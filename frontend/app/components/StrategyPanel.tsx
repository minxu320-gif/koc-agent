"use client";

import { ChevronDown, LineChart } from "lucide-react";
import { useMemo, useState } from "react";
import type { WorkflowHistoryItem } from "../workflow/workflowHistory";
import {
  extractExecutionFinalScoreForDisplay,
  resolvePayloadEvaluation,
  shouldShowScore,
} from "../lib/workflowScoreVisibility";

type StrategyPoint = {
  strategy: string;
  /** learning 向：仅当当前点为执行向评分时展示（与折线同源语义）。 */
  score: number | null;
  improvement: string;
  iteration: number;
};

type StrategyPanelProps = {
  current: StrategyPoint | null;
  outputHistory: WorkflowHistoryItem[];
  activeSelectedTopic: string;
  /** 与当前浏览的历史条目一致：按「同一提示词」聚合折线；为空时回退为按选题过滤 */
  activeCurvePrompt?: string;
};

const SHELL_DETAILS =
  "group overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm transition-[border-color,box-shadow] duration-200 ease-out open:border-indigo-200/80 open:shadow-md hover:border-slate-300";

const SUMMARY_ROW =
  "flex cursor-pointer list-none items-center gap-3 p-4 outline-none transition-colors hover:bg-slate-50/90 [&::-webkit-details-marker]:hidden focus-visible:ring-2 focus-visible:ring-indigo-300/50 focus-visible:ring-offset-2 focus-visible:ring-offset-white";

const ICON_WRAP =
  "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 transition-colors duration-200 group-open:bg-indigo-100/90";

const CHIP =
  "rounded-md border border-slate-200/80 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600";

const BODY_WRAP = "border-t border-slate-100 bg-gradient-to-b from-slate-50/50 to-white px-4 pb-5 pt-4";

function normalizeTopic(topic: string | undefined): string {
  return (topic ?? "").trim();
}

function normalizePrompt(prompt: string | undefined): string {
  return (prompt ?? "").trim().replace(/\s+/g, " ");
}

