import { AnalysisResult, GrowthStrategy } from "./types";

type GrowthFeedbackSectionProps = {
  growthStrategies: GrowthStrategy[];
  feedback: AnalysisResult | null;
};

export function GrowthFeedbackSection({
  growthStrategies,
  feedback,
}: GrowthFeedbackSectionProps) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white px-6 py-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        增长复盘反馈
      </p>

      <div className="mt-4 grid gap-6 lg:grid-cols-2">
        <div>
          <h3 className="text-[17px] font-semibold text-slate-900">问题诊断</h3>
          {!feedback ? (
            <p className="mt-2 text-sm text-slate-500">
              内容策略生成后将自动出现诊断结果。
            </p>
          ) : (
            <ul className="mt-2 space-y-2">
              {feedback.analysis.map((item) => (
                <li key={item} className="text-sm text-slate-700">
                  <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full bg-orange-500" />
                  {item}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div>
          <h3 className="text-[17px] font-semibold text-slate-900">增长建议</h3>
          {!feedback ? (
            <p className="mt-2 text-sm text-slate-500">等待生成增长建议。</p>
          ) : (
            <ul className="mt-2 space-y-2">
              {feedback.suggestions.map((item) => (
                <li key={item} className="text-sm text-slate-700">
                  <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  {item}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <div className="mt-5 border-t border-slate-200 pt-4">
        <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
          增长策略建议
        </p>
        {growthStrategies.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">等待策略输出。</p>
        ) : (
          <div className="mt-2 space-y-2">
            {growthStrategies.map((strategy, idx) => (
              <div key={`${strategy.name}-${idx}`} className="text-sm text-slate-700">
                <span className="font-medium text-slate-900">{strategy.name}</span>
                <span className="mx-2 text-slate-400">·</span>
                <span>{strategy.action}</span>
                <span className="mx-2 text-slate-400">·</span>
                <span className="text-blue-700">{strategy.metric}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
