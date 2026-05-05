"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import AnalysisBlock, { type AnalysisSection } from "./AnalysisBlock";
import StrategyBlock from "./StrategyBlock";

export type StrategyCardStrategy = {
  type: string;
  label: string;
};

export type StrategyCardAnalysis = {
  sections: AnalysisSection[];
};

export type StrategyAnalysisCardProps = {
  strategy: StrategyCardStrategy;
  analysis?: StrategyCardAnalysis;
  /** 是否默认展开「策略解释」面板；默认折叠 */
  defaultExpanded?: boolean;
};

const FALLBACK_SECTIONS: AnalysisSection[] = [
  { title: "Why this strategy", body: "为什么选择该策略：基于用户兴趣 + 热点匹配" },
  { title: "Hook 建议", body: "前 3 秒制造冲突或反差，提高停留与完播。" },
  {
    title: "内容结构建议",
    body: "痛点 → 反转 → 方法 → CTA，节奏清晰。\n结尾可用二选一提问或轻引导，放大评论与收藏。",
  },
  { title: "风险与优化", body: "增加情绪词与场景化表达，避免空泛口号。" },
];

export default function StrategyAnalysisCard({
  strategy,
  analysis,
  defaultExpanded = false,
}: StrategyAnalysisCardProps) {
  const [open, setOpen] = useState(defaultExpanded);
  const resolvedSections = analysis?.sections?.length ? analysis.sections : FALLBACK_SECTIONS;

  const Icon = open ? ChevronDown : ChevronRight;

  return (
    <div className="rounded-2xl bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_12px_32px_-8px_rgba(15,23,42,0.08)] transition-shadow duration-200 ease-out hover:shadow-[0_2px_4px_rgba(15,23,42,0.06),0_16px_40px_-8px_rgba(15,23,42,0.1)]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-start justify-between gap-3 rounded-xl text-left outline-none transition-colors hover:bg-slate-50/60 focus-visible:ring-2 focus-visible:ring-indigo-300/60 focus-visible:ring-offset-2"
        aria-expanded={open}
      >
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-wide text-slate-400">Strategy</p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">{strategy.type}</span>
            <span className="text-sm font-semibold text-slate-900">策略与解释</span>
          </div>
        </div>
        <Icon className="mt-1 h-5 w-5 shrink-0 text-slate-500 transition-transform duration-200" strokeWidth={2} />
      </button>

      <StrategyBlock label={strategy.label} />
      <AnalysisBlock open={open} sections={resolvedSections} />
    </div>
  );
}

/** 从 workflow 结果构建 Strategy + Analysis（兼容 evolution / routing / analysis） */
export function buildStrategyAnalysisFromPayload(payload: Record<string, any> | null | undefined): {
  strategy: StrategyCardStrategy;
  analysis: StrategyCardAnalysis;
} {
  if (!payload || typeof payload !== "object") {
    return {
      strategy: { type: "策略", label: "—" },
      analysis: { sections: FALLBACK_SECTIONS },
    };
  }

  const unifiedLabel =
    (typeof payload.output?.strategy_text === "string" && payload.output.strategy_text.trim()) ||
    (typeof payload.evolution?.visualization?.strategy_used === "string" &&
      payload.evolution.visualization.strategy_used.trim()) ||
    "";

  const pd = (payload.policy_decision ?? payload.strategy?.policy_decision) as Record<string, any> | undefined;
  const typeFromPolicy =
    (pd && typeof pd.selected_strategy === "string" && pd.selected_strategy.trim()) ||
    (pd && typeof pd.best_strategy === "string" && pd.best_strategy.trim()) ||
    "";

  const label = unifiedLabel || "暂无";
  const typeLabel =
    typeFromPolicy ||
    (label.includes("型") ? label.split("+")[0]?.trim() || "策略类型" : "Growth 策略");

  const routing = (payload.routing ?? {}) as Record<string, any>;
  const reasoning = String(routing.reasoning ?? routing.decision_reason ?? "").trim();
  const plannerHint = pd && typeof pd.planner_hint === "string" ? pd.planner_hint.trim() : "";

  const analysisBlob = payload.analysis;
  const suggestions: string[] = [];
  if (Array.isArray(analysisBlob)) {
    analysisBlob.forEach((chunk) => {
      if (typeof chunk === "object" && chunk !== null && Array.isArray((chunk as any).suggestions)) {
        (chunk as any).suggestions.forEach((s: unknown) => {
          if (typeof s === "string" && s.trim()) suggestions.push(s.trim());
        });
      }
    });
  } else if (analysisBlob && typeof analysisBlob === "object" && Array.isArray((analysisBlob as any).suggestions)) {
    (analysisBlob as any).suggestions.forEach((s: unknown) => {
      if (typeof s === "string" && s.trim()) suggestions.push(s.trim());
    });
  }

  const topic = payload.topic as Record<string, any> | undefined;
  const growth: string[] = [];
  if (topic && Array.isArray(topic.growth_strategies)) {
    topic.growth_strategies.forEach((g: any) => {
      const action = typeof g?.action === "string" ? g.action.trim() : "";
      if (action) growth.push(action);
    });
  }

  const sections: AnalysisSection[] = [];

  const whyBody = [reasoning && `路由与意图：${reasoning}`, plannerHint && `策略提示：${plannerHint}`]
    .filter(Boolean)
    .join("\n");
  if (whyBody) sections.push({ title: "Why this strategy", body: whyBody });

  const hookLine =
    suggestions.find((s) => /钩|hook|开头|前3|反差/i.test(s)) || plannerHint || growth[0];
  if (hookLine) sections.push({ title: "Hook 建议", body: hookLine });

  const structureLines = suggestions.filter((s) => !hookLine || s !== hookLine).slice(0, 3);
  const structureBody =
    structureLines.join("\n") ||
    growth.slice(1, 4).join("\n") ||
    (typeof payload.output?.analysis_text === "string" && payload.output.analysis_text.trim()) ||
    "";
  if (structureBody) sections.push({ title: "内容结构建议", body: structureBody });

  const riskLines = suggestions.filter(
    (s) => s !== hookLine && !structureLines.includes(s),
  );
  const riskBody = riskLines.slice(-3).join("\n");
  if (riskBody) sections.push({ title: "风险与优化", body: riskBody });

  const finalSections = sections.length > 0 ? sections : FALLBACK_SECTIONS;

  return {
    strategy: { type: typeLabel || "策略", label },
    analysis: { sections: finalSections },
  };
}
