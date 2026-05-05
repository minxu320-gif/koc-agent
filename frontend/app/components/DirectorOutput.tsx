import { motion } from "framer-motion";

import { ContentResult } from "./types";

type DirectorOutputProps = {
  selectedTopic: string;
  content: ContentResult | null;
  loading: boolean;
};

export function DirectorOutput({
  selectedTopic,
  content,
  loading,
}: DirectorOutputProps) {
  const scenes = content?.script
    ? content.script.split("\n").filter((line) => line.trim().length > 0)
    : [];

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        内容导演分镜
      </p>
      <p className="mt-1 text-sm text-slate-600">
        {selectedTopic || "选择策略行后自动进入内容推演。"}
      </p>

      {loading ? (
        <p className="mt-4 text-sm text-slate-600">正在生成分镜结构...</p>
      ) : !content ? (
        <p className="mt-4 text-sm text-slate-500">等待内容策略输出。</p>
      ) : (
        <motion.div
          layoutId="director-output"
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35, ease: "easeOut" }}
          className="mt-4 space-y-3"
        >
          <div className="border-l-2 border-violet-400 pl-3">
            <p className="text-xs text-slate-500">标题</p>
            <h3 className="text-[17px] font-semibold text-slate-900">
              {content.title}
            </h3>
          </div>

          <div>
            <p className="text-xs text-slate-500">分镜结构</p>
            <div className="mt-2 space-y-2">
              {scenes.map((scene, idx) => (
                <motion.p
                  key={`${scene}-${idx}`}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: idx * 0.06, duration: 0.22 }}
                  className="text-sm leading-6 text-slate-800"
                >
                  {idx + 1}. {scene}
                </motion.p>
              ))}
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3 text-sm text-slate-700">
            <p>节奏建议：前3秒冲突，15秒结论，30秒行动引导。</p>
            <p className="mt-1">
              发布建议：20:00-22:00；标签策略：{content.tags.join(" / ")}
            </p>
          </div>
        </motion.div>
      )}
    </section>
  );
}
