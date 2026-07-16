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
  | "pull"
  | "merge"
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
  can_sync: boolean;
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

export type RunMode = "rerun" | "sync";

export interface TriggerRunBody {
  mode?: RunMode;
  from_step?: StepName;
  workers?: number;
  skip_vector?: boolean;
  rebuild_l5_core?: boolean;
  force_rebuild?: boolean;
  allow_test?: boolean;
}

export interface EvalJob {
  status: "idle" | "running" | "succeeded" | "failed";
  persona_id: string | null;
  done: number;
  total: number;
  error: string | null;
  result_file: string | null;
  started_at: number | null;
  finished_at: number | null;
}

export interface TriggerEvalBody {
  workers?: number;
  limit?: number | null;
  category?: string | null;
}

// ---- 数据集在线查看（/api/pipeline/preview/*）----

export interface MsgRow {
  ts: number;
  dt: string;
  who: string;
  type: number;
  text: string | null;
  msg_id: string | null;
  reply_to: string | null;
}

export interface MsgsPreview {
  persona_id: string;
  total: number;
  offset: number;
  limit: number;
  rows: MsgRow[];
}

export interface PagedItems {
  persona_id: string;
  total: number;
  offset: number;
  limit: number;
  items: Record<string, unknown>[];
}

/** L1 与 chunks 均为「后端分页 + JSON 条目」同构结构。 */
export type L1Preview = PagedItems;
export type ChunksPreview = PagedItems;

export type LayerName = "l2" | "l3" | "l4";

export interface LayerPreview {
  persona_id: string;
  name: LayerName;
  items: Record<string, unknown>[];
}

export interface L5Preview {
  persona_id: string;
  full: string | null;
  core: string | null;
  dynamic: string | null;
}

// ============================================================
// fetch wrappers
// ============================================================

/** 给路径拼上 `?persona=`（admin 端点统一支持）。 */
function withPersona(path: string, persona: string, extra?: Record<string, string>): string {
  const q = new URLSearchParams({ persona, ...(extra ?? {}) });
  return `${path}?${q.toString()}`;
}

async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(`${API_BASE}${path}`, { credentials: "include" });
  if (!r.ok) {
    const text = await r.text().catch(() => "");
    throw new Error(`GET ${path} → ${r.status}: ${text.slice(0, 200)}`);
  }
  return r.json() as Promise<T>;
}

async function sendJson<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(`${API_BASE}${path}`, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    credentials: "include",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let detail: string;
    try {
      detail = ((await r.json()) as { detail?: string }).detail ?? "";
    } catch {
      detail = await r.text().catch(() => "");
    }
    throw new Error(`${method} ${path} → ${r.status}: ${detail.slice(0, 200)}`);
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

export async function fetchStatus(persona: string): Promise<PipelineStatus> {
  return getJson<PipelineStatus>(withPersona("/api/pipeline/status", persona));
}

export async function fetchRuns(
  persona: string,
  limit = 20,
): Promise<{ persona_id: string; runs: RunSummary[] }> {
  return getJson(withPersona("/api/pipeline/runs", persona, { limit: String(limit) }));
}

export async function fetchRun(
  persona: string,
  runId: string,
): Promise<{ persona_id: string; run: RunSummary }> {
  return getJson(withPersona(`/api/pipeline/runs/${runId}`, persona));
}

export async function triggerRun(
  persona: string,
  body: TriggerRunBody,
): Promise<{ run_id: string; persona_id: string }> {
  return sendJson("POST", withPersona("/api/pipeline/runs", persona), body);
}

export async function cancelRun(
  persona: string,
  runId: string,
): Promise<{ ok: true; run_id: string }> {
  return sendJson("DELETE", withPersona(`/api/pipeline/runs/${runId}`, persona));
}

export async function fetchEvals(limit = 50): Promise<{ runs: EvalRunSummary[] }> {
  return getJson(`/api/evals?limit=${limit}`);
}

export async function triggerEval(
  persona: string,
  body: TriggerEvalBody = {},
): Promise<EvalJob> {
  return sendJson("POST", withPersona("/api/evals", persona), body);
}

export async function fetchEvalJob(): Promise<EvalJob> {
  return getJson("/api/evals/job");
}

// ---- 数据集在线查看 ----

export async function fetchMsgs(
  persona: string,
  offset: number,
  limit: number,
): Promise<MsgsPreview> {
  return getJson(
    withPersona("/api/pipeline/preview/msgs", persona, {
      offset: String(offset),
      limit: String(limit),
    }),
  );
}

export async function fetchL1(
  persona: string,
  offset: number,
  limit: number,
): Promise<L1Preview> {
  return getJson(
    withPersona("/api/pipeline/preview/l1", persona, {
      offset: String(offset),
      limit: String(limit),
    }),
  );
}

export async function fetchChunks(
  persona: string,
  offset: number,
  limit: number,
): Promise<ChunksPreview> {
  return getJson(
    withPersona("/api/pipeline/preview/chunks", persona, {
      offset: String(offset),
      limit: String(limit),
    }),
  );
}

export async function fetchLayer(persona: string, name: LayerName): Promise<LayerPreview> {
  return getJson(withPersona(`/api/pipeline/preview/layer/${name}`, persona));
}

export async function fetchL5(persona: string): Promise<L5Preview> {
  return getJson(withPersona("/api/pipeline/preview/l5", persona));
}

// ============================================================
// SSE helper：用 EventSource 监听 run 事件
// ============================================================

export interface SseHandle {
  close: () => void;
}

export function subscribeRunEvents(
  persona: string,
  runId: string,
  onEvent: (ev: PipelineEvent) => void,
  onClose?: () => void,
): SseHandle {
  const url = `${API_BASE}${withPersona(`/api/pipeline/runs/${runId}/sse`, persona)}`;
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
