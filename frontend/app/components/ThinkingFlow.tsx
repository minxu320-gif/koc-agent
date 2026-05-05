"use client";

import { useEffect, useRef, useState } from "react";

type StepStatus = "running" | "completed" | "failed";

interface StepItem {
  id: string;
  step: string;
  status: StepStatus;
}

interface ThinkingFlowProps {
  steps: StepItem[];
}

function getThinkingText(step: string) {
  const map: Record<string, string[]> = {
    routing: [
      "正在分析用户输入...",
      "判断任务类型为内容创作",
      "选择合适的处理路径",
    ],
    planning: [
      "开始制定执行计划...",
      "拆解生成任务结构",
      "准备进入内容生成阶段",
    ],
    execution: [
      "正在生成核心内容...",
      "优化表达与结构",
      "完善细节与逻辑",
    ],
    result: [
      "整理最终输出结果",
      "进行最后校验",
      "准备返回给用户",
    ],
  };

  return map[step] || ["处理中..."];
}

export function ThinkingFlow({ steps }: ThinkingFlowProps) {
  const [lines, setLines] = useState<string[]>([]);
  const containerRef = useRef<HTMLDivElement>(null);
  const processedStepIdsRef = useRef<Set<string>>(new Set());
  const timeoutIdsRef = useRef<NodeJS.Timeout[]>([]);

  useEffect(() => {
    if (steps.length === 0) {
      timeoutIdsRef.current.forEach(clearTimeout);
      timeoutIdsRef.current = [];
      processedStepIdsRef.current.clear();
      setLines([]);
      return;
    }

    const newSteps = steps.filter((step) => !processedStepIdsRef.current.has(step.id));
    if (newSteps.length === 0) {
      return;
    }

    let delay = 0;
    newSteps.forEach((step) => {
      processedStepIdsRef.current.add(step.id);
      const texts = getThinkingText(step.step);
      texts.forEach((text) => {
        delay += 500;
        const id = setTimeout(() => {
          setLines((prev) => [...prev, text]);
        }, delay);
        timeoutIdsRef.current.push(id);
      });
    });

    return () => {
      timeoutIdsRef.current.forEach(clearTimeout);
      timeoutIdsRef.current = [];
    };
  }, [steps]);

  useEffect(() => {
    containerRef.current?.scrollTo({
      top: containerRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [lines]);

  return (
    <div
      ref={containerRef}
      className="mt-4 max-h-[240px] overflow-auto rounded-xl bg-slate-50 p-4 text-sm"
    >
      <p className="mb-3 text-xs text-slate-400">AI 正在逐步完成任务</p>

      <div className="space-y-2">
        {lines.map((line, index) => {
          const isLast = index === lines.length - 1;

          return (
            <div
              key={index}
              className={`flex items-center gap-2 ${
                isLast ? "text-slate-800" : "text-slate-400"
              }`}
            >
              <span>→</span>
              <span>{line}</span>

              {isLast && (
                <span className="ml-1 inline-block w-[6px] animate-pulse bg-slate-400">
                  &nbsp;
                </span>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
