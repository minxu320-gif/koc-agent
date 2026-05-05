"use client";

import { StepCard, type WorkflowStep as StepCardWorkflowStep } from "./StepCard";

type PlannerNode = {
  id: string;
  type: string;
  description?: string;
  depends_on?: string[];
};

type PlannerGraphData = {
  nodes: PlannerNode[];
  executionOrder: string[][];
  title?: string;
};

type PlannerGraphProps = {
  graph: PlannerGraphData | null;
};

function toStepCardStatus(raw: string): "running" | "completed" | "failed" | "disconnected" {
  if (raw === "completed") return "completed";
  if (raw === "failed") return "failed";
  if (raw === "disconnected") return "disconnected";
  return "running";
}

function formatNodeLabel(node: PlannerNode): string {
  return `${node.type}${node.description ? ` · ${node.description}` : ""}`;
}

export default function PlannerGraph({ graph }: PlannerGraphProps) {
  if (!graph || graph.nodes.length === 0) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
        <p className="text-xs uppercase tracking-wide text-slate-500">Planner DAG</p>
        <div className="mt-3 space-y-2">
          <div className="h-4 w-1/2 animate-pulse rounded bg-slate-200" />
          <div className="h-20 w-full animate-pulse rounded-xl bg-slate-100" />
        </div>
      </div>
    );
  }

  const nodeMap = new Map(graph.nodes.map((node) => [node.id, node]));
  const nodeStatusMap = new Map<string, "running" | "completed" | "failed" | "disconnected">();
  graph.executionOrder.forEach((level) => {
    level.forEach((nodeId) => {
      nodeStatusMap.set(String(nodeId), "completed");
    });
  });

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
      <div className="mb-3 flex items-center justify-between">
        <p className="text-xs uppercase tracking-wide text-slate-500">Planner DAG</p>
        <span className="text-xs text-slate-500">{graph.title ?? "analysis -> content -> optimization"}</span>
      </div>

      <div className="space-y-3">
        {graph.executionOrder.map((level, levelIndex) => {
          return (
            <div key={`level-${levelIndex}`}>
              <div className="flex flex-wrap items-start gap-3">
                {level.map((nodeId, nodeIndex) => {
                  const node = nodeMap.get(nodeId);
                  if (!node) return null;
                  const stepItem: StepCardWorkflowStep = {
                    id: `planner-${node.id}`,
                    step: formatNodeLabel(node),
                    status: toStepCardStatus(nodeStatusMap.get(node.id) ?? "running"),
                    data: {
                      node_id: node.id,
                      node_type: node.type,
                      depends_on: node.depends_on ?? [],
                    },
                    createdAt: Date.now(),
                  };
                  return (
                    <div key={node.id} className="min-w-[240px] flex-1">
                      <StepCard index={nodeIndex} stepItem={stepItem} compactCompletedByDefault={false} />
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

