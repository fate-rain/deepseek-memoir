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
  | { type: "done" }
  | { type: "max_rounds_exceeded" }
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

/** 三视角：p1 / p2 / objective。 */
export type Viewpoint = "p1" | "p2" | "objective";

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
}
