# Web view

React Flow evidence graph and gap report for the latest assessment in a workspace.

| Mode | How |
| --- | --- |
| Live | `uv run govaudit serve`, then http://127.0.0.1:8770/ (serves `ui/dist`) |
| Recorded | `pnpm -C ui preview` with no server; `?sample=tampered` opens the tampered ledger |
| Dev | `uv run govaudit serve` and `pnpm -C ui dev` (proxies `/api` to port 8770) |

Build once with `pnpm -C ui install && pnpm -C ui build`. Tests: `pnpm -C ui test:e2e` (set `SHOTS=<folder>` to save screenshots).
