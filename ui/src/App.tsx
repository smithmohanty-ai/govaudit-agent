import { ReactFlowProvider } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertTriangle,
  CircleCheck,
  Database,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { buildGraph, chainLines, chainOf, gapCount, isGap, short, setStatusRules } from "./derive";
import { EvidenceGraph, STATUS_CHIP } from "./graph";
import type { Bundle, Finding } from "./types";

type Source = { kind: "live" } | { kind: "sample"; url: string };

const params = new URLSearchParams(window.location.search);
const SAMPLES: Record<string, string> = {
  clean: "./samples/fernhill.json",
  tampered: "./samples/fernhill-tampered.json",
};

async function getJson(url: string): Promise<Bundle> {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(`${url}: ${res.status}`);
  return res.json();
}

export default function App() {
  const [source, setSource] = useState<Source | null>(null);
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);

  const load = useCallback(async () => {
    const sample = params.get("sample");
    try {
      if (sample) {
        const url = SAMPLES[sample] ?? SAMPLES.clean;
        setBundle(await getJson(url));
        setSource({ kind: "sample", url });
        return;
      }
      setBundle(await getJson("/api/bundle"));
      setSource({ kind: "live" });
    } catch {
      try {
        setBundle(await getJson(SAMPLES.clean));
        setSource({ kind: "sample", url: SAMPLES.clean });
      } catch (e) {
        setError(String(e));
      }
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const graph = useMemo(() => (bundle ? buildGraph(bundle) : null), [bundle]);
  const finding = bundle?.findings.find((f) => f.seq === picked) ?? null;
  const lit = useMemo(
    () => (finding && bundle ? chainOf(finding) : null),
    [finding, bundle],
  );

  if (error) return <Centered>Could not load evidence: {error}</Centered>;
  if (!bundle || !graph) return <Centered>Loading evidence…</Centered>;
  if (!bundle.assessment)
    return (
      <Centered>
        No assessment in this workspace yet. Run <code>govaudit assess</code>,
        then reload.
      </Centered>
    );

  const a = bundle.assessment;
  setStatusRules(bundle.statuses);
  const gaps = bundle.findings.filter(isGap);
  const integrity = bundle.integrity;
  const tamperedSeq =
    integrity && !integrity.ok ? integrity.first_bad_seq : null;

  return (
    <div className="flex h-screen flex-col bg-zinc-50 text-zinc-900">
      <header className="flex items-center gap-3 border-b bg-white px-5 py-2.5">
        <ShieldAlert className="size-5 text-teal-700" />
        <div>
          <h1 className="text-[15px] leading-tight font-semibold">
            {bundle.product.name} · evidence graph
          </h1>
          <p className="text-xs text-zinc-500">{bundle.product.tagline}</p>
        </div>
        <div className="ml-auto flex items-center gap-2 text-xs text-zinc-500">
          <span
            data-testid="source"
            className={`rounded px-2 py-0.5 font-medium ${
              source?.kind === "live"
                ? "bg-teal-50 text-teal-800"
                : "bg-zinc-100 text-zinc-600"
            }`}
          >
            {source?.kind === "live"
              ? "Live: local workspace (read-only)"
              : "Recorded sample"}
          </span>
          <Button size="sm" variant="outline" onClick={load}>
            <RefreshCw className="size-3.5" /> Reload
          </Button>
        </div>
      </header>

      {integrity && !integrity.ok ? (
        <div
          role="alert"
          data-testid="tamper-banner"
          className="flex items-center gap-2 bg-red-600 px-5 py-2 text-sm text-white"
        >
          <AlertTriangle className="size-4 shrink-0" />
          <span>
            <b>
              Ledger integrity FAIL at entry {integrity.first_bad_seq ?? "?"}
            </b>
            : {integrity.reason}. {integrity.checked} entries checked before the
            break. Treat every finding below as unverified until this is
            explained.
          </span>
          {tamperedSeq !== null && (
            <Button
              size="sm"
              variant="secondary"
              className="ml-auto"
              onClick={() => setPicked(tamperedSeq)}
            >
              Show entry {tamperedSeq}
            </Button>
          )}
        </div>
      ) : integrity ? (
        <div
          data-testid="verified"
          className="flex items-center gap-2 border-b border-emerald-200 bg-emerald-50 px-5 py-1.5 text-xs text-emerald-800"
        >
          <CircleCheck className="size-3.5" /> Ledger verified:{" "}
          {integrity.checked} entries, head #{integrity.head_seq}{" "}
          <code>{short(integrity.head_hash, 16)}</code>
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1">
        <aside className="flex w-[420px] shrink-0 flex-col overflow-y-auto border-r bg-white">
          <section className="border-b px-5 py-3">
            <h2 className="text-sm font-semibold">
              Gap report · {a.system.name}
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Assessment <code>{a.id}</code> · evidence as of {a.as_of}
            </p>
            <p className="mt-1 flex items-center gap-1 text-xs text-zinc-500">
              <Database className="size-3" /> {a.evidence_counts.runs} runs ·{" "}
              {a.evidence_counts.spans} spans · {a.evidence_counts.approvals}{" "}
              approvals · entries {a.first_seq} to {a.last_seq}
            </p>
          </section>

          <section className="border-b px-5 py-3" data-testid="controls">
            <h3 className="mb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase">
              Controls
            </h3>
            <ul className="space-y-1.5">
              {bundle.controls.map((c) => {
                const bad = gapCount(c.counts);
                return (
                  <li
                    key={c.control_id}
                    className="flex items-center gap-2 rounded-md border px-2.5 py-1.5"
                    data-testid={`control-${c.control_id}`}
                  >
                    <span
                      className={`w-14 rounded px-1.5 py-0.5 text-center text-[11px] font-semibold ${STATUS_CHIP[c.status]}`}
                    >
                      {c.status === "NOT_APPLICABLE" ? "N/A" : c.status}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[13px] font-medium">
                        {c.control_id}{" "}
                        <span className="text-zinc-400">· {c.severity}</span>
                      </div>
                      <div className="truncate text-xs text-zinc-500">
                        {c.title}
                      </div>
                    </div>
                    <div className="ml-auto text-right text-[11px] text-zinc-500">
                      {c.checked} checked
                      <br />
                      {bad ? (
                        <span className="font-semibold text-red-600">
                          {bad} failing
                        </span>
                      ) : (
                        "0 failing"
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>

          <section className="border-b px-5 py-3">
            <h3 className="mb-2 text-xs font-semibold tracking-wide text-zinc-500 uppercase">
              Gaps ({gaps.length}) · click one to light its evidence chain
            </h3>
            {gaps.length === 0 && (
              <p className="text-sm text-zinc-600">
                No gaps. Every applicable control passed on this evidence.
              </p>
            )}
            <ul className="space-y-1">
              {gaps.map((f) => (
                <li key={f.seq}>
                  <button
                    type="button"
                    data-testid={`gap-${f.seq}`}
                    onClick={() => setPicked(picked === f.seq ? null : f.seq)}
                    className={`w-full rounded-md border px-2.5 py-1.5 text-left text-[13px] hover:bg-zinc-50 ${
                      picked === f.seq ? "border-teal-500 bg-teal-50" : ""
                    }`}
                  >
                    <span className="font-medium">
                      {f.control_id} {f.status}: {f.reason}
                    </span>
                    {tamperedSeq === f.seq && (
                      <span className="ml-1.5 rounded bg-red-600 px-1 text-[10px] text-white">
                        tampered
                      </span>
                    )}
                    <div className="text-[11px] text-zinc-500">
                      run {short(f.subject, 16)} · ledger entry {f.seq}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
            {tamperedSeq !== null &&
              !gaps.some((f) => f.seq === tamperedSeq) && (
                <p className="mt-2 text-xs text-red-700">
                  Entry {tamperedSeq} no longer reads as a gap: its stored
                  status does not match the hash it was written with.
                </p>
              )}
          </section>

          {finding ? (
            <ChainPanel
              finding={finding}
              bundle={bundle}
              tampered={tamperedSeq === finding.seq}
            />
          ) : (
            <p className="px-5 py-3 text-xs text-zinc-500">
              Pick a gap, or click any run or tool span in the graph, to see the
              evidence chain the finding rests on.
            </p>
          )}
        </aside>

        <main className="relative min-w-0 flex-1">
          <Legend />
          <ReactFlowProvider>
            <EvidenceGraph
              nodes={graph.nodes}
              edges={graph.edges}
              lit={lit}
              onPick={(seq) => setPicked(seq ?? null)}
            />
          </ReactFlowProvider>
        </main>
      </div>
    </div>
  );
}

function ChainPanel({
  finding,
  bundle,
  tampered,
}: {
  finding: Finding;
  bundle: Bundle;
  tampered: boolean;
}) {
  const lines = chainLines(finding, bundle);
  return (
    <section className="px-5 py-3" data-testid="chain">
      <h3 className="mb-1 text-xs font-semibold tracking-wide text-zinc-500 uppercase">
        Evidence chain
      </h3>
      <p className="mb-2 text-[13px] font-medium">
        <span
          className={`mr-1.5 rounded px-1.5 py-0.5 text-[11px] font-semibold ${STATUS_CHIP[finding.status]}`}
        >
          {finding.status}
        </span>
        {finding.control_id}: {finding.reason}
      </p>
      {tampered && (
        <p className="mb-2 rounded bg-red-50 px-2 py-1 text-xs text-red-700">
          This entry does not match the hash it was written with. What you see
          here is what is stored now, not what the assessment recorded.
        </p>
      )}
      <ol className="space-y-1.5">
        {lines.map((l, i) => (
          <li key={`${l.label}-${i}`} className="text-xs leading-snug">
            <span className="font-semibold text-zinc-700">
              {i + 1}. {l.label}
            </span>
            <div
              className={`font-mono text-[11px] break-all ${
                l.tone === "bad"
                  ? "text-red-700"
                  : l.tone === "ok"
                    ? "text-emerald-700"
                    : "text-zinc-600"
              }`}
            >
              {l.text}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Legend() {
  const item = (color: string, label: string, dash = false) => (
    <span className="flex items-center gap-1">
      <span
        className="inline-block h-0 w-5 border-t-2"
        style={{ borderColor: color, borderStyle: dash ? "dashed" : "solid" }}
      />
      {label}
    </span>
  );
  return (
    <div className="absolute bottom-3 left-1/2 z-10 -translate-x-1/2 flex gap-3 rounded-md border bg-white/90 px-3 py-1.5 text-[11px] text-zinc-600 shadow-sm">
      {item("#10b981", "approval used / passing")}
      {item("#ef4444", "failing link")}
      {item("#ef4444", "missing edge", true)}
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-screen items-center justify-center p-8 text-sm text-zinc-600">
      {children}
    </div>
  );
}
