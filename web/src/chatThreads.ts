/** 顾问多会话历史：后端 /api/chat/threads* 的 fetch 封装 + rawHistory 反构。 */

import type { ThreadMessageLike } from "@assistant-ui/react";

import { API_BASE } from "./config";
import { shareHeaders } from "./auth/shareToken";
import type { ChatThreadDetail, ChatThreadMeta, RawMessage } from "./types";

function jsonHeaders(): HeadersInit {
  return { ...shareHeaders(), "Content-Type": "application/json" };
}

export async function listThreads(
  before?: number,
): Promise<{ threads: ChatThreadMeta[]; next_cursor: number | null }> {
  const url =
    `${API_BASE}/api/chat/threads?limit=50` +
    (before != null ? `&before=${before}` : "");
  const r = await fetch(url, { credentials: "include", headers: shareHeaders() });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as { threads: ChatThreadMeta[]; next_cursor: number | null };
}

export async function getThread(id: number): Promise<ChatThreadDetail> {
  const r = await fetch(`${API_BASE}/api/chat/threads/${id}`, {
    credentials: "include",
    headers: shareHeaders(),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as ChatThreadDetail;
}

export async function renameThread(id: number, title: string): Promise<void> {
  await fetch(`${API_BASE}/api/chat/threads/${id}`, {
    method: "PATCH",
    credentials: "include",
    headers: jsonHeaders(),
    body: JSON.stringify({ title }),
  });
}

export async function deleteThread(id: number): Promise<void> {
  await fetch(`${API_BASE}/api/chat/threads/${id}`, {
    method: "DELETE",
    credentials: "include",
    headers: shareHeaders(),
  });
}

function tryParseJSON(s: string): unknown {
  try {
    return JSON.parse(s);
  } catch {
    return s;
  }
}

/** DeepSeek 原生 rawHistory → assistant-ui 可 reset 种入的消息数组。
 *
 * 映射与 adapter.ts:handleEvent 产出的 UiPart 一一对应，保证旧消息与实时消息渲染一致：
 * - user → text part
 * - assistant → reasoning + text + tool-call parts（无结果）
 * - tool → 按 tool_call_id 把 content 作为 result 合并进对应 tool-call part
 */
export function rawToThreadMessages(raw: RawMessage[]): ThreadMessageLike[] {
  const out: ThreadMessageLike[] = [];
  // toolCallId → 对应 tool-call part（后续 tool 消息据此回填 result）
  const toolParts = new Map<string, { result?: unknown }>();

  for (const m of raw) {
    if (m.role === "user") {
      out.push({ role: "user", content: [{ type: "text", text: m.content }] });
    } else if (m.role === "assistant") {
      const parts: Array<Record<string, unknown>> = [];
      if (m.reasoning_content) {
        parts.push({ type: "reasoning", text: m.reasoning_content });
      }
      if (m.content) {
        parts.push({ type: "text", text: m.content });
      }
      for (const tc of m.tool_calls ?? []) {
        const argsText = tc.function.arguments || "{}";
        const part: Record<string, unknown> = {
          type: "tool-call",
          toolCallId: tc.id,
          toolName: tc.function.name,
          args: (tryParseJSON(argsText) as Record<string, unknown>) ?? {},
          argsText,
        };
        toolParts.set(tc.id, part as { result?: unknown });
        parts.push(part);
      }
      out.push({
        role: "assistant",
        content: parts as unknown as ThreadMessageLike["content"],
      });
    } else {
      // tool：把结果回填进对应 tool-call part
      const part = toolParts.get(m.tool_call_id);
      if (part) part.result = tryParseJSON(m.content);
    }
  }
  return out;
}
