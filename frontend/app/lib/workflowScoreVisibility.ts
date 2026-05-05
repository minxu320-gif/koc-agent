/**
 * 前端评分可见性：
 * - ``shouldShowScore``：默认仍为 ``score_scope === "execution"``（学习向 / 与其它组件对齐）。
 * - ``resolvePayloadEvaluation``：凡含 ``score_scope`` / ``ui_scope`` / ``execution_scope`` 的 evaluation 对象均可解析，
 *   供 workflow 页 history / execution_scope 闸门使用。
 */

export type EvaluationLike = {
  score_scope?: string;
  ui_scope?: string;
  execution_scope?: boolean;
  score?: unknown;
} | null | undefined;

/** 仅 ``score_scope === "execution"`` 为 true；无其它分支。 */
export function shouldShowScore(evaluation?: any): boolean {
  return evaluation?.score_scope === "execution";
}

function _pickEvaluationDict(ev: unknown): EvaluationLike {
  if (!ev || typeof ev !== "object") return undefined;
  const o = ev as Record<string, unknown>;
  if (typeof o.score_scope === "string") return ev as EvaluationLike;
  if (typeof o.ui_scope === "string") return ev as EvaluationLike;
  if (typeof o.execution_scope === "boolean") return ev as EvaluationLike;
  return undefined;
}

export function resolvePayloadEvaluation(
  payload: Record<string, unknown> | null | undefined,
): EvaluationLike {
  if (!payload || typeof payload !== "object") return undefined;

  const pick = (ev: unknown): EvaluationLike => _pickEvaluationDict(ev);

  const direct = pick(payload.evaluation);
  if (direct) return direct;

  const fr = payload.final_result;
  if (fr && typeof fr === "object") {
    const inner = pick((fr as Record<string, unknown>).evaluation);
    if (inner) return inner;
  }

  const res = payload.result;
  if (res && typeof res === "object") {
    const inner = pick((res as Record<string, unknown>).evaluation);
    if (inner) return inner;
  }

  return undefined;
}

/** SSE ``evaluation`` 步骤或完整 ``result`` payload 上解析用于闸门判断的 evaluation。 */
export function resolveEvaluationFromStepData(
  _step: string,
  data: Record<string, unknown> | undefined | null,
): EvaluationLike {
  if (!data || typeof data !== "object") return undefined;
  const slim = data.evaluation;
  const fromSlim = _pickEvaluationDict(slim);
  if (fromSlim) return fromSlim;
  const er = data.evaluate_result;
  return _pickEvaluationDict(er);
}

/** 执行向展示分：仅 ``evaluation.score_scope === "execution"`` 时取 ``evaluation.score``（与 ``final_result.evaluation`` 对齐）。 */
export function extractExecutionFinalScoreForDisplay(
  payload: Record<string, unknown> | null | undefined,
): number | null {
  if (!payload || typeof payload !== "object") return null;
  const ev = resolvePayloadEvaluation(payload);
  if (!shouldShowScore(ev)) return null;
  const raw = (ev as { score?: unknown }).score;
  const n = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(n)) return null;
  return Math.max(0, Math.min(1, n));
}

function stripEvaluatorScores(obj: Record<string, unknown>): void {
  delete obj.score;
  delete obj.run_score;
  delete obj.dimensions;
  delete obj.details;
  delete obj.breakdown;
}

/** StepCard / 时间线 raw JSON：非 execution 阶段去掉分数字段，避免在 UI 中泄露。 */
export function redactNonExecutionScoresFromStepData(
  step: string,
  data: Record<string, unknown>,
): Record<string, unknown> {
  const scopeSrc = resolveEvaluationFromStepData(step, data);
  if (shouldShowScore(scopeSrc)) {
    return data;
  }
  let out: Record<string, unknown>;
  try {
    out = JSON.parse(JSON.stringify(data)) as Record<string, unknown>;
  } catch {
    return data;
  }
  if (typeof out.evaluation === "object" && out.evaluation) {
    stripEvaluatorScores(out.evaluation as Record<string, unknown>);
  }
  if (typeof out.evaluate_result === "object" && out.evaluate_result) {
    stripEvaluatorScores(out.evaluate_result as Record<string, unknown>);
  }
  if (typeof out.workflow_evaluation === "object" && out.workflow_evaluation) {
    stripEvaluatorScores(out.workflow_evaluation as Record<string, unknown>);
  }
  if (typeof out.output === "object" && out.output) {
    const op = out.output as Record<string, unknown>;
    delete op.final_score;
    delete op.score_scope;
  }
  if (typeof out.final_evaluation === "object" && out.final_evaluation) {
    const fe = out.final_evaluation as Record<string, unknown>;
    delete fe.topic_score;
    delete fe.content_score;
    delete fe.analysis_score;
    delete fe.final_score;
    delete fe.score_scope;
  }
  if (typeof out.decision_trace === "object" && out.decision_trace) {
    const dt = out.decision_trace as Record<string, unknown>;
    const evl = dt.evaluation;
    if (typeof evl === "object" && evl) {
      const wf = (evl as Record<string, unknown>).workflow;
      if (typeof wf === "object" && wf) stripEvaluatorScores(wf as Record<string, unknown>);
    }
  }
  const strat = out.strategy;
  if (typeof strat === "object" && strat) {
    const we = (strat as Record<string, unknown>).workflow_evaluation;
    if (typeof we === "object" && we) stripEvaluatorScores(we as Record<string, unknown>);
  }
  return out;
}
