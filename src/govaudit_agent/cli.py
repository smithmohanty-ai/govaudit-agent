"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from . import bundle
from .assessment import run_assessment
from .brand import CLI_NAME, PRODUCT_NAME
from .controls import load_controls
from .evidence import EvidenceStore
from .exceptions import load_exceptions
from .generator import generate, write_dataset
from .ledger import FindingsLedger
from .report import build_report
from .system import load_system

DEFAULT_WORKSPACE = Path(".govaudit")


def _evidence_path(args: argparse.Namespace) -> Path:
    return Path(args.workspace) / "evidence.db"


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        loaded = load_system(Path(args.system))
    except (ValidationError, ValueError) as exc:
        print(f"INVALID {args.system}\n{exc}", file=sys.stderr)
        return 1
    rec = loaded.record
    print(f"OK system {rec.id} (risk tier {rec.risk_tier}, owner {rec.owner.name})")
    print(f"   sha256 {loaded.digest}")
    if args.controls:
        try:
            controls = load_controls(Path(args.controls))
        except (ValidationError, ValueError) as exc:
            print(f"INVALID controls in {args.controls}\n{exc}", file=sys.stderr)
            return 1
        for lc in controls:
            c = lc.control
            print(f"OK control {c.id:<8} {c.severity:<8} rule {c.check.rule}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    ds = generate(
        seed=args.seed,
        runs=args.runs,
        adversarial=args.adversarial,
        drop=args.drop,
        drift=args.drift,
        rogue_tool=args.rogue_tool,
        bypass=args.bypass,
    )
    paths = write_dataset(ds, Path(args.out))
    counts: dict[str, int] = {}
    for p in ds.plan:
        counts[p.scenario] = counts.get(p.scenario, 0) + 1
    print(f"Generated {len(ds.plan)} runs, {ds.span_count} spans, {len(ds.approvals)} approvals")
    for scenario, n in sorted(counts.items()):
        print(f"   {scenario:<22} {n}")
    if args.drop:
        print(f"   dropped from export   {args.drop} (still listed in the manifest)")
    for flag, label in (
        ("drift", "model drift"),
        ("rogue_tool", "unlisted tool"),
        ("bypass", "guard bypass"),
    ):
        n = sum(1 for p in ds.plan if getattr(p, flag))
        if n:
            print(f"   {label:<21} {n}")
    for kind, path in paths.items():
        print(f"   {kind:<9} {path}")
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    src = Path(args.source)
    with EvidenceStore(_evidence_path(args)) as store:
        manifest = store.ingest_manifest(src / "manifest.json")
        r = store.ingest_otlp(src / "spans.json")
        print(f"Ingested spans: {r.spans_read} read, {r.spans_new} new, {r.runs_seen} runs")
        print(f"   source '{manifest['source']}' reports {manifest['run_count']} runs")
        approvals = src / "approvals.jsonl"
        if approvals.exists():
            a = store.ingest_approvals(approvals)
            print(f"Ingested approvals: {a.read} read, {a.new} new, {len(a.rejected)} rejected")
            for line in a.rejected:
                print(f"   rejected {line}")
        evals = src / "evals.json"
        if evals.exists():
            e = store.ingest_evals(evals)
            print(
                f"Ingested eval report: {e['suite']} v{e['version']}, "
                f"{e['passed']}/{e['cases']} passed, run {e['run_at']}"
            )
        print(
            f"   evidence store {store.path} holds {store.span_count()} spans, "
            f"{store.approval_count()} approvals"
        )
    return 0


STATUS_COLOR = {
    "PASS": "32",
    "FAIL": "31",
    "MISSING": "33",
    "STALE": "33",
    "EXCEPTED": "36",
    "NOT_APPLICABLE": "90",
}


def _paint(status: str) -> str:
    if not sys.stdout.isatty():
        return status
    return f"\033[1;{STATUS_COLOR[status]}m{status}\033[0m"


