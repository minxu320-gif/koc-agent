"use client";

import { ChevronDown, Sparkles } from "lucide-react";
import { useState } from "react";

type ExplainabilityData = {
  routeWhy: {
    keywordHits: string[];
    llmReason: string;
  };
  planWhy: {
    analysisFirst: string;
    contentDependsOnAnalysis: string;
  };
  contentWhy: {
    strategyUsed: string;
    strategySource: string;
    memoryHits: string;
  };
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

function ExplainabilityBody({ data }: { data: ExplainabilityData }) {
  return (
    <div className="space-y-4">
      <article className="rounded-xl border border-slate-100 bg-white/80 p-3 shadow-sm">
        <h3 className="text-sm font-semibold text-slate-800">1) Why this route?</h3>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">命中关键词：</span>
          {data.routeWhy.keywordHits.length ? data.routeWhy.keywordHits.join(" / ") : "无显式命中"}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">LLM判断理由：</span>
          {data.routeWhy.llmReason || "暂无"}
        </p>
      </article>

      <article className="rounded-xl border border-slate-100 bg-white/80 p-3 shadow-sm">
        <h3 className="text-sm font-semibold text-slate-800">2) Why this plan?</h3>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">为什么先 analysis：</span>
          {data.planWhy.analysisFirst}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">为什么 content 依赖 analysis：</span>
          {data.planWhy.contentDependsOnAnalysis}
        </p>
      </article>

      <article className="rounded-xl border border-slate-100 bg-white/80 p-3 shadow-sm">
        <h3 className="text-sm font-semibold text-slate-800">3) Why this content?</h3>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">使用的策略：</span>
          {data.contentWhy.strategyUsed}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">策略来源（可解释）：</span>
          {data.contentWhy.strategySource || "none"}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          <span className="text-slate-500">memory命中：</span>
          {data.contentWhy.memoryHits}
        </p>
      </article>
    </div>
  );
}

export default function ExplainabilityPanel({ data }: { data: ExplainabilityData | null }) {
  const [panelOpen, setPanelOpen] = useState(false);

  const subtitle = data
    ? "展开查看路由依据、规划顺序与正文策略的可解释说明。"
    : "推理说明加载中，就绪后可展开查看 Route / Plan / Content 三段解释。";

  return (
    <details
      className={SHELL_DETAILS}
      open={panelOpen}
      onToggle={(event) => setPanelOpen(event.currentTarget.open)}
    >
      <summary className={SUMMARY_ROW}>
        <div className={ICON_WRAP} aria-hidden>
          <Sparkles className="h-5 w-5" strokeWidth={2} />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-wide text-slate-400">Explainability</p>
          <p className="mt-1 text-sm font-semibold text-slate-900">可解释性</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {(["Route", "Plan", "Content"] as const).map((label) => (
              <span key={label} className={CHIP}>
                {label}
              </span>
            ))}
          </div>
          <p className="mt-2 text-xs leading-relaxed text-slate-500">{subtitle}</p>
        </div>
        <ChevronDown
          className="h-5 w-5 shrink-0 text-slate-400 transition-transform duration-200 ease-out group-open:rotate-180"
          strokeWidth={2}
          aria-hidden
        />
      </summary>
      <div className={BODY_WRAP}>
        {!data ? (
          <div className="space-y-2">
            <div className="h-4 w-2/5 animate-pulse rounded bg-slate-200" />
            <div className="h-16 w-full animate-pulse rounded-xl bg-slate-100" />
            <div className="h-16 w-full animate-pulse rounded-xl bg-slate-100" />
          </div>
        ) : (
          <ExplainabilityBody data={data} />
        )}
      </div>
    </details>
  );
}
