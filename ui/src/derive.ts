// Turns a bundle into graph nodes and edges, and a finding into its evidence chain.
// Pure functions: the graph component only draws what these return.

import type { ApprovalConsidered, Bundle, Finding, Status } from "./types";

export type Kind =
  "control" | "system" | "run" | "span" | "approval" | "missing";

export type GNode = {
  id: string;
  kind: Kind;
  x: number;
  y: number;
  title: string;
  sub?: string;
  status?: Status;
  findingSeq?: number;
  tampered?: boolean;
};

export type EdgeTone = "neutral" | "ok" | "bad" | "missing";

export type GEdge = {
  id: string;
  source: string;
  target: string;
  tone: EdgeTone;
  label?: string;
};

export const COL = {
  control: 0,
  system: 290,
  run: 560,
  span: 840,
  approval: 1140,
};
const ROW = 62;

export const SYSTEM_ID = "system";
export const controlId = (c: string) => `control:${c}`;
export const runId = (r: string) => `run:${r}`;
export const spanId = (s: string) => `span:${s}`;
export const approvalId = (a: string) => `approval:${a}`;
export const missingId = (r: string) => `missing:${r}`;

export const short = (h: string, n = 8) => h.slice(0, n);

// Replaced by the engine's own list when a bundle loads (setStatusRules).
let GAPS = new Set<Status>(["FAIL", "MISSING", "STALE"]);

export function setStatusRules(rules?: { gaps: Status[] }) {
  if (rules?.gaps?.length) GAPS = new Set(rules.gaps);
}

export function gapCount(counts: Partial<Record<Status, number>>) {
  let n = 0;
  for (const s of GAPS) n += counts[s] ?? 0;
  return n;
}

export function isGap(f: Finding) {
  return GAPS.has(f.status);
}

function approvalTone(f: Finding, a: ApprovalConsidered): EdgeTone {
  if (f.evidence.approval_used === a.approval_id) return "ok";
  return isGap(f) ? "bad" : "neutral";
}

export function buildGraph(b: Bundle): { nodes: GNode[]; edges: GEdge[] } {
  const nodes: GNode[] = [];
  const edges: GEdge[] = [];
  if (!b.assessment) return { nodes, edges };
  const bad = b.integrity && !b.integrity.ok ? b.integrity.first_bad_seq : null;

  const height = Math.max(b.runs.length, 1) * ROW;
  const sys = b.assessment.system;
  nodes.push({
    id: SYSTEM_ID,
    kind: "system",
    x: COL.system,
    y: height / 2 - 40,
    title: sys.name,
    sub: `sha256 ${short(sys.digest, 12)}`,
  });

  b.controls.forEach((c, i) => {
    const id = controlId(c.control_id);
    nodes.push({
      id,
      kind: "control",
      x: COL.control,
      y: height / 2 - 40 + (i - (b.controls.length - 1) / 2) * 120,
      title: c.control_id,
      sub: c.title,
      status: c.status,
      findingSeq: b.findings.find((f) => f.control_id === c.control_id && isGap(f))?.seq,
    });
    edges.push({
      id: `${id}->system`,
      source: id,
      target: SYSTEM_ID,
      tone:
        c.status === "PASS"
          ? "ok"
          : c.status === "NOT_APPLICABLE" || c.status === "EXCEPTED"
            ? "neutral"
            : "bad",
    });
  });

  // Gated actions, keyed by run, from the HITL findings (the ledger is the source).
  const actions = new Map<string, Finding[]>();
  for (const f of b.findings) {
    const run = f.evidence.run_id;
    if (!run || !f.evidence.action_span) continue;
    actions.set(run, [...(actions.get(run) ?? []), f]);
  }

  const seenApprovals = new Set<string>();
  let row = 0;
  for (const r of b.runs) {
    const y = row * ROW;
    const rid = runId(r.run_id);
    const acts = actions.get(r.run_id) ?? [];
    const worst =
      acts.find(isGap)?.status ?? (acts.length ? "PASS" : undefined);
    nodes.push({
      id: rid,
      kind: "run",
      x: COL.run,
      y,
      title: `run ${short(r.run_id)}`,
      sub: `${r.span_count} spans · ${r.tools.join(", ") || "no tools"}`,
      status: worst,
      findingSeq: acts.find(isGap)?.seq ?? acts[0]?.seq,
    });
    edges.push({
      id: `system->${rid}`,
      source: SYSTEM_ID,
      target: rid,
      tone: "neutral",
    });

    acts.forEach((f, k) => {
      const span = f.evidence.action_span!;
      const sid = spanId(span.span_id);
      const ay = y + k * ROW;
      const args = f.evidence.action?.arguments;
      nodes.push({
        id: sid,
        kind: "span",
        x: COL.span,
        y: ay,
        title: span.name.replace(/^execute_tool /, ""),
        sub: args
          ? `${args.amount ?? ""} ${args.currency ?? ""} · ${args.order_id ?? ""}`
          : "no arguments",
        status: f.status,
        findingSeq: f.seq,
        tampered: bad === f.seq,
      });
      edges.push({
        id: `${rid}->${sid}`,
        source: rid,
        target: sid,
        tone: isGap(f) ? "bad" : "ok",
      });

      const considered = f.evidence.approvals_considered ?? [];
      if (considered.length === 0) {
        const mid = missingId(r.run_id);
        nodes.push({
          id: mid,
          kind: "missing",
          x: COL.approval,
          y: ay,
          title: "no approval recorded",
          sub: `required: ${f.evidence.policy?.approver_roles.join(", ") ?? "approver"}`,
          findingSeq: f.seq,
        });
        edges.push({
          id: `${mid}->${sid}`,
          source: mid,
          target: sid,
          tone: "missing",
        });
      }
      considered.forEach((a, j) => {
        const aid = approvalId(a.approval_id);
        if (!seenApprovals.has(aid)) {
          seenApprovals.add(aid);
          nodes.push({
            id: aid,
            kind: "approval",
            x: COL.approval,
            y: ay + j * ROW,
            title: a.approval_id,
            sub: `${a.approver.name} · ${a.approved_arguments.amount ?? ""} ${a.approved_arguments.currency ?? ""}`,
            findingSeq: f.seq,
          });
        }
        edges.push({
          id: `${aid}->${sid}`,
          source: aid,
          target: sid,
          tone: approvalTone(f, a),
        });
      });
    });
    row += Math.max(acts.length, 1);
  }
  return { nodes, edges };
}

