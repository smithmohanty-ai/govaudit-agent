"""Signed audit bundle: one assessment's results and findings, with personal names
replaced by digests, signed with Ed25519 so an auditor can check it offline.

The bundle carries the ledger head hash and the hash of every ledger entry it came from,
so anyone who also holds the ledger can tie the bundle back to it (`verify-bundle
--workspace`). Without the ledger, the signature alone proves who issued the bundle and
that nothing in it changed since.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .hashing import canonical_json, sha256_hex
from .ledger import FindingsLedger

FORMAT = "govaudit-bundle/1"
PERSON_KEYS = {"approver", "owner"}
GAPS = ("FAIL", "MISSING", "STALE")
PSEUDONYM = re.compile(r"person:[0-9a-f]{16}")


# ---- keys ------------------------------------------------------------------------


def keygen(out_dir: Path, name: str = "audit") -> tuple[Path, Path]:
    """Write a new Ed25519 key pair. The private key file is readable by its owner only."""
    out_dir.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    priv = out_dir / f"{name}.key"
    pub = out_dir / f"{name}.pub"
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(priv, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    pub.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return priv, pub


def load_private(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"{path}: not an Ed25519 private key")
    return key


def load_public(path: Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError(f"{path}: not an Ed25519 public key")
    return key


def key_id(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return sha256_hex(raw)[:16]


# ---- redaction -------------------------------------------------------------------


def pseudonym_secret(key: Ed25519PrivateKey) -> bytes:
    """A secret derived from the issuer's private key, so pseudonyms cannot be reversed
    by hashing a list of likely names. Only the issuer can map one back to a person."""
    raw = key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return hashlib.sha256(b"govaudit-pseudonym/1" + raw).digest()


def redact(value: Any, secret: bytes | None, parent: str = "") -> Any:
    """Replace personal names under approver and owner with a keyed pseudonym (HMAC), or
    with "*" when no secret is given. Roles stay, because a control checks roles."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "name" and parent in PERSON_KEYS and isinstance(v, str):
                if secret is None:
                    out[k] = "*"
                else:
                    mac = hmac.new(secret, v.encode("utf-8"), hashlib.sha256).hexdigest()
                    out[k] = "person:" + mac[:16]
            else:
                out[k] = redact(v, secret, k)
        return out
    if isinstance(value, list):
        return [redact(v, secret, parent) for v in value]
    return value


# ---- build, sign, verify ---------------------------------------------------------


def build_payload(
    ledger: FindingsLedger, secret: bytes, assessment_id: str | None = None
) -> dict[str, Any]:
    aid = assessment_id or ledger.latest_assessment_id()
    if aid is None:
        raise ValueError("no completed assessment in the ledger; run assess first")
    entries = ledger.entries(aid)
    started = next(e for e in entries if e["kind"] == "assessment_started")
    completed = next(e for e in entries if e["kind"] == "assessment_completed")
    findings = [e for e in entries if e["kind"] == "finding"]
    return {
        "format": FORMAT,
        "assessment_id": aid,
        "as_of": started["body"]["as_of"],
        "system": started["body"]["system"],
        "controls": started["body"]["controls"],
        "frameworks": started["body"]["frameworks"],
        "evidence_counts": started["body"]["evidence_counts"],
        "exceptions": started["body"].get("exceptions", []),
        "results": completed["body"]["results"],
        "findings_hash": completed["body"]["findings_hash"],
        "findings": [{"seq": f["seq"], **redact(f["body"], secret)} for f in findings],
        "ledger": {
            "first_seq": started["seq"],
            "head_seq": completed["seq"],
            "head_hash": completed["hash"],
            "entry_hashes": {str(e["seq"]): e["hash"] for e in entries},
        },
    }


def sign(payload: dict[str, Any], key: Ed25519PrivateKey) -> dict[str, Any]:
    message = canonical_json(payload).encode("utf-8")
    pub = key.public_key()
    return {
        "payload": payload,
        "signature": {
            "alg": "Ed25519",
            "key_id": key_id(pub),
            "value": base64.b64encode(key.sign(message)).decode("ascii"),
        },
    }


@dataclass(frozen=True)
class BundleCheck:
    ok: bool
    reason: str
    key_id: str = ""
    assessment_id: str = ""


def verify(bundle: dict[str, Any], trusted: Ed25519PublicKey) -> BundleCheck:
    try:
        payload = bundle["payload"]
        sig = bundle["signature"]
        value = base64.b64decode(sig["value"], validate=True)
    except (KeyError, TypeError, ValueError):
        return BundleCheck(False, "not a signed bundle")
    if sig.get("alg") != "Ed25519":
        return BundleCheck(False, f"unsupported algorithm {sig.get('alg')!r}")
    if payload.get("format") != FORMAT:
        return BundleCheck(False, f"unknown bundle format {payload.get('format')!r}")
    kid = key_id(trusted)
    if sig.get("key_id") != kid:
        return BundleCheck(False, "signed by a different key than the trusted one", kid)
    try:
        trusted.verify(value, canonical_json(payload).encode("utf-8"))
    except InvalidSignature:
        return BundleCheck(False, "signature does not match the bundle contents", kid)
    return BundleCheck(True, "signature valid", kid, payload["assessment_id"])


