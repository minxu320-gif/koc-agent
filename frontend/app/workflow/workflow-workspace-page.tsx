"use client";
// MODIFIED: 两阶段 UI — stage 状态机 + TopicSelectionPanel；选题提交 POST { query:"", selected_topic, intent:"content" }

import { ChevronDown, Workflow } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import WorkflowStickyHeader from "./workflow-sticky-header";
import ExecutionTimeline from "../components/ExecutionTimeline";
import ExplainabilityPanel from "../components/ExplainabilityPanel";
import PlannerGraph from "../components/PlannerGraph";
import RoutingCard from "../components/RoutingCard";
import StrategyAnalysisCard, {
  buildStrategyAnalysisFromPayload,
} from "../components/StrategyAnalysisCard";
import StrategyPanel from "../components/StrategyPanel";
import { PENDING_SELECTED_TOPIC_KEY } from "../lib/pendingWorkflowTopic";
import TopicSelectionPanel from "../components/TopicSelectionPanel";
import type { Topic } from "../components/types";
import { resolvePayloadEvaluation, shouldShowScore as isExecutionScoreVisible } from "../lib/workflowScoreVisibility";
import type { WorkflowHistoryItem } from "./workflowHistory";

/** 学习向闸门：优先 ``execution_scope``（与后端语义一致）；旧 payload 回退 ``score_scope === "execution"``。 */
export function shouldShowScore(
  evaluation: { execution_scope?: boolean; score_scope?: string } | null | undefined,
): boolean {
  if (evaluation && typeof evaluation === "object" && typeof evaluation.execution_scope === "boolean") {
    return evaluation.execution_scope === true;
  }
  return isExecutionScoreVisible(evaluation);
}

type WorkflowStepStatus = "running" | "completed" | "failed" | "disconnected";
type WorkflowStep = {
  id: string;
  step: string;
  status: WorkflowStepStatus;
  data: Record<string, unknown>;
  createdAt: number;
  startedAt: number;
  endedAt?: number;
};

function resolveApiBase(): string {
  // 未设置 NEXT_PUBLIC_API_URL 时的开发默认；任意端口均可通过环境变量覆盖
  const raw = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
  try {
    const parsed = new URL(raw);
    // Windows 环境下 localhost 可能优先解析到 ::1，部分服务会出现空响应
    if (parsed.hostname === "localhost") {
      parsed.hostname = "127.0.0.1";
    }
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return raw.replace(/\/$/, "");
  }
}

const API_BASE = resolveApiBase();
/** 超过此时长仍未收到 `result/completed` 则结束 loading，避免界面永久「处理中」（后端 task_understanding / LLM 可能无超时） */
const STREAM_RESULT_WATCHDOG_MS = 600_000;

/**
 * 首次提交前探测 /health。Docker 里 backend 常先跑 pip install，端口长时间无监听；
 * 单次短超时易误判为「无法连接」。轮询直到就绪或耗尽次数。
 */
async function fetchBackendHealthWithRetries(base: string): Promise<Response> {
  const attempts = 45;
  const delayMs = 3000;
  const perAttemptMs = 8000;
  const url = `${base.replace(/\/$/, "")}/health`;
  let lastNonOk: Response | undefined;
  for (let i = 0; i < attempts; i++) {
    const ac = new AbortController();
    const tid = window.setTimeout(() => ac.abort(), perAttemptMs);
    try {
      const res = await fetch(url, { signal: ac.signal, cache: "no-store" });
      window.clearTimeout(tid);
      if (res.ok) return res;
      lastNonOk = res;
    } catch {
      window.clearTimeout(tid);
    }
    if (i < attempts - 1) {
      await new Promise<void>((r) => window.setTimeout(r, delayMs));
    }
  }
  if (lastNonOk) return lastNonOk;
  throw new Error("HEALTH_UNREACHABLE");
}
const DEMO_EXAMPLES = ["帮我做一个针对在校大学生的军训消暑小红书爆款内容"];

type WorkflowStage = "IDLE" | "TOPIC" | "CONTENT" | "ANALYSIS";

function extractTopicsFromResult(data: Record<string, any> | null | undefined): Topic[] {
  if (!data) return [];
  const raw = data.topic;
  if (!raw || typeof raw !== "object") return [];
  const topics = (raw as { topics?: unknown }).topics;
  if (!Array.isArray(topics)) return [];
  return topics
    .filter((item): item is Topic => {
      if (!item || typeof item !== "object") return false;
      const t = item as Topic;
      return typeof t.title === "string" && t.title.trim().length > 0;
    })
    .map((t) => ({
      title: String(t.title).trim(),
      reason: typeof t.reason === "string" ? t.reason : "",
      hook: typeof t.hook === "string" ? t.hook : "",
    }));
}

function resultHasContent(data: Record<string, any> | null | undefined): boolean {
  if (!data?.content) return false;
  const c = data.content;
  if (typeof c === "string") return c.trim().length > 0;
  if (Array.isArray(c)) {
    return c.some((item) => {
      if (!item || typeof item !== "object") return false;
      const o = item as { script?: string; title?: string };
      return Boolean(String(o.script ?? "").trim() || String(o.title ?? "").trim());
    });
  }
  const script = String(c.script ?? "").trim();
  if (script) return true;
  const mode = String((c as { mode?: string }).mode ?? "");
  const scriptPreview = String((c as { script_preview?: string }).script_preview ?? "").trim();
  const title = String(c.title ?? "").trim();
  if (mode === "PREVIEW_ONLY" && scriptPreview && !script) return false;
  if (mode === "FORBIDDEN") return false;
  return Boolean(title || scriptPreview);
}

function resolveSelectedTopicFromResult(data: Record<string, any> | null | undefined): string {
  if (!data) return "";
  const st = data.selected_topic;
  if (typeof st === "string" && st.trim()) return st.trim();
  const topics = data.topic?.topics;
  if (Array.isArray(topics) && topics[0] && typeof topics[0] === "object") {
    const title = (topics[0] as { title?: string }).title;
    if (typeof title === "string" && title.trim()) return title.trim();
  }
  const ct = data.content?.title;
  if (typeof ct === "string" && ct.trim()) return ct.trim();
  return "";
}

type StreamPayload = {
  step?: string;
  status?: WorkflowStepStatus;
  data?: Record<string, unknown>;
};

type RoutingViewData = {
  intent: string;
  route: string;
  reason: string;
  decisionPath: string;
};

type PlannerGraphViewData = {
  nodes: Array<{
    id: string;
    type: string;
    description?: string;
    depends_on?: string[];
  }>;
  executionOrder: string[][];
  title?: string;
};

type StrategyPoint = {
  strategy: string;
  /** 仅 learning 向：`execution_scope` 为 true 时展示 ``evaluation.score`` */
  score: number | null;
  improvement: string;
  iteration: number;
};

