"use client";

import { WorkflowStep } from "./StepCard";

type StageKey = "routing" | "planning" | "execution" | "result";

const STAGES: Array<{ key: StageKey; label: string }> = [
  { key: "routing", label: "Routing" },
  { key: "planning", label: "Planning" },
  { key: "execution", label: "Execution" },
  { key: "result", label: "Result" },
];

interface WorkflowStageTabsProps {
  steps: WorkflowStep[];
  currentStep: string;
}

function toStageKey(stepName: string): StageKey | null {
  if (stepName === "routing") return "routing";
  if (stepName === "planning") return "planning";
  if (stepName === "execution") return "execution";
  if (stepName === "result") return "result";
  if (stepName.endsWith("_agent")) return "execution";
  return null;
}

export function WorkflowStageTabs({ steps, currentStep }: WorkflowStageTabsProps) {
  const stageStatus = new Map<StageKey, "idle" | "running" | "completed" | "failed">(
    STAGES.map((item) => [item.key, "idle"]),
  );

  for (const item of steps) {
    const stageKey = toStageKey(item.step);
    if (!stageKey) continue;
    if (item.status === "completed") {
      stageStatus.set(stageKey, "completed");
      continue;
    }
    if (item.status === "failed" || item.status === "disconnected") {
      stageStatus.set(stageKey, "failed");
      continue;
    }
    if (item.status === "running" && stageStatus.get(stageKey) !== "completed") {
      stageStatus.set(stageKey, "running");
    }
  }

  const currentStageFromStep = toStageKey(currentStep);
  if (
    currentStageFromStep &&
    stageStatus.get(currentStageFromStep) !== "completed" &&
    stageStatus.get(currentStageFromStep) !== "failed"
  ) {
    stageStatus.set(currentStageFromStep, "running");
  }

  const activeIndex = STAGES.findIndex((stage) => {
    const status = stageStatus.get(stage.key);
    return status === "running" || status === "failed";
  });
  const fallbackIndex = STAGES.findIndex(
    (stage) => stageStatus.get(stage.key) === "completed",
  );
  const currentIndex = activeIndex >= 0 ? activeIndex : fallbackIndex;

  const completedCount = STAGES.filter(
    (stage) => stageStatus.get(stage.key) === "completed",
  ).length;
  const progressPercent =
    completedCount === STAGES.length
      ? 100
      : Math.max(0, Math.round((Math.max(currentIndex, 0) / STAGES.length) * 100));

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition duration-200 hover:shadow-md">
      <div className="flex items-center gap-4 text-sm">
        {STAGES.map((stage, index) => {
          const isCurrent = index === currentIndex && currentIndex !== -1;
          return (
            <span
              key={stage.key}
              className={isCurrent ? "text-indigo-600 font-medium" : "text-slate-400"}
            >
              {stage.label}
            </span>
          );
        })}
      </div>
      <div className="mt-3 h-1 rounded-full bg-slate-100">
        <div
          className="h-full rounded-full bg-indigo-500 transition-all duration-500 ease-out"
          style={{ width: `${progressPercent}%` }}
          aria-label={`workflow stage progress ${progressPercent}%`}
        />
      </div>
    </div>
  );
}

