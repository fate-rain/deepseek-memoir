/** 共享的思考 / 工具展示块：顾问（MessageParts）与回复助手（ProcessTrace）复用。
 *
 * 这些块是纯展示组件（吃普通 props、自管折叠态），不依赖 assistant-ui runtime，
 * 故可同时被绑 runtime 的 AssistantParts 与不绑 runtime 的 ProcessTrace 使用。
 */

import { useState, type FC } from "react";
import { ChevronDown, ChevronRight, Wrench } from "lucide-react";

const TOOL_LABEL: Record<string, string> = {
  search_l1: "语义检索 · L1",
  query_sql: "DuckDB · SQL",
  get_window: "原始消息上下文",
  get_month_profile: "月度画像 · L3",
  get_week_profile: "周报 · L2",
  get_fact: "事实库 · 单条",
  list_facts: "事实库 · 列清单",
  make_plan: "检索计划",
  self_check: "回答前自检",
};

export interface ToolCallPart {
  type: "tool-call";
  toolCallId: string;
  toolName: string;
  args?: Record<string, unknown>;
  result?: unknown;
  status?: { type: "running" | "complete" | "incomplete" };
}

export const ReasoningBlock: FC<{ text: string; running: boolean }> = ({ text, running }) => {
  const [open, setOpen] = useState(false);
  return (
    <div className="my-2 rounded-lg border border-border bg-black/20">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-muted-foreground"
      >
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        <span>思考过程{running ? "（进行中…）" : ""}</span>
        <span className="ml-auto opacity-60">{text.length} 字</span>
      </button>
      {open && (
        <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap px-3 pb-3 text-[11px] leading-relaxed text-muted-foreground">
          {text}
        </pre>
      )}
    </div>
  );
};

export const ToolCallBlock: FC<{ part: ToolCallPart }> = ({ part }) => {
  const [open, setOpen] = useState(false);
  const running =
    part.result === undefined && (!part.status || part.status.type === "running");
  const label = TOOL_LABEL[part.toolName] ?? part.toolName;
  return (
    <div className="my-2 rounded-lg border border-yellow-500/30 bg-yellow-500/5">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-yellow-300/90"
      >
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        <Wrench className="size-3" />
        <span className="font-medium">{label}</span>
        <span className="ml-auto text-[10px] opacity-70">
          {running ? "执行中…" : "已完成"}
        </span>
      </button>
      {open && (
        <div className="space-y-2 px-3 pb-3">
          {part.args && Object.keys(part.args).length > 0 && (
            <div>
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
                参数
              </div>
              <pre className="mt-1 max-h-40 overflow-auto rounded bg-black/40 p-2 text-[11px] leading-relaxed text-foreground/90">
                {JSON.stringify(part.args, null, 2)}
              </pre>
            </div>
          )}
          {part.result !== undefined && (
            <div>
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
                返回
              </div>
              <pre className="mt-1 max-h-60 overflow-auto rounded bg-black/40 p-2 text-[11px] leading-relaxed text-foreground/90">
                {typeof part.result === "string"
                  ? part.result
                  : JSON.stringify(part.result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
