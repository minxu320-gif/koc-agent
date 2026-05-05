import { AnimatePresence, motion } from "framer-motion";

import { AnalysisResult, GrowthStrategy } from "./types";

type FeedbackSidePanelProps = {
  feedback: AnalysisResult | null;
  strategies: GrowthStrategy[];
  loading: boolean;
};

export function FeedbackSidePanel({
  feedback,
  strategies,
  loading,
}: FeedbackSidePanelProps) {
  return (
    <aside className="h-full rounded-2xl border border-slate-200 bg-white p-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        增长反馈侧栏
      </p>

      <div className="mt-3 max-h-[70vh] space-y-4 overflow-y-auto pr-1">
        {loading && <p className="text-sm text-slate-600">反馈面板更新中...</p>}

        <div>
          <h3 className="text-sm font-semibold text-slate-900">为什么会爆 / 不爆</h3>
          <AnimatePresence>
            {feedback ? (
              <motion.ul
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="mt-2 space-y-2"
              >
                {feedback.analysis.map((line, idx) => (
                  <motion.li
                    key={`${line}-${idx}`}
                    initial={{ opacity: 0, x: 8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: idx * 0.1 }}
                    className="text-sm text-slate-700"
                  >
                    <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full bg-orange-500" />
                    {line}
                  </motion.li>
                ))}
              </motion.ul>
            ) : (
              <p className="mt-2 text-sm text-slate-500">等待诊断结果。</p>
            )}
          </AnimatePresence>
        </div>

        <div>
          <h3 className="text-sm font-semibold text-slate-900">优化建议</h3>
          <AnimatePresence>
            {feedback ? (
              <motion.ul
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="mt-2 space-y-2"
              >
                {feedback.suggestions.map((line, idx) => (
                  <motion.li
                    key={`${line}-${idx}`}
                    initial={{ opacity: 0, x: 8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: idx * 0.1 }}
                    className="text-sm text-slate-700"
                  >
                    <span className="mr-2 inline-block h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    {line}
                  </motion.li>
                ))}
              </motion.ul>
            ) : (
              <p className="mt-2 text-sm text-slate-500">等待策略建议。</p>
            )}
          </AnimatePresence>
        </div>

        <div>
          <h3 className="text-sm font-semibold text-slate-900">实时策略补充</h3>
          {strategies.length === 0 ? (
            <p className="mt-2 text-sm text-slate-500">暂无策略。</p>
          ) : (
            <div className="mt-2 space-y-2">
              {strategies.map((item, idx) => (
                <motion.div
                  key={`${item.name}-${idx}`}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: idx * 0.08 }}
                  className="rounded-lg bg-slate-50 p-2 text-xs text-slate-700"
                  title={`AI为什么这么建议：${item.action}`}
                >
                  <p className="font-medium text-slate-900">{item.name}</p>
                  <p className="mt-1">{item.action}</p>
                  <p className="mt-1 text-blue-700">{item.metric}</p>
                </motion.div>
              ))}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
