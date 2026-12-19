import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import {
  Ban,
  Bot,
  FileCheck2,
  ShieldCheck,
  Workflow,
  Wrench,
} from "lucide-react";
import { useEffect, useMemo } from "react";
import type { EdgeTone, GEdge, GNode, Kind } from "./derive";
import type { Status } from "./types";

export const STATUS_CHIP: Record<Status, string> = {
  PASS: "bg-emerald-100 text-emerald-800",
  FAIL: "bg-red-100 text-red-700",
  MISSING: "bg-amber-100 text-amber-800",
  STALE: "bg-amber-100 text-amber-800",
  EXCEPTED: "bg-sky-100 text-sky-800",
  NOT_APPLICABLE: "bg-zinc-100 text-zinc-600",
};

const STATUS_RING: Record<Status, string> = {
  PASS: "border-emerald-400",
  FAIL: "border-red-500",
  MISSING: "border-amber-500",
  STALE: "border-amber-500",
  EXCEPTED: "border-sky-400",
  NOT_APPLICABLE: "border-zinc-300",
};

const ICON: Record<Kind, typeof Bot> = {
  control: ShieldCheck,
  system: Bot,
  run: Workflow,
  span: Wrench,
  approval: FileCheck2,
  missing: Ban,
};

const KIND_LABEL: Record<Kind, string> = {
  control: "control",
  system: "system record",
  run: "run",
  span: "tool span",
  approval: "approval",
  missing: "missing edge",
};

type Data = GNode & { dim: boolean; lit: boolean };

function EvidenceNode({ data }: NodeProps<Node<Data>>) {
  const Icon = ICON[data.kind];
  const ring =
    data.kind === "missing"
      ? "border-dashed border-red-500 bg-red-50"
      : data.status
        ? STATUS_RING[data.status]
        : data.kind === "system"
          ? "border-teal-600"
          : "border-zinc-300";
  const width =
    data.kind === "control" ? "w-60" : data.kind === "system" ? "w-56" : "w-52";
  return (
    <div
      data-testid={`node-${data.id}`}
      data-kind={data.kind}
      className={`${width} rounded-lg border-2 bg-white px-3 py-1.5 text-left shadow-sm transition-all ${ring} ${
        data.dim ? "opacity-25" : ""
      } ${data.lit ? "shadow-lg ring-4 ring-teal-200" : ""} ${data.tampered ? "ring-4 ring-red-400" : ""}`}
    >
      <Handle type="target" position={Position.Left} className="!bg-zinc-400" />
      <div className="flex items-center gap-1.5">
        <Icon
          className={`size-3.5 shrink-0 ${data.kind === "missing" ? "text-red-600" : "text-zinc-500"}`}
        />
        <span className="truncate text-[13px] font-semibold text-zinc-900">
          {data.title}
        </span>
        {data.status && (
          <span
            className={`ml-auto rounded px-1.5 text-[10px] font-semibold ${STATUS_CHIP[data.status]}`}
          >
            {data.status === "NOT_APPLICABLE" ? "N/A" : data.status}
          </span>
        )}
        {data.tampered && (
          <span className="rounded bg-red-600 px-1.5 text-[10px] font-semibold text-white">
            tampered
          </span>
        )}
      </div>
      <div className="truncate text-[11px] text-zinc-500">
        <span className="text-zinc-400">{KIND_LABEL[data.kind]}</span>
        {data.sub ? ` · ${data.sub}` : ""}
      </div>
      <Handle
        type="source"
        position={Position.Right}
        className="!bg-zinc-400"
      />
    </div>
  );
}

const nodeTypes = { evidence: EvidenceNode };

const TONE: Record<EdgeTone, { stroke: string; dash?: string; width: number }> =
  {
    neutral: { stroke: "#a1a1aa", width: 1 },
    ok: { stroke: "#10b981", width: 1.6 },
    bad: { stroke: "#ef4444", width: 2 },
    missing: { stroke: "#ef4444", dash: "6 4", width: 2 },
  };

export function EvidenceGraph({
  nodes,
  edges,
  lit,
  onPick,
}: {
  nodes: GNode[];
  edges: GEdge[];
  lit: Set<string> | null;
  onPick: (seq: number | undefined) => void;
}) {
  const rfNodes: Node<Data>[] = useMemo(
    () =>
      nodes.map((n) => ({
        id: n.id,
        type: "evidence",
        position: { x: n.x, y: n.y },
        data: {
          ...n,
          dim: lit !== null && !lit.has(n.id),
          lit: lit?.has(n.id) ?? false,
        },
        draggable: false,
      })),
    [nodes, lit],
  );
  const rfEdges: Edge[] = useMemo(
    () =>
      edges.map((e) => {
        const on = lit === null || (lit.has(e.source) && lit.has(e.target));
        const t = TONE[e.tone];
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          animated: on && lit !== null && e.tone !== "neutral",
          style: {
            stroke: t.stroke,
            strokeWidth: lit !== null && on ? t.width + 1 : t.width,
            strokeDasharray: t.dash,
            opacity: on ? 1 : 0.12,
          },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: t.stroke,
            width: 14,
            height: 14,
          },
        };
      }),
    [edges, lit],
  );
  return (
    <ReactFlow
      nodes={rfNodes}
      edges={rfEdges}
      nodeTypes={nodeTypes}
      onNodeClick={(_, n) => onPick((n.data as Data).findingSeq)}
      onPaneClick={() => onPick(undefined)}
      fitView
      fitViewOptions={{ padding: 0.08 }}
      minZoom={0.15}
      nodesConnectable={false}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={24} color="#e4e4e7" />
      <Controls showInteractive={false} />
      <FitToChain lit={lit} />
    </ReactFlow>
  );
}

/** Zooms to the lit chain when a finding is picked, and back out when it is cleared. */
function FitToChain({ lit }: { lit: Set<string> | null }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    const t = setTimeout(() => {
      if (lit) fitView({ nodes: [...lit].map((id) => ({ id })), padding: 0.25, duration: 400, maxZoom: 1.1 });
      else fitView({ padding: 0.08, duration: 400 });
    }, 30);
    return () => clearTimeout(t);
  }, [lit, fitView]);
  return null;
}