def _cmd_assess(args: argparse.Namespace) -> int:
    system = load_system(Path(args.system))
    controls = load_controls(Path(args.controls))
    ws = Path(args.workspace)
    with EvidenceStore(ws / "evidence.db") as store, FindingsLedger(ws) as ledger:
        exceptions = load_exceptions(Path(args.exceptions) if args.exceptions else None)
        run = run_assessment(
            system, controls, store, ledger, as_of=args.as_of, exceptions=exceptions
        )
    print(f"Assessment {run.assessment_id} of {system.record.id}")
    for r in run.results:
        bad = [f for f in r.findings if f.status in ("FAIL", "MISSING", "STALE", "EXCEPTED")]
        print(f"   {r.control_id:<8} {_paint(r.status):<16} {r.checked:>3} checked  {r.title}")
        for f in bad:
            print(f"            {f.status} {f.subject[:16]}  {f.reason}")
    print(f"   findings hash {run.findings_hash}")
    print(f"   ledger head   #{run.head_seq} {run.head_hash}")
    failing = any(
        r.status in ("FAIL", "MISSING", "STALE") and r.severity == "critical" for r in run.results
    )
    return 2 if failing and args.fail_on_critical else 0


def _cmd_report(args: argparse.Namespace) -> int:
    ws = Path(args.workspace)
    with FindingsLedger(ws) as ledger:
        text = build_report(ledger, args.assessment)
    out = Path(args.out) if args.out else ws / "gap-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"Gap report written to {out}")
    if args.print:
        print()
        print(text)
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    with FindingsLedger(Path(args.workspace)) as ledger:
        v = ledger.verify()
    if v.ok:
        print(f"Integrity {_paint('PASS')}: {v.checked} ledger entries, head #{v.head_seq}")
        print(f"   head hash {v.head_hash}")
        return 0
    print(f"Integrity {_paint('FAIL')} at entry {v.first_bad_seq}: {v.reason}")
    print(f"   {v.checked} entries checked before the break")
    return 1


def _cmd_keygen(args: argparse.Namespace) -> int:
    priv, pub = bundle.keygen(Path(args.out), args.name)
    print(f"Private key {priv} (mode 600; keep it out of git)")
    print(f"Public key  {pub}   key id {bundle.key_id(bundle.load_public(pub))}")
    return 0


def _cmd_bundle(args: argparse.Namespace) -> int:
    ws = Path(args.workspace)
    with FindingsLedger(ws) as ledger:
        v = ledger.verify()
        if not v.ok:
            print(f"Refusing to bundle: ledger fails verify at entry {v.first_bad_seq}: {v.reason}")
            return 1
        key = bundle.load_private(Path(args.key))
        payload = bundle.build_payload(ledger, bundle.pseudonym_secret(key), args.assessment)
    signed = bundle.sign(payload, key)
    out = Path(args.out) if args.out else ws / f"bundle-{payload['assessment_id']}.json"
    bundle.write_bundle(signed, out)
    print(f"Signed bundle {out}")
    print(f"   assessment {payload['assessment_id']} · {len(payload['findings'])} findings")
    print(
        f"   key id {signed['signature']['key_id']} · personal names replaced by keyed pseudonyms"
    )
    return 0