function normalizeHistoryTopic(topic: string | undefined): string {
  return (topic ?? "").trim();
}

/** outputHistory 按选题分组时的桶名；空选题归入此桶（与后端 selected_topic 无关，仅存前端语义）。 */
const HISTORY_TOPIC_GROUP_DEFAULT = "default";

/** 不变量：每个 topic 桶在 ``appendWorkflowHistoryItem`` 内 FIFO 裁剪后最多保留条数（仅 POST 写入 history）。 */
const MAX_HISTORY_ITEMS_PER_TOPIC = 5;

function topicGroupKey(topic: string | undefined): string {
  const t = normalizeHistoryTopic(topic);
  return t || HISTORY_TOPIC_GROUP_DEFAULT;
}

/** 全局时间升序数组中，某 topic 桶最后一条（最新）的下标；无则 -1。 */
function findLastGlobalIndexForTopicBucket(items: WorkflowHistoryItem[], bucket: string): number {
  let last = -1;
  items.forEach((item, idx) => {
    if (topicGroupKey(item.topic) === bucket) last = idx;
  });
  return last;
}

/** 与分页分组对齐：同一段用户提示词（textarea / 首轮 SSE 的 query） */
function normalizeHistoryQuery(q: string | undefined): string {
  return (q ?? "").trim();
}

function evaluationObjectFromFinalResult(finalResult: Record<string, any>): any {
  const topEv = finalResult.evaluation;
  if (topEv && typeof topEv === "object") return topEv;
  const nested = resolvePayloadEvaluation(finalResult as Record<string, unknown>);
  if (nested && typeof nested === "object") return nested;
  return null;
}

function compareWorkflowHistoryItemTime(a: WorkflowHistoryItem, b: WorkflowHistoryItem): number {
  const d = a.timestamp - b.timestamp;
  if (d !== 0) return d;
  return a.id.localeCompare(b.id);
}

/**
 * ChatGPT 式追加：仅在数组末尾加入新条目（不就地改写既有元素内容）；
 * trim 按 topic FIFO 每组最多 ``MAX_HISTORY_ITEMS_PER_TOPIC`` 条；全局列表按时间升序（旧→新，最新在末尾）。
 * indexInTopic：同一 topic 内按时间升序连续 1…n。
 */
function appendWorkflowHistoryItem(prev: WorkflowHistoryItem[], newRecord: WorkflowHistoryItem): WorkflowHistoryItem[] {
  const combined = [...prev, newRecord];

  const byTopic = new Map<string, WorkflowHistoryItem[]>();
  for (const item of combined) {
    const k = topicGroupKey(item.topic);
    const g = byTopic.get(k);
    if (g) g.push(item);
    else byTopic.set(k, [item]);
  }

  const retained: WorkflowHistoryItem[] = [];
  for (const [, group] of byTopic) {
    const sorted = [...group].sort(compareWorkflowHistoryItemTime);
    retained.push(...sorted.slice(-MAX_HISTORY_ITEMS_PER_TOPIC));
  }

  retained.sort(compareWorkflowHistoryItemTime);

  const indexById = new Map<string, number>();
  const groupsForIndex = new Map<string, WorkflowHistoryItem[]>();
  for (const item of retained) {
    const k = topicGroupKey(item.topic);
    const g = groupsForIndex.get(k);
    if (g) g.push(item);
    else groupsForIndex.set(k, [item]);
  }
  for (const [, group] of groupsForIndex) {
    [...group].sort(compareWorkflowHistoryItemTime).forEach((item, idx) => {
      indexById.set(item.id, idx + 1);
    });
  }

  return retained.map((item) => ({
    ...item,
    indexInTopic: indexById.get(item.id) ?? 1,
  }));
}

function buildWorkflowHistoryItem(prompt: string, finalResult: Record<string, any>): WorkflowHistoryItem {
  const selected_topic = resolveSelectedTopicFromResult(finalResult);
  return {
    id: crypto.randomUUID(),
    prompt: prompt.trim(),
    topic: topicGroupKey(selected_topic),
    result: finalResult,
    evaluation: evaluationObjectFromFinalResult(finalResult),
    timestamp: Date.now(),
    indexInTopic: 0,
  };
}

type ExplainabilityViewData = {
  routeWhy: {
    keywordHits: string[];
    llmReason: string;
  };
  planWhy: {
    analysisFirst: string;
    contentDependsOnAnalysis: string;
  };
  contentWhy: {
    strategyUsed: string;
    strategySource: string;
    memoryHits: string;
  };
};

/** Strategy display: evolution + policy_decision only (aligned with backend strategy_resolve). */
function resolveUnifiedStrategyFromPayload(payload: Record<string, any> | null | undefined): {
  text: string;
  source: string;
} {
  if (!payload || typeof payload !== "object") return { text: "", source: "none" };
  const out = payload.output as Record<string, any> | undefined;
  if (out && typeof out.strategy_text === "string" && out.strategy_text.trim()) {
    const ex = out.strategy_explainability as Record<string, any> | undefined;
    const src = typeof ex?.source === "string" ? ex.source : "output";
    const path = typeof ex?.path === "string" ? ex.path : "";
    return { text: out.strategy_text.trim(), source: path ? `${src} → ${path}` : src };
  }
  const evo = payload.evolution as Record<string, any> | undefined;
  const viz = evo?.visualization as Record<string, any> | undefined;
  const used = viz?.strategy_used;
  if (typeof used === "string" && used.trim()) {
    return { text: used.trim(), source: "evolution → visualization.strategy_used" };
  }
  const pd = (payload.policy_decision ?? payload.strategy?.policy_decision) as Record<string, any> | undefined;
  if (pd && typeof pd === "object") {
    for (const k of ["summary", "planner_hint", "selected_strategy", "best_strategy"] as const) {
      const v = pd[k];
      if (typeof v === "string" && v.trim()) {
        return { text: v.trim(), source: `policy_decision → ${k}` };
      }
    }
  }
  return { text: "", source: "none" };
}

