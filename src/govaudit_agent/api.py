"""Read-only local API over the findings ledger and the evidence store, for the web view.

Standard library only. Every response is built from the ledger and the evidence store
as they are on disk at the time of the request; nothing here writes to either. The
same `bundle` is what `govaudit export-ui` writes, so the web view reads one shape
whether it talks to this server or opens a saved file.
"""

from __future__ import annotations

import json
import mimetypes
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import status
from .brand import PRODUCT_NAME, TAGLINE
from .evidence import EvidenceStore
from .ledger import FindingsLedger

_LOCK = threading.Lock()
DEFAULT_PORT = 8770


def _runs(store: EvidenceStore) -> list[dict[str, Any]]:
    out = []
    for run_id in sorted(store.run_ids()):
        spans = store.spans_for_run(run_id)
        out.append(
            {
                "run_id": run_id,
                "started_ns": spans[0]["start_ns"] if spans else None,
                "span_count": len(spans),
                "tools": sorted({s["tool_name"] for s in spans if s["tool_name"]}),
            }
        )
    out.sort(key=lambda r: (r["started_ns"] or 0, r["run_id"]))
    return out


def bundle(workspace: Path) -> dict[str, Any]:
    """Everything the web view shows for the latest assessment in `workspace`."""
    result: dict[str, Any] = {
        "product": {"name": PRODUCT_NAME, "tagline": TAGLINE},
        "assessment": None,
        "controls": [],
        "findings": [],
        "runs": [],
        "integrity": None,
        "statuses": status.export(),
    }
    if not (workspace / "findings.db").exists():
        return result
    with FindingsLedger(workspace) as ledger:
        result["integrity"] = asdict(ledger.verify())
        aid = ledger.latest_assessment_id()
        if aid is None:
            return result
        entries = ledger.entries(aid)
    started = next(e for e in entries if e["kind"] == "assessment_started")
    completed = next(e for e in entries if e["kind"] == "assessment_completed")
    s = started["body"]
    result["assessment"] = {
        "id": aid,
        "as_of": s["as_of"],
        "system": s["system"],
        "evidence_counts": s["evidence_counts"],
        "findings_hash": completed["body"]["findings_hash"],
        "first_seq": started["seq"],
        "last_seq": completed["seq"],
        "head_hash": completed["hash"],
    }
    result["controls"] = [
        r | {"frameworks": s["frameworks"].get(r["control_id"], [])}
        for r in completed["body"]["results"]
    ]
    result["findings"] = [
        {"seq": e["seq"], "hash": e["hash"], **e["body"]} for e in entries if e["kind"] == "finding"
    ]
    evidence_db = workspace / "evidence.db"
    if evidence_db.exists():
        with EvidenceStore(evidence_db) as store:
            result["runs"] = _runs(store)
    return result


def make_handler(workspace: Path, static_dir: Path | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "govaudit"

        def log_message(self, format, *args):  # noqa: A002  keep the terminal quiet for demos
            return

        def _json(self, code: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _local_only(self) -> bool:
            """Refuse requests not addressed to this local server (DNS rebinding) and
            requests a page on another site makes (cross-site reads)."""
            port = self.server.server_address[1]
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host", "") not in allowed:
                self._json(403, {"error": "host not allowed"})
                return False
            origin = self.headers.get("Origin")
            if origin is not None and origin.removeprefix("http://") not in allowed:
                self._json(403, {"error": "origin not allowed"})
                return False
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                self._json(403, {"error": "cross-site request refused"})
                return False
            return True

        def do_GET(self):
            if not self._local_only():
                return None
            path = self.path.split("?", 1)[0]
            if path == "/api/bundle":
                with _LOCK:
                    return self._json(200, bundle(workspace))
            if path == "/api/health":
                return self._json(200, {"ok": True})
            if path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            return self._static(path)

        def _read_only(self):
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_PATCH = do_DELETE = _read_only

        def _static(self, path: str):
            if static_dir is None:
                return self._json(404, {"error": "web view not built: run pnpm build in ui/"})
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (static_dir / rel).resolve()
            if not target.is_relative_to(static_dir.resolve()) or not target.is_file():
                return self._json(404, {"error": "not found"})
            data = target.read_bytes()
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

    return Handler


def default_static_dir() -> Path | None:
    built = Path(__file__).resolve().parents[2] / "ui" / "dist"
    return built if (built / "index.html").exists() else None


def make_server(workspace: Path, port: int = DEFAULT_PORT, static_dir: Path | None = None):
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(workspace, static_dir))


def serve(workspace: Path, port: int = DEFAULT_PORT) -> int:
    static_dir = default_static_dir()
    server = make_server(workspace, port, static_dir)
    print(f"{PRODUCT_NAME} web view on http://127.0.0.1:{port}/ (read-only, Ctrl+C to stop)")
    if static_dir is None:
        print("   ui/dist not found: build it with `cd ui && pnpm install && pnpm build`")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
