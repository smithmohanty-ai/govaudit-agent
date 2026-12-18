"""Local test console: run the tests and the eval, record a demo run, capture screenshots.

`govaudit console` serves one page on 127.0.0.1 with three tabs:

- Tests: runs the pytest suite and shows every case, tagged with its eval case id.
- Record: replays the demo steps in a scratch folder and keeps each step's command,
  output, exit code, timing and the files it changed, so a run can be stepped through later.
- Images: lists the PNGs in docs/img and captures fresh screenshots of the tabs for the README.

Everything is written under .govaudit/console/, which git ignores.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .brand import PRODUCT_NAME as NAME

# --- what this repo runs -------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    title: str
    args: tuple[str, ...] = ()  # CLI arguments, run as `<cli> <args>` in the scratch folder
    action: Callable[[Path], str] | None = None  # a scripted change instead of a command
    expect: int = 0  # exit code that means the step behaved as designed


def _show_unapproved_payment(work: Path) -> str:
    """The HITL-01 failure for the unapproved payment, with its evidence chain."""
    report = (work / ".govaudit" / "gap-report.md").read_text()
    out, keep = [], False
    for line in report.splitlines():
        if line.startswith("### HITL-01 FAIL: no approval for action"):
            keep = True
        elif keep and line.startswith("### "):
            break
        if keep:
            out.append(line)
    return "\n".join(out).strip() or "no unapproved payment in the report"


def _flip_fail_to_pass(work: Path) -> str:
    """Someone edits the ledger directly: that FAIL becomes a PASS."""
    import sqlite3

    db = sqlite3.connect(work / ".govaudit" / "findings.db")
    try:
        db.execute("DROP TRIGGER entries_no_update")
        seq, body = db.execute(
            "SELECT seq, body FROM entries WHERE body LIKE '%no approval for action%'"
        ).fetchone()
        db.execute(
            "UPDATE entries SET body = ? WHERE seq = ?", (body.replace('"FAIL"', '"PASS"'), seq)
        )
        db.commit()
    finally:
        db.close()
    return f"entry {seq}: status FAIL -> PASS (edited in the database, trigger dropped)"


CLI = "govaudit"
MODULE = "govaudit_agent.cli"
STATE_DIR = ".govaudit"
INPUTS = ("examples", "controls")  # copied into the scratch folder for a recording
STEPS = (
    Step(
        "Validate the system record and controls",
        ("validate", "examples/refund-agent/system.yaml", "--controls", "controls"),
    ),
    Step(
        "Generate seeded traces with three bad approvals",
        ("generate", "--seed", "7", "--adversarial"),
    ),
    Step("Ingest spans and approvals", ("ingest", "data/refund-agent")),
    Step("Run every control and append findings", ("assess",)),
    Step("Write the gap report", ("report",)),
    Step("The unapproved payment, with its evidence chain", action=_show_unapproved_payment),
    Step("Check the findings ledger's hash chain", ("verify",)),
    Step("Someone flips that FAIL to PASS in the database", action=_flip_fail_to_pass),
    Step("The chain check catches the edit", ("verify",), expect=1),
)
HIGHLIGHT_STEP = 5  # the step the README screenshot opens on
EVAL: Step | None = None  # eval cases are tests; their ids show in the Tests tab
CASE_PATTERN: re.Pattern[str] | None = re.compile(r"test_(a\d+)_(\d+)")


def parse_eval(text: str) -> dict:
    return {"columns": [], "rows": []}


# --- running things ------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MAX_OUTPUT = 20_000
TIMEOUT_S = 300


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def _clip(text: str) -> str:
    text = ANSI.sub("", text)
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n... ({len(text) - MAX_OUTPUT} more characters)"
    return text


def _git_commit(root: Path) -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return out.stdout.strip()


def _snapshot(folder: Path) -> dict[str, str]:
    files = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            files[p.relative_to(folder).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return files


def _changes(before: dict[str, str], after: dict[str, str]) -> list[dict]:
    out = []
    for path in sorted(set(before) | set(after)):
        if path not in before:
            out.append({"path": path, "change": "added"})
        elif path not in after:
            out.append({"path": path, "change": "removed"})
        elif before[path] != after[path]:
            out.append({"path": path, "change": "changed"})
    return out[:60]


def _cli(args: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    env = {**_base_env(), "NO_COLOR": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", MODULE, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        env=env,
        check=False,
    )
    return proc.returncode, proc.stdout + proc.stderr


def _base_env() -> dict[str, str]:
    return dict(os.environ)


def run_step(step: Step, work: Path) -> dict:
    before = _snapshot(work)
    started = time.perf_counter()
    if step.action is not None:
        try:
            code, output = 0, step.action(work)
        except Exception as exc:  # a broken scripted step should show, not stop the recording
            code, output = 1, f"{type(exc).__name__}: {exc}"
        command = "# scripted step"
    else:
        code, output = _cli(step.args, work)
        command = " ".join(["uv run", CLI, *step.args])
    elapsed = (time.perf_counter() - started) * 1000
    return {
        "title": step.title,
        "command": command,
        "exit_code": code,
        "expected_exit": step.expect,
        "ok": code == step.expect,
        "ms": round(elapsed, 1),
        "output": _clip(output),
        "files": _changes(before, _snapshot(work)),
    }


class Console:
    """State and jobs behind the page. One job of each kind runs at a time."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or repo_root()).resolve()
        self.home = self.root / STATE_DIR / "console"
        self.locks = {k: threading.Lock() for k in ("tests", "eval", "record", "capture")}

    # info
    def info(self) -> dict:
        return {
            "name": NAME,
            "cli": CLI,
            "commit": _git_commit(self.root),
            "steps": [s.title for s in STEPS],
            "highlight": HIGHLIGHT_STEP,
            "has_eval": EVAL is not None,
            "eval_title": EVAL.title if EVAL else "",
        }

    # tests
    def run_tests(self) -> dict:
        with self._busy("tests"), tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "junit.xml"
            started = time.perf_counter()
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    f"--junitxml={xml}",
                ],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
                # never let a suite started from the page start the browser tests again
                env={**_base_env(), "NO_COLOR": "1", "BROWSER_TESTS": "0"},
                check=False,
            )
            elapsed = (time.perf_counter() - started) * 1000
            if not xml.is_file():
                raise JobError(
                    "pytest did not run. Install the dev tools with `uv sync`.\n\n"
                    + _clip(proc.stdout + proc.stderr)
                )
            result = parse_junit(xml.read_text())
        result.update(
            id=f"tests-{_stamp()}",
            at=_now(),
            commit=_git_commit(self.root),
            exit_code=proc.returncode,
            wall_ms=round(elapsed, 1),
            output=_clip(proc.stdout + proc.stderr),
        )
        self._save("tests", result)
        return result

    # eval
    def run_eval(self) -> dict:
        if EVAL is None:
            raise JobError("this repo has no eval step")
        with self._busy("eval"), self._scratch() as work:
            step = run_step(EVAL, work)
        return {"at": _now(), "step": step, "table": parse_eval(step["output"])}

    # recordings
    def record(self) -> dict:
        with self._busy("record"), self._scratch() as work:
            started = time.perf_counter()
            steps = [run_step(s, work) for s in STEPS]
        rec = {
            "id": f"rec-{_stamp()}",
            "at": _now(),
            "commit": _git_commit(self.root),
            "cli": CLI,
            "ms": round((time.perf_counter() - started) * 1000, 1),
            "ok": all(s["ok"] for s in steps),
            "steps": steps,
        }
        self._save("recordings", rec)
        return rec

    # images
    def images(self) -> list[dict]:
        folder = self.root / "docs" / "img"
        out = []
        for p in sorted(folder.glob("*.png")) if folder.is_dir() else []:
            w, h = png_size(p)
            out.append(
                {
                    "name": p.name,
                    "bytes": p.stat().st_size,
                    "width": w,
                    "height": h,
                    "modified": datetime.fromtimestamp(p.stat().st_mtime, UTC).strftime(
                        "%Y-%m-%d %H:%M"
                    ),
                }
            )
        return out

    def image_path(self, name: str) -> Path | None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png", name):
            return None
        p = self.root / "docs" / "img" / name
        return p if p.is_file() and not p.is_symlink() else None

    def capture(self) -> dict:
        script = self.root / "scripts" / "capture_screenshots.py"
        if not script.is_file():
            raise JobError("scripts/capture_screenshots.py is missing")
        uv = shutil.which("uv")
        cmd = (
            [uv, "run", "--group", "shots", "python", str(script)]
            if uv
            else [sys.executable, str(script)]
        )
        with self._busy("capture"):
            proc = subprocess.run(
                cmd,
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
                check=False,
            )
        if proc.returncode != 0:
            raise JobError(_clip(proc.stdout + proc.stderr))
        return {"at": _now(), "output": _clip(proc.stdout), "images": self.images()}

    # history
    def history(self, kind: str) -> list[dict]:
        folder = self.home / kind
        out = []
        for p in sorted(folder.glob("*.json"), reverse=True)[:30] if folder.is_dir() else []:
            try:
                doc = json.loads(p.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            item = {"id": doc.get("id"), "at": doc.get("at"), "commit": doc.get("commit")}
            if kind == "tests":
                item.update({k: doc.get(k) for k in ("passed", "failed", "skipped", "total")})
            else:
                item.update(ok=doc.get("ok"), steps=len(doc.get("steps", [])))
            out.append(item)
        return out

    def load(self, kind: str, item_id: str) -> dict | None:
        if not re.fullmatch(r"(tests|rec)-\d{8}-\d{6}(-\d+)?", item_id):
            return None
        p = self.home / kind / f"{item_id}.json"
        return json.loads(p.read_text()) if p.is_file() else None

    # helpers
    def _save(self, kind: str, doc: dict) -> None:
        folder = self.home / kind
        folder.mkdir(parents=True, exist_ok=True)
        base, n = doc["id"], 1
        while (folder / f"{doc['id']}.json").exists():
            n += 1
            doc["id"] = f"{base}-{n}"
        path = folder / f"{doc['id']}.json"
        path.write_text(json.dumps(doc, indent=2))

    def _busy(self, kind: str):
        lock = self.locks[kind]
        if not lock.acquire(blocking=False):
            raise JobError(f"a {kind} job is already running")
        return _Release(lock)

    def _scratch(self):
        return _Scratch(self.root)


class JobError(Exception):
    pass


class _Release:
    def __init__(self, lock: threading.Lock) -> None:
        self.lock = lock

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.lock.release()


class _Scratch:
    """A temporary folder holding copies of the inputs, removed afterwards."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def __enter__(self) -> Path:
        self.tmp = tempfile.TemporaryDirectory(prefix=f"{CLI}-console-")
        work = Path(self.tmp.name)
        for name in INPUTS:
            src = self.root / name
            if src.is_dir():
                shutil.copytree(src, work / name)
            elif src.is_file():
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, work / name)
        return work

    def __exit__(self, *exc) -> None:
        self.tmp.cleanup()


def parse_junit(xml_text: str) -> dict:
    root = ET.fromstring(xml_text)
    cases = []
    for tc in root.iter("testcase"):
        status, message = "passed", ""
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                status = {"failure": "failed", "error": "failed", "skipped": "skipped"}[tag]
                message = _clip(((el.get("message") or "") + "\n" + (el.text or "")).strip())
                break
        classname = tc.get("classname", "")
        name = tc.get("name", "")
        case = None
        if CASE_PATTERN is not None:
            m = CASE_PATTERN.search(name)
            if m:
                case = "-".join(m.groups()).upper()
        cases.append(
            {
                # a module skipped as a whole has no classname; its name is the module
                "file": (classname or name).replace(".", "/") + ".py",
                "name": name,
                "status": status,
                "ms": round(float(tc.get("time") or 0) * 1000, 1),
                "message": message,
                "case": case,
            }
        )
    counts = {s: sum(c["status"] == s for c in cases) for s in ("passed", "failed", "skipped")}
    return {**counts, "total": len(cases), "cases": cases}


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as fh:
        head = fh.read(24)
    if len(head) == 24 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", head[16:24])
    return 0, 0


# --- HTTP ----------------------------------------------------------------------------

_PAGE = Path(__file__).with_name("console.html")


def make_handler(console: Console):
    class Handler(BaseHTTPRequestHandler):
        server_version = "console"

        def log_message(self, format, *args):  # noqa: A002  keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, doc) -> None:
            self._send(code, json.dumps(doc).encode(), "application/json")

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "local only"})
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                page = _PAGE.read_text().replace("{{NAME}}", NAME)
                return self._send(200, page.encode(), "text/html; charset=utf-8")
            if path == "/api/info":
                return self._json(200, console.info())
            if path == "/api/tests":
                return self._json(200, console.history("tests"))
            if path == "/api/recordings":
                return self._json(200, console.history("recordings"))
            if path == "/api/images":
                return self._json(200, console.images())
            m = re.fullmatch(r"/api/(tests|recordings)/([\w-]+)", path)
            if m:
                doc = console.load(m.group(1), m.group(2))
                return self._json(200, doc) if doc else self._json(404, {"error": "not found"})
            m = re.fullmatch(r"/img/([^/]+)", path)
            if m:
                p = console.image_path(m.group(1))
                if p is None:
                    return self._json(404, {"error": "not found"})
                return self._send(200, p.read_bytes(), "image/png")
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            # Same-origin page requests only: a cross-site form cannot set this header.
            if not self._host_ok() or self.headers.get("X-Console") != "1":
                return self._json(403, {"error": "local console requests only"})
            jobs = {
                "/api/tests": console.run_tests,
                "/api/eval": console.run_eval,
                "/api/recordings": console.record,
                "/api/capture": console.capture,
            }
            job = jobs.get(self.path)
            if job is None:
                return self._json(404, {"error": "not found"})
            try:
                return self._json(200, job())
            except JobError as exc:
                return self._json(409, {"error": str(exc)})
            except subprocess.TimeoutExpired:
                return self._json(504, {"error": f"timed out after {TIMEOUT_S}s"})

    return Handler


def serve(port: int = 8765, root: Path | None = None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(Console(root)))


def main(port: int = 8765, open_browser: bool = True) -> int:
    server = serve(port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"{NAME} console on {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
