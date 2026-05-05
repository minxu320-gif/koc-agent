"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import WorkflowStickyHeader from "../workflow-sticky-header";

type CommentItem = {
  id: string;
  role: string;
  content: string;
  reply?: string;
};

type RealismKind = "hot" | "deep" | "normal";
type DisplayMode = "authentic" | "enhanced";

const REALISM_META: Record<
  RealismKind,
  { label: string; badgeClass: string; badgeClassEnhanced: string }
> = {
  hot: {
    label: "🔥 热门评论",
    badgeClass: "border-amber-200/80 bg-amber-50 text-amber-900",
    badgeClassEnhanced: "border-amber-300 bg-amber-100 text-amber-950 shadow-sm",
  },
  deep: {
    label: "🧠 深度分析",
    badgeClass: "border-violet-200/80 bg-violet-50 text-violet-900",
    badgeClassEnhanced: "border-violet-300 bg-violet-100 text-violet-950 shadow-sm",
  },
  normal: {
    label: "💬 普通",
    badgeClass: "border-slate-200/90 bg-slate-100 text-slate-800",
    badgeClassEnhanced: "border-slate-300 bg-slate-50 text-slate-900 shadow-sm",
  },
};

/** 视角分桶：用于「真实度」标签 + 多样性排序（非时间序） */
function realismKindFromRole(role: string): RealismKind {
  const r = role;
  if (/质疑|反对|极端|传播/.test(r)) return "hot";
  if (/专业|从业者|中立/.test(r) || /深度|分析/.test(r)) return "deep";
  return "normal";
}

function diversitySortByPerspective<T extends { role: string }>(items: T[]): T[] {
  const buckets: [T[], T[], T[]] = [[], [], []];
  for (const it of items) {
    const k = realismKindFromRole(it.role);
    const idx = k === "hot" ? 0 : k === "deep" ? 1 : 2;
    buckets[idx].push(it);
  }
  const [hot, deep, normal] = buckets;
  const out: T[] = [];
  const q0 = [...hot];
  const q1 = [...deep];
  const q2 = [...normal];
  while (q0.length || q1.length || q2.length) {
    if (q0.length) out.push(q0.shift()!);
    if (q1.length) out.push(q1.shift()!);
    if (q2.length) out.push(q2.shift()!);
  }
  return out;
}

function roleBadgeClass(role: string, mode: DisplayMode): string {
  const enhanced = mode === "enhanced";
  const base = enhanced
    ? "ring-1 ring-inset ring-black/5"
    : "border border-transparent";
  if (/普通用户/.test(role))
    return `${base} bg-sky-100 text-sky-900 ${enhanced ? "ring-sky-200/60" : ""}`;
  if (/质疑/.test(role)) return `${base} bg-rose-100 text-rose-900 ${enhanced ? "ring-rose-200/60" : ""}`;
  if (/专业分析/.test(role)) return `${base} bg-blue-100 text-blue-900 ${enhanced ? "ring-blue-200/60" : ""}`;
  if (/吃瓜/.test(role)) return `${base} bg-purple-100 text-purple-900 ${enhanced ? "ring-purple-200/60" : ""}`;
  if (/从业者/.test(role)) return `${base} bg-teal-100 text-teal-900 ${enhanced ? "ring-teal-200/60" : ""}`;
  if (/反对/.test(role)) return `${base} bg-red-100 text-red-900 ${enhanced ? "ring-red-200/60" : ""}`;
  if (/支持/.test(role)) return `${base} bg-emerald-100 text-emerald-900 ${enhanced ? "ring-emerald-200/60" : ""}`;
  if (/中立/.test(role)) return `${base} bg-slate-200 text-slate-900 ${enhanced ? "ring-slate-300/60" : ""}`;
  if (/传播/.test(role)) return `${base} bg-orange-100 text-orange-900 ${enhanced ? "ring-orange-200/60" : ""}`;
  if (/极端/.test(role)) return `${base} bg-fuchsia-100 text-fuchsia-900 ${enhanced ? "ring-fuchsia-200/60" : ""}`;
  return `${base} bg-slate-100 text-slate-800`;
}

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

