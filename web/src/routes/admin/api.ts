/** Admin 后台用到的 fetch wrapper + SSE helper。
 *
 * 与 web/src/sse.ts 的差异：sse.ts 走 POST + XHR（chat 流），这里 SSE 是 GET，
 * 直接用浏览器原生 EventSource 即可。
 */

import { API_BASE } from "../../config";

// ============================================================
// 数据契约（与 server/admin.py 保持一致）
// ============================================================

export type StepName =
  | "preprocess"
  | "l1"
  | "facts"
  | "episodes"
  | "l2"
  | "l3"
  | "l4"
  | "l5"
  | "duckdb"
  | "vector";

export interface PipelineEvent {
  id: number;
  ts: number;
  type:
    | "step_start"
    | "step_progress"
    | "step_done"
    | "step_failed"
    | "done"
    | "stream_end";
  step: StepName | null;
  payload: Record<string, unknown>;
}

export interface RunSummary {
  id: string;
  started_at: number;
  finished_at: number | null;
  status: "running" | "succeeded" | "failed" | "cancelled";
  args: Record<string, unknown>;
  exit_error: string | null;
  duration_ms: number | null;
}

export interface ArtifactMeta {
  path: string;
  exists: boolean;
  size?: number;
  mtime?: number;
  n_items?: number;
}

export interface MsgSpan {
  min_ts: string | null;
  max_ts: string | null;
  n_msgs: number;
}

export interface PipelineStatus {
  persona_id: string;
  raws: ArtifactMeta[];
  artifacts: Record<string, ArtifactMeta>;
  msg_span: MsgSpan | null;
}

export interface LlmCallsTotal {
  calls: number;
  cache_hit: number;
  cost_usd: number;
  prompt_tokens: number;
  completion_tokens: number;
  avg_latency_ms: number;
}

export interface LlmCallsBucket extends LlmCallsTotal {
  key: string;
}

export interface LlmCallsResp {
  persona_id: string;
  since: string;
  group_by: "model" | "prompt_version" | "day";
  total: LlmCallsTotal;
  buckets: LlmCallsBucket[];
}

export interface EvalRunSummary {
  file: string;
  ts: string | null;
  git_commit: string | null;
  model: string | null;
  prompt_version: string | null;
  n: number | null;
  metrics: {
    n: number;
    accuracy: number;
    tool_recall: number | null;
    hallucination_rate: number;
    correct: number;
    tool_eligible: number;
    tool_hit: number;
    hallucinated: number;
    composite_n?: number;
    composite_correct?: number;
    composite_accuracy?: number | null;
    by_category?: Record<string, unknown>;
  };
}

export interface TriggerRunBody {
  from_step?: StepName;
  workers?: number;
  skip_vector?: boolean;
  rebuild_l5_core?: boolean;
  force_rebuild?: boolean;
  allow_test?: boolean;
}

// ============================================================
// fetch wrappers
// ============================================================

async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(`${API_BASE}${path}`, { credentials: "include" });
  if (!r.ok) {
    const text = await r.text().catch(() => "");
    throw new Error(`GET ${path} → ${r.status}: ${text.slice(0, 200)}`);
  }
  return r.json() as Promise<T>;
}

export async function fetchStatus(): Promise<PipelineStatus> {
  return getJson<PipelineStatus>("/api/pipeline/status");
}

export async function fetchRuns(limit = 20): Promise<{ persona_id: string; runs: RunSummary[] }> {
  return getJson(`/api/pipeline/runs?limit=${limit}`);
}

export async function fetchRun(runId: string): Promise<{ persona_id: string; run: RunSummary }> {
  return getJson(`/api/pipeline/runs/${runId}`);
}

export async function fetchLlmCalls(params: {
  since?: string;
  group_by?: "model" | "prompt_version" | "day";
}): Promise<LlmCallsResp> {
  const q = new URLSearchParams();
  if (params.since) q.set("since", params.since);
  if (params.group_by) q.set("group_by", params.group_by);
  const qs = q.toString();
  return getJson(`/api/llm-calls${qs ? `?${qs}` : ""}`);
}

export async function fetchEvals(limit = 50): Promise<{ runs: EvalRunSummary[] }> {
  return getJson(`/api/evals?limit=${limit}`);
}

export async function triggerRun(body: TriggerRunBody): Promise<{ run_id: string; persona_id: string }> {
  const r = await fetch(`${API_BASE}/api/pipeline/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const text = await r.text().catch(() => "");
    throw new Error(`POST /api/pipeline/runs → ${r.status}: ${text}`);
  }
  return r.json();
}

// ============================================================
// SSE helper：用 EventSource 监听 run 事件
// ============================================================

export interface SseHandle {
  close: () => void;
}

export function subscribeRunEvents(
  runId: string,
  onEvent: (ev: PipelineEvent) => void,
  onClose?: () => void,
): SseHandle {
  const url = `${API_BASE}/api/pipeline/runs/${runId}/sse`;
  // P3-1：跨源时（如 dev 5173 → 8787）必须显式 withCredentials，cookie 才会带上
  const es = new EventSource(url, { withCredentials: true });
  es.onmessage = (e) => {
    try {
      const ev = JSON.parse(e.data) as PipelineEvent;
      onEvent(ev);
      if (ev.type === "stream_end") {
        es.close();
        onClose?.();
      }
    } catch {
      /* ignore malformed */
    }
  };
  es.onerror = () => {
    es.close();
    onClose?.();
  };
  return {
    close: () => {
      es.close();
    },
  };
}