/** 与后端 SSE step 字段对齐；先匹配更具体的 Agent，避免 topic/content/analysis 共用同一段「生成核心内容」文案 */
function getStatusTextsForStep(item: WorkflowStep): string[] {
  const value = item.step.toLowerCase();
  const nodeType = String(
    (item.data as Record<string, unknown>)?.step_type ??
      (item.data as Record<string, unknown>)?.event_type ??
      "",
  ).toLowerCase();

  if (value.includes("task_understanding")) {
    return ["理解任务意图中...", "解析约束与目标"];
  }
  if (value.includes("strategy_engine")) {
    return ["策略引擎运行中...", "选择增长范式与规划提示"];
  }
  if (value.includes("routing") || value.includes("route")) {
    return ["正在分析用户输入...", "判断任务类型", "选择处理路径"];
  }
  if (value.includes("planning") || value.includes("plan")) {
    return ["制定执行计划...", "拆解 DAG 节点", "准备执行"];
  }
  if (value === "node") {
    if (nodeType === "content") {
      return [
        "执行 content 节点",
        "正在调用大模型生成文案（通常 30～180 秒，界面会暂时停在这里属正常）",
      ];
    }
    if (nodeType === "topic") return ["执行 topic 节点", "正在生成选题..."];
    if (nodeType === "analysis" || nodeType === "optimization") {
      return [`执行 ${nodeType} 节点`, "分析 / 优化处理中..."];
    }
    return ["执行工作流节点", `节点类型: ${nodeType || "unknown"}`];
  }
  if (value.includes("profile_agent")) return ["用户画像 Agent", "提炼 profile..."];
  if (value.includes("topic_agent")) return ["选题 Agent", "生成选题与方向..."];
  if (value.includes("content_agent")) {
    return [
      "内容 Agent",
      "正在调用大模型写正文（最耗时步骤，请耐心等待）",
    ];
  }
  if (value.includes("analysis_agent")) return ["分析 Agent", "评估与归因..."];
  if (value.includes("optimization_agent")) return ["优化 Agent", "汇总优化建议..."];
  if (value.includes("execution")) {
    return ["执行阶段：仅 DAG 与各 Agent 节点", "复盘与闭环在 evaluation 步骤"];
  }
  if (value.includes("evaluation")) {
    return ["复盘评估...", "执行阶段评分仅在 execution 时于结果区展示"];
  }
  if (value.includes("strategy_update")) {
    return ["策略更新...", "策略记忆与闭环进化"];
  }
  if (value.includes("memory_update")) {
    return ["写回记忆...", "长期记忆持久化"];
  }
  if (value.includes("result") || value.includes("final")) {
    return ["整理最终结果", "校验并返回"];
  }
  return [`进行中: ${item.step}`, "等待后端事件..."];
}

function describeReadyState(readyState: number): string {
  if (readyState === 0) return "CONNECTING";
  if (readyState === 1) return "OPEN";
  if (readyState === 2) return "CLOSED";
  return `UNKNOWN(${readyState})`;
}

function normalizeStep(payload: StreamPayload): WorkflowStep | null {
  if (!payload.step || !payload.status) return null;
  const now = Date.now();
  const endedAt = payload.status === "completed" || payload.status === "failed" || payload.status === "disconnected"
    ? now
    : undefined;
  return {
    id: `${payload.step}-${now}-${Math.random()}`,
    step: payload.step,
    status: payload.status,
    data: payload.data ?? {},
    createdAt: now,
    startedAt: now,
    endedAt,
  };
}

