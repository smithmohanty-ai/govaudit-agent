# GovAudit Agent

Governance controls you can run, against evidence you can check.

> Working name. Display names live in one place, `src/govaudit_agent/brand.py`.

## The problem

A governance policy for an agent says things like "a finance lead approves every refund before it is paid." Whether that held is usually answered once a year, by sampling a few runs and asking people. Agents act thousands of times a day, and the run that matters is the one where the approval was missing, was for a different amount, or came after the money moved.

GovAudit Agent turns each control into a YAML file with an executable check, runs it against what the agent actually emitted (OpenTelemetry GenAI spans and approval events), and writes every finding to an append-only, hash-chained ledger. A failed control comes with its evidence chain: which run, which spans, which approval, and why it did not count.

## Non-goals

- Not a policy writer. It checks controls you define; it does not decide what your policy should be.
- Not a legal opinion. Framework mappings are drafts until a reviewer signs them off.
- Not an observability platform. It reads exported traces; it does not collect or store them long term.
- No real data. Everything in this repo is synthetic, built around Fernhill Supply Co., an invented distributor.

## Status

Phase 1 in progress: system record schema and validation.

```bash
uv sync
uv run govaudit validate examples/refund-agent/system.yaml
uv run pytest
```

## License

Apache-2.0
