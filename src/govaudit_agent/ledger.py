"""Append-only, hash-chained findings ledger.

Each entry stores the hash of the entry before it. SQLite triggers refuse updates and
deletes, and the head (last sequence number and hash) is also written to a file next
to the database, so a cut tail is caught even if the database is replaced.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .hashing import canonical_json, sha256_hex

GENESIS = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    seq INTEGER PRIMARY KEY,
    assessment_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    body TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS entries_no_update BEFORE UPDATE ON entries
BEGIN SELECT RAISE(ABORT, 'findings ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS entries_no_delete BEFORE DELETE ON entries
BEGIN SELECT RAISE(ABORT, 'findings ledger is append-only'); END;
"""


def entry_hash(
    seq: int, assessment_id: str, kind: str, recorded_at: str, body: str, prev: str
) -> str:
    return sha256_hex(
        prev
        + canonical_json(
            {
                "seq": seq,
                "assessment_id": assessment_id,
                "kind": kind,
                "recorded_at": recorded_at,
                "body": body,
            }
        )
    )


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    checked: int
    head_seq: int
    head_hash: str
    first_bad_seq: int | None = None
    reason: str = ""


class FindingsLedger:
    def __init__(self, workspace: Path):
        workspace.mkdir(parents=True, exist_ok=True)
        self.path = workspace / "findings.db"
        self.head_path = workspace / "ledger.head"
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> FindingsLedger:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def head(self) -> tuple[int, str]:
        row = self.db.execute("SELECT seq, hash FROM entries ORDER BY seq DESC LIMIT 1").fetchone()
        return (row["seq"], row["hash"]) if row else (0, GENESIS)

    def next_assessment_id(self) -> str:
        n = self.db.execute(
            "SELECT COUNT(*) FROM entries WHERE kind = 'assessment_started'"
        ).fetchone()[0]
        return f"asm-{n + 1:04d}"

    def append(self, assessment_id: str, kind: str, body: dict[str, Any]) -> tuple[int, str]:
        seq, prev = self.head()
        seq += 1
        recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        body_json = canonical_json(body)
        h = entry_hash(seq, assessment_id, kind, recorded_at, body_json, prev)
        with self.db:
            self.db.execute(
                "INSERT INTO entries VALUES (?,?,?,?,?,?,?)",
                (seq, assessment_id, kind, recorded_at, body_json, prev, h),
            )
        self.head_path.write_text(json.dumps({"seq": seq, "hash": h}) + "\n")
        return seq, h

    def entries(self, assessment_id: str | None = None) -> list[dict[str, Any]]:
        if assessment_id:
            rows = self.db.execute(
                "SELECT * FROM entries WHERE assessment_id = ? ORDER BY seq", (assessment_id,)
            )
        else:
            rows = self.db.execute("SELECT * FROM entries ORDER BY seq")
        return [{**dict(r), "body": json.loads(r["body"])} for r in rows]

    def latest_assessment_id(self) -> str | None:
        row = self.db.execute(
            "SELECT assessment_id FROM entries WHERE kind = 'assessment_completed' "
            "ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else None

    def verify(self) -> VerifyResult:
        """Walk the chain from the start. Integrity only: says nothing about controls."""
        prev = GENESIS
        expected_seq = 1
        checked = 0
        rows = self.db.execute("SELECT * FROM entries ORDER BY seq").fetchall()
        for r in rows:
            if r["seq"] != expected_seq:
                return VerifyResult(
                    False,
                    checked,
                    expected_seq - 1,
                    prev,
                    expected_seq,
                    f"entry {expected_seq} is missing (next present is {r['seq']})",
                )
            if r["prev_hash"] != prev:
                return VerifyResult(
                    False,
                    checked,
                    r["seq"],
                    prev,
                    r["seq"],
                    f"entry {r['seq']} does not link to entry {r['seq'] - 1}",
                )
            h = entry_hash(
                r["seq"], r["assessment_id"], r["kind"], r["recorded_at"], r["body"], prev
            )
            if h != r["hash"]:
                return VerifyResult(
                    False,
                    checked,
                    r["seq"],
                    prev,
                    r["seq"],
                    f"entry {r['seq']} content does not match its hash",
                )
            prev = h
            expected_seq += 1
            checked += 1
        last_seq = expected_seq - 1
        if self.head_path.exists():
            head = json.loads(self.head_path.read_text())
            if head["seq"] != last_seq or head["hash"] != prev:
                return VerifyResult(
                    False,
                    checked,
                    last_seq,
                    prev,
                    last_seq + 1,
                    f"ledger ends at entry {last_seq} but the head file records entry "
                    f"{head['seq']}: entries were cut from the end",
                )
        elif checked:
            return VerifyResult(False, checked, last_seq, prev, None, "head file is missing")
        return VerifyResult(True, checked, last_seq, prev)
