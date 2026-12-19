// The shape `govaudit export-ui` writes and GET /api/bundle returns.

export type Status = "PASS" | "FAIL" | "MISSING" | "STALE" | "EXCEPTED" | "NOT_APPLICABLE";

export type Approver = { name: string; role: string };

export type ApprovalConsidered = {
  approval_id: string;
  approver: Approver;
  approved_arguments: Record<string, unknown>;
  action_digest: string;
  approved_at: string;
  expires_at: string;
};

export type Evidence = {
  run_id?: string;
  system_digest?: string;
  action_span?: { span_id: string; name: string; start: string; tool_call_id?: string };
  action?: { tool: string; arguments: Record<string, unknown> };
  action_digest?: string;
  approvals_considered?: ApprovalConsidered[];
  approval_used?: string;
  seconds_before_action?: number;
  policy?: { gated_tools: string[]; approver_roles: string[]; max_age_minutes: number };
  [key: string]: unknown;
};

export type Finding = {
  seq: number;
  hash: string;
  control_id: string;
  control_version: string;
  status: Status;
  subject: string;
  reason: string;
  evidence: Evidence;
};

export type Control = {
  control_id: string;
  title: string;
  severity: string;
  rule: string;
  status: Status;
  checked: number;
  counts: Partial<Record<Status, number>>;
  frameworks: { framework: string; ref: string; status: string }[];
};

export type Run = {
  run_id: string;
  started_ns: number | null;
  span_count: number;
  tools: string[];
};

export type Integrity = {
  ok: boolean;
  checked: number;
  head_seq: number;
  head_hash: string;
  first_bad_seq: number | null;
  reason: string;
};

export type Bundle = {
  product: { name: string; tagline: string };
  /** Status rules from the engine, so the view never keeps its own copy. */
  statuses?: { order: Status[]; gaps: Status[] };
  assessment: {
    id: string;
    as_of: string;
    system: { id: string; name: string; path: string; digest: string };
    evidence_counts: { runs: number; spans: number; approvals: number };
    findings_hash: string;
    first_seq: number;
    last_seq: number;
    head_hash: string;
  } | null;
  controls: Control[];
  findings: Finding[];
  runs: Run[];
  integrity: Integrity | null;
};
