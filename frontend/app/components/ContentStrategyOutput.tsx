import { ContentResult } from "./types";

type ContentStrategyOutputProps = {
  selectedTopic: string;
  content: ContentResult | null;
  loadingContent: boolean;
};

export function ContentStrategyOutput({
  selectedTopic,
  content,
  loadingContent,
}: ContentStrategyOutputProps) {
  const paragraphs = content?.script
    ? content.script.split("\n").filter((line) => line.trim().length > 0)
    : [];

  return (
    <section className="rounded-2xl border border-slate-200 bg-white px-6 py-5">
      <p className="text-xs font-medium uppercase tracking-[0.12em] text-slate-500">
        内容策略生成结果
      </p>
      <p className="mt-2 text-sm text-slate-600">
        {selectedTopic || "点击上方任一选题策略后，系统将自动展开内容方案。"}
      </p>

      {loadingContent ? (
        <p className="mt-5 text-sm text-slate-600">正在生成导演脚本...</p>
      ) : !content ? (
        <p className="mt-5 text-sm text-slate-500">等待内容策略输出。</p>
      ) : (
        <div className="mt-5 space-y-4">
          <div className="border-l-2 border-violet-400 pl-3">
            <p className="text-xs text-slate-500">标题（可编辑）</p>
            <h2 className="mt-1 text-[17px] font-semibold text-slate-900">
              {content.title}
            </h2>
          </div>

          <div className="space-y-2">
            <p className="text-xs text-slate-500">内容脚本（导演分段）</p>
            {paragraphs.map((paragraph) => (
              <p key={paragraph} className="text-sm leading-6 text-slate-800">
                {paragraph}
              </p>
            ))}
          </div>

          <div className="border-t border-slate-200 pt-3">
            <p className="text-xs text-slate-500">发布建议</p>
            <p className="mt-1 text-sm text-slate-700">
              时间建议：工作日 19:30-22:00；结构建议：开头冲突 → 3步拆解 →
              行动引导。
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {content.tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
                >
                  {tag}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
