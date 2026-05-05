"use client";

import Image from "next/image";

type WorkflowStickyHeaderProps = {
  title?: string;
  subtitle?: string;
};

export default function WorkflowStickyHeader({
  title = "CheeseFlow AI",
  subtitle = "Think freely. Create fluently. Grow continuously. 自由思考，流畅创作，持续增长。",
}: WorkflowStickyHeaderProps) {
  return (
    <div className="sticky top-0 z-30 -mx-6 mb-6 border-b border-slate-200/80 bg-slate-50/95 px-6 py-3 backdrop-blur">
      <div className="flex items-center gap-4">
        <div className="shrink-0 rounded-2xl shadow-lg shadow-indigo-500/20 ring-1 ring-white/40" aria-hidden>
          <Image
            src="/cheeseflow-logo.png"
            alt=""
            width={48}
            height={48}
            className="h-12 w-12 rounded-2xl object-cover"
            priority
          />
        </div>
        <div className="min-w-0">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900">{title}</h1>
          <p className="mt-1 text-sm text-slate-500">{subtitle}</p>
        </div>
      </div>
    </div>
  );
}
