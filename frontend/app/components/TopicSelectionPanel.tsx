"use client";
// NEW: 选题两阶段 — 用户点选后 POST selected_topic + intent（禁止拼接 prompt）

import type { Topic } from "./types";

export type TopicSelectionPanelProps = {
  topics: Topic[];
  onSelect: (topic: string) => void;
  disabled?: boolean;
};

export default function TopicSelectionPanel({ topics, onSelect, disabled }: TopicSelectionPanelProps) {
  if (!topics.length) {
    return (
      <div className="text-sm text-slate-500">
        <p>暂无选题，请重新生成或调整提示。</p>
      </div>
    );
  }

  return (
    <ul className="space-y-3">
      {topics.map((t, index) => (
        <li key={`${t.title}-${index}`}>
          <button
            type="button"
            disabled={disabled}
            onClick={() => onSelect(t.title)}
            className="w-full rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-3 text-left transition hover:border-indigo-300 hover:bg-indigo-50/60 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <span className="text-sm font-semibold text-slate-900">{t.title}</span>
            {t.reason ? (
              <p className="mt-1 text-xs leading-relaxed text-slate-600">{t.reason}</p>
            ) : null}
            {t.hook ? (
              <p className="mt-1 text-xs font-medium text-indigo-700">钩子：{t.hook}</p>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  );
}
