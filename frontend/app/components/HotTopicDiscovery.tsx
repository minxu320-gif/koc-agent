"use client";

import { PENDING_SELECTED_TOPIC_KEY } from "../lib/pendingWorkflowTopic";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";

export type HotTopicCard = {
  title: string;
  score: number;
  tags: string[];
  angle: string;
};

function resolveApiBase(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
  try {
    const parsed = new URL(raw);
    if (parsed.hostname === "localhost") {
      parsed.hostname = "127.0.0.1";
    }
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return raw.replace(/\/$/, "");
  }
}

const API_BASE = resolveApiBase();

export default function HotTopicDiscovery() {
  const router = useRouter();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [topics, setTopics] = useState<HotTopicCard[]>([]);

  const discover = useCallback(async () => {
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/v1/topic/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const text = await res.text();
      let data: unknown;
      try {
        data = text ? JSON.parse(text) : {};
      } catch {
        throw new Error(text || `HTTP ${res.status}`);
      }
      if (!res.ok) {
        const detail =
          typeof data === "object" && data && "detail" in data
            ? String((data as { detail?: unknown }).detail ?? "")
            : text;
        throw new Error(detail || `HTTP ${res.status}`);
      }
      const rawTopics = (data as { topics?: unknown }).topics;
      if (!Array.isArray(rawTopics)) {
        throw new Error("响应缺少 topics 数组");
      }
      const next: HotTopicCard[] = [];
      for (const item of rawTopics) {
        if (!item || typeof item !== "object") continue;
        const o = item as Record<string, unknown>;
        const title = typeof o.title === "string" ? o.title.trim() : "";
        if (!title) continue;
        const score = typeof o.score === "number" && Number.isFinite(o.score) ? Math.round(o.score) : 50;
        const tags = Array.isArray(o.tags)
          ? o.tags.map((t) => String(t).trim()).filter(Boolean)
          : [];
        const angle = typeof o.angle === "string" ? o.angle.trim() : "";
        next.push({
          title,
          score: Math.max(0, Math.min(100, score)),
          tags,
          angle,
        });
      }
      setTopics(next);
    } catch (e) {
      setTopics([]);
      setError(e instanceof Error ? e.message : "请求失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const onCardClick = useCallback(
    (title: string) => {
      try {
        sessionStorage.setItem(PENDING_SELECTED_TOPIC_KEY, title.trim());
      } catch {
        /* ignore */
      }
      router.push("/workflow");
    },
    [router],
  );

  return (
    <div>
      <p className="text-center text-xs uppercase tracking-wide text-slate-400">AI 热点</p>
      <h2 className="mt-1 text-center text-lg font-semibold text-slate-900">爆款选题灵感</h2>
      <p className="mx-auto mt-1.5 max-w-md text-center text-sm text-slate-600">
        一键拉取当日方向感强的选题卡片，点选即可带到内容工作台。
      </p>

      <div className="mt-5 flex justify-center">
        <button
          type="button"
          disabled={loading}
          onClick={() => void discover()}
          className="rounded-2xl bg-gradient-to-r from-rose-500 to-orange-500 px-8 py-4 text-base font-semibold text-white shadow-lg shadow-rose-500/25 transition hover:from-rose-600 hover:to-orange-600 active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-60"
        >
          {loading ? "正在发现…" : "🔥 发现今日爆款选题"}
        </button>
      </div>

      {error ? (
        <p className="mx-auto mt-4 max-w-lg text-center text-sm text-rose-600 whitespace-pre-line">{error}</p>
      ) : null}

      {topics.length > 0 ? (
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3 [align-content:flex-start]">
          {topics.map((t, idx) => {
            const s = (t.score / 100) * 0.45 + 0.82;
            const titleRem = 0.8 + (t.score / 100) * 0.45;
            const pad = 10 + (t.score / 100) * 10;
            return (
              <button
                key={`${idx}-${t.title}`}
                type="button"
                onClick={() => onCardClick(t.title)}
                className="max-w-[20rem] cursor-pointer rounded-2xl border border-slate-200/90 bg-white text-left shadow-sm transition hover:border-indigo-300 hover:shadow-md focus-visible:outline focus-visible:ring-2 focus-visible:ring-indigo-400"
                style={{
                  padding: `${pad}px`,
                  transform: `scale(${s})`,
                  transformOrigin: "center center",
                }}
              >
                <div className="flex items-start justify-between gap-2">
                  <span
                    className="font-semibold leading-snug text-slate-900"
                    style={{ fontSize: `${titleRem}rem` }}
                  >
                    {t.title}
                  </span>
                  <span className="shrink-0 rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-medium tabular-nums text-indigo-700">
                    {t.score}
                  </span>
                </div>
                {t.tags.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {t.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                ) : null}
                {t.angle ? <p className="mt-2 text-xs leading-relaxed text-slate-600">{t.angle}</p> : null}
                <p className="mt-3 text-[11px] text-indigo-600">点击带入工作台 →</p>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