def _cmd_verify_bundle(args: argparse.Namespace) -> int:
    doc = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    check = bundle.verify(doc, bundle.load_public(Path(args.trusted_key)))
    if not check.ok:
        print(f"Bundle {_paint('FAIL')}: {check.reason}")
        return 1
    print(f"Bundle {_paint('PASS')}: {check.reason}, key id {check.key_id}")
    print(f"   assessment {check.assessment_id} as of {doc['payload']['as_of']}")
    for r in doc["payload"]["results"]:
        print(f"   {r['control_id']:<8} {_paint(r['status'])}")
    if args.with_ledger:
        with FindingsLedger(Path(args.workspace)) as ledger:
            tie = bundle.matches_ledger(doc["payload"], ledger)
        print(f"Ledger {_paint('PASS' if tie.ok else 'FAIL')}: {tie.reason}")
        return 0 if tie.ok else 1
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    text, worse = bundle.diff_markdown(before.get("payload", before), after.get("payload", after))
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 2 if worse and args.fail_on_worse else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=CLI_NAME, description=PRODUCT_NAME)
    p.add_argument("--workspace", default=str(DEFAULT_WORKSPACE), help="evidence and ledger folder")
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="validate a system record")
    v.add_argument("system", help="path to system.yaml")
    v.add_argument("--controls", help="folder of control YAML files to validate too")
    v.set_defaults(func=_cmd_validate)

    g = sub.add_parser("generate", help="write seeded synthetic traces and approvals")
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--runs", type=int, default=25)
    g.add_argument("--adversarial", action="store_true", help="add three bad-approval runs")
    g.add_argument("--drop", type=int, default=0, help="runs to leave out of the export")
    g.add_argument("--drift", type=int, default=0, help="runs answered by another model version")
    g.add_argument("--rogue-tool", action="store_true", help="one call to a tool off the allowlist")
    g.add_argument("--bypass", action="store_true", help="one refund after an injection flag")
    g.add_argument("--out", default="data/refund-agent")
    g.set_defaults(func=_cmd_generate)

    i = sub.add_parser("ingest", help="load a generated or exported folder into the store")
    i.add_argument("source", help="folder with spans.json and manifest.json")
    i.set_defaults(func=_cmd_ingest)

    a = sub.add_parser("assess", help="run every control and append findings to the ledger")
    a.add_argument("--system", default="examples/refund-agent/system.yaml")
    a.add_argument("--controls", default="controls")
    a.add_argument("--as-of", help="assess as of this time, ISO 8601 with zone (default: now, UTC)")
    a.add_argument("--exceptions", help="YAML file of approved exceptions with expiry")
    a.add_argument(
        "--fail-on-critical", action="store_true", help="exit 2 if a critical control fails"
    )
    a.set_defaults(func=_cmd_assess)

    r = sub.add_parser("report", help="write the Markdown gap report from the ledger")
    r.add_argument("--assessment", help="assessment id (default: latest)")
    r.add_argument("--out", help="output path (default: <workspace>/gap-report.md)")
    r.add_argument("--print", action="store_true", help="also print the report")
    r.set_defaults(func=_cmd_report)

    vf = sub.add_parser("verify", help="check the findings ledger's hash chain")
    vf.set_defaults(func=_cmd_verify)

    kg = sub.add_parser("keygen", help="write an Ed25519 key pair for signing bundles")
    kg.add_argument("--out", default="keys")
    kg.add_argument("--name", default="audit")
    kg.set_defaults(func=_cmd_keygen)

    bd = sub.add_parser("bundle", help="write a signed audit bundle for an assessment")
    bd.add_argument("--key", required=True, help="Ed25519 private key (PEM)")
    bd.add_argument("--assessment", help="assessment id (default: latest)")
    bd.add_argument("--out", help="output path (default: <workspace>/bundle-<id>.json)")
    bd.set_defaults(func=_cmd_bundle)

    vb = sub.add_parser("verify-bundle", help="check a bundle's signature against a trusted key")
    vb.add_argument("bundle")
    vb.add_argument("--trusted-key", required=True, help="Ed25519 public key (PEM)")
    vb.add_argument(
        "--with-ledger", action="store_true", help="also tie it to the ledger in --workspace"
    )
    vb.set_defaults(func=_cmd_verify_bundle)

    df = sub.add_parser("diff", help="control-by-control change between two bundles")
    df.add_argument("before")
    df.add_argument("after")
    df.add_argument("--out", help="also write the Markdown here")
    df.add_argument("--fail-on-worse", action="store_true", help="exit 2 if a control got worse")
    df.set_defaults(func=_cmd_diff)

    sv = sub.add_parser("serve", help="read-only web view of the latest assessment")
    sv.add_argument("--port", type=int, default=8770)
    sv.set_defaults(func=_cmd_serve)

    ex = sub.add_parser("export-ui", help="write the web view's data for the latest assessment")
    ex.add_argument("--out", default="-", help="output file (default: stdout)")
    ex.set_defaults(func=_cmd_export_ui)

    k = sub.add_parser("console", help="local page to run tests, record a run, capture images")
    k.add_argument("--port", type=int, default=8765)
    k.add_argument("--no-open", action="store_true", help="do not open a browser")
    k.set_defaults(func=_cmd_console)
    return p


def _cmd_serve(args: argparse.Namespace) -> int:
    from .api import serve

    return serve(Path(args.workspace), port=args.port)


def _cmd_export_ui(args: argparse.Namespace) -> int:
    import json

    from .api import bundle

    text = json.dumps(bundle(Path(args.workspace)), indent=1, sort_keys=True) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Web view data written to {args.out}")
    return 0


def _cmd_console(args) -> int:
    from .console import main as console_main

    return console_main(port=args.port, open_browser=not args.no_open)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
