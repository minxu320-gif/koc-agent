"use client";

import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";

import {
  extractExecutionFinalScoreForDisplay,
  redactNonExecutionScoresFromStepData,
  resolvePayloadEvaluation,
  shouldShowScore,
} from "../lib/workflowScoreVisibility";
import { StreamingText } from "./StreamingText";

type ResultStatus = "idle" | "running" | "completed" | "failed";

interface ResultPanelProps {
  status: ResultStatus;
  result: any;
  onRegenerate?: () => void;
}

function resolveStrategyTextOnly(result: any): string {
  const out = result?.output;
  if (out && typeof out.strategy_text === "string" && out.strategy_text.trim()) {
    return out.strategy_text.trim();
  }
  const used = result?.evolution?.visualization?.strategy_used;
  if (typeof used === "string" && used.trim()) return used.trim();
  const pd = result?.policy_decision ?? result?.strategy?.policy_decision;
  if (pd && typeof pd === "object") {
    for (const k of ["summary", "planner_hint", "selected_strategy", "best_strategy"]) {
      const v = pd[k];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
  }
  return "";
}

function extractResultSections(result: any): {
  topic: string;
  content: string;
  strategy: string;
} {
  const topic =
    result?.topic?.topics?.[0]?.title ??
    result?.topic?.title ??
    result?.topic ??
    "";

  const content =
    result?.content?.script ??
    result?.content?.title ??
    result?.content ??
    "";

  const strategy = resolveStrategyTextOnly(result);

  return {
    topic: String(topic || "暂无"),
    content: String(content || "暂无"),
    strategy: String(strategy || "暂无"),
  };
}

function Badge({ status }: { status: ResultStatus }) {
  if (status === "running") {
    return (
      <span className="inline-flex animate-pulse items-center rounded-full bg-blue-50 px-3 py-1 text-xs font-medium text-blue-700">
        运行中
      </span>
    );
  }
  if (status === "completed") {
    return (
      <span className="inline-flex items-center rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700">
        完成
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className="inline-flex items-center rounded-full bg-rose-50 px-3 py-1 text-xs font-medium text-rose-700">
        失败
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">
      等待中
    </span>
  );
}

export function ResultPanel({ status, result, onRegenerate }: ResultPanelProps) {
  const [copied, setCopied] = useState(false);
  const [showStrategy, setShowStrategy] = useState(false);
  const hasResult = Boolean(result) && status === "completed";
  const evaluation = useMemo(
    () => resolvePayloadEvaluation(result as Record<string, unknown> | undefined),
    [result],
  );
  const executionFinalScore = useMemo(
    () => extractExecutionFinalScoreForDisplay(result as Record<string, unknown> | undefined),
    [result],
  );
  const sections = useMemo(() => extractResultSections(result), [result]);
  const topic = sections.topic;
  const content = sections.content;
  const strategy = sections.strategy;
  const summary = useMemo(() => {
    const topicTitle = sections.topic && sections.topic !== "暂无" ? sections.topic : "";
    const strategyList: string[] = Array.isArray(result?.analysis?.suggestions)
      ? result.analysis.suggestions
      : Array.isArray(result?.topic?.growth_strategies)
        ? result.topic.growth_strategies
            .map((item: any) => String(item?.action || "").trim())
            .filter((item: string) => Boolean(item))
        : [];
    const firstStrategy = strategyList[0] || "";

    if (topicTitle && firstStrategy) {
      return `围绕「${topicTitle}」执行，优先动作：${firstStrategy.slice(0, 48)}。`;
    }
    if (topicTitle) {
      return `围绕「${topicTitle}」优先推进内容生产与分发验证。`;
    }
    if (firstStrategy) {
      return `当前优先动作：${firstStrategy.slice(0, 60)}。`;
    }
    return "正在根据你的目标自动提炼增长策略。";
  }, [result, sections.topic]);

  useEffect(() => {
    setShowStrategy(false);
    if (!hasResult || !strategy || strategy === "暂无") {
      return;
    }
    const timer = window.setTimeout(() => setShowStrategy(true), 1200);
    return () => window.clearTimeout(timer);
  }, [hasResult, strategy]);

  useEffect(() => {
    if (!hasResult || !content || content === "暂无") {
      return;
    }
    window.scrollTo({
      top: document.body.scrollHeight,
      behavior: "smooth",
    });
  }, [hasResult, content]);

  async function handleCopy() {
    if (!result) return;
    try {
      const payload =
        typeof result === "object" && result !== null
          ? redactNonExecutionScoresFromStepData("result", result as Record<string, unknown>)
          : result;
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1200);
    } catch {
      // ignore clipboard failures
    }
  }

  return (
    <motion.section
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      className="space-y-4 rounded-2xl border border-slate-200 bg-white/95 p-6 shadow-lg backdrop-blur transition-all duration-200 ease-out hover:shadow-xl lg:sticky lg:top-6"
    >
      <p className="text-xs text-slate-400">AI 已生成策略</p>
      <div className="mb-5 flex items-center justify-between">
        <h2 className="text-lg font-medium text-slate-900">执行结果</h2>
        <Badge status={status} />
      </div>

      <div className="rounded-xl bg-indigo-50 p-4">
        <p className="text-sm font-medium text-indigo-700">🎯 本次生成重点：{summary}</p>
      </div>

      {hasResult && shouldShowScore(evaluation) && executionFinalScore !== null ? (
        <div className="rounded-xl border border-slate-200 bg-white p-3 text-sm text-slate-800">
          <span className="text-slate-500">执行评分（evaluation.score · execution）</span>
          <span className="ml-2 font-semibold tabular-nums">{executionFinalScore.toFixed(2)}</span>
        </div>
      ) : null}

      <div className="space-y-4">
        {!hasResult ? (
          <div className="space-y-4">
            <div className="rounded-xl bg-slate-50 p-4">
              <p className="text-sm text-slate-500">正在生成选题...</p>
              <div className="mt-3 h-4 w-4/5 animate-pulse rounded bg-slate-200" />
            </div>
            <div className="rounded-xl bg-slate-50 p-4">
              <p className="text-sm text-slate-500">正在构建内容策略...</p>
              <div className="mt-3 h-4 w-3/4 animate-pulse rounded bg-slate-200" />
              <div className="mt-2 h-4 w-2/3 animate-pulse rounded bg-slate-200" />
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-xl bg-slate-50 p-4 transition-opacity duration-500">
              <p className="text-sm text-slate-500">选题（Topic）</p>
              <p className="mt-2 text-base text-slate-800">{topic}</p>
            </div>

            <div className="rounded-xl bg-slate-50 p-4 transition-opacity duration-500">
              <p className="text-sm text-slate-500">内容脚本（Content）</p>
              {content && content !== "暂无" ? (
                <div className="mt-2 text-base">
                  <StreamingText text={content} speed={10} />
                </div>
              ) : (
                <div className="mt-2 text-sm text-slate-400 animate-pulse">
                  AI 正在生成内容...
                </div>
              )}
            </div>

            <div className="rounded-xl bg-slate-50 p-4 transition-opacity duration-500">
              <p className="text-sm text-slate-500">发布建议（Strategy）</p>
              {strategy && strategy !== "暂无" ? (
                <div className="mt-2 text-base">
                  {showStrategy ? (
                    <StreamingText text={strategy} speed={18} />
                  ) : (
                    <div className="text-sm text-slate-400 animate-pulse">正在生成发布建议...</div>
                  )}
                </div>
              ) : (
                <div className="mt-2 text-sm text-slate-400 animate-pulse">正在生成发布建议...</div>
              )}
            </div>
          </div>
        )}
      </div>

      <div className="mt-6 flex items-center gap-3">
        <button
          type="button"
          onClick={handleCopy}
          disabled={!result}
          className="inline-flex items-center rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition-all duration-200 ease-out hover:bg-indigo-500 active:scale-95 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {copied ? "已复制 ✓" : "复制结果"}
        </button>
        <button
          type="button"
          onClick={onRegenerate}
          className="inline-flex items-center rounded-xl bg-slate-100 px-4 py-2 text-sm font-medium text-slate-700 transition-all duration-200 ease-out hover:bg-slate-200 hover:text-slate-900 active:scale-95"
        >
          重新生成
        </button>
      </div>
    </motion.section>
  );
}

