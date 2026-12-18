"""Write the web view's recorded samples from a fresh, seeded assessment.

    uv run python scripts/build_ui_samples.py

Writes ui/public/samples/fernhill.json (untouched ledger) and
ui/public/samples/fernhill-tampered.json (one finding flipped from FAIL to PASS
directly in the database, the same edit the phase 1 demo makes). The web view
opens these when no local API is running, and the browser tests read them.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from pathlib import Path

from govaudit_agent.api import bundle
from govaudit_agent.cli import main

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ui" / "public" / "samples"


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def run() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)  # relative paths, so the samples name no local folder
    with tempfile.TemporaryDirectory() as tmp:
        ws, data = Path(tmp) / "ws", Path(tmp) / "data"
        system = Path("examples/refund-agent/system.yaml")
        common = ["--workspace", str(ws)]
        main([*common, "generate", "--seed", "7", "--adversarial", "--out", str(data)])
        main([*common, "ingest", str(data)])
        main(
            [
                *common,
                "assess",
                "--system",
                str(system),
                "--controls",
                "controls",
                "--as-of",
                "2026-12-20T16:00:00Z",
            ]
        )
        _write(OUT / "fernhill.json", bundle(ws))

        db = sqlite3.connect(ws / "findings.db")
        db.execute("DROP TRIGGER entries_no_update")
        seq, body = db.execute(
            "SELECT seq, body FROM entries WHERE body LIKE '%no approval for action%'"
        ).fetchone()
        db.execute(
            "UPDATE entries SET body = ? WHERE seq = ?", (body.replace('"FAIL"', '"PASS"'), seq)
        )
        db.commit()
        db.close()
        print(f"flipped entry {seq} from FAIL to PASS")
        _write(OUT / "fernhill-tampered.json", bundle(ws))


if __name__ == "__main__":
    run()