type SseEnvelope = { step: string; data?: Record<string, unknown> };

/** 将缓冲区按 SSE 事件块（空行分隔）拆分并解析 `data:` JSON */
function parseSseEventBuffer(buffer: string): { events: SseEnvelope[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  const events: SseEnvelope[] = [];
  for (const part of parts) {
    const lines = part.split("\n").filter((l) => l.length > 0);
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith(":")) continue;
      if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) continue;
    const payload = dataLines.join("\n");
    try {
      events.push(JSON.parse(payload) as SseEnvelope);
    } catch {
      /* 忽略非 JSON 块 */
    }
  }
  return { events, rest };
}

async function consumePublishCommentsSse(
  url: string,
  signal: AbortSignal,
  onComment: (item: CommentItem) => void,
  onStreamError: (detail: string) => void
): Promise<void> {
  const res = await fetch(url, {
    method: "GET",
    signal,
    headers: { Accept: "text/event-stream" },
  });
  if (!res.ok) {
    const text = await res.text();
    let detail = text;
    try {
      const j = JSON.parse(text) as { detail?: unknown };
      if (typeof j.detail === "string") detail = j.detail;
    } catch {
      /* use raw */
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  const reader = res.body?.getReader();
  if (!reader) throw new Error("响应无 body，无法读取 SSE");

  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const { events, rest } = parseSseEventBuffer(buf);
    buf = rest;
    for (const msg of events) {
      if (msg.step === "comment" && msg.data && typeof msg.data === "object") {
        const d = msg.data;
        const id =
          typeof d.id === "string" && d.id.trim() ? d.id.trim() : `sse-${Date.now()}-${Math.random()}`;
        const role = typeof d.role === "string" ? d.role.trim() : "";
        const content = typeof d.content === "string" ? d.content.trim() : "";
        if (!role && !content) continue;
        onComment({ id, role: role || "评论", content });
      } else if (msg.step === "error" && msg.data && typeof msg.data === "object") {
        const detail = String((msg.data as { detail?: unknown }).detail ?? "生成失败");
        onStreamError(detail);
        return;
      } else if (msg.step === "done") {
        return;
      }
    }
  }
  if (buf.trim()) {
    const { events } = parseSseEventBuffer(`${buf}\n\n`);
    for (const msg of events) {
      if (msg.step === "comment" && msg.data && typeof msg.data === "object") {
        const d = msg.data;
        const id =
          typeof d.id === "string" && d.id.trim() ? d.id.trim() : `sse-${Date.now()}-${Math.random()}`;
        const role = typeof d.role === "string" ? d.role.trim() : "";
        const content = typeof d.content === "string" ? d.content.trim() : "";
        if (!role && !content) continue;
        onComment({ id, role: role || "评论", content });
      } else if (msg.step === "error" && msg.data && typeof msg.data === "object") {
        onStreamError(String((msg.data as { detail?: unknown }).detail ?? "生成失败"));
        return;
      } else if (msg.step === "done") {
        return;
      }
    }
  }
}

function avatarForRole(role: string): string {
  if (role.includes("质疑")) return "🤔";
  if (role.includes("专业")) return "📊";
  if (role.includes("吃瓜")) return "🍉";
  return "🙂";
}

export default function WorkflowPublishPage() {
  const [publishContent, setPublishContent] = useState("");
  const [commentList, setCommentList] = useState<CommentItem[]>([]);
  const [generatingComments, setGeneratingComments] = useState(false);
  const [replyingId, setReplyingId] = useState<string | null>(null);
  const [errorToast, setErrorToast] = useState<string | null>(null);
  const [displayMode, setDisplayMode] = useState<DisplayMode>("authentic");
  const streamAbortRef = useRef<AbortController | null>(null);

  const sortedComments = useMemo(
    () => diversitySortByPerspective(commentList),
    [commentList]
  );

  useEffect(() => {
    if (!errorToast) return;
    const t = window.setTimeout(() => setErrorToast(null), 4500);
    return () => window.clearTimeout(t);
  }, [errorToast]);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
    };
  }, []);

  const generateComments = useCallback(async () => {
    const trimmed = publishContent.trim();
    if (!trimmed) {
      setErrorToast("请先粘贴发布内容");
      return;
    }

    streamAbortRef.current?.abort();
    const ac = new AbortController();
    streamAbortRef.current = ac;

    setGeneratingComments(true);
    setCommentList([]);
    const qs = new URLSearchParams({ content: publishContent });
    const url = `${API_BASE}/api/v1/workflow/publish/comments/stream?${qs.toString()}`;

    try {
      await consumePublishCommentsSse(
        url,
        ac.signal,
        (item) => {
          setCommentList((prev) => [...prev, item]);
        },
        (detail) => {
          setErrorToast(detail);
        }
      );
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      if (e instanceof Error && e.name === "AbortError") return;
      setErrorToast(e instanceof Error ? e.message : "生成模拟评论失败");
    } finally {
      setGeneratingComments(false);
    }
  }, [publishContent]);

  const requestAiReply = useCallback(
    async (item: CommentItem) => {
      const post = publishContent.trim();
      if (!post) {
        setErrorToast("请先填写发布内容（postContent）");
        return;
      }

      setReplyingId(item.id);
      try {
        const res = await fetch(`${API_BASE}/api/v1/workflow/publish/comments/reply`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            comment: item.content,
            postContent: publishContent,
          }),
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
          throw new Error(detail || `请求失败（HTTP ${res.status}）`);
        }
        const replyRaw = (data as { reply?: unknown }).reply;
        if (typeof replyRaw !== "string" || !replyRaw.trim()) {
          throw new Error("响应缺少有效 reply");
        }
        const reply = replyRaw.trim();
        setCommentList((prev) =>
          prev.map((c) => (c.id === item.id ? { ...c, reply } : c))
        );
      } catch (e) {
        setErrorToast(e instanceof Error ? e.message : "生成回复失败");
      } finally {
        setReplyingId(null);
      }
    },
    [publishContent]
  );

  const enhanced = displayMode === "enhanced";

  return (
    <main className="mx-auto min-h-screen w-full max-w-7xl bg-slate-50 px-6 py-8 [background-image:radial-gradient(circle_at_center,rgb(148_163_184/0.28)_1px,transparent_1px)] [background-size:1.25rem_1.25rem]">
      {errorToast ? (
        <div
          className="fixed bottom-6 left-1/2 z-50 max-w-md -translate-x-1/2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 shadow-lg"
          role="alert"
        >
          {errorToast}
        </div>
      ) : null}

      <WorkflowStickyHeader />

      <div className="mx-auto max-w-2xl space-y-8">
        <section className="rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">AI 评论模拟区</h2>
              <p className="mt-1 text-sm text-slate-500">
                粘贴发布内容，通过 SSE 流式拉取模拟评论（GET /api/v1/workflow/publish/comments/stream），逐条展示生成过程。
              </p>
            </div>
            <div
              className="inline-flex shrink-0 rounded-xl border border-slate-200 bg-slate-50/80 p-1 text-xs font-medium shadow-inner"
              role="group"
              aria-label="显示模式"
            >
              <button
                type="button"
                onClick={() => setDisplayMode("authentic")}
                className={`rounded-lg px-3 py-1.5 transition ${
                  displayMode === "authentic"
                    ? "bg-white text-slate-900 shadow-sm"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                真实模式
              </button>
              <button
                type="button"
                onClick={() => setDisplayMode("enhanced")}
                className={`rounded-lg px-3 py-1.5 transition ${
                  displayMode === "enhanced"
                    ? "bg-indigo-600 text-white shadow-sm"
                    : "text-slate-500 hover:text-slate-800"
                }`}
              >
                AI 增强模式
              </button>
            </div>
          </div>

          <label className="mt-6 block">
            <span className="sr-only">发布内容</span>
            <textarea
              value={publishContent}
              onChange={(e) => setPublishContent(e.target.value)}
              placeholder="粘贴你的发布内容..."
              rows={5}
              className="w-full resize-y rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-300 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </label>

          <div className="mt-4">
            <button
              type="button"
              onClick={() => void generateComments()}
              disabled={generatingComments}
              className="inline-flex rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white transition hover:bg-indigo-500 disabled:pointer-events-none disabled:opacity-60"
            >
              {generatingComments ? "生成中…" : "生成模拟评论"}
            </button>
          </div>

          {commentList.length > 0 && (
            <div className="mt-8 space-y-4">
              <div className="flex flex-wrap items-end justify-between gap-2">
                <h3 className="text-sm font-medium text-slate-700">模拟评论</h3>
                <p className="text-xs text-slate-400">
                  已按视角多样性排序（热门 / 深度 / 普通轮询，非发布时间）
                </p>
              </div>
              <ul className="space-y-4">
                {sortedComments.map((item) => {
                  const kind = realismKindFromRole(item.role);
                  const realism = REALISM_META[kind];
                  const realismBadge =
                    displayMode === "enhanced" ? realism.badgeClassEnhanced : realism.badgeClass;
                  return (
                    <li key={item.id}>
                      <article
                        className={`rounded-xl border bg-slate-50/60 p-4 transition-all duration-200 ease-out ${
                          enhanced
                            ? "border-slate-200/90 shadow-sm hover:-translate-y-0.5 hover:border-indigo-200/80 hover:shadow-md hover:ring-1 hover:ring-indigo-100/80"
                            : "border-slate-100 hover:-translate-y-0.5 hover:border-slate-200 hover:bg-white hover:shadow-md"
                        }`}
                      >
                        <div className="flex gap-3">
                          <div
                            className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-lg shadow-sm ring-1 ${
                              enhanced
                                ? "bg-gradient-to-br from-white to-indigo-50 ring-indigo-100"
                                : "bg-white ring-slate-100"
                            }`}
                            aria-hidden
                          >
                            {avatarForRole(item.role)}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2 gap-y-1.5">
                              <span
                                className={`inline-flex max-w-full items-center rounded-full px-2.5 py-0.5 text-xs font-semibold transition-colors ${roleBadgeClass(item.role, displayMode)}`}
                              >
                                {item.role}
                              </span>
                              <span
                                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${realismBadge}`}
                              >
                                {realism.label}
                              </span>
                            </div>
                            <p className="mt-2 text-sm leading-relaxed text-slate-800">
                              {item.content}
                            </p>
                            <div className="mt-3">
                              <button
                                type="button"
                                onClick={() => void requestAiReply(item)}
                                disabled={replyingId === item.id}
                                className="inline-flex rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:pointer-events-none disabled:opacity-60"
                              >
                                {replyingId === item.id ? "生成中…" : "AI 回复"}
                              </button>
                            </div>
                            {(replyingId === item.id || item.reply) && (
                              <div className="mt-3 ml-1 border-l-2 border-slate-200 pl-4 sm:ml-2 sm:pl-5">
                                <div className="rounded-2xl rounded-tl-sm bg-slate-100 px-3.5 py-2.5 text-sm text-slate-700 shadow-inner ring-1 ring-slate-200/60">
                                  {replyingId === item.id ? (
                                    <p className="text-xs text-slate-500">
                                      {item.reply ? "正在重新生成回复…" : "正在生成回复…"}
                                    </p>
                                  ) : null}
                                  {item.reply && replyingId !== item.id ? (
                                    <p className="leading-relaxed">
                                      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                                        AI 回复
                                      </span>
                                      <span className="mt-1 block text-slate-800">{item.reply}</span>
                                    </p>
                                  ) : null}
                                  {item.reply && replyingId === item.id ? (
                                    <p className="mt-2 text-sm leading-relaxed text-slate-600">
                                      <span className="text-xs font-medium text-slate-500">上一版 · </span>
                                      {item.reply}
                                    </p>
                                  ) : null}
                                </div>
                              </div>
                            )}
                          </div>
                        </div>
                      </article>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
