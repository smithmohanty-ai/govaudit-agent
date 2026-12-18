"""Capture the console's three tabs as PNGs in docs/img for the README.

    uv run --group shots python scripts/capture_screenshots.py

Uses the installed Chrome when there is one, otherwise Playwright's own Chromium
(`uv run --group shots playwright install chromium` once).
"""

from __future__ import annotations

import argparse
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

from govaudit_agent.console import Console, make_handler, repo_root

SHOTS = (
    ("tests", "console-tests.png"),
    ("record", "console-record.png"),
    ("images", "console-images.png"),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture the console tabs as PNGs.")
    parser.add_argument("--out", type=Path, default=repo_root() / "docs" / "img")
    parser.add_argument("--scale", type=float, default=2.0, help="device scale factor")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Console()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1440, "height": 900}, device_scale_factor=args.scale
        )
        page.goto(url)

        page.get_by_test_id("tab-tests").click()
        page.get_by_test_id("run-tests").click()
        page.wait_for_selector("#test-files table", timeout=300_000)
        if page.get_by_test_id("run-eval").is_visible():
            page.get_by_test_id("run-eval").click()
            page.wait_for_selector("[data-testid=eval-table]", timeout=300_000)
        page.wait_for_load_state("networkidle")
        page.screenshot(path=args.out / SHOTS[0][1])

        page.get_by_test_id("tab-record").click()
        page.get_by_test_id("record-run").click()
        page.wait_for_selector("[data-testid=step-0]", timeout=300_000)
        page.wait_for_function("!document.getElementById('record-run').disabled")
        page.screenshot(path=args.out / SHOTS[1][1])

        page.get_by_test_id("tab-images").click()
        page.wait_for_selector(".shot img")
        page.wait_for_function("[...document.querySelectorAll('.shot img')].every(i => i.complete)")
        page.screenshot(path=args.out / SHOTS[2][1])
        browser.close()

    server.shutdown()
    written = ", ".join(name for _, name in SHOTS)
    print(f"wrote {written} to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
