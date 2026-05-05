import { ProfileAnalysis } from "./types";

type GrowthOverviewProps = {
  profileAnalysis: ProfileAnalysis | null;
  topicCount: number;
  strategyCount: number;
};

export function GrowthOverview({
  profileAnalysis,
  topicCount,
  strategyCount,
}: GrowthOverviewProps) {
  const direction =
    profileAnalysis?.growth_goal ?? "先完成画像输入，系统将给出今日增长方向。";
  const status =
    topicCount > 0
      ? `当前已生成 ${topicCount} 条选题策略，配套 ${strategyCount} 条增长动作。`
      : "当前账号状态：等待首轮策略生成。";

  return (
    <section className="rounded-2xl border border-slate-200 bg-white px-6 py-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        今日增长建议
      </p>
      <h1 className="mt-2 text-[22px] font-semibold leading-8 text-slate-900">
        {direction}
      </h1>
      <p className="mt-2 text-sm text-slate-600">{status}</p>
    </section>
  );
}
