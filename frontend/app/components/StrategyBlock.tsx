"use client";

type StrategyBlockProps = {
  label: string;
};

/** 决策层：单行策略摘要，不可展开长文 */
export default function StrategyBlock({ label }: StrategyBlockProps) {
  return (
    <div className="mt-3 rounded-xl bg-gradient-to-br from-indigo-50/95 to-sky-50/50 px-4 py-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.7),0_1px_2px_rgba(79,70,229,0.06)]">
      <p className="text-[10px] font-medium uppercase tracking-wider text-indigo-600/90">决策摘要</p>
      <p className="mt-1 text-sm font-semibold leading-snug text-slate-900">{label || "—"}</p>
    </div>
  );
}