export default function WorkflowWorkspacePage() {
  const [query, setQuery] = useState("帮我做一个针对在校大学生的军训消暑小红书爆款内容");
  const [steps, setSteps] = useState<WorkflowStep[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [visibleBlocks, setVisibleBlocks] = useState({
    topic: false,
    content: false,
    strategy: false,
  });
  const sourceRef = useRef<EventSource | null>(null);
  const manualCloseRef = useRef(false);
  const terminalEventReceivedRef = useRef(false);
  const anyEventReceivedRef = useRef(false);
  const currentRunQueryRef = useRef("");
  const statusProcessedStepIdsRef = useRef<Set<string>>(new Set());
  const statusTimeoutIdsRef = useRef<number[]>([]);
  const statusContainerRef = useRef<HTMLDivElement | null>(null);
  const streamWatchdogRef = useRef<number | null>(null);
  const lastSelectedTopicRef = useRef<string | null>(null);
  /** 用于检测 ``activeSelectedTopic`` 是否相对上一轮发生语义切换（仅此时将游标打到该 topic 最新一条）。 */
  const prevActiveTopicNormRef = useRef<string>("");
  const [displayStatusLines, setDisplayStatusLines] = useState<string[]>([]);
  /**
   * outputHistory 不变量：
   * - 仅 POST /api/v1/workflow/run 成功后经 ``handleRunWorkflowSuccess`` 写入；SSE / appendStep 永不写入。
   * - 按 topic 桶每组最多 ``MAX_HISTORY_ITEMS_PER_TOPIC`` 条（FIFO）。
   * - 数组全局按时间升序。
   */
  const [outputHistory, setOutputHistory] = useState<WorkflowHistoryItem[]>([]);
  /** 当前聚焦的选题键（StrategyPanel / 选题兜底） */
  const [activeSelectedTopic, setActiveSelectedTopic] = useState("");
  /** 正在查看的 ``outputHistory`` 下标；展示 ``outputHistory[currentHistoryIndex]?.result`` */
  const [currentHistoryIndex, setCurrentHistoryIndex] = useState(0);
  /** 与当前下标对应条目的 topic 桶（与 ``WorkflowHistoryItem.topic`` 对齐） */
  const [currentHistoryTopic, setCurrentHistoryTopic] = useState("");
  /**
   * POST /workflow/run 响应体缓存（execution_result_source 在客户端的等价物）。
   * POST result overrides SSE stream for final UI state — 展示链路须优先于此，禁止 SSE ``result/completed`` 覆盖。
   */
  const [lastPostWorkflowResult, setLastPostWorkflowResult] = useState<Record<string, any> | null>(null);
  /** SSE ``result/completed`` 的最终 payload；仅由流式 handler 写入，永不写入 ``outputHistory``。 */
  const [liveResult, setLiveResult] = useState<Record<string, any> | null>(null);
  /**
   * 新一轮「生成」开始后为 true：展示链路忽略本地 ``outputHistory``，以免上一轮 POST 正文盖住本轮 SSE 的选题列表。
   * POST 成功入库或用户手动翻历史时置回 false。
   */
  const [preferStreamOverHistory, setPreferStreamOverHistory] = useState(false);
  const [stage, setStage] = useState<WorkflowStage>("IDLE");
  /** 选题页写入的待确认标题；须用户点「生成正文」才 POST，避免误触发 workflow */
  const [pendingBenchTopicTitle, setPendingBenchTopicTitle] = useState<string | null>(null);

  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(PENDING_SELECTED_TOPIC_KEY);
      if (!raw) return;
      sessionStorage.removeItem(PENDING_SELECTED_TOPIC_KEY);
      const trimmed = raw.trim();
      if (!trimmed) return;
      setActiveSelectedTopic(trimmed);
      setPendingBenchTopicTitle(trimmed);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    if (outputHistory.length === 0) {
      setCurrentHistoryIndex(0);
      return;
    }
    setCurrentHistoryIndex((i) => {
      if (i < 0) return 0;
      if (i >= outputHistory.length) return outputHistory.length - 1;
      return i;
    });
  }, [outputHistory]);

  useEffect(() => {
    const item = outputHistory[currentHistoryIndex];
    setCurrentHistoryTopic(item ? topicGroupKey(item.topic) : "");
  }, [outputHistory, currentHistoryIndex]);

  /** selectedTopic（``activeSelectedTopic``）切换时：对齐到该 topic 桶内全局最新一条（``currentHistoryIndex`` → last）。 */
  useEffect(() => {
    const t = normalizeHistoryTopic(activeSelectedTopic);
    const prevNorm = prevActiveTopicNormRef.current;
    const topicChanged = t !== prevNorm;
    prevActiveTopicNormRef.current = t;

    if (!t) return;

    const bucket = topicGroupKey(t);
    const lastIdx = findLastGlobalIndexForTopicBucket(outputHistory, bucket);
    if (lastIdx < 0) return;
    if (topicChanged) setCurrentHistoryIndex(lastIdx);
  }, [activeSelectedTopic, outputHistory]);

  /**
   * 默认：POST 历史 → ``lastPostWorkflowResult`` → ``liveResult``。
   * ``preferStreamOverHistory`` 时跳过历史（见 state 注释），避免同提示词第二轮仍显示上一轮正文而无法进入选题。
   */
  const viewedOutput = useMemo(() => {
    if (
      !preferStreamOverHistory &&
      outputHistory.length > 0 &&
      currentHistoryIndex >= 0 &&
      currentHistoryIndex < outputHistory.length
    ) {
      const r = outputHistory[currentHistoryIndex]?.result;
      if (r && typeof r === "object") return r as Record<string, any>;
    }
    if (lastPostWorkflowResult) return lastPostWorkflowResult;
    return liveResult;
  }, [
    preferStreamOverHistory,
    outputHistory,
    currentHistoryIndex,
    lastPostWorkflowResult,
    liveResult,
  ]);

  /**
   * 底部导航计数：**时间线** = 全局 ``outputHistory`` 与 ``currentHistoryIndex``（与按钮一致）；
   * **本选题** = 当前 topic 桶内序号（仅当该桶多条时有意义；单条时常为 1/1）。
   */
  const historyNavXN = useMemo(() => {
    const total = outputHistory.length;
    if (total === 0) {
      return { globalG: 0, globalT: 0, topicX: 0, topicN: 0 };
    }
    const globalG = currentHistoryIndex + 1;
    const globalT = total;
    const cur = outputHistory[currentHistoryIndex];
    const bucket = topicGroupKey(cur?.topic ?? currentHistoryTopic);
    const inBucket = outputHistory
      .filter((i) => topicGroupKey(i.topic) === bucket)
      .sort(compareWorkflowHistoryItemTime);
    const topicN = inBucket.length;
    if (topicN === 0 || !cur) {
      return { globalG, globalT, topicX: 0, topicN: 0 };
    }
    const pos = inBucket.findIndex((i) => i.id === cur.id);
    const topicX = pos >= 0 ? pos + 1 : 1;
    return { globalG, globalT, topicX, topicN };
  }, [outputHistory, currentHistoryIndex, currentHistoryTopic]);

  const routingData = useMemo<RoutingViewData | null>(() => {
    for (let i = steps.length - 1; i >= 0; i -= 1) {
      const item = steps[i];
      if (item.step !== "routing" || item.status !== "completed") continue;
      const data = item.data as Record<string, unknown>;
      const debugTrace = (data.debug_trace ?? {}) as Record<string, unknown>;
      const intent = String(data.intent ?? "unknown");
      const route = String(data.route ?? "unknown");
      const reason = String(data.reasoning ?? data.decision_reason ?? "no reason");
      const decisionPath = String(debugTrace.routing_path ?? debugTrace.decision_path ?? "rule");
      return { intent, route, reason, decisionPath };
    }
    return null;
  }, [steps]);

  const plannerGraphData = useMemo<PlannerGraphViewData | null>(() => {
    for (let i = steps.length - 1; i >= 0; i -= 1) {
      const item = steps[i];
      if (item.step !== "planning" || item.status !== "completed") continue;
      const data = item.data as Record<string, any>;
      const plan = (data.plan ?? {}) as Record<string, any>;
      const nodesRaw = Array.isArray(plan.nodes) ? plan.nodes : [];
      const executionOrderRaw = Array.isArray(plan.execution_order) ? plan.execution_order : [];
      const nodes = nodesRaw
        .filter((node) => node && typeof node === "object")
        .map((node) => ({
          id: String(node.id ?? ""),
          type: String(node.type ?? "unknown"),
          description: String(node.description ?? ""),
          depends_on: Array.isArray(node.depends_on) ? node.depends_on.map((dep: unknown) => String(dep)) : [],
        }))
        .filter((node) => node.id);
      const executionOrder = executionOrderRaw
        .filter((level) => Array.isArray(level))
        .map((level) => level.map((nodeId: unknown) => String(nodeId)).filter(Boolean));
      if (!nodes.length || !executionOrder.length) return null;
      return {
        nodes,
        executionOrder,
        title: "analysis -> content -> optimization",
      };
    }
    return null;
  }, [steps]);

  const sections = useMemo(() => {
    const vo = viewedOutput as Record<string, any> | null | undefined;
    const topic =
      vo?.topic?.topics?.[0]?.title ||
      vo?.content?.title ||
      vo?.selected_topic ||
      lastSelectedTopicRef.current ||
      "暂无";
    const content =
      vo?.content?.script ??
      vo?.content?.title ??
      vo?.content ??
      "暂无";
    return { topic: String(topic), content: String(content) };
  }, [viewedOutput]);

  const panelTopics = useMemo(() => extractTopicsFromResult(viewedOutput as Record<string, any>), [viewedOutput]);

  useEffect(() => {
    if (loading) return;
    const data = viewedOutput as Record<string, any> | null | undefined;
    if (!data) {
      setStage("IDLE");
      return;
    }
    const route = String(data.routing?.route ?? data.planning?.route ?? "").toLowerCase();
    if (route === "analysis") {
      setStage("ANALYSIS");
      return;
    }
    if (resultHasContent(data)) {
      setStage("CONTENT");
      return;
    }
    if (extractTopicsFromResult(data).length > 0) {
      setStage("TOPIC");
      return;
    }
    setStage("IDLE");
  }, [viewedOutput, loading]);

  const strategyCardData = useMemo(
    () => buildStrategyAnalysisFromPayload(viewedOutput as Record<string, any>),
    [viewedOutput],
  );

  /** 与当前浏览的历史条目一致；标量分仅当 ``execution_scope``（学习向） */
  const strategyDisplayPoint = useMemo<StrategyPoint | null>(() => {
    const payload = viewedOutput as Record<string, any> | null;
    if (!payload) return null;
    const evo = (payload.evolution ?? {}) as Record<string, any>;
    const viz = (evo.visualization ?? {}) as Record<string, any>;
    const strategy = String(viz.strategy_used ?? "").trim();
    if (!strategy) return null;
    const improvement = String(viz.improvement ?? "0%");
    const iterationRaw = Number(viz.learning_iteration ?? 0);
    const iteration = Number.isFinite(iterationRaw) ? iterationRaw : 0;
    const ev = resolvePayloadEvaluation(payload as Record<string, unknown>);
    let score: number | null = null;
    if (ev && typeof ev === "object" && (ev as { execution_scope?: boolean }).execution_scope === true) {
      const raw = (ev as { score?: unknown }).score;
      const n = typeof raw === "number" ? raw : Number(raw);
      score = Number.isFinite(n) ? Math.max(0, Math.min(1, n)) : null;
    }
    return { strategy, score, improvement, iteration };
  }, [viewedOutput]);

  const explainabilityData = useMemo<ExplainabilityViewData | null>(() => {
    const payload = viewedOutput as Record<string, any> | null | undefined;
    if (!payload) return null;

    const routing = (payload.routing ?? {}) as Record<string, any>;
    const planning = (payload.planning ?? {}) as Record<string, any>;
    const plan = (planning.plan ?? {}) as Record<string, any>;
    const debugTrace = (routing.debug_trace ?? {}) as Record<string, any>;
    const keywordScore = (debugTrace.keyword_score ?? {}) as Record<string, any>;
    // 不读取路由 keyword 分值（仅展示命中键名，避免与执行评分混淆）
    const keywordHits = Object.keys(keywordScore);
    const llmReason = String(routing.reasoning ?? routing.decision_reason ?? "N/A");

    const executionOrder = Array.isArray(plan.execution_order) ? plan.execution_order : [];
    const firstLevel = Array.isArray(executionOrder[0]) ? executionOrder[0] : [];
    const analysisFirst = firstLevel.some((nodeId: unknown) => String(nodeId).includes("analysis"))
      ? "analysis 节点提供用户/趋势洞察，作为后续生成基础。"
      : "按复杂度策略自动编排执行顺序。";
    const nodes = Array.isArray(plan.nodes) ? plan.nodes : [];
    const contentNode = nodes.find((n: any) => String(n?.type ?? "") === "content");
    const contentDeps = Array.isArray(contentNode?.depends_on) ? contentNode.depends_on.map((x: unknown) => String(x)) : [];
    const contentDependsOnAnalysis = contentDeps.some((d: string) => d.includes("analysis"))
      ? `content 依赖 analysis 输出（depends_on: ${contentDeps.join(", ")}）。`
      : "content 直接基于当前任务输入生成。";

    const content = (payload.content ?? {}) as Record<string, any>;
    const { text: strategyUsed, source: strategySource } = resolveUnifiedStrategyFromPayload(
      payload as Record<string, any>
    );
    const memoryHitsObj = (content?.explainability?.memory_hits ?? {}) as Record<string, any>;
    const memoryHits = Object.keys(memoryHitsObj).length
      ? Object.entries(memoryHitsObj)
          .map(([k, v]) => `${k}:${Number(v) || 0}`)
          .join(" / ")
      : "暂无命中统计";

    return {
      routeWhy: { keywordHits, llmReason },
      planWhy: { analysisFirst, contentDependsOnAnalysis },
      contentWhy: {
        strategyUsed: strategyUsed || "N/A",
        strategySource,
        memoryHits,
      },
    };
  }, [viewedOutput]);

  useEffect(() => {
    if (steps.length === 0) {
      statusTimeoutIdsRef.current.forEach((id) => window.clearTimeout(id));
      statusTimeoutIdsRef.current = [];
      statusProcessedStepIdsRef.current.clear();
      setDisplayStatusLines([]);
      return;
    }

    const newSteps = steps.filter((item) => !statusProcessedStepIdsRef.current.has(item.id));
    if (newSteps.length === 0) return;

    let delay = 0;
    newSteps.forEach((step) => {
      statusProcessedStepIdsRef.current.add(step.id);
      const lines = getStatusTextsForStep(step);
      lines.forEach((line) => {
        delay += 360;
        const timeoutId = window.setTimeout(() => {
          setDisplayStatusLines((prev) => [...prev, line]);
        }, delay);
        statusTimeoutIdsRef.current.push(timeoutId);
      });
    });
    // 不在每次 steps 变更时 cleanup 定时器：否则 SSE 高频更新会取消未触发的文案，表现为重复/卡住
  }, [steps]);

  useEffect(() => {
    return () => {
      statusTimeoutIdsRef.current.forEach((id) => window.clearTimeout(id));
      statusTimeoutIdsRef.current = [];
    };
  }, []);

  useEffect(() => {
    if (!statusContainerRef.current) return;
    statusContainerRef.current.scrollTo({
      top: statusContainerRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [displayStatusLines]);

  const globalStatusLines = useMemo(() => {
    if (displayStatusLines.length > 0) return displayStatusLines;
    if (loading) return ["处理中..."];
    if (liveResult || lastPostWorkflowResult) return ["任务已完成"];
    return ["等待输入任务"];
  }, [displayStatusLines, loading, liveResult, lastPostWorkflowResult]);

  const liveStepHint = useMemo(() => {
    if (!loading || steps.length === 0) return "";
    const last = steps[steps.length - 1];
    const st = String(last?.step ?? "");
    const stat = String(last?.status ?? "");
    const nid = String((last?.data as Record<string, unknown>)?.node_id ?? "");
    return [st && `step=${st}`, stat && `status=${stat}`, nid && `node=${nid}`].filter(Boolean).join(" · ");
  }, [loading, steps]);

  useEffect(() => {
    let t1: number | undefined;
    let t2: number | undefined;
    let t3: number | undefined;
    const payload = viewedOutput as Record<string, any> | null | undefined;
    if (payload) {
      setVisibleBlocks({ topic: false, content: false, strategy: false });
      t1 = window.setTimeout(() => setVisibleBlocks((p) => ({ ...p, topic: true })), 0);
      t2 = window.setTimeout(() => setVisibleBlocks((p) => ({ ...p, content: true })), 400);
      t3 = window.setTimeout(() => setVisibleBlocks((p) => ({ ...p, strategy: true })), 800);
    } else {
      setVisibleBlocks({ topic: false, content: false, strategy: false });
    }
    return () => {
      if (t1) window.clearTimeout(t1);
      if (t2) window.clearTimeout(t2);
      if (t3) window.clearTimeout(t3);
    };
  }, [viewedOutput]);

  /** 仅更新步骤时间线与 ``liveResult``；不得调用 ``setOutputHistory``（历史仅 POST 写入）。 */
  function appendStep(payload: StreamPayload) {
    const next = normalizeStep(payload);
    if (!next) return;
    setSteps((prev) => {
      const index = prev.findIndex((item) => item.step === next.step);
      if (index === -1) return [...prev, next];
      const updated = [...prev];
      const prevItem = updated[index];
      const endedAt = next.status === "completed" || next.status === "failed" || next.status === "disconnected"
        ? next.createdAt
        : prevItem.endedAt;
      updated[index] = {
        ...prevItem,
        status: next.status,
        data: next.data,
        createdAt: next.createdAt,
        startedAt: prevItem.startedAt ?? next.startedAt,
        endedAt,
      };
      return updated;
    });

    if (next.status === "completed" && next.step === "result") {
      const payloadData = next.data;
      if (payloadData && typeof payloadData === "object") {
        setLiveResult(payloadData as Record<string, any>);
      }
      if (streamWatchdogRef.current != null) {
        window.clearTimeout(streamWatchdogRef.current);
        streamWatchdogRef.current = null;
      }
      setLoading(false);
      terminalEventReceivedRef.current = true;
      manualCloseRef.current = true;
      sourceRef.current?.close();
      sourceRef.current = null;
    } else if (next.status === "failed") {
      if (streamWatchdogRef.current != null) {
        window.clearTimeout(streamWatchdogRef.current);
        streamWatchdogRef.current = null;
      }
      setLoading(false);
      setPreferStreamOverHistory(false);
      terminalEventReceivedRef.current = true;
      const maybeMessage = typeof next.data?.error === "string" ? next.data.error : "";
      setError(maybeMessage || "工作流执行失败，请重试。");
      manualCloseRef.current = true;
      sourceRef.current?.close();
      sourceRef.current = null;
    } else if (next.status === "disconnected") {
      if (streamWatchdogRef.current != null) {
        window.clearTimeout(streamWatchdogRef.current);
        streamWatchdogRef.current = null;
      }
      setLoading(false);
      if (!terminalEventReceivedRef.current) {
        setPreferStreamOverHistory(false);
      }
    }
  }

  function goPrevHistory() {
    setPreferStreamOverHistory(false);
    setCurrentHistoryIndex((i) => {
      if (i <= 0) return i;
      return i - 1;
    });
  }

  function goNextHistory() {
    setPreferStreamOverHistory(false);
    setCurrentHistoryIndex((i) => {
      if (outputHistory.length === 0) return i;
      const max = outputHistory.length - 1;
      if (i >= max) return i;
      return i + 1;
    });
  }

  function setHistoryByIndex(index: number) {
    if (index < 0 || index >= outputHistory.length) return;
    setPreferStreamOverHistory(false);
    setCurrentHistoryIndex(index);
  }

  /** 唯一允许 ``setOutputHistory`` 的入口：POST /workflow/run 成功（SSE 路径不得写入 history）。 */
  function handleRunWorkflowSuccess(result: Record<string, any>) {
    setPreferStreamOverHistory(false);
    const runQuery =
      normalizeHistoryQuery(currentRunQueryRef.current) || normalizeHistoryQuery(query.trim());
    const newRecord = buildWorkflowHistoryItem(runQuery, result);
    setOutputHistory((prev) => {
      const next = appendWorkflowHistoryItem(prev, newRecord);
      const lastIdx = Math.max(0, next.length - 1);
      setCurrentHistoryIndex(lastIdx);
      return next;
    });
  }

  async function confirmTopicSelection(title: string) {
    const trimmed = title.trim();
    if (!trimmed || loading) return;
    setError("");
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/v1/workflow/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: "",
          selected_topic: trimmed,
          intent: "content",
          user_id: "anonymous",
          user_feedback: {},
        }),
      });
      if (!res.ok) {
        const errText = await res.text();
        throw new Error(errText || `HTTP ${res.status}`);
      }
      const data = (await res.json()) as Record<string, unknown>;
      const base = (data.final_result ?? data.result) as Record<string, any>;
      if (!base || typeof base !== "object") {
        throw new Error("响应缺少 final_result / result");
      }
      const apiSelectedTopic =
        typeof data.selected_topic === "string" ? data.selected_topic.trim() : "";
      const payload = {
        ...base,
        selected_topic:
          (typeof base.selected_topic === "string" && base.selected_topic.trim()) ||
          apiSelectedTopic ||
          trimmed,
      };
      setLastPostWorkflowResult(payload);
      const topicKey = topicGroupKey(
        normalizeHistoryTopic(resolveSelectedTopicFromResult(payload)) || normalizeHistoryTopic(trimmed),
      );
      setActiveSelectedTopic(topicKey);
      handleRunWorkflowSuccess(payload);
      setVisibleBlocks({ topic: true, content: true, strategy: true });
      setStage("CONTENT");
      setPendingBenchTopicTitle(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "选题提交失败");
    } finally {
      setLoading(false);
    }
  }

  async function startWorkflow(input: string) {
    const normalized = input.trim();
    if (!normalized || loading) return;

    currentRunQueryRef.current = normalized;
    setError("");
    setLastPostWorkflowResult(null);
    setLiveResult(null);
    setPreferStreamOverHistory(true);
    setActiveSelectedTopic("");
    setSteps([]);
    setStage("IDLE");
    setLoading(true);
    setVisibleBlocks({ topic: false, content: false, strategy: false });

    sourceRef.current?.close();
    manualCloseRef.current = false;
    terminalEventReceivedRef.current = false;
    anyEventReceivedRef.current = false;

    const url = `${API_BASE}/api/v1/workflow/stream?query=${encodeURIComponent(normalized)}`;

    try {
      const healthRes = await fetchBackendHealthWithRetries(API_BASE);
      if (!healthRes.ok) {
        setError(
          `后端异常：GET /health 返回 HTTP ${healthRes.status}。请确认 ${API_BASE} 上后端已就绪（若在 Docker 中：在 koc-agent 目录执行 docker compose up）。`,
        );
        setLoading(false);
        setPreferStreamOverHistory(false);
        return;
      }
    } catch {
      setError(
        [
          `多次请求 ${API_BASE}/health 仍失败，无法开始生成选题（SSE 前会先做健康检查）。`,
          "常见情况：① Docker 里 backend 仍在 pip install，需等日志出现 Uvicorn running；② 容器未启动或端口与 NEXT_PUBLIC_API_URL 不一致。",
          "排查：docker compose logs backend -f，确认无报错后再重试。",
        ].join("\n"),
      );
      setLoading(false);
      setPreferStreamOverHistory(false);
      return;
    }

    const source = new EventSource(url);
    sourceRef.current = source;

    source.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data) as StreamPayload;
        anyEventReceivedRef.current = true;
        // 仅 appendStep → steps + liveResult；不写 outputHistory
        appendStep(payload);
      } catch {
        setError("事件数据解析失败");
        setLoading(false);
        setPreferStreamOverHistory(false);
        if (streamWatchdogRef.current != null) {
          window.clearTimeout(streamWatchdogRef.current);
          streamWatchdogRef.current = null;
        }
      }
    };

    if (streamWatchdogRef.current != null) {
      window.clearTimeout(streamWatchdogRef.current);
    }
    streamWatchdogRef.current = window.setTimeout(() => {
      streamWatchdogRef.current = null;
      if (terminalEventReceivedRef.current || manualCloseRef.current) return;
      setError(
        [
          "等待超时：未收到工作流「完成」事件，界面会一直显示「处理中」。",
          "常见原因：① 后端 task_understanding / LLM 调用很慢或卡住（路由阶段无 wait_for）；② executor 排队过久；③ NEXT_PUBLIC_API_URL 不可达或 SSE 被代理断开。",
          "请查看后端终端日志与 API 地址。",
        ].join("\n"),
      );
      setLoading(false);
      setPreferStreamOverHistory(false);
      manualCloseRef.current = true;
      sourceRef.current?.close();
      sourceRef.current = null;
    }, STREAM_RESULT_WATCHDOG_MS);

    source.onerror = () => {
      if (manualCloseRef.current || terminalEventReceivedRef.current) return;
      const stateText = describeReadyState(source.readyState);
      const hasAnyEvent = anyEventReceivedRef.current;
      const detail = hasAnyEvent
        ? `连接状态: ${stateText}`
        : `未收到首条事件。请检查 NEXT_PUBLIC_API_URL 或后端服务是否可达。连接状态: ${stateText}`;
      setError(`SSE 连接已断开，请重试。\n${detail}\nURL: ${url}`);
      if (streamWatchdogRef.current != null) {
        window.clearTimeout(streamWatchdogRef.current);
        streamWatchdogRef.current = null;
      }
      appendStep({
        step: "stream",
        status: "disconnected",
        data: { message: "connection closed" },
      });
      source.close();
      sourceRef.current = null;
    };
  }

  function applyDemoExample(value: string) {
    setQuery(value);
    void startWorkflow(value);
  }

  useEffect(() => {
    return () => {
      if (streamWatchdogRef.current != null) {
        window.clearTimeout(streamWatchdogRef.current);
        streamWatchdogRef.current = null;
      }
      sourceRef.current?.close();
      sourceRef.current = null;
    };
  }, []);

  return (
    <main
      className="mx-auto min-h-screen w-full max-w-7xl bg-slate-50 px-6 py-8 [background-image:radial-gradient(circle_at_center,rgb(148_163_184/0.28)_1px,transparent_1px)] [background-size:1.25rem_1.25rem]"
    >
      <WorkflowStickyHeader />

      {pendingBenchTopicTitle && !loading ? (
        <div className="mx-auto mb-4 flex max-w-7xl flex-col gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950 sm:flex-row sm:items-center sm:justify-between">
          <span>
            已从选题页带入选题：<strong className="font-semibold">{pendingBenchTopicTitle}</strong>
            <span className="ml-1 text-amber-800">（需确认后才会请求生成）</span>
          </span>
          <button
            type="button"
            className="shrink-0 rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-amber-700"
            onClick={() => void confirmTopicSelection(pendingBenchTopicTitle)}
          >
            生成正文
          </button>
        </div>
      ) : null}

      <div className="grid grid-cols-12 gap-6">
        <aside className="col-span-4 space-y-4">
          <div className="sticky top-28 space-y-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium uppercase tracking-wide text-slate-500">快速示例</span>
                {DEMO_EXAMPLES.map((example) => (
                  <button
                    key={example}
                    type="button"
                    disabled={loading}
                    onClick={() => applyDemoExample(example)}
                    className="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs text-indigo-700 transition hover:bg-indigo-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {example}
                  </button>
                ))}
              </div>

              <div className="space-y-3">
                <textarea
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="请输入你的源源不绝的创意"
                  className="h-44 w-full resize-none rounded-xl bg-slate-100 px-4 py-3 text-sm outline-none transition-all duration-200 ease-out focus:ring-2 focus:ring-indigo-300"
                />
                <button
                  type="button"
                  disabled={loading || query.trim().length === 0}
                  onClick={() => void startWorkflow(query)}
                  className="w-full rounded-xl bg-indigo-600 px-5 py-2.5 text-sm text-white transition-all duration-200 ease-out hover:bg-indigo-500 active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {loading ? "生成中..." : "生成"}
                </button>
              </div>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
              <p className="text-xs uppercase tracking-wide text-slate-500">全局状态</p>
              <p className="mt-2 text-xs text-slate-400">
                {loading
                  ? "SSE 执行中：需收到 result/completed 才结束。若长时间停在某一阶段，多为大模型或 executor 耗时（单轮 stream 约 180s 上限）。"
                  : liveResult || lastPostWorkflowResult
                    ? "最近一轮已完成"
                    : "等待输入任务"}
              </p>
              {liveStepHint ? (
                <p className="mt-1 font-mono text-[10px] text-slate-500">最新事件 {liveStepHint}</p>
              ) : null}
              <div
                ref={statusContainerRef}
                className="mt-2 max-h-44 space-y-1 overflow-auto rounded-lg bg-slate-50 p-2"
              >
                {globalStatusLines.slice(-10).map((line, index, arr) => {
                  const isLatest = index === arr.length - 1;
                  return (
                    <div
                      key={`${line}-${index}`}
                      className={`flex items-center gap-1.5 text-xs ${isLatest ? "text-slate-800" : "text-slate-500"}`}
                    >
                      <span>→</span>
                      <span>{line}</span>
                      {isLatest && loading && <span className="ml-1 inline-block w-[6px] animate-pulse bg-slate-400">&nbsp;</span>}
                    </div>
                  );
                })}
              </div>
              {error && <p className="mt-2 whitespace-pre-line text-xs text-rose-600">{error}</p>}
            </div>
          </div>
        </aside>

        <section className="col-span-8 space-y-6">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition-all duration-200 ease-out hover:-translate-y-0.5 hover:shadow-md">
            <p className="text-xs text-slate-400">AI 输出</p>
            <h2 className="mt-1 text-2xl font-semibold text-slate-900">内容策略生成结果</h2>

            <div className="mt-5 space-y-6">
              {stage === "TOPIC" && (
                <div className="transition-opacity duration-500">
                  <h3 className="text-xs uppercase tracking-wide text-slate-400">选题（请选择一项生成正文）</h3>
                  <div className="mt-4">
                    <TopicSelectionPanel
                      topics={panelTopics}
                      onSelect={(selectedTopic) => {
                        lastSelectedTopicRef.current = selectedTopic;
                        void confirmTopicSelection(selectedTopic);
                      }}
                      disabled={loading}
                    />
                  </div>
                </div>
              )}

              {stage === "CONTENT" && (
                <div className="transition-opacity duration-500">
                  <h3 className="text-xs uppercase tracking-wide text-slate-400">Topic</h3>
                  {visibleBlocks.topic ? (
                    <p className="mt-2 text-lg text-slate-900">{sections.topic}</p>
                  ) : (
                    <div className="mt-2 h-6 w-2/3 animate-pulse rounded bg-slate-200" />
                  )}
                  <h3 className="mt-6 text-xs uppercase tracking-wide text-slate-400">Content</h3>
                  {visibleBlocks.content ? (
                    <p className="mt-2 whitespace-pre-wrap text-base text-slate-800">{sections.content}</p>
                  ) : (
                    <div className="mt-2 space-y-2">
                      <div className="h-4 w-5/6 animate-pulse rounded bg-slate-200" />
                      <div className="h-4 w-4/6 animate-pulse rounded bg-slate-200" />
                      <div className="h-4 w-3/6 animate-pulse rounded bg-slate-200" />
                    </div>
                  )}
                </div>
              )}

              {stage === "ANALYSIS" && (
                <div className="transition-opacity duration-500">
                  <h3 className="text-xs uppercase tracking-wide text-slate-400">Analysis</h3>
                  <div className="mt-2 space-y-2 text-sm text-slate-800">
                    {Array.isArray(viewedOutput?.analysis?.suggestions) ? (
                      <ul className="list-disc space-y-1 pl-5">
                        {(viewedOutput.analysis.suggestions as string[]).map((s, i) => (
                          <li key={i}>{s}</li>
                        ))}
                      </ul>
                    ) : viewedOutput?.analysis && typeof viewedOutput.analysis === "object" ? (
                      <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-xs">
                        {JSON.stringify(viewedOutput.analysis, null, 2)}
                      </pre>
                    ) : (
                      <p className="text-slate-500">暂无分析结构化字段</p>
                    )}
                  </div>
                </div>
              )}

              {stage === "IDLE" && !loading && (
                <p className="text-sm text-slate-500">提交任务后将在此展示选题、正文或分析结果。</p>
              )}

              {stage === "IDLE" && loading && (
                <div className="space-y-4">
                  <div className="h-6 w-2/3 animate-pulse rounded bg-slate-200" />
                  <div className="h-24 w-full animate-pulse rounded-xl bg-slate-100" />
                </div>
              )}

              <div className="transition-opacity duration-500">
                {stage !== "TOPIC" && visibleBlocks.strategy && stage !== "IDLE" ? (
                  <StrategyAnalysisCard
                    strategy={strategyCardData.strategy}
                    analysis={strategyCardData.analysis}
                  />
                ) : null}
                {stage !== "TOPIC" && stage !== "IDLE" && !visibleBlocks.strategy ? (
                  <div className="mt-2 h-32 w-full animate-pulse rounded-2xl bg-slate-100" />
                ) : null}
              </div>
            </div>

            {outputHistory.length > 0 && (
              <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
                <button
                  type="button"
                  disabled={currentHistoryIndex <= 0}
                  onClick={goPrevHistory}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <span className="text-slate-500" aria-hidden>
                    ←
                  </span>
                  上一条
                </button>
                <p className="order-first flex-none basis-full text-center text-xs leading-relaxed text-slate-500 sm:order-none sm:basis-auto">
                  当前：时间线第{" "}
                  <span className="font-medium tabular-nums text-slate-800">{historyNavXN.globalG}</span> /{" "}
                  <span className="font-medium tabular-nums text-slate-800">{historyNavXN.globalT}</span> 条
                  {historyNavXN.topicN > 1 ? (
                    <>
                      <span className="text-slate-400"> · </span>
                      本选题第{" "}
                      <span className="font-medium tabular-nums text-slate-800">{historyNavXN.topicX}</span> /{" "}
                      <span className="font-medium tabular-nums text-slate-800">{historyNavXN.topicN}</span> 条
                    </>
                  ) : null}
                </p>
                <button
                  type="button"
                  disabled={currentHistoryIndex >= outputHistory.length - 1}
                  onClick={goNextHistory}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  下一条
                  <span className="text-slate-500" aria-hidden>
                    →
                  </span>
                </button>
              </div>
            )}
          </div>

          {loading && steps.length === 0 && (
            <div className="grid grid-cols-1 gap-4">
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                <div className="h-3 w-1/4 animate-pulse rounded bg-slate-200" />
                <div className="mt-3 h-2 w-full animate-pulse rounded bg-slate-200" />
                <div className="mt-2 h-2 w-5/6 animate-pulse rounded bg-slate-200" />
              </div>
              <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                <div className="h-3 w-1/3 animate-pulse rounded bg-slate-200" />
                <div className="mt-3 h-20 w-full animate-pulse rounded-xl bg-slate-100" />
              </div>
            </div>
          )}

          <StrategyPanel
            current={strategyDisplayPoint}
            outputHistory={outputHistory}
            activeSelectedTopic={activeSelectedTopic}
            activeCurvePrompt={outputHistory[currentHistoryIndex]?.prompt ?? ""}
          />
          <ExplainabilityPanel data={explainabilityData} />

          <details className="group overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm transition-[border-color,box-shadow] duration-200 ease-out open:border-indigo-200/80 open:shadow-md hover:border-slate-300">
            <summary className="flex cursor-pointer list-none items-center gap-3 p-4 outline-none transition-colors hover:bg-slate-50/90 [&::-webkit-details-marker]:hidden focus-visible:ring-2 focus-visible:ring-indigo-300/50 focus-visible:ring-offset-2 focus-visible:ring-offset-white">
              <div
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 transition-colors duration-200 group-open:bg-indigo-100/90"
                aria-hidden
              >
                <Workflow className="h-5 w-5" strokeWidth={2} />
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-xs uppercase tracking-wide text-slate-400">Execution</p>
                <p className="mt-1 text-sm font-semibold text-slate-900">执行细节</p>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  {(["Routing", "Planning", "Timeline"] as const).map((label) => (
                    <span
                      key={label}
                      className="rounded-md border border-slate-200/80 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600"
                    >
                      {label}
                    </span>
                  ))}
                </div>
                <p className="mt-2 text-xs leading-relaxed text-slate-500">
                  {steps.length > 0
                    ? `当前会话已记录 ${steps.length} 个步骤，展开可对照路由、规划与 Timeline。`
                    : "展开查看路由结论、规划关系图与各步骤时间线（尚无步骤时区块可能为空）。"}
                </p>
              </div>
              <ChevronDown
                className="h-5 w-5 shrink-0 text-slate-400 transition-transform duration-200 ease-out group-open:rotate-180"
                strokeWidth={2}
                aria-hidden
              />
            </summary>
            <div className="border-t border-slate-100 bg-gradient-to-b from-slate-50/50 to-white px-4 pb-5 pt-4">
              <div className="space-y-6">
                <RoutingCard data={routingData} />
                <PlannerGraph graph={plannerGraphData} />
                <ExecutionTimeline steps={steps} />
              </div>
            </div>
          </details>
        </section>
      </div>
    </main>
  );
}

