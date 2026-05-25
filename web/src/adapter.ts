/** Custom ChatModelAdapter：维护一份 DeepSeek 原生消息历史，避免 reasoning/tool 丢失。
 *
 * - 用户提问时，从 assistant-ui 的 messages 取最后一条 user 文本，append 到 rawHistory
 * - POST /api/chat with rawHistory，订阅 SSE 事件
 * - 增量更新 content parts（text / reasoning / tool-call）并 yield 完整 content 数组
 * - 收到 assistant_message / tool_message 事件时，append 到 rawHistory
 */

import type { ChatModelAdapter, ChatModelRunResult } from "@assistant-ui/react";

import { API_BASE } from "./config";
import type { RawMessage, ServerEvent, Viewpoint } from "./types";
import { postSseStream } from "./sse";

interface AdapterOptions {
  /** 当前会话的 DeepSeek 原生消息历史。 */
  rawHistory: { current: RawMessage[] };
  /** 当前对话视角（p1 / p2 / objective），通过 ref 实时读以避免 stale closure。 */
  viewpoint: { current: Viewpoint };
  /** reset 按钮触发：把 ref 清空。 */
  onReset?: () => void;
}

function lastUserText(
  messages: Parameters<ChatModelAdapter["run"]>[0]["messages"],
): string {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.role !== "user") continue;
    if (typeof m.content === "string") return m.content;
    const text = m.content
      ?.map((p) => (p.type === "text" ? p.text : ""))
      .filter(Boolean)
      .join("\n");
    return text ?? "";
  }
  return "";
}

type UiPart =
  | { type: "reasoning"; text: string }
  | { type: "text"; text: string }
  | {
      type: "tool-call";
      toolCallId: string;
      toolName: string;
      args: Record<string, unknown>;
      argsText: string;
      result?: unknown;
    };

export function createChatAdapter(opts: AdapterOptions): ChatModelAdapter {
  const { rawHistory, viewpoint } = opts;

  return {
    async *run({ messages, abortSignal }) {
      const userText = lastUserText(messages);
      if (userText) {
        const last = rawHistory.current[rawHistory.current.length - 1];
        if (!last || last.role !== "user" || last.content !== userText) {
          rawHistory.current.push({ role: "user", content: userText });
        }
      }

      const parts: UiPart[] = [];
      let reasoningPart: { type: "reasoning"; text: string } | null = null;
      let textPart: { type: "text"; text: string } | null = null;
      let lastKind: "reasoning" | "text" | "tool" | null = null;
      const toolCallMap = new Map<
        string,
        Extract<UiPart, { type: "tool-call" }>
      >();
      let dirty = false;
      let pendingError: Error | null = null;
      let resolveTick: (() => void) | null = null;
      let streamDone = false;

      const tick = () => {
        if (resolveTick) {
          const r = resolveTick;
          resolveTick = null;
          r();
        }
      };

      const handleEvent = (ev: ServerEvent) => {
        switch (ev.type) {
          case "reasoning_delta": {
            if (lastKind !== "reasoning" || !reasoningPart) {
              reasoningPart = { type: "reasoning", text: "" };
              parts.push(reasoningPart);
              textPart = null;
            }
            reasoningPart.text += ev.text;
            lastKind = "reasoning";
            dirty = true;
            tick();
            break;
          }
          case "text_delta": {
            if (lastKind !== "text" || !textPart) {
              textPart = { type: "text", text: "" };
              parts.push(textPart);
              reasoningPart = null;
            }
            textPart.text += ev.text;
            lastKind = "text";
            dirty = true;
            tick();
            break;
          }
          case "tool_call": {
            const args = ev.args ?? {};
            const tc: Extract<UiPart, { type: "tool-call" }> = {
              type: "tool-call",
              toolCallId: ev.id,
              toolName: ev.name,
              args,
              argsText: JSON.stringify(args),
            };
            toolCallMap.set(ev.id, tc);
            parts.push(tc);
            reasoningPart = null;
            textPart = null;
            lastKind = "tool";
            dirty = true;
            tick();
            break;
          }
          case "tool_result": {
            const tc = toolCallMap.get(ev.id);
            if (tc) {
              tc.result = tryParseJSON(ev.result);
              dirty = true;
              tick();
            }
            break;
          }
          case "assistant_message": {
            rawHistory.current.push(ev.message);
            break;
          }
          case "tool_message": {
            rawHistory.current.push(ev.message);
            break;
          }
          case "max_rounds_exceeded": {
            parts.push({ type: "text", text: "\n\n[工具调用次数超限]" });
            dirty = true;
            tick();
            break;
          }
          case "plan":
          case "reflection":
            // P1-4：plan / reflection 事件由对应的 tool-call (make_plan / self_check)
            // 通道天然承载渲染所需数据，这里仅为 SSE 协议完整性占位
            // （未来若想脱离 tool 通道独立渲染，可在此 push 新 UiPart 类型）
            break;
          case "error": {
            pendingError = new Error(ev.message);
            tick();
            break;
          }
          case "done":
          default:
            break;
        }
      };

      const emit = (): ChatModelRunResult => ({
        content: parts.map((p) => ({ ...p })) as ChatModelRunResult["content"],
      });

      const streamPromise = postSseStream({
        url: `${API_BASE}/api/chat`,
        body: {
          messages: rawHistory.current,
          self: viewpoint.current,
        },
        signal: abortSignal,
        onEvent: handleEvent,
      })
        .catch((e) => {
          pendingError = e instanceof Error ? e : new Error(String(e));
        })
        .finally(() => {
          streamDone = true;
          tick();
        });

      while (!streamDone) {
        if (dirty) {
          dirty = false;
          yield emit();
        }
        if (streamDone) break;
        await new Promise<void>((res) => {
          resolveTick = res;
        });
      }
      await streamPromise;
      if (dirty) yield emit();
      if (pendingError) throw pendingError;
    },
  };
}

function tryParseJSON(s: string): unknown {
  try {
    return JSON.parse(s);
  } catch {
    return s;
  }
}
