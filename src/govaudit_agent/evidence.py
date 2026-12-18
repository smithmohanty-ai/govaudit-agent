"""Evidence store: spans, approvals and source manifests in one SQLite file.

The store keeps evidence as it arrived. It never decides whether a control passed;
that is the rule engine's job.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .hashing import action_digest, canonical_json, sha256_hex

SCHEMA = """
CREATE TABLE IF NOT EXISTS spans (
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_span_id TEXT,
    name TEXT NOT NULL,
    start_ns INTEGER NOT NULL,
    end_ns INTEGER NOT NULL,
    operation TEXT,
    tool_name TEXT,
    status_code INTEGER,
    attributes TEXT NOT NULL,
    resource TEXT NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX IF NOT EXISTS spans_tool ON spans (tool_name);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    approver_name TEXT NOT NULL,
    approver_role TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    action_digest TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS approvals_run ON approvals (run_id);
CREATE TABLE IF NOT EXISTS eval_reports (
    suite TEXT NOT NULL,
    version TEXT NOT NULL,
    run_at TEXT NOT NULL,
    cases INTEGER NOT NULL,
    passed INTEGER NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (suite, version, run_at)
);
CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY,
    run_count INTEGER NOT NULL,
    run_ids TEXT NOT NULL,
    window_start TEXT,
    window_end TEXT
);
"""


def _value(v: dict[str, Any]) -> Any:
    if "stringValue" in v:
        return v["stringValue"]
    if "intValue" in v:
        return int(v["intValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "boolValue" in v:
        return bool(v["boolValue"])
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values", [])]
    return None


def _attrs(items: list[dict[str, Any]] | None) -> dict[str, Any]:
    return {a["key"]: _value(a.get("value", {})) for a in items or []}


@dataclass(frozen=True)
class ApprovalIngestResult:
    read: int
    new: int
    rejected: list[str]


@dataclass(frozen=True)
class IngestResult:
    spans_read: int
    spans_new: int
    runs_seen: int


def _is_aware(value: Any) -> bool:
    """True for an ISO 8601 string that carries a time zone ("Z" or an offset)."""
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


class EvidenceStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> EvidenceStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- ingest -------------------------------------------------------------

    def ingest_otlp(self, path: Path) -> IngestResult:
        doc = json.loads(path.read_text(encoding="utf-8"))
        read = new = 0
        traces: set[str] = set()
        with self.db:
            for rs in doc.get("resourceSpans", []):
                resource = _attrs(rs.get("resource", {}).get("attributes"))
                for ss in rs.get("scopeSpans", []):
                    for s in ss.get("spans", []):
                        read += 1
                        attrs = _attrs(s.get("attributes"))
                        traces.add(s["traceId"])
                        cur = self.db.execute(
                            "INSERT OR IGNORE INTO spans VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                s["traceId"],
                                s["spanId"],
                                s.get("parentSpanId"),
                                s["name"],
                                int(s["startTimeUnixNano"]),
                                int(s["endTimeUnixNano"]),
                                attrs.get("gen_ai.operation.name"),
                                attrs.get("gen_ai.tool.name"),
                                s.get("status", {}).get("code"),
                                json.dumps(attrs, sort_keys=True),
                                json.dumps(resource, sort_keys=True),
                            ),
                        )
                        new += cur.rowcount
        return IngestResult(spans_read=read, spans_new=new, runs_seen=len(traces))

    def ingest_approvals(self, path: Path) -> ApprovalIngestResult:
        """Load approval events. An event whose stated digest does not match its own
        action is rejected: the digest is recomputed here, never trusted."""
        read = new = 0
        rejected: list[str] = []
        with self.db:
            for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                read += 1
                e = json.loads(line)
                tool = e["action"]["tool"]
                args = e["action"]["arguments"]
                computed = action_digest(tool, args)
                if computed != e.get("action_digest"):
                    rejected.append(f"line {line_no} ({e.get('approval_id')}): digest mismatch")
                    continue
                if not (_is_aware(e.get("approved_at")) and _is_aware(e.get("expires_at"))):
                    rejected.append(
                        f"line {line_no} ({e.get('approval_id')}): "
                        "timestamps must be ISO 8601 with a time zone"
                    )
                    continue
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO approvals VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        e["approval_id"],
                        e["run_id"],
                        e["decision"],
                        e["approver"]["name"],
                        e["approver"]["role"],
                        tool,
                        canonical_json(args),
                        computed,
                        e["approved_at"],
                        e["expires_at"],
                    ),
                )
                new += cur.rowcount
        return ApprovalIngestResult(read=read, new=new, rejected=rejected)

    def ingest_manifest(self, path: Path) -> dict[str, Any]:
        m = json.loads(path.read_text(encoding="utf-8"))
        if len(set(m["run_ids"])) != len(m["run_ids"]):
            raise ValueError(f"{path}: run_ids lists the same run more than once")
        if m["run_count"] != len(m["run_ids"]):
            raise ValueError(f"{path}: run_count does not match the run_ids listed")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?)",
                (
                    m["source"],
                    m["run_count"],
                    json.dumps(m["run_ids"]),
                    m.get("window_start"),
                    m.get("window_end"),
                ),
            )
        return m

    def ingest_evals(self, path: Path) -> dict[str, Any]:
        """Load an offline eval run: suite, version, when it ran, cases and passes."""
        raw = path.read_bytes()
        e = json.loads(raw)
        for key in ("suite", "version", "run_at", "cases", "passed"):
            if key not in e:
                raise ValueError(f"{path}: eval report has no '{key}'")
        if not _is_aware(e["run_at"]):
            raise ValueError(f"{path}: run_at must be ISO 8601 with a time zone")
        if not 0 <= int(e["passed"]) <= int(e["cases"]):
            raise ValueError(f"{path}: passed must be between 0 and cases")
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO eval_reports VALUES (?,?,?,?,?,?)",
                (
                    e["suite"],
                    str(e["version"]),
                    e["run_at"],
                    int(e["cases"]),
                    int(e["passed"]),
                    sha256_hex(raw),
                ),
            )
        return e

    # ---- queries ------------------------------------------------------------

    def eval_reports(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM eval_reports ORDER BY run_at DESC").fetchall()
        return [dict(r) for r in rows]

    def spans_by_operation(self, operation: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM spans WHERE operation = ? ORDER BY start_ns, trace_id", (operation,)
        ).fetchall()
        return [self._span(r) for r in rows]

    def guardrail_spans(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM spans WHERE name LIKE 'guardrail %' ORDER BY start_ns, trace_id"
        ).fetchall()
        return [self._span(r) for r in rows]

    def span_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM spans").fetchone()[0]

    def run_ids(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT DISTINCT trace_id FROM spans")}

    def spans_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM spans WHERE trace_id = ? ORDER BY start_ns", (run_id,)
        ).fetchall()
        return [self._span(r) for r in rows]

    def tool_calls(self, tools: list[str]) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(tools))
        rows = self.db.execute(
            f"SELECT * FROM spans WHERE tool_name IN ({marks}) ORDER BY start_ns, trace_id",
            tools,
        ).fetchall()
        return [self._span(r) for r in rows]

    def approvals_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM approvals WHERE run_id = ? ORDER BY approved_at, approval_id",
            (run_id,),
        ).fetchall()
        return [{**dict(r), "arguments": json.loads(r["arguments"])} for r in rows]

    def approval_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]

    def sources(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM sources ORDER BY name").fetchall()
        return [{**dict(r), "run_ids": json.loads(r["run_ids"])} for r in rows]

    @staticmethod
    def _span(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["attributes"] = json.loads(d["attributes"])
        d["resource"] = json.loads(d["resource"])
        return d
