"use client";

type RoutingCardData = {
  intent: string;
  route: string;
  reason: string;
  decisionPath: string;
};

export default function RoutingCard({ data }: { data: RoutingCardData | null }) {
  if (!data) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
        <p className="text-xs uppercase tracking-wide text-slate-500">Routing</p>
        <div className="mt-3 space-y-2">
          <div className="h-3 w-1/3 animate-pulse rounded bg-slate-200" />
          <div className="h-2 w-full animate-pulse rounded bg-slate-200" />
          <div className="h-2 w-5/6 animate-pulse rounded bg-slate-200" />
        </div>
      </div>
    );
  }

  const decisionPathLabel = data.decisionPath.toLowerCase() === "llm" ? "llm" : "rule";

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
      <div className="flex items-center justify-between">
        <p className="text-xs uppercase tracking-wide text-slate-500">Routing</p>
        <span className="rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700">
          intent: {data.intent}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-2 text-sm text-slate-700 md:grid-cols-2">
        <p>
          <span className="text-slate-500">route：</span>
          {data.route}
        </p>
        <p>
          <span className="text-slate-500">decision path：</span>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs">{decisionPathLabel}</span>
        </p>
      </div>

      <p className="mt-4 text-xs text-slate-500">
        <span className="font-medium">reason：</span>
        {data.reason}
      </p>
    </div>
  );
}