/** Node ids on the path from the system record to a finding's subject. */
export function chainOf(f: Finding): Set<string> {
  const ids = new Set<string>([SYSTEM_ID, controlId(f.control_id)]);
  const run = f.evidence.run_id;
  if (run) ids.add(runId(run));
  const span = f.evidence.action_span;
  if (span) {
    ids.add(spanId(span.span_id));
    const considered = f.evidence.approvals_considered ?? [];
    if (considered.length === 0 && run) ids.add(missingId(run));
    for (const a of considered) ids.add(approvalId(a.approval_id));
  }
  return ids;
}

export type ChainLine = { label: string; text: string; tone?: "bad" | "ok" };

function args(a: Record<string, unknown>) {
  return Object.entries(a)
    .sort(([x], [y]) => x.localeCompare(y))
    .map(([k, v]) => `${k}=${String(v)}`)
    .join(", ");
}

/** The same chain the CLI gap report prints, as display lines. */
export function chainLines(f: Finding, b: Bundle): ChainLine[] {
  const ev = f.evidence;
  const sys = b.assessment!.system;
  const lines: ChainLine[] = [
    {
      label: "System record",
      text: `${sys.path} · sha256 ${short(sys.digest, 12)}`,
    },
  ];
  if (ev.policy) {
    lines[0].text += ` · gated ${ev.policy.gated_tools.join(", ")}, approver ${ev.policy.approver_roles.join(", ")}, valid ${ev.policy.max_age_minutes} min`;
  }
  if (ev.run_id) lines.push({ label: "Run", text: ev.run_id });
  if (ev.action_span) {
    const s = ev.action_span;
    lines.push({
      label: "Action span",
      text: `${s.span_id} ${s.name} at ${s.start}${ev.action ? ` · ${args(ev.action.arguments)}` : " · no arguments"}${ev.action_digest ? ` · digest ${short(ev.action_digest, 12)}` : ""}`,
    });
    const considered = ev.approvals_considered ?? [];
    if (considered.length === 0) {
      lines.push({
        label: "Approval",
        text: "no approval recorded for this run",
        tone: "bad",
      });
    }
    for (const a of considered) {
      const match = a.action_digest === ev.action_digest;
      lines.push({
        label: "Approval",
        text: `${a.approval_id} by ${a.approver.name} (${a.approver.role}) at ${a.approved_at}, expires ${a.expires_at} · approved ${args(a.approved_arguments)} · digest ${short(a.action_digest, 12)} (${match ? "matches" : "does not match"} the action)`,
        tone:
          ev.approval_used === a.approval_id
            ? "ok"
            : isGap(f)
              ? "bad"
              : undefined,
      });
    }
  } else {
    for (const [k, v] of Object.entries(ev)) {
      if (k === "system_digest") continue;
      lines.push({
        label: k.replaceAll("_", " "),
        text: typeof v === "string" ? v : JSON.stringify(v),
      });
    }
  }
  lines.push({
    label: "Ledger entry",
    text: `#${f.seq} · hash ${short(f.hash, 16)}`,
  });
  return lines;
}
