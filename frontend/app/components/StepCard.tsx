"use client";

import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useMemo, useRef, useState } from "react";

import { redactNonExecutionScoresFromStepData } from "../lib/workflowScoreVisibility";

export type WorkflowStepStatus =
  | "running"
  | "completed"
  | "failed"
  | "disconnected";

export interface WorkflowStep {
  id: string;
  step: string;
  status: WorkflowStepStatus;
  data: Record<string, unknown>;
  createdAt: number;
}

interface StepCardProps {
  index: number;
  stepItem: WorkflowStep;
  compactCompletedByDefault?: boolean;
}

const stepLabelMap: Record<string, string> = {
  routing: "🧠 分析任务类型",
  planning: "📋 制定执行计划",
  execution: "⚙️ 执行内容生成",
  result: "✅ 生成最终结果",
};

export function StepCard({
  index,
  stepItem,
  compactCompletedByDefault = false,
}: StepCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const [compactCompleted, setCompactCompleted] = useState(
    compactCompletedByDefault && stepItem.status === "completed",
  );
  const prevStatusRef = useRef(stepItem.status);
  const isRunning = stepItem.status === "running";
  const isCompleted = stepItem.status === "completed";
  const isError = stepItem.status === "failed" || stepItem.status === "disconnected";
  const isCompactView = isCompleted && compactCompleted;
  const displayData = useMemo(
    () =>
      redactNonExecutionScoresFromStepData(
        stepItem.step,
        (stepItem.data ?? {}) as Record<string, unknown>,
      ),
    [stepItem.step, stepItem.data],
  );
  const jsonText = JSON.stringify(displayData ?? {}, null, 2);
  const hasData = jsonText !== "{}";
  const displayStepLabel = stepLabelMap[stepItem.step] ?? stepItem.step;

  useEffect(() => {
    const prevStatus = prevStatusRef.current;
    if (
      compactCompletedByDefault &&
      prevStatus !== "completed" &&
      stepItem.status === "completed"
    ) {
      setCompactCompleted(true);
      setExpanded(false);
    }
    if (stepItem.status !== "completed") {
      setCompactCompleted(false);
    }
    prevStatusRef.current = stepItem.status;
  }, [compactCompletedByDefault, stepItem.status]);

  function expandCompactCard() {
    if (!isCompactView) return;
    setCompactCompleted(false);
    setExpanded(true);
  }

  async function handleCopyJson() {
    if (!hasData) {
      return;
    }
    try {
      await navigator.clipboard.writeText(jsonText);
      setCopied(true);
      window.setTimeout(() => {
        setCopied(false);
      }, 1400);
    } catch {
      // 忽略复制异常，避免影响主流程展示。
    }
  }

  return (
    <motion.article
      layout
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25, ease: "easeOut" }}
      onClick={expandCompactCard}
      className={`relative rounded-2xl bg-white/80 p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md ${
        isCompactView ? "cursor-pointer hover:bg-slate-50" : ""
      }`}
    >
      <span className="absolute -left-[31px] top-7 h-3 w-3 rounded-full border-2 border-white bg-slate-300 shadow" />

      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-slate-400">
            Step {index + 1}
          </p>
          <p className="mt-1 text-xs font-semibold text-slate-700">{displayStepLabel}</p>
          <p className="mt-1 text-[11px] text-slate-500">{stepItem.status}</p>
        </div>
        <div className="flex items-start gap-2">
          {!isCompactView && (
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                handleCopyJson();
              }}
              disabled={!hasData}
              className="rounded-md bg-slate-100 px-2 py-1 text-[11px] font-medium text-slate-600 transition-all duration-200 ease-out hover:bg-slate-200 hover:text-slate-900 active:scale-95 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {copied ? "已复制 ✓" : "复制 JSON"}
            </button>
          )}
          <div className="mt-0.5 flex h-6 w-6 items-center justify-center">
          {isRunning && (
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-blue-600" />
          )}
          {isCompleted && (
            <motion.span
              initial={{ scale: 0.2, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-emerald-500 text-xs font-bold text-white"
            >
              ✓
            </motion.span>
          )}
          {isError && (
            <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-rose-500 text-xs font-bold text-white">
              !
            </span>
          )}
          </div>
        </div>
      </div>

      {!isCompactView && (
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            setExpanded((prev) => !prev);
          }}
          className="mt-3 text-[11px] font-medium text-slate-600 hover:text-slate-900"
        >
          {expanded ? "收起 data" : "展开 data"}
        </button>
      )}

      <AnimatePresence initial={false}>
        {!isCompactView && expanded && (
          <motion.pre
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
            className="mt-3 max-h-52 overflow-auto rounded-xl bg-slate-900 p-3 text-[11px] text-slate-100"
          >
            {jsonText}
          </motion.pre>
        )}
      </AnimatePresence>
    </motion.article>
  );
}
