"use client";

import { AnimatePresence, motion } from "framer-motion";
import { useMemo, useState } from "react";

import { resolveEvaluationFromStepData, shouldShowScore } from "../lib/workflowScoreVisibility";

type WorkflowStepStatus = "running" | "completed" | "failed" | "disconnected";
type WorkflowStep = {
  id: string;
  step: string;
  status: WorkflowStepStatus;
  data: Record<string, unknown>;
  createdAt: number;
  startedAt: number;
  endedAt?: number;
};

function formatDurationMs(step: WorkflowStep): string {
  const end = step.endedAt ?? Date.now();
  const duration = Math.max(0, end - step.startedAt);
  if (duration < 1000) return `${duration} ms`;
  return `${(duration / 1000).toFixed(2)} s`;
}

function statusColor(status: WorkflowStepStatus): string {
  if (status === "completed") return "bg-emerald-100 text-emerald-700";
  if (status === "failed" || status === "disconnected") return "bg-rose-100 text-rose-700";
  return "bg-amber-100 text-amber-700";
}

function resolveAgentType(stepName: string): string {
  const value = stepName.toLowerCase();
  if (value.includes("routing")) return "router";
  if (value.includes("planning")) return "planner";
  if (value.includes("topic")) return "topic_agent";
  if (value.includes("content")) return "content_agent";
  if (value.includes("analysis") || value.includes("profile")) return "analysis_agent";
  if (value.includes("execution")) return "executor";
  if (value.includes("strategy_update")) return "strategy_engine";
  if (value.includes("memory_update")) return "memory";
  if (value.includes("result")) return "result_handler";
  return "system";
}

function summarizeInput(step: WorkflowStep): string {
  const data = step.data ?? {};
  const active = data.active_step;
  const progress = data.progress;
  const pct = typeof progress === "number" && Number.isFinite(progress) ? ` ${(progress * 100).toFixed(0)}%` : "";
  if (typeof active === "string" && active.trim()) {
    return `当前子步骤: ${active.trim()}${pct}`;
  }
  const message = data.message;
  if (typeof message === "string" && message.trim()) {
    return `${message.trim()}${pct}`;
  }
  const context = data.context;
  if (context && typeof context === "object") {
    const keys = Object.keys(context as Record<string, unknown>);
    if (keys.length) return `context keys: ${keys.slice(0, 4).join(", ")}`;
  }
  const query = data.query;
  if (typeof query === "string" && query.trim()) return query.trim().slice(0, 80);
  const nodeId = data.node_id;
  if (typeof nodeId === "string" && nodeId.trim()) return `node: ${nodeId}`;
  return "无显式输入，来自上游事件流";
}

function summarizeOutput(step: WorkflowStep): string {
  const data = step.data ?? {};
  if (step.status === "failed") {
    const err = data.error;
    if (typeof err === "string" && err.trim()) return err.trim().slice(0, 120);
    return "执行失败";
  }
  const nested = data.result;
  if (nested && typeof nested === "object" && !Array.isArray(nested)) {
    const rk = Object.keys(nested as Record<string, unknown>);
    if (rk.length) return `result keys: ${rk.slice(0, 8).join(", ")}`;
  }
  const directTextKeys = ["title", "script", "message", "reasoning", "route", "intent"];
  for (const key of directTextKeys) {
    const val = data[key];
    if (typeof val === "string" && val.trim()) {
      return `${key}: ${val.trim().slice(0, 100)}`;
    }
  }
  const keys = Object.keys(data);
  if (!keys.length) return "无输出";
  const stepName = step.step.toLowerCase();
  if (stepName.includes("evaluation")) {
    const ev = resolveEvaluationFromStepData(step.step, data as Record<string, unknown>);
    if (!shouldShowScore(ev)) {
      return "评估已完成；界面仅展示执行阶段（execution）评分。";
    }
    return "评估已完成；执行评分见结果区。";
  }
  return `output keys: ${keys.slice(0, 6).join(", ")}`;
}

export default function ExecutionTimeline({ steps }: { steps: WorkflowStep[] }) {
  const [panelOpen, setPanelOpen] = useState(false);
  const [expandedStepIds, setExpandedStepIds] = useState<Set<string>>(new Set());

  const orderedStepIds = useMemo(() => steps.map((step) => step.id), [steps]);

  function toggleStep(stepId: string) {
    setExpandedStepIds((prev) => {
      const next = new Set(prev);
      if (next.has(stepId)) {
        next.delete(stepId);
      } else {
        next.add(stepId);
      }
      return next;
    });
  }

  function toggleExpandAll() {
    setExpandedStepIds((prev) => {
      if (prev.size === orderedStepIds.length) return new Set();
      return new Set(orderedStepIds);
    });
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
      <div className="mb-3 flex items-center justify-between">
        <p className="text-xs uppercase tracking-wide text-slate-500">Execution Timeline</p>
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-500">{steps.length} steps</span>
          {panelOpen && steps.length > 0 && (
            <button
              type="button"
              onClick={toggleExpandAll}
              className="rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 transition hover:bg-slate-50"
            >
              {expandedStepIds.size === orderedStepIds.length ? "全部收起" : "全部展开"}
            </button>
          )}
          <button
            type="button"
            onClick={() => setPanelOpen((prev) => !prev)}
            className="rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 transition hover:bg-slate-50"
          >
            {panelOpen ? "收起" : "展开"}
          </button>
        </div>
      </div>

      {!panelOpen ? (
        <p className="text-xs text-slate-500">已折叠，点击右上角“展开”查看执行过程。</p>
      ) : steps.length === 0 ? (
        <div className="space-y-2">
          <div className="h-3 w-1/4 animate-pulse rounded bg-slate-200" />
          <div className="h-16 w-full animate-pulse rounded-xl bg-slate-100" />
          <div className="h-16 w-full animate-pulse rounded-xl bg-slate-100" />
        </div>
      ) : (
        <div className="space-y-3">
          <AnimatePresence mode="popLayout">
          {steps.map((step) => (
            <motion.article
              key={step.id}
              initial={{ opacity: 0, y: 10, scale: 0.995 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -8 }}
              transition={{ duration: 0.24, ease: "easeOut" }}
              className="rounded-xl border border-slate-100 bg-slate-50 p-3 transition-all duration-200 ease-out hover:border-slate-200 hover:bg-white"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-slate-800">{step.step}</span>
                  <span className={`rounded-full px-2 py-0.5 text-xs ${statusColor(step.status)}`}>
                    {step.status}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-slate-500">耗时：{formatDurationMs(step)}</span>
                  <button
                    type="button"
                    onClick={() => toggleStep(step.id)}
                    className="rounded-md border border-slate-200 px-2 py-0.5 text-xs text-slate-600 transition hover:bg-slate-50"
                  >
                    {expandedStepIds.has(step.id) ? "收起" : "展开"}
                  </button>
                </div>
              </div>

              {expandedStepIds.has(step.id) && (
                <div className="mt-2 grid grid-cols-1 gap-1 text-xs text-slate-600 md:grid-cols-3">
                  <p>
                    <span className="text-slate-400">agent：</span>
                    {resolveAgentType(step.step)}
                  </p>
                  <p className="md:col-span-1">
                    <span className="text-slate-400">输入摘要：</span>
                    {summarizeInput(step)}
                  </p>
                  <p className="md:col-span-1">
                    <span className="text-slate-400">输出摘要：</span>
                    {summarizeOutput(step)}
                  </p>
                </div>
              )}
            </motion.article>
          ))}
          </AnimatePresence>
        </div>
      )}
    </section>
  );
}

