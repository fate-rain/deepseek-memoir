/** 后端 SSE 事件协议（与 analyzer/agent.py 保持一致）。 */

export type ServerEvent =
  | { type: "reasoning_delta"; text: string }
  | { type: "text_delta"; text: string }
  | { type: "assistant_message"; message: RawAssistantMessage }
  | { type: "tool_call"; id: string; name: string; args: Record<string, unknown> }
  | { type: "tool_result"; id: string; name: string; result: string }
  | { type: "tool_message"; message: RawToolMessage }
  | { type: "plan"; id: string; goal: string; steps: PlanStep[] }
  | { type: "reflection"; id: string; ok: boolean; advice: string }
  | {
      type: "model_progress";
      pct: number;
      downloaded_mb?: number;
      total_mb?: number;
      done?: boolean;
      failed?: boolean;
      message?: string;
    }
  | { type: "done" }
  | { type: "suggestions"; items: string[] }
  | { type: "max_rounds_exceeded" }
  // 顾问会话懒创建：无 thread_id 提问时服务端建库后回发，供前端回填 activeThreadId
  | { type: "thread_created"; id: number; title: string; viewpoint: Viewpoint }
  | { type: "error"; message: string };

/** P1-4：make_plan 工具上报的检索计划单步。 */
export interface PlanStep {
  tool: string;
  why: string;
}

/** 后端期待的 DeepSeek 风格消息（直接回传，避免 thinking/tool_call 信息丢失）。 */
export type RawMessage = RawUserMessage | RawAssistantMessage | RawToolMessage;

export interface RawUserMessage {
  role: "user";
  content: string;
}

export interface RawAssistantMessage {
  role: "assistant";
  content: string;
  reasoning_content?: string;
  tool_calls?: Array<{
    id: string;
    type: "function";
    function: { name: string; arguments: string };
  }>;
}

export interface RawToolMessage {
  role: "tool";
  tool_call_id: string;
  content: string;
}

/** 回复助手：单条候选回复。 */
export interface ReplyItem {
  text: string;
  tone: string;
  why: string;
  /** 连发气泡：拆成多条小消息发送（>=2 条时存在）。 */
  bubbles?: string[];
}

/** 全场景军师：一条可选的聊天路线（策略方向，非单句话术）。 */
export interface ChatRoute {
  id: string;
  title: string;
  direction: string;
  why: string;
  risk: string;
  /** 一句贴本人语气的示范开口（可选，可直接复制）。 */
  sample?: string;
}

/** L3-v2：一条战略分支（route 身份 + 它自己的军师主线 thread）。 */
export interface BranchMeta {
  id: string;
  title: string;
  direction: string;
  risk: string;
  thread: string;
}

/** 全场景军师：深度判读结果。 */
export interface SceneAnalysis {
  read: string;
  signals: string[];
  pitfalls: string[];
}

/** 回复助手 SSE 事件族（独立于 ServerEvent；items 是对象而非字符串）。 */
export type ReplyDepth = "l5" | "facts" | "tools";

/** 回复助手 L1：一个并发会话的元信息。 */
export interface SessionMeta {
  talker: string;
  persona: string;
  display_name: string;
  /** v2：恢复的分支集合 + 当前 HEAD（替换原 coach）。 */
  head?: string;
  branches?: BranchMeta[];
  /** 长期目标（北极星，与分支正交）；恢复回显用。 */
  goal?: string;
}

export type AssistEvent =
  | {
      type: "ready";
      depth: ReplyDepth;
      window_hours: number;
      sessions?: SessionMeta[];
      persona?: string;
    }
  | {
      type: "message";
      text: string;
      timestamp?: number | null;
      rawid?: string | null;
      talker?: string;
    }
  | { type: "thinking"; turn_id?: number; talker?: string }
  // 思考执行过程事件（自动流带 talker+turn_id；opener/analyze 单请求可不带）
  | { type: "reasoning_delta"; text: string; turn_id?: number; talker?: string }
  | {
      type: "tool_call";
      id: string;
      name: string;
      args?: Record<string, unknown>;
      turn_id?: number;
      talker?: string;
    }
  | {
      type: "tool_result";
      id: string;
      name: string;
      result: string;
      turn_id?: number;
      talker?: string;
    }
  | { type: "reply_item"; item: ReplyItem; turn_id?: number; talker?: string }
  | { type: "coach"; text: string; turn_id?: number; talker?: string }
  | {
      type: "suggestions";
      items: ReplyItem[];
      coach?: string;
      depth?: ReplyDepth;
      window_hours?: number;
      turn_id?: number;
      talker?: string;
      /** 历史归档行 id（写库成功才带，供复制上报把手）。 */
      history_id?: number;
      /** L2：reply=对方收尾的候选回复；followup=我方收尾后的军师点评+接话；opener=主动起话头。 */
      kind?: "reply" | "followup" | "opener";
    }
  // 深度分析收尾（/analyze SSE）：过程事件流完后一次性给判读 + 路线
  | { type: "analysis"; talker?: string; analysis: SceneAnalysis; routes: ChatRoute[] }
  | { type: "error"; message: string };

/** 三视角：p1 / p2 / objective。 */
export type Viewpoint = "p1" | "p2" | "objective";

/** 顾问持久化会话的列表元信息（不含 messages）。 */
export interface ChatThreadMeta {
  id: number;
  viewpoint: Viewpoint;
  title: string;
  created_at: number;
  updated_at: number;
}

/** 顾问持久化会话详情（含整段 rawHistory）。 */
export interface ChatThreadDetail extends ChatThreadMeta {
  messages: RawMessage[];
}

export interface Member {
  id: string;
  name: string;
  avatar: string;
}

export interface MetaResp {
  persona_id: string;
  display_name: string;
  has_l5: boolean;
  l5_mtime: number | null;
  members: { p1: Member; p2: Member } | null;
  viewpoints: Viewpoint[];
  default_viewpoint: Viewpoint;
  llm_key_configured?: boolean;
  llm_key_env?: string;
}