function clampScore(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

function strategyUsedFromResult(result: Record<string, unknown> | undefined): string {
  if (!result) return "";
  const evo = result.evolution as Record<string, unknown> | undefined;
  const viz = evo?.visualization as Record<string, unknown> | undefined;
  const used = viz?.strategy_used;
  return typeof used === "string" ? used.trim() : "";
}

/** 从一条 UI history 构造与后端一致的 evaluation 解析用 payload（优先完整 result）。 */
function evaluationPayloadFromHistoryItem(item: WorkflowHistoryItem): Record<string, unknown> | undefined {
  if (item.result && typeof item.result === "object") {
    return item.result as Record<string, unknown>;
  }
  if (item.evaluation && typeof item.evaluation === "object") {
    return { evaluation: item.evaluation as Record<string, unknown> };
  }
  return undefined;
}

/** 与页面其它「执行向评分」展示对齐：learning 闸门或旧版 score_scope=execution。 */
function curveEvaluationEligible(ev: ReturnType<typeof resolvePayloadEvaluation>): boolean {
  if (!ev || typeof ev !== "object") return false;
  if ((ev as { execution_scope?: boolean }).execution_scope === true) return true;
  return shouldShowScore(ev);
}

/** 单条历史对应的折线图 Y 值；无法解析则 null（不参与曲线）。 */
function executionScoreForCurve(payload: Record<string, unknown> | undefined): number | null {
  if (!payload || typeof payload !== "object") return null;
  const ev = resolvePayloadEvaluation(payload);
  if (!curveEvaluationEligible(ev)) return null;
  const raw = ev?.score;
  const n = typeof raw === "number" ? raw : Number(raw);
  if (Number.isFinite(n)) return clampScore(n);
  return extractExecutionFinalScoreForDisplay(payload);
}

/**
 * 折线图准入：存在可展示的执行向评分（``execution_scope`` 或 ``score_scope === "execution"``），且能解析出分值。
 */
export function filterOutputHistoryForExecutionScoreCurve(
  items: WorkflowHistoryItem[],
): WorkflowHistoryItem[] {
  return items.filter((item) => {
    const payload = evaluationPayloadFromHistoryItem(item);
    return executionScoreForCurve(payload) !== null;
  });
}

/** 折线绘图区：略扁的 viewBox，避免「竖条图 + min-w」在宽屏被拉成过高 SVG */
const CHART_PADDING = { l: 32, r: 8, t: 8, b: 22 };
const PLOT_H = 76;
const STEP_X = 52;

export default function StrategyPanel({
  current,
  outputHistory,
  activeSelectedTopic,
  activeCurvePrompt = "",
}: StrategyPanelProps) {
  const [panelOpen, setPanelOpen] = useState(false);
  const [hoveredExecutionIndex, setHoveredExecutionIndex] = useState<number | null>(null);

  const showExecutionScoreColumn = current?.score !== null;

  const promptKey = normalizePrompt(activeCurvePrompt);

  const executionScores = useMemo(() => {
    let curveItems = filterOutputHistoryForExecutionScoreCurve(outputHistory);

    if (promptKey) {
      curveItems = curveItems.filter((i) => normalizePrompt(i.prompt) === promptKey);
    } else {
      const active = normalizeTopic(activeSelectedTopic);
      if (!active) return [];
      curveItems = curveItems.filter((i) => normalizeTopic(i.topic) === active);
    }

    return curveItems
      .sort((a, b) => a.timestamp - b.timestamp)
      .map((i) => {
        const payload = evaluationPayloadFromHistoryItem(i);
        const score = executionScoreForCurve(payload);
        if (score === null) return null;
        return {
          score,
          time: i.timestamp,
          result: i.result as Record<string, unknown> | undefined,
          prompt: i.prompt,
        };
      })
      .filter(
        (p): p is { score: number; time: number; result?: Record<string, unknown>; prompt: string } =>
          p !== null,
      );
  }, [outputHistory, activeSelectedTopic, promptKey]);

  const plotW = Math.max(STEP_X, (executionScores.length - 1) * STEP_X);
  const svgW = CHART_PADDING.l + plotW + CHART_PADDING.r;
  const svgH = CHART_PADDING.t + PLOT_H + CHART_PADDING.b;

  const xAt = (i: number) => CHART_PADDING.l + i * STEP_X;
  const yAt = (score: number) => CHART_PADDING.t + (1 - score) * PLOT_H;

  const polylinePoints = executionScores.map((p, i) => `${xAt(i)},${yAt(p.score)}`).join(" ");

  const yTicks = [1, 0.75, 0.5, 0.25, 0] as const;

  const best = useMemo(() => {
    if (executionScores.length === 0) return null;
    let maxI = 0;
    for (let i = 1; i < executionScores.length; i++) {
      if (executionScores[i].score > executionScores[maxI].score) maxI = i;
    }
    const label = strategyUsedFromResult(executionScores[maxI].result) || "—";
    return { strategy: label };
  }, [executionScores]);

  const summaryHint =
    executionScores.length === 0
      ? promptKey
        ? "尚未在同一提示词下采集到可展示的执行向评分（需完成的 workflow 且 evaluation 带执行向分）。"
        : "尚未采集到可展示的执行向评分；exploration / decision 不向此图供数。"
      : executionScores.length === 1
        ? promptKey
          ? "已有 1 条执行向评分；图表显示当前点位。再次使用同一提示词生成并产出评分后，将出现对比折线。"
          : "已有 1 条执行向评分；再次生成后可绘制趋势线。"
        : promptKey
          ? `同一提示词已收录 ${executionScores.length} 条执行向评分，折线按时间顺序连接。`
          : `本选题已收录 ${executionScores.length} 条执行向评分点。`;

  const chartLead = promptKey
    ? "以下图表聚合与当前浏览条目相同的用户提示词（prompt）下的执行向评分（execution_scope 或 score_scope=execution），按时间排序。"
    : "以下图表按选题聚合执行向评分（execution_scope 或 score_scope=execution）。";

  return (
    <details
      className={SHELL_DETAILS}
      open={panelOpen}
      onToggle={(event) => setPanelOpen(event.currentTarget.open)}
    >
      <summary className={SUMMARY_ROW}>
        <div className={ICON_WRAP} aria-hidden>
          <LineChart className="h-5 w-5" strokeWidth={2} />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-wide text-slate-400">Evolution</p>
          <p className="mt-1 text-sm font-semibold text-slate-900">策略演进</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {(["Execution scope", "同提示词", "评分折线"] as const).map((label) => (
              <span key={label} className={CHIP}>
                {label}
              </span>
            ))}
            {best ? (
              <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-100">
                最优：{best.strategy}
              </span>
            ) : null}
          </div>
          <p className="mt-2 text-xs leading-relaxed text-slate-500">{summaryHint}</p>
        </div>
        <ChevronDown
          className="h-5 w-5 shrink-0 text-slate-400 transition-transform duration-200 ease-out group-open:rotate-180"
          strokeWidth={2}
          aria-hidden
        />
      </summary>

      <div className={BODY_WRAP}>
        {current ? (
          <div
            className={`grid grid-cols-1 gap-3 rounded-xl border border-slate-100 bg-white/80 p-3 text-sm text-slate-700 shadow-sm ${showExecutionScoreColumn ? "md:grid-cols-4" : "md:grid-cols-3"}`}
          >
            <p className="min-w-0">
              <span className="text-slate-500">strategy：</span>
              <span className="break-words">{current.strategy}</span>
            </p>
            {showExecutionScoreColumn ? (
              <p>
                <span className="text-slate-500">execution score：</span>
                {current.score === null ? "—" : current.score.toFixed(2)}
              </p>
            ) : null}
            <p className="min-w-0 md:col-span-1">
              <span className="text-slate-500">improvement：</span>
              <span className="break-words">{current.improvement}</span>
            </p>
            <p>
              <span className="text-slate-500">iteration：</span>
              {current.iteration}
            </p>
          </div>
        ) : (
          <div className="space-y-2 rounded-xl border border-slate-100 bg-white/60 p-3">
            <div className="h-3 w-1/3 animate-pulse rounded bg-slate-200" />
            <div className="h-3 w-2/3 animate-pulse rounded bg-slate-200" />
          </div>
        )}

        <div className="mt-4 rounded-xl border border-slate-100 bg-white/80 p-3 shadow-sm">
          <p className="mb-1 text-xs font-medium text-slate-600">同提示词 · AI 内容执行评分趋势</p>
          <p className="mb-3 text-[11px] leading-relaxed text-slate-500">{chartLead}</p>
          {promptKey ? (
            <p className="mb-3 line-clamp-2 rounded-lg bg-slate-50 px-2 py-1.5 font-mono text-[10px] text-slate-500">
              prompt：{promptKey}
            </p>
          ) : null}
          {executionScores.length === 0 ? (
            <p className="text-xs text-slate-400">
              暂无符合条件的历史记录：请确保 workflow 已完成且返回的执行向 evaluation 中含有分值（与页面策略卡所用闸门一致）。
            </p>
          ) : (
            <div className="relative w-full overflow-x-auto">
              {executionScores.length === 1 ? (
                <p className="mb-2 text-[11px] text-slate-500">
                  当前仅 1 次有效评分；多点后将自动连接折线便于对比。
                </p>
              ) : null}
              <svg
                viewBox={`0 0 ${svgW} ${svgH}`}
                preserveAspectRatio="xMinYMid meet"
                className="block h-auto max-h-[220px] w-full min-w-0 max-w-full sm:max-h-[240px]"
                role="img"
                aria-label="AI 内容执行评分折线图"
              >
                <text x={CHART_PADDING.l - 4} y={12} fill="#64748b" fontSize="11" fontWeight="600">
                  评分
                </text>

                {yTicks.map((t) => {
                  const y = yAt(t);
                  return (
                    <g key={t}>
                      <line
                        x1={CHART_PADDING.l}
                        y1={y}
                        x2={CHART_PADDING.l + plotW}
                        y2={y}
                        stroke="#e2e8f0"
                        strokeWidth="1"
                        strokeDasharray={t === 0 || t === 1 ? "0" : "4 4"}
                      />
                      <text x={CHART_PADDING.l - 6} y={y + 3} textAnchor="end" fill="#94a3b8" fontSize="10">
                        {`${Math.round(t * 100)}%`}
                      </text>
                    </g>
                  );
                })}

                <line
                  x1={CHART_PADDING.l}
                  y1={CHART_PADDING.t + PLOT_H}
                  x2={CHART_PADDING.l + plotW}
                  y2={CHART_PADDING.t + PLOT_H}
                  stroke="#cbd5e1"
                  strokeWidth="1.5"
                />
                <line
                  x1={CHART_PADDING.l}
                  y1={CHART_PADDING.t}
                  x2={CHART_PADDING.l}
                  y2={CHART_PADDING.t + PLOT_H}
                  stroke="#cbd5e1"
                  strokeWidth="1.5"
                />

                {executionScores.length >= 2 ? (
                  <polyline
                    points={polylinePoints}
                    fill="none"
                    stroke="#4f46e5"
                    strokeWidth="2.5"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                ) : null}

                {executionScores.map((p, i) => {
                  const x = xAt(i);
                  const y = yAt(p.score);
                  const hovered = hoveredExecutionIndex === i;
                  return (
                    <g key={`exec-${p.time}-${i}`}>
                      <circle
                        cx={x}
                        cy={y}
                        r={hovered ? 5.5 : 4}
                        fill="#4f46e5"
                        stroke="#eef2ff"
                        strokeWidth="2"
                        className="cursor-pointer transition-all"
                        onMouseEnter={() => setHoveredExecutionIndex(i)}
                        onMouseLeave={() => setHoveredExecutionIndex((prev) => (prev === i ? null : prev))}
                      />
                      <text
                        x={x}
                        y={svgH - 8}
                        textAnchor="middle"
                        fill="#64748b"
                        fontSize="10"
                        className="tabular-nums"
                      >
                        #{i + 1}
                      </text>
                    </g>
                  );
                })}
              </svg>

              {hoveredExecutionIndex !== null && executionScores[hoveredExecutionIndex] ? (
                <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50/90 px-3 py-2 text-xs leading-snug text-slate-700">
                  <p className="font-medium text-slate-800">
                    第 {hoveredExecutionIndex + 1} 次 · 执行评分{" "}
                    {(executionScores[hoveredExecutionIndex].score * 100).toFixed(1)}%
                  </p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    {new Date(executionScores[hoveredExecutionIndex].time).toLocaleString()}
                  </p>
                  <p className="mt-1 line-clamp-2 font-mono text-[10px] text-slate-400">
                    {normalizePrompt(executionScores[hoveredExecutionIndex].prompt)}
                  </p>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </details>
  );
}
