#!/bin/sh
# Phase 1 demo for screen recording. Runs offline from a clean state on seeded data.
# Press Enter to move to each step.
set -e
cd "$(git rev-parse --show-toplevel)"
rm -rf .govaudit data

step() {
  printf '\n\033[1;36m$ %s\033[0m' "$*"
  read -r _
  "$@" || true
}

step uv run govaudit validate examples/refund-agent/system.yaml --controls controls
step uv run govaudit generate --seed 7 --adversarial
step uv run govaudit ingest data/refund-agent
step uv run govaudit assess
step uv run govaudit report

printf '\n\033[1;36m# The unapproved payment, with its evidence chain\033[0m'
read -r _
sed -n '/^### HITL-01 FAIL: no approval for action/,/^### /p' .govaudit/gap-report.md | sed '$d'

step uv run govaudit verify

printf '\n\033[1;36m# Someone flips that FAIL to PASS directly in the database\033[0m'
read -r _
python3 - <<'EOF'
import sqlite3
db = sqlite3.connect(".govaudit/findings.db")
db.execute("DROP TRIGGER entries_no_update")
seq, body = db.execute(
    "SELECT seq, body FROM entries WHERE body LIKE '%no approval for action%'"
).fetchone()
db.execute("UPDATE entries SET body = ? WHERE seq = ?", (body.replace('"FAIL"', '"PASS"'), seq))
db.commit()
print(f"  entry {seq}: status FAIL -> PASS")
EOF

step uv run govaudit verify
