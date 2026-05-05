import { motion } from "framer-motion";

import { ThinkingPhase } from "./types";

type ThinkingStreamProps = {
  isThinking: boolean;
  phase: ThinkingPhase;
};

export function ThinkingStream({ isThinking, phase }: ThinkingStreamProps) {
  if (!isThinking) return null;

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: 8 }}
      transition={{ duration: 0.35, ease: "easeOut" }}
      className="rounded-xl border border-blue-100 bg-blue-50 px-4 py-3"
    >
      <div className="flex items-center gap-3 text-sm text-blue-900">
        <span className="relative inline-flex h-2.5 w-2.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-blue-500 opacity-75" />
          <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-blue-600" />
        </span>
        <span className="font-medium">AI正在分析增长策略...</span>
      </div>
      <p className="mt-2 text-xs text-blue-700">{phase}</p>
    </motion.div>
  );
}