def matches_ledger(payload: dict[str, Any], ledger: FindingsLedger) -> BundleCheck:
    """Tie a bundle to a ledger: same entry hashes for the assessment, and a ledger that
    still verifies."""
    v = ledger.verify()
    if not v.ok:
        return BundleCheck(False, f"ledger fails verify at entry {v.first_bad_seq}: {v.reason}")
    entries = {str(e["seq"]): e["hash"] for e in ledger.entries(payload["assessment_id"])}
    if entries != payload["ledger"]["entry_hashes"]:
        return BundleCheck(False, "bundle entry hashes differ from the ledger")
    # The verifier does not hold the pseudonym secret, so names are masked on both sides
    # and everything else must match exactly.
    from_ledger = [
        {"seq": e["seq"], **redact(e["body"], None)}
        for e in ledger.entries(payload["assessment_id"])
        if e["kind"] == "finding"
    ]
    if canonical_json(from_ledger) != canonical_json(redact(payload["findings"], None)):
        return BundleCheck(False, "bundle findings differ from the ledger")
    # Names are masked above, so check the pseudonyms on their own: well formed, and one
    # pseudonym per person in both directions.
    pairs: list[tuple[str, str]] = []
    for e, b in zip(
        [e for e in ledger.entries(payload["assessment_id"]) if e["kind"] == "finding"],
        payload["findings"],
        strict=True,
    ):
        _name_pairs(e["body"], b, "", pairs)
    forward: dict[str, str] = {}
    backward: dict[str, str] = {}
    for real, alias in pairs:
        if not PSEUDONYM.fullmatch(alias):
            return BundleCheck(False, f"malformed pseudonym {alias[:24]!r}")
        if forward.setdefault(real, alias) != alias or backward.setdefault(alias, real) != real:
            return BundleCheck(False, "pseudonyms are not one per person")
    return BundleCheck(True, "bundle matches the ledger", assessment_id=payload["assessment_id"])


def _name_pairs(real: Any, alias: Any, parent: str, out: list[tuple[str, str]]) -> None:
    if isinstance(real, dict) and isinstance(alias, dict):
        for k, v in real.items():
            if k == "name" and parent in PERSON_KEYS and isinstance(v, str):
                out.append((v, str(alias.get(k, ""))))
            elif k in alias:
                _name_pairs(v, alias[k], k, out)
    elif isinstance(real, list) and isinstance(alias, list):
        for r, a in zip(real, alias, strict=False):
            _name_pairs(r, a, parent, out)


def write_bundle(bundle: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bundle, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# ---- diff, for a pull request summary ---------------------------------------------


def diff_markdown(before: dict[str, Any], after: dict[str, Any]) -> tuple[str, bool]:
    """Control-by-control change between two bundles' payloads. Returns the Markdown and
    whether any control got worse."""
    rank = {"PASS": 0, "NOT_APPLICABLE": 0, "EXCEPTED": 1, "STALE": 2, "MISSING": 3, "FAIL": 4}
    old = {r["control_id"]: r for r in before["results"]}
    new = {r["control_id"]: r for r in after["results"]}
    rows, worse = [], False
    for cid in sorted(set(old) | set(new)):
        a, b = old.get(cid), new.get(cid)
        sa, sb = (a or {}).get("status", "absent"), (b or {}).get("status", "absent")
        fa = sum(v for k, v in (a or {}).get("counts", {}).items() if k in GAPS)
        fb = sum(v for k, v in (b or {}).get("counts", {}).items() if k in GAPS)
        if a is None or b is None:
            change = "new control" if a is None else "removed"
            worse = worse or (a is None and fb > 0) or b is None
        elif rank.get(sb, 0) > rank.get(sa, 0) or fb > fa:
            change, worse = "worse", True
        elif rank.get(sb, 0) < rank.get(sa, 0) or fb < fa:
            change = "better"
        else:
            change = "same"
        rows.append(f"| {cid} | {sa} | {sb} | {fa} → {fb} | {change} |")
    head = [
        "## Control impact",
        "",
        f"Before `{before['assessment_id']}` · after `{after['assessment_id']}`",
        "",
        "| Control | Before | After | Gaps | Change |",
        "| --- | --- | --- | --- | --- |",
    ]
    return "\n".join(head + rows) + "\n", worse
