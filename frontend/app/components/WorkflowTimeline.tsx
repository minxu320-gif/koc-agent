"use client";

import { AnimatePresence } from "framer-motion";
import { useEffect, useMemo, useRef } from "react";

import { StepCard, WorkflowStep } from "./StepCard";

interface TimelinePanelProps {
  steps: WorkflowStep[];
  currentStep: string;
  loading: boolean;
  connectionHint?: string;
  expectedTotalSteps?: number | null;
}

export function TimelinePanel({
  steps,
  currentStep,
  loading,
  connectionHint = "",
  expectedTotalSteps = null,
}: TimelinePanelProps) {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const userPinnedToBottomRef = useRef(true);
  const { totalSteps, completedSteps, progressPercent } = useMemo(() => {
    const observedTotal = steps.length;
    const total = expectedTotalSteps && expectedTotalSteps > 0
      ? expectedTotalSteps
      : observedTotal;
    const completed = steps.filter((item) => item.status === "completed").length;
    const percent = total > 0 ? Math.round((completed / total) * 100) : 0;
    return {
      totalSteps: total,
      completedSteps: completed,
      progressPercent: percent,
    };
  }, [expectedTotalSteps, steps]);

  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    if (!userPinnedToBottomRef.current) return;
    container.scrollTop = container.scrollHeight;
  }, [steps.length]);

  function handleTimelineScroll() {
    const container = scrollContainerRef.current;
    if (!container) return;
    const threshold = 20;
    const distanceToBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    userPinnedToBottomRef.current = distanceToBottom <= threshold;
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white/50 p-5 shadow-sm transition-all duration-200 ease-out hover:shadow-md">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-medium text-slate-600">执行过程</h2>
        <span className="text-xs font-medium text-slate-600">
          {completedSteps} / {totalSteps || 0} steps
        </span>
      </div>

      <div className="mb-4">
        <div className="mb-1 flex items-center justify-between text-[11px] text-slate-500">
          <span>
            {loading
              ? `运行中：${currentStep || connectionHint || "等待事件"}`
              : "已完成"}
          </span>
          <span className="font-medium text-slate-600">{progressPercent}%</span>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
          <div
            className="h-full rounded-full bg-indigo-400 transition-all duration-500 ease-out"
            style={{ width: `${progressPercent}%` }}
            aria-label={`workflow progress ${progressPercent}%`}
          />
        </div>
      </div>

      <div
        ref={scrollContainerRef}
        onScroll={handleTimelineScroll}
        className="max-h-[70vh] overflow-y-auto pr-2"
      >
        <div className="relative pl-8">
          <div className="absolute bottom-0 left-[13px] top-1 w-px bg-slate-200/80" />
          <AnimatePresence mode="popLayout">
            {steps.map((item, index) => (
              <div key={item.id} className="mb-3 last:mb-0">
                <StepCard index={index} stepItem={item} compactCompletedByDefault />
              </div>
            ))}
          </AnimatePresence>
          {steps.length === 0 && (
            <div className="rounded-xl bg-slate-50 p-4 text-xs text-slate-500">
              请输入 query 并启动 workflow，步骤会实时出现在这里。
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

export { TimelinePanel as WorkflowTimeline };
