import { ProfileAnalysis, Topic } from "./types";

type TopicDecisionFlowProps = {
  profile: string;
  loadingTopic: boolean;
  topics: Topic[];
  profileAnalysis: ProfileAnalysis | null;
  onProfileChange: (value: string) => void;
  onGenerateTopics: () => void;
  onSelectTopic: (title: string) => void;
  selectedTopic: string;
};

function heatFromReason(reason: string): number {
  const size = reason.length;
  if (size > 90) return 92;
  if (size > 60) return 78;
  if (size > 35) return 64;
  return 52;
}

export function TopicDecisionFlow({
  profile,
  loadingTopic,
  topics,
  profileAnalysis,
  onProfileChange,
  onGenerateTopics,
  onSelectTopic,
  selectedTopic,
}: TopicDecisionFlowProps) {
  return (
    <section className="grid gap-6 rounded-2xl border border-slate-200 bg-white p-6 lg:grid-cols-[360px_minmax(0,1fr)]">
      <aside className="space-y-4">
        <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
          用户画像输入
        </p>
        <textarea
          value={profile}
          onChange={(e) => onProfileChange(e.target.value)}
          placeholder="例如：25-35岁职场女性，关注副业与效率，偏好真实案例与可执行建议"
          className="min-h-44 w-full resize-none rounded-xl border border-slate-300 bg-slate-50 px-4 py-3 text-sm text-slate-800 outline-none transition focus:border-slate-500"
        />
        <button
          type="button"
          onClick={onGenerateTopics}
          disabled={loadingTopic || profile.trim().length === 0}
          className="w-full rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-400"
        >
          {loadingTopic ? "策略推演中..." : "生成选题决策流"}
        </button>

        <div className="rounded-xl bg-slate-50 px-4 py-3 text-xs text-slate-500">
          <p className="font-medium text-slate-700">画像摘要</p>
          <p className="mt-1">
            {profileAnalysis?.core_audience ?? "系统将在生成后识别核心受众。"}
          </p>
        </div>
      </aside>

      <div>
        <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
          选题决策流
        </p>
        <div className="mt-3 divide-y divide-slate-200 rounded-xl border border-slate-200 bg-slate-50/60">
          {topics.length === 0 ? (
            <div className="px-5 py-6 text-sm text-slate-500">
              这里会按“标题 → 为什么会火 → 开头 Hook → 热度评分”展示策略行。
            </div>
          ) : (
            topics.map((topic, idx) => {
              const heat = heatFromReason(topic.reason);
              const active = selectedTopic === topic.title;
              return (
                <button
                  key={`${topic.title}-${idx}`}
                  type="button"
                  onClick={() => onSelectTopic(topic.title)}
                  title={`AI为什么这么建议：${topic.reason}`}
                  className={`group w-full px-5 py-4 text-left transition ${
                    active ? "bg-white" : "hover:bg-white"
                  }`}
                >
                  <div className="flex items-start gap-3">
                    <span className="mt-1 h-5 w-1.5 rounded-full bg-gradient-to-b from-violet-500 to-blue-500" />
                    <div className="min-w-0 flex-1">
                      <h2 className="text-[17px] font-semibold text-slate-900">
                        {topic.title}
                      </h2>
                      <p className="mt-1 text-xs text-slate-500">{topic.reason}</p>
                      <p className="mt-2 text-sm text-slate-700">{topic.hook}</p>
                      <div className="mt-3 flex items-center gap-3">
                        <span className="text-xs font-medium text-orange-600">
                          热度评分
                        </span>
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-200">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-blue-500 to-violet-500"
                            style={{ width: `${heat}%` }}
                          />
                        </div>
                        <span className="text-xs font-medium text-slate-600">
                          {heat}
                        </span>
                      </div>
                    </div>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </section>
  );
}
