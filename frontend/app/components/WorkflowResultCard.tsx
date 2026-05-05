"use client";

import { useMemo, useState } from "react";

type TopicItem = {
  title?: string;
};

type ContentItem = {
  script?: string;
};

type AnalysisItem = {
  suggestions?: string[];
};

interface WorkflowResultCardProps {
  result: Record<string, unknown>;
}

export function WorkflowResultCard({ result }: WorkflowResultCardProps) {
  const [showScript, setShowScript] = useState(false);
  const topicPart = (result.topic ?? {}) as { topics?: TopicItem[] };
  const contentPart = (result.content ?? {}) as ContentItem;
  const analysisPart = (result.analysis ?? {}) as AnalysisItem;

  const topicTitle = useMemo(() => {
    const topics = topicPart.topics;
    if (!Array.isArray(topics) || topics.length === 0) {
      return "暂无推荐选题";
    }
    return topics[0]?.title?.trim() || "暂无推荐选题";
  }, [topicPart.topics]);

  const scriptText = contentPart.script?.trim() || "暂无内容脚本";
  const suggestions = Array.isArray(analysisPart.suggestions)
    ? analysisPart.suggestions
    : [];

  return (
    <section className="rounded-2xl border border-emerald-200 bg-emerald-50/60 p-6 shadow-sm">
      <div className="mb-4 flex items-center gap-2">
        <span className="text-lg">🎉</span>
        <h2 className="text-lg font-semibold text-emerald-900">AI 已完成增长流程</h2>
      </div>

      <div className="space-y-4 rounded-xl bg-white p-4">
        <div>
          <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
            推荐选题
          </p>
          <p className="mt-1 text-sm font-semibold text-slate-900">{topicTitle}</p>
        </div>

        <div>
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
              内容脚本
            </p>
            <button
              type="button"
              onClick={() => setShowScript((prev) => !prev)}
              className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600 transition hover:bg-slate-100"
            >
              {showScript ? "收起" : "展开"}
            </button>
          </div>
          {showScript && (
            <p className="mt-2 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-sm leading-6 text-slate-700">
              {scriptText}
            </p>
          )}
        </div>

        <div>
          <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
            增长建议
          </p>
          {suggestions.length > 0 ? (
            <ul className="mt-2 space-y-1 text-sm text-slate-700">
              {suggestions.map((item) => (
                <li key={item} className="flex gap-2">
                  <span className="mt-[6px] h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-slate-500">暂无增长建议</p>
          )}
        </div>
      </div>
    </section>
  );
}
