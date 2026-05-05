import { ProfileAnalysis } from "./types";

type GrowthStatusBarProps = {
  profileAnalysis: ProfileAnalysis | null;
  hasTopics: boolean;
  riskHint: string;
};

export function GrowthStatusBar({
  profileAnalysis,
  hasTopics,
  riskHint,
}: GrowthStatusBarProps) {
  const direction =
    profileAnalysis?.growth_goal ?? "请输入画像后启动增长推演路径。";
  const status = hasTopics
    ? "策略引擎已进入推演阶段，建议优先测试前两条选题。"
    : "当前处于策略准备阶段。";

  return (
    <section className="rounded-2xl border border-amber-200 bg-amber-50 px-5 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2 text-slate-800">
        <span>🟡</span>
        <span className="font-medium">增长状态：</span>
        <span>{status}</span>
      </div>
      <div className="mt-1 text-slate-700">
        今日建议方向：{direction}
        <span className="mx-2 text-slate-400">|</span>
        AI风险提示：{riskHint}
      </div>
    </section>
  );
}
