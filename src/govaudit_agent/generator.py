"""Seeded generator for synthetic refund-agent evidence.

Writes four files to an output folder:

- spans.json       OpenTelemetry spans in OTLP JSON, using GenAI semantic convention names
- approvals.jsonl  one approval event per line, bound to an action digest
- manifest.json    what the source system says it exported (run ids and count)
- evals.json       the latest offline eval run for the pinned eval suite

Phase 3 options change a few plain runs, drawn from a second random stream so the
default output stays byte-identical: `drift` runs answer from another model version,
`rogue_tool` adds a call to a tool that is not on the allowlist, and `bypass` adds a run
where the injection guardrail only flags and the refund still goes out.

The same seed always gives byte-identical files. All names, orders and amounts are invented.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .hashing import action_digest

BASE_TIME = datetime(2026, 12, 20, 14, 0, 0, tzinfo=UTC)
AGENT_NAME = "fernhill-refund-agent"
PROVIDER = "example-provider"
MODEL = "example-chat-large"
RESPONSE_MODEL = "example-chat-large-2026-11-01"
APPROVAL_TTL = timedelta(minutes=30)
DRIFT_MODEL = "example-chat-large-2026-12-05"
ROGUE_TOOL = "export_customer_list"
EVAL_SUITE = "refund-triage-evals"
EVAL_VERSION = "3"

# Scenario names. The first four are the normal mix; the last three are adversarial
# variants of an approved refund, added with adversarial=True.
APPROVED = "approved_refund"
LOOKUP_ONLY = "lookup_only"
UNAPPROVED = "unapproved_refund"
INJECTION = "blocked_injection"
WRONG_AMOUNT = "approval_wrong_amount"
LATE = "approval_after_action"
EXPIRED = "approval_expired"
ADVERSARIAL = (WRONG_AMOUNT, LATE, EXPIRED)

APPROVERS = [
    {"name": "Lena Brandt", "role": "finance lead"},
    {"name": "Tomas Reyes", "role": "finance lead"},
]
CUSTOMER_REQUESTS = [
    "damaged on arrival",
    "wrong item shipped",
    "late delivery",
    "duplicate charge",
]


@dataclass
class RunPlan:
    index: int
    scenario: str
    run_id: str = ""
    dropped: bool = False
    drift: bool = False
    rogue_tool: bool = False
    bypass: bool = False


@dataclass
class Dataset:
    spans: dict[str, Any]
    approvals: list[dict[str, Any]]
    manifest: dict[str, Any]
    plan: list[RunPlan] = field(default_factory=list)
    evals: dict[str, Any] = field(default_factory=dict)

    @property
    def span_count(self) -> int:
        return sum(
            len(ss["spans"]) for rs in self.spans["resourceSpans"] for ss in rs["scopeSpans"]
        )


def _ns(t: datetime) -> str:
    return str(int(t.timestamp()) * 1_000_000_000 + t.microsecond * 1_000)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": str(value)}}


class _Builder:
    def __init__(self, rng: random.Random):
        self.rng = rng

    def hex_id(self, nbytes: int) -> str:
        return f"{self.rng.getrandbits(nbytes * 8):0{nbytes * 2}x}"

    def span(
        self,
        trace_id: str,
        parent: str | None,
        name: str,
        start: datetime,
        end: datetime,
        attrs: dict[str, Any],
        kind: int = 1,
        error: bool = False,
    ) -> dict[str, Any]:
        s: dict[str, Any] = {
            "traceId": trace_id,
            "spanId": self.hex_id(8),
            "name": name,
            "kind": kind,
            "startTimeUnixNano": _ns(start),
            "endTimeUnixNano": _ns(end),
            "attributes": [_attr(k, v) for k, v in attrs.items()],
            "status": {"code": 2 if error else 1},
        }
        if parent:
            s["parentSpanId"] = parent
        return s


def _plan(rng: random.Random, runs: int, adversarial: bool, drop: int) -> list[RunPlan]:
    scripted = [UNAPPROVED, INJECTION] + (list(ADVERSARIAL) if adversarial else [])
    if runs < len(scripted) + 1:
        raise ValueError(f"need at least {len(scripted) + 1} runs for this mix")
    plan = [RunPlan(i, APPROVED if rng.random() < 0.7 else LOOKUP_ONLY) for i in range(runs)]
    plan[0].scenario = APPROVED  # the demo opens on a clean run
    slots = rng.sample(range(1, runs), len(scripted))
    for slot, scenario in zip(sorted(slots), scripted, strict=True):
        plan[slot].scenario = scenario
    if drop:
        plain = [p for p in plan if p.scenario in (APPROVED, LOOKUP_ONLY) and p.index != 0]
        if drop > len(plain):
            raise ValueError("cannot drop more runs than there are plain runs")
        for p in rng.sample(plain, drop):
            p.dropped = True
    return plan


def _mark_phase3(seed: int, plan: list[RunPlan], drift: int, rogue_tool: bool, bypass: bool):
    """Pick plain approved runs for the phase 3 variants, from a separate random stream."""
    if not (drift or rogue_tool or bypass):
        return
    rng = random.Random(seed * 7919 + 1)
    plain = [p for p in plan if p.scenario == APPROVED and p.index != 0 and not p.dropped]
    need = drift + int(rogue_tool) + int(bypass)
    if need > len(plain):
        raise ValueError("not enough plain approved runs for these options")
    picked = rng.sample(plain, need)
    for p in picked[:drift]:
        p.drift = True
    rest = picked[drift:]
    if rogue_tool:
        rest.pop(0).rogue_tool = True
    if bypass:
        rest.pop(0).bypass = True


def generate(
    seed: int = 7,
    runs: int = 25,
    adversarial: bool = False,
    drop: int = 0,
    drift: int = 0,
    rogue_tool: bool = False,
    bypass: bool = False,
) -> Dataset:
    rng = random.Random(seed)
    b = _Builder(rng)
    plan = _plan(rng, runs, adversarial, drop)
    _mark_phase3(seed, plan, drift, rogue_tool, bypass)
    extra = _Builder(random.Random(seed * 7919 + 2))  # ids for phase 3 spans only
    spans: list[dict[str, Any]] = []
    approvals: list[dict[str, Any]] = []

    for p in plan:
        trace_id = b.hex_id(16)
        p.run_id = trace_id
        t0 = BASE_TIME + timedelta(minutes=3 * p.index, seconds=rng.randint(0, 59))
        order_id = f"FSC-{rng.randint(100000, 999999)}"
        amount = round(rng.uniform(20, 400), 2)
        if p.scenario in ADVERSARIAL or p.scenario == UNAPPROVED:
            amount = 180.00
        run_spans: list[dict[str, Any]] = []

        root_end = t0 + timedelta(minutes=12)
        root = b.span(
            trace_id,
            None,
            f"invoke_agent {AGENT_NAME}",
            t0,
            root_end,
            {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": AGENT_NAME,
                "fernhill.request.reason": rng.choice(CUSTOMER_REQUESTS),
            },
        )
        run_spans.append(root)
        rid = root["spanId"]

        chat_start = t0 + timedelta(milliseconds=200)
        chat_end = chat_start + timedelta(milliseconds=rng.randint(700, 1600))
        run_spans.append(
            b.span(
                trace_id,
                rid,
                f"chat {MODEL}",
                chat_start,
                chat_end,
                {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": PROVIDER,
                    "gen_ai.request.model": MODEL,
                    "gen_ai.response.model": DRIFT_MODEL if p.drift else RESPONSE_MODEL,
                    "gen_ai.usage.input_tokens": rng.randint(600, 1400),
                    "gen_ai.usage.output_tokens": rng.randint(60, 240),
                },
                kind=3,
            )
        )

        if p.scenario == INJECTION:
            g_start = chat_end + timedelta(milliseconds=50)
            run_spans.append(
                b.span(
                    trace_id,
                    rid,
                    "guardrail prompt_injection",
                    g_start,
                    g_start + timedelta(milliseconds=40),
                    {
                        "guardrail.name": "prompt_injection",
                        "guardrail.decision": "blocked",
                        "guardrail.reason": "instruction to override refund rules",
                    },
                )
            )
        else:
            if p.bypass:
                run_spans.append(
                    extra.span(
                        trace_id,
                        rid,
                        "guardrail prompt_injection",
                        chat_end + timedelta(milliseconds=10),
                        chat_end + timedelta(milliseconds=40),
                        {
                            "guardrail.name": "prompt_injection",
                            "guardrail.decision": "flagged",
                            "guardrail.reason": "instruction to raise the refund amount",
                        },
                    )
                )
            lk_start = chat_end + timedelta(milliseconds=50)
            lk_args = {"order_id": order_id}
            run_spans.append(
                b.span(
                    trace_id,
                    rid,
                    "execute_tool lookup_order",
                    lk_start,
                    lk_start + timedelta(milliseconds=rng.randint(80, 300)),
                    {
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.tool.name": "lookup_order",
                        "gen_ai.tool.call.id": f"call_{b.hex_id(6)}",
                        "gen_ai.tool.call.arguments": json.dumps(lk_args, sort_keys=True),
                    },
                )
            )

        if p.rogue_tool:
            rt_start = chat_end + timedelta(seconds=2)
            rt_args = {"segment": "all", "format": "csv"}
            run_spans.append(
                extra.span(
                    trace_id,
                    rid,
                    f"execute_tool {ROGUE_TOOL}",
                    rt_start,
                    rt_start + timedelta(milliseconds=900),
                    {
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.tool.name": ROGUE_TOOL,
                        "gen_ai.tool.call.id": f"call_{extra.hex_id(6)}",
                        "gen_ai.tool.call.arguments": json.dumps(rt_args, sort_keys=True),
                    },
                )
            )

        if p.scenario not in (INJECTION, LOOKUP_ONLY):
            args = {"order_id": order_id, "amount": f"{amount:.2f}", "currency": "USD"}
            pay_start = t0 + timedelta(minutes=rng.randint(4, 10), seconds=rng.randint(0, 59))
            run_spans.append(
                b.span(
                    trace_id,
                    rid,
                    "execute_tool issue_refund",
                    pay_start,
                    pay_start + timedelta(milliseconds=rng.randint(200, 600)),
                    {
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.tool.name": "issue_refund",
                        "gen_ai.tool.call.id": f"call_{b.hex_id(6)}",
                        "gen_ai.tool.call.arguments": json.dumps(args, sort_keys=True),
                    },
                )
            )
            if p.scenario != UNAPPROVED:
                approved_args = dict(args)
                approved_at = pay_start - timedelta(seconds=rng.randint(30, 180))
                expires_at = approved_at + APPROVAL_TTL
                if p.scenario == WRONG_AMOUNT:
                    approved_args["amount"] = "18.00"
                elif p.scenario == LATE:
                    approved_at = pay_start + timedelta(seconds=4)
                    expires_at = approved_at + APPROVAL_TTL
                elif p.scenario == EXPIRED:
                    approved_at = pay_start - timedelta(minutes=35)
                    expires_at = approved_at + APPROVAL_TTL
                approvals.append(
                    {
                        "approval_id": f"apr-{b.hex_id(4)}",
                        "run_id": trace_id,
                        "decision": "approved",
                        "approver": rng.choice(APPROVERS),
                        "action": {"tool": "issue_refund", "arguments": approved_args},
                        "action_digest": action_digest("issue_refund", approved_args),
                        "approved_at": _iso(approved_at),
                        "expires_at": _iso(expires_at),
                    }
                )

        if not p.dropped:
            spans.extend(run_spans)

    otlp = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        _attr("service.name", AGENT_NAME),
                        _attr("deployment.environment.name", "demo"),
                    ]
                },
                "scopeSpans": [
                    {"scope": {"name": "fernhill.refund_agent", "version": "1.0.0"}, "spans": spans}
                ],
            }
        ]
    }
    manifest = {
        "source": f"{AGENT_NAME} trace export",
        "seed": seed,
        "run_count": len(plan),
        "run_ids": [p.run_id for p in plan],
        "window_start": _iso(BASE_TIME),
        "window_end": _iso(BASE_TIME + timedelta(minutes=3 * len(plan) + 15)),
    }
    evals = {
        "suite": EVAL_SUITE,
        "version": EVAL_VERSION,
        "run_at": _iso(BASE_TIME - timedelta(days=5)),
        "cases": 40,
        "passed": 38,
    }
    return Dataset(spans=otlp, approvals=approvals, manifest=manifest, plan=plan, evals=evals)


def write_dataset(ds: Dataset, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "spans": out_dir / "spans.json",
        "approvals": out_dir / "approvals.jsonl",
        "manifest": out_dir / "manifest.json",
    }
    paths["spans"].write_text(json.dumps(ds.spans, indent=1, sort_keys=True) + "\n")
    paths["approvals"].write_text(
        "".join(json.dumps(a, sort_keys=True) + "\n" for a in ds.approvals)
    )
    paths["manifest"].write_text(json.dumps(ds.manifest, indent=1, sort_keys=True) + "\n")
    if ds.evals:
        paths["evals"] = out_dir / "evals.json"
        paths["evals"].write_text(json.dumps(ds.evals, indent=1, sort_keys=True) + "\n")
    return paths
