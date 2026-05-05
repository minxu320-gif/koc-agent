"use client";

import { AnimatePresence, motion } from "framer-motion";

export type AnalysisSection = {
  title: string;
  body: string;
};

type AnalysisBlockProps = {
  open: boolean;
  sections: AnalysisSection[];
};

const transition = { duration: 0.25, ease: [0.25, 0.1, 0.25, 1] as const };

/** 推理层：可折叠，分块展示 */
export default function AnalysisBlock({ open, sections }: AnalysisBlockProps) {
  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.div
          key="analysis-panel"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: "auto", opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={transition}
          className="overflow-hidden"
        >
          <div className="mt-4 rounded-2xl bg-slate-50/70 px-4 py-5 shadow-[inset_0_1px_0_rgba(255,255,255,0.5)]">
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-500">策略解释</p>
            <ul className="mt-3 space-y-6">
              {sections.map((sec, idx) => (
                <li key={`${sec.title}-${idx}`}>
                  <p className="text-xs font-semibold text-slate-800">{sec.title}</p>
                  <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-600">{sec.body}</p>
                </li>
              ))}
            </ul>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
