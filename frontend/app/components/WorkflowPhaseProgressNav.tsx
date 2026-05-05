"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

type Phase = "topic" | "content" | "publish";

function phaseFromPath(pathname: string): Phase {
  if (pathname === "/workflow/topic" || pathname.startsWith("/workflow/topic/")) return "topic";
  if (pathname === "/workflow/publish" || pathname.startsWith("/workflow/publish/")) return "publish";
  return "content";
}

const TOPIC_HREF = "/workflow/topic";
const CONTENT_HREF = "/workflow";
const PUBLISH_HREF = "/workflow/publish";

/** 选题 → 内容 → 发布：基于路由高亮，三步均可点击跳转 */
export default function WorkflowPhaseProgressNav() {
  const pathname = usePathname();
  const phase = phaseFromPath(pathname ?? "");

  const topicDone = phase !== "topic";
  const contentDone = phase === "publish";
  const onTopic = phase === "topic";
  const onContent = phase === "content";
  const onPublish = phase === "publish";

  const dotBase =
    "flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold transition-colors";

  return (
    <nav className="py-1" aria-label="创作流程">
      <div className="mx-auto grid max-w-lg grid-cols-[1fr_minmax(2rem,4rem)_1fr_minmax(2rem,4rem)_1fr] items-center gap-x-2 gap-y-2 sm:gap-x-4">
        <Link
          href={TOPIC_HREF}
          className="-m-1 flex flex-col items-center gap-1 rounded-xl p-1 text-center outline-none ring-offset-2 ring-offset-slate-50 transition hover:bg-slate-100/90 focus-visible:ring-2 focus-visible:ring-indigo-400"
          aria-current={onTopic ? "page" : undefined}
        >
          <span
            className={`${dotBase} ${
              topicDone
                ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/25"
                : "bg-white text-indigo-700 ring-2 ring-indigo-500 ring-offset-2 ring-offset-slate-50"
            }`}
          >
            {topicDone ? "✓" : "1"}
          </span>
          <span className={`text-xs font-semibold ${onTopic ? "text-indigo-900" : "text-slate-600"}`}>选题</span>
          <span className="hidden text-[10px] leading-tight text-slate-400 sm:block">选择方向</span>
        </Link>

        <div
          className={`h-1 w-full rounded-full ${topicDone ? "bg-indigo-400" : "bg-slate-200"}`}
          aria-hidden
        />

        <Link
          href={CONTENT_HREF}
          className="-m-1 flex flex-col items-center gap-1 rounded-xl p-1 text-center outline-none ring-offset-2 ring-offset-slate-50 transition hover:bg-slate-100/90 focus-visible:ring-2 focus-visible:ring-indigo-400"
          aria-current={onContent ? "page" : undefined}
        >
          <span
            className={`${dotBase} ${
              onContent
                ? "bg-white text-indigo-700 ring-2 ring-indigo-500 ring-offset-2 ring-offset-slate-50"
                : contentDone
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/25"
                  : "bg-slate-200 text-slate-500"
            }`}
          >
            {contentDone ? "✓" : "2"}
          </span>
          <span className={`text-xs font-semibold ${onContent ? "text-indigo-900" : contentDone ? "text-slate-600" : "text-slate-500"}`}>
            内容
          </span>
          <span className="hidden text-[10px] leading-tight text-slate-400 sm:block">策略与生成</span>
        </Link>

        <div
          className={`h-1 w-full rounded-full ${contentDone || onPublish ? "bg-indigo-400" : "bg-slate-200"}`}
          aria-hidden
        />

        <Link
          href={PUBLISH_HREF}
          className="-m-1 flex flex-col items-center gap-1 rounded-xl p-1 text-center outline-none ring-offset-2 ring-offset-slate-50 transition hover:bg-slate-100/90 focus-visible:ring-2 focus-visible:ring-indigo-400"
          aria-current={onPublish ? "page" : undefined}
        >
          <span
            className={`${dotBase} ${
              onPublish
                ? "bg-white text-indigo-700 ring-2 ring-indigo-500 ring-offset-2 ring-offset-slate-50"
                : "bg-slate-200 text-slate-400"
            }`}
          >
            {onPublish ? "3" : "3"}
          </span>
          <span className={`text-xs font-semibold ${onPublish ? "text-indigo-900" : "text-slate-500"}`}>发布</span>
          <span className="hidden text-[10px] leading-tight text-slate-400 sm:block">分发与追踪</span>
        </Link>
      </div>
    </nav>
  );
}
