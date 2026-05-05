import { AnimatePresence, LayoutGroup, motion } from "framer-motion";

import { Topic } from "./types";

type StrategyStreamProps = {
  topics: Topic[];
  visibleCount: number;
  expandedTopic: string | null;
  selectedTopic: string;
  onToggleExpand: (title: string) => void;
  onSelectTopic: (title: string) => void;
};

function heatScore(topic: Topic): number {
  const base = Math.min(95, 55 + Math.floor(topic.reason.length / 3));
  return Math.max(48, base);
}

export function StrategyStream({
  topics,
  visibleCount,
  expandedTopic,
  selectedTopic,
  onToggleExpand,
  onSelectTopic,
}: StrategyStreamProps) {
  const shown = topics.slice(0, visibleCount);

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        Strategy Stream
      </p>

      <LayoutGroup>
        <div className="mt-3 divide-y divide-slate-200">
          <AnimatePresence>
            {shown.map((topic, index) => {
              const score = heatScore(topic);
              const expanded = expandedTopic === topic.title;
              const active = selectedTopic === topic.title;
              const risk =
                topic.risk_tip ??
                (score > 80
                  ? "同类内容竞争较高，需强化差异化观点。"
                  : "标题表达偏保守，建议加强冲突感。");
              const audience =
                topic.audience_fit ?? "适配目标：追求可执行方法和结果反馈的人群";
              const publish =
                topic.publish_time ?? "推荐发布时间：20:00 - 22:00";

              return (
                <motion.div
                  key={topic.title}
                  layout
                  initial={{ opacity: 0, x: -20, filter: "blur(8px)" }}
                  animate={{ opacity: 1, x: 0, filter: "blur(0px)" }}
                  exit={{ opacity: 0, x: 10, filter: "blur(6px)" }}
                  transition={{
                    delay: index * 0.1,
                    duration: 0.45,
                    ease: "easeOut",
                  }}
                  className={`group py-3 ${
                    active ? "bg-violet-50/50" : "bg-transparent"
                  }`}
                  title={`AI为什么这么推荐：${topic.reason}`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      onToggleExpand(topic.title);
                      onSelectTopic(topic.title);
                    }}
                    className="w-full text-left"
                  >
                    <div className="flex items-start gap-3 px-1">
                      <span className="mt-1 h-5 w-1.5 rounded-full bg-gradient-to-b from-blue-500 to-violet-500" />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-3">
                          <h2 className="text-[17px] font-semibold text-slate-900">
                            {topic.title}
                          </h2>
                          <span className="text-xs text-slate-500">
                            {expanded ? "收起" : "展开"}
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-slate-500">{topic.reason}</p>
                        <p className="mt-2 text-sm font-medium text-blue-700">
                          {topic.hook}
                        </p>

                        <div className="mt-3 flex items-center gap-2">
                          <span className="text-xs text-orange-600">爆款概率</span>
                          <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-200">
                            <motion.div
                              initial={{ width: 0 }}
                              animate={{ width: `${score}%` }}
                              transition={{ duration: 0.55, ease: "easeOut" }}
                              className="h-full rounded-full bg-gradient-to-r from-blue-500 to-violet-500"
                            />
                          </div>
                          <span className="text-xs font-medium text-slate-600">
                            {score}%
                          </span>
                        </div>
                      </div>
                    </div>
                  </button>

                  <AnimatePresence initial={false}>
                    {expanded && (
                      <motion.div
                        layout
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={{ duration: 0.28, ease: "easeOut" }}
                        className="overflow-hidden pl-8 pr-2"
                      >
                        <div className="mt-3 space-y-1 text-xs text-slate-600">
                          <p>适合人群：{audience}</p>
                          <p>风险点：{risk}</p>
                          <p>{publish}</p>
                          <p>分发建议：{topic.distribution_tip ?? "评论区设置投票问题。"}</p>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </motion.div>
              );
            })}
          </AnimatePresence>
        </div>
      </LayoutGroup>
    </section>
  );
}
