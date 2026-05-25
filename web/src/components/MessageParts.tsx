import { useState, type FC } from "react";
import { MessagePrimitive } from "@assistant-ui/react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ListChecks,
  Wrench,
} from "lucide-react";

import { MarkdownText } from "./markdown";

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

const ReasoningBlock: FC<{ text: string; running: boolean }> = ({ text, running }) => {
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

interface ToolCallPart {
  type: "tool-call";
  toolCallId: string;
  toolName: string;
  args?: Record<string, unknown>;
  result?: unknown;
  status?: { type: "running" | "complete" | "incomplete" };
}

interface PlanStepShape {
  tool?: unknown;
  why?: unknown;
}

const PlanBlock: FC<{ part: ToolCallPart }> = ({ part }) => {
  const [open, setOpen] = useState(false);
  const args = (part.args ?? {}) as { goal?: unknown; steps?: unknown };
  const goal = typeof args.goal === "string" ? args.goal : "";
  const steps = Array.isArray(args.steps) ? (args.steps as PlanStepShape[]) : [];
  return (
    <div className="my-2 rounded-lg border border-sky-500/30 bg-sky-500/5">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-3 py-1.5 text-xs text-sky-300/90"
      >
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        <ListChecks className="size-3" />
        <span className="font-medium">检索计划</span>
        <span className="truncate text-[11px] text-sky-200/70">{goal}</span>
        <span className="ml-auto text-[10px] opacity-70">{steps.length} 步</span>
      </button>
      {open && (
        <ol className="space-y-1.5 px-3 pb-3 pt-1 text-[11px] text-foreground/80">
          {steps.map((s, i) => (
            <li key={i} className="flex gap-2">
              <span className="shrink-0 text-sky-300/70">{i + 1}.</span>
              <div className="space-y-0.5">
                <div>
                  <span className="rounded bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-200">
                    {typeof s.tool === "string" ? s.tool : "?"}
                  </span>
                </div>
                <div className="text-foreground/70">
                  {typeof s.why === "string" ? s.why : ""}
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
};

const SelfCheckBlock: FC<{ part: ToolCallPart }> = ({ part }) => {
  const args = (part.args ?? {}) as {
    evidence_cited?: unknown;
    missing_info?: unknown;
  };
  const result = (part.result ?? {}) as { ok?: unknown; advice?: unknown; next?: unknown };
  const running = part.result === undefined;
  const ok = typeof result.ok === "boolean" ? result.ok : Boolean(args.evidence_cited);
  const advice =
    (typeof result.advice === "string" && result.advice) ||
    (typeof result.next === "string" && result.next) ||
    (typeof args.missing_info === "string" && args.missing_info) ||
    "";
  const colorBorder = running
    ? "border-muted-foreground/30"
    : ok
      ? "border-emerald-500/30"
      : "border-amber-500/40";
  const colorBg = running
    ? "bg-muted/30"
    : ok
      ? "bg-emerald-500/5"
      : "bg-amber-500/10";
  const colorText = running
    ? "text-muted-foreground"
    : ok
      ? "text-emerald-300/90"
      : "text-amber-300/90";
  return (
    <div className={`my-2 rounded-lg border ${colorBorder} ${colorBg}`}>
      <div className={`flex items-center gap-2 px-3 py-1.5 text-xs ${colorText}`}>
        {running ? (
          <Wrench className="size-3" />
        ) : ok ? (
          <CheckCircle2 className="size-3" />
        ) : (
          <AlertTriangle className="size-3" />
        )}
        <span className="font-medium">回答前自检</span>
        <span className="text-[11px] opacity-80">
          {running ? "判断中…" : ok ? "证据充分" : "需要补充"}
        </span>
        {advice && !running && (
          <span className="ml-2 truncate text-[11px] text-foreground/70">· {advice}</span>
        )}
      </div>
    </div>
  );
};

const ToolCallBlock: FC<{ part: ToolCallPart }> = ({ part }) => {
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

export const AssistantPending: FC = () => (
  <div className="flex items-center gap-2 py-0.5 text-xs text-muted-foreground">
    <span className="flex gap-1">
      <span className="size-1.5 animate-bounce rounded-full bg-muted-foreground/70 [animation-delay:-0.3s]" />
      <span className="size-1.5 animate-bounce rounded-full bg-muted-foreground/70 [animation-delay:-0.15s]" />
      <span className="size-1.5 animate-bounce rounded-full bg-muted-foreground/70" />
    </span>
    <span>思考中…</span>
  </div>
);

export const AssistantParts: FC = () => {
  return (
    <MessagePrimitive.Parts>
      {({ part }) => {
        if (part.type === "text") return <MarkdownText />;
        if (part.type === "reasoning") {
          const p = part as { text: string; status?: { type: string } };
          return (
            <ReasoningBlock
              text={p.text}
              running={p.status?.type === "running"}
            />
          );
        }
        if (part.type === "tool-call") {
          const tc = part as unknown as ToolCallPart;
          if (tc.toolName === "make_plan") return <PlanBlock part={tc} />;
          if (tc.toolName === "self_check") return <SelfCheckBlock part={tc} />;
          return <ToolCallBlock part={tc} />;
        }
        return null;
      }}
    </MessagePrimitive.Parts>
  );
};

export const UserParts: FC = () => (
  <MessagePrimitive.Parts>
    {({ part }) => {
      if (part.type === "text") {
        return (
          <span className="whitespace-pre-wrap">{(part as { text: string }).text}</span>
        );
      }
      return null;
    }}
  </MessagePrimitive.Parts>
);
