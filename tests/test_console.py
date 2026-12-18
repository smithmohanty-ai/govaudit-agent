import json
import shutil
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from govaudit_agent import console
from govaudit_agent.console import Console, make_handler, parse_junit

ROOT = Path(__file__).resolve().parents[1]

JUNIT = """<?xml version="1.0"?><testsuites><testsuite name="pytest">
<testcase classname="tests.test_a" name="test_ok" time="0.010"/>
<testcase classname="tests.test_a" name="test_bad" time="0.002">
  <failure message="assert 1 == 2">long trace</failure></testcase>
<testcase classname="tests.test_b" name="test_skip" time="0"><skipped message="later"/></testcase>
</testsuite></testsuites>"""


def test_parse_junit_counts_and_files():
    r = parse_junit(JUNIT)
    assert (r["passed"], r["failed"], r["skipped"], r["total"]) == (1, 1, 1, 3)
    assert r["cases"][0]["file"] == "tests/test_a.py"
    assert "assert 1 == 2" in r["cases"][1]["message"]


def test_record_runs_every_step_in_a_scratch_folder(tmp_path):
    for name in console.INPUTS:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(src, tmp_path / name)
    c = Console(tmp_path)
    rec = c.record()
    assert len(rec["steps"]) == len(console.STEPS)
    assert rec["ok"], [(s["title"], s["exit_code"], s["output"][-300:]) for s in rec["steps"]]
    assert any(s["files"] for s in rec["steps"])  # the run writes its ledger
    state = tmp_path / console.STATE_DIR  # but nothing lands in the checkout except the record
    assert [p.name for p in state.iterdir()] == ["console"]
    saved = c.history("recordings")
    assert saved[0]["id"] == rec["id"]
    assert c.load("recordings", rec["id"])["steps"][0]["title"] == console.STEPS[0].title


def test_image_names_are_checked(tmp_path):
    (tmp_path / "docs" / "img").mkdir(parents=True)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (3).to_bytes(4, "big")
        + (2).to_bytes(4, "big")
    )
    (tmp_path / "docs" / "img" / "a.png").write_bytes(png)
    c = Console(tmp_path)
    assert c.images()[0]["width"] == 3
    assert c.image_path("a.png") is not None
    assert c.image_path("../pyproject.toml") is None
    assert c.image_path("missing.png") is None
    assert c.load("recordings", "../../etc") is None


@pytest.fixture
def server(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Console(tmp_path)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _req(url, method="GET", headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def test_page_and_info_served(server):
    code, body = _req(server + "/")
    assert code == 200 and b"Record a run" in body
    code, body = _req(server + "/api/info")
    assert code == 200 and json.loads(body)["cli"] == console.CLI


def test_post_needs_console_header_and_local_host(server):
    assert _req(server + "/api/recordings", "POST")[0] == 403
    host = {"X-Console": "1", "Host": "evil.example"}
    assert _req(server + "/api/recordings", "POST", host)[0] == 403
    assert _req(server + "/api/info", headers={"Host": "evil.example"})[0] == 403
    assert _req(server + "/api/nope", "POST", {"X-Console": "1"})[0] == 404


def test_parse_junit_names_a_module_skipped_as_a_whole():
    case = '<testcase classname="" name="tests.browser.test_x"><skipped/></testcase>'
    xml = f"<testsuite>{case}</testsuite>"
    assert parse_junit(xml)["cases"][0]["file"] == "tests/browser/test_x.py"
