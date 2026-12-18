"""Browser test of the console, driven by Playwright, with a video of the session.

    BROWSER_TESTS=1 uv run --group shots pytest tests/browser -v

Skipped unless BROWSER_TESTS=1, so the console's own Tests tab (which runs pytest)
never starts a browser that runs pytest again. The video lands in
<state dir>/console/videos/, which git ignores.
"""

from __future__ import annotations

import os
import re
import threading
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer

import pytest

if os.environ.get("BROWSER_TESTS") != "1":
    pytest.skip("set BROWSER_TESTS=1 to run browser tests", allow_module_level=True)

sync_api = pytest.importorskip("playwright.sync_api")

from govaudit_agent import console  # noqa: E402
from govaudit_agent.console import Console, make_handler  # noqa: E402


@pytest.fixture(scope="module")
def url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Console()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()


@pytest.fixture(scope="module")
def page():
    videos = Console().home / "videos"
    videos.mkdir(parents=True, exist_ok=True)
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            record_video_dir=str(videos),
            record_video_size={"width": 1440, "height": 900},
        )
        pg = context.new_page()
        yield pg
        context.close()  # writes the video
        named = videos / f"browser-test-{datetime.now(UTC):%Y%m%d-%H%M%S}.webm"
        pg.video.save_as(named)
        pg.video.delete()
        print(f"\nvideo: {named}")
        browser.close()


def test_tests_tab_runs_the_suite(page, url):
    expect = sync_api.expect
    page.goto(url)
    page.get_by_test_id("tab-tests").click()
    page.get_by_test_id("run-tests").click()
    expect(page.locator("#test-files table").first).to_be_visible(timeout=300_000)
    expect(page.locator(".tile.bad")).to_have_count(0)  # no failed tests
    if console.EVAL is not None:
        page.get_by_test_id("run-eval").click()
        expect(page.get_by_test_id("eval-table")).to_be_visible(timeout=300_000)


def test_record_tab_records_and_plays_back(page, url):
    expect = sync_api.expect
    page.get_by_test_id("tab-record").click()
    page.get_by_test_id("record-run").click()
    last = len(console.STEPS) - 1
    expect(page.get_by_test_id(f"step-{last}")).to_be_visible(timeout=300_000)
    tiles = page.locator("#rec-tiles")
    expect(tiles).to_contain_text(f"{len(console.STEPS)}/{len(console.STEPS)}")  # all as designed
    page.get_by_test_id("step-0").click()
    page.get_by_test_id("play").click()
    expect(page.get_by_test_id(f"step-{last}")).to_have_class(re.compile("active"), timeout=30_000)
    expect(page.locator("#step-title")).to_contain_text(console.STEPS[last].title)


def test_images_tab_lists_docs_img(page, url):
    expect = sync_api.expect
    page.get_by_test_id("tab-images").click()
    expect(page.locator(".shot").first).to_be_visible()
    src = page.locator(".shot img").first.get_attribute("src")
    assert page.request.get(url.rstrip("/") + src.split("?")[0]).ok
