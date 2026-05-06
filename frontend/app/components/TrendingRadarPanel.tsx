"use client";

import { PENDING_SELECTED_TOPIC_KEY } from "../lib/pendingWorkflowTopic";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";

type RadarTopicRow = {
  title: string;
  score: number;
  tags: string[];
  angle: string;
};

/** 与 workflow-workspace-page 一致：直连后端，避免 Next rewrite 代理长 LLM 导致 ECONNRESET */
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
const RADAR_URL = `${API_BASE}/api/v1/trending/radar`;

function formatFetchError(e: unknown): string {
  if (e instanceof TypeError && /fetch|network|failed/i.test(String(e.message))) {
    return (
      `无法连接后端 ${API_BASE}。请确认：① 后端已启动且安全组/防火墙放行 8000；② NEXT_PUBLIC_API_URL 须为「用户浏览器能访问的地址」（公网部署用 http://公网IP:8000 或域名，勿用 127.0.0.1——在访客电脑上 127.0.0.1 指向访客本机）。`
    );
  }
  return e instanceof Error ? e.message : "请求失败";
}

export default function TrendingRadarPanel() {
  const router = useRouter();
  const [topics, setTopics] = useState<RadarTopicRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");

  const refresh = useCallback(async () => {
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await fetch(RADAR_URL, { method: "GET", cache: "no-store", credentials: "omit" });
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
      const body = data as {
        topics?: unknown;
        status?: unknown;
        detail?: unknown;
        source?: unknown;
        radar_trace_id?: unknown;
        error_trace_id?: unknown;
        latency_ms?: unknown;
        cache_hit?: unknown;
        enrichment_pending?: unknown;
      };
      const rawTopics = body.topics;
      if (!Array.isArray(rawTopics)) {
        throw new Error("响应缺少 topics 数组");
      }
      const next: RadarTopicRow[] = [];
      for (const item of rawTopics) {
        if (!item || typeof item !== "object") continue;
        const o = item as Record<string, unknown>;
        const title = typeof o.title === "string" ? o.title.trim() : "";
        if (!title) continue;
        const rawScore = o.score;
        const scoreNum =
          typeof rawScore === "number" && Number.isFinite(rawScore)
            ? Math.round(rawScore)
            : typeof rawScore === "string" && rawScore.trim() !== ""
              ? Math.round(Number.parseFloat(rawScore))
              : 50;
        const score = Number.isFinite(scoreNum) ? scoreNum : 50;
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
      setTopics([...next]);

      const st = typeof body.status === "string" ? body.status : "";
      const det = body.detail != null ? String(body.detail) : "";
      const src = typeof body.source === "string" ? body.source : "";
      const rtid = body.radar_trace_id != null ? String(body.radar_trace_id) : "";
      const etid = body.error_trace_id != null ? String(body.error_trace_id) : "";
      const latencyMs = typeof body.latency_ms === "number" && Number.isFinite(body.latency_ms) ? Math.round(body.latency_ms) : null;
      const cacheHit = body.cache_hit === true;
      const enrichPending = body.enrichment_pending === true;

      const traceLine = [rtid && `radar_trace_id=${rtid}`, etid && `error_trace_id=${etid}`, src && `source=${src}`]
        .filter(Boolean)
        .join(" · ");
      const latencyBit = latencyMs != null ? `${latencyMs}ms` : "";

      const cacheLooksLikeModel = cacheHit && src === "llm" && st !== "error";

      if (cacheLooksLikeModel) {
        setInfo(
          [
            `已加载缓存选题（${latencyBit || "低延迟"}）。`,
            traceLine ? traceLine : null,
            det ? det : null,
          ]
            .filter(Boolean)
            .join(" "),
        );
      } else if (cacheHit && !cacheLooksLikeModel) {
        setInfo(
          [
            `服务端曾返回缓存标记但内容非模型稳定结果（source=${src || "?"}），已按降级展示。`,
            traceLine ? traceLine : null,
            det ? det : null,
          ]
            .filter(Boolean)
            .join(" "),
        );
      } else if (enrichPending) {
        setInfo(
          [
            `快路径已返回（${latencyBit || "低延迟"}）；后台正在生成模型选题，稍后再次点击「刷新趋势」可命中缓存。`,
            traceLine ? traceLine : null,
            det ? det : null,
          ]
            .filter(Boolean)
            .join(" "),
        );
      } else if (st === "degraded") {
        setInfo(
          traceLine
            ? `降级（可观测）：${traceLine}${det ? `。${det}` : ""}`
            : det || "降级：模型或解析未完全成功，请查看后端日志。",
        );
      } else if (st === "error") {
        setInfo(traceLine ? `错误（仍返回选题列表）：${traceLine}${det ? `。${det}` : ""}` : det || "error");
      } else if (latencyMs != null || traceLine || det) {
        setInfo([latencyBit && `${latencyBit}`, traceLine, det].filter(Boolean).join(" · "));
      }
    } catch (e) {
      setTopics([]);
      setInfo("");
      setError(formatFetchError(e));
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
      <h2 className="text-center text-xl font-semibold tracking-tight text-slate-900">Trending Radar</h2>
      <p className="mx-auto mt-1 max-w-md text-center text-sm text-slate-600">
        热点信号 → 趋势解读 → 可执行选题；首次刷新毫秒级返回，模型 enrichment 在后台写入缓存。
      </p>

      <div className="mt-5 flex justify-center">
        <button
          type="button"
          disabled={loading}
          aria-busy={loading}
          onClick={() => void refresh()}
          className="min-w-[8.5rem] rounded-2xl bg-gradient-to-r from-violet-600 to-indigo-600 px-8 py-3.5 text-sm font-semibold text-white shadow-lg shadow-indigo-500/25 transition hover:from-violet-700 hover:to-indigo-700 active:scale-[0.99] disabled:cursor-wait disabled:opacity-80"
        >
          {loading ? (
            <span className="inline-flex items-center justify-center gap-2">
              <span
                className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white"
                aria-hidden
              />
              刷新中…
            </span>
          ) : (
            "刷新趋势"
          )}
        </button>
      </div>

      {loading ? (
        <p className="mx-auto mt-4 max-w-lg rounded-lg border border-indigo-200 bg-indigo-50/90 px-3 py-2 text-center text-sm text-indigo-900">
          正在请求雷达快路径（通常 <strong className="font-semibold">数百毫秒</strong>）；完整模型选题在服务端后台运行，可稍后再次刷新加载缓存。
        </p>
      ) : null}

      {error ? (
        <p className="mx-auto mt-4 max-w-lg text-center text-sm text-rose-600 whitespace-pre-line">{error}</p>
      ) : null}

      {info ? (
        <p className="mx-auto mt-4 max-w-lg text-center text-sm text-amber-800 whitespace-pre-line">{info}</p>
      ) : null}

      <div className="mt-6">
        <p className="text-center text-xs font-medium uppercase tracking-wider text-slate-400">Topic Cloud</p>
        {topics.length === 0 && !loading && !error ? (
          <p className="mt-3 text-center text-sm text-slate-500">点击「刷新趋势」加载雷达选题。</p>
        ) : null}
        {topics.length > 0 ? (
          <div className="mt-4 flex flex-wrap items-center justify-center gap-x-8 gap-y-10 [align-content:flex-start] px-1 sm:px-2">
            {topics.map((t, idx) => (
              <button
                key={`${idx}-${t.title}`}
                type="button"
                onClick={() => onCardClick(t.title)}
                className="relative z-0 m-2 max-w-[17rem] cursor-pointer rounded-xl border border-slate-200/90 bg-white p-3 text-left shadow-sm transition-[transform,box-shadow,border-color] duration-200 ease-out hover:z-10 hover:scale-110 hover:border-violet-400 hover:shadow-lg focus-visible:outline focus-visible:ring-2 focus-visible:ring-violet-500 active:scale-105 sm:m-3 sm:max-w-[18rem] sm:rounded-2xl sm:p-3.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-sm font-semibold leading-snug text-slate-900">{t.title}</span>
                  <span className="shrink-0 rounded-full bg-violet-100 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-violet-800 sm:text-xs">
                    {t.score}
                  </span>
                </div>
                {t.tags.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {t.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-600 sm:text-[11px]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                ) : null}
                {t.angle ? (
                  <p className="mt-2 line-clamp-3 text-[11px] leading-relaxed text-slate-600 sm:line-clamp-4 sm:text-xs">
                    {t.angle}
                  </p>
                ) : null}
                <p className="mt-2.5 text-[10px] text-violet-600 sm:text-[11px]">进入工作台 →</p>
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}
