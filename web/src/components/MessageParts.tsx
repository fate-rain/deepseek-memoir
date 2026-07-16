import { useState, type FC } from "react";
import { MessagePrimitive } from "@assistant-ui/react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  ListChecks,
  Wrench,
} from "lucide-react";

import { MarkdownText } from "./markdown";
import { Progress } from "./ui/progress";
import { ReasoningBlock, ToolCallBlock, type ToolCallPart } from "./trace/blocks";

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
        {open ? (
          <ChevronDown className="size-3 shrink-0" />
        ) : (
          <ChevronRight className="size-3 shrink-0" />
        )}
        <ListChecks className="size-3 shrink-0" />
        <span className="shrink-0 whitespace-nowrap font-medium">检索计划</span>
        <span className="min-w-0 flex-1 truncate text-[11px] text-sky-200/70">{goal}</span>
        <span className="shrink-0 whitespace-nowrap text-[10px] opacity-70">
          {steps.length} 步
        </span>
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
          <Wrench className="size-3 shrink-0" />
        ) : ok ? (
          <CheckCircle2 className="size-3 shrink-0" />
        ) : (
          <AlertTriangle className="size-3 shrink-0" />
        )}
        <span className="shrink-0 whitespace-nowrap font-medium">回答前自检</span>
        <span className="shrink-0 whitespace-nowrap text-[11px] opacity-80">
          {running ? "判断中…" : ok ? "证据充分" : "需要补充"}
        </span>
        {advice && !running && (
          <span className="min-w-0 flex-1 truncate text-[11px] text-foreground/70">
            · {advice}
          </span>
        )}
      </div>
    </div>
  );
};

const MODEL_DOWNLOAD_TOOL = "__model_download__";

const ModelProgressBlock: FC<{ part: ToolCallPart }> = ({ part }) => {
  const a = (part.args ?? {}) as {
    pct?: unknown;
    downloaded_mb?: unknown;
    total_mb?: unknown;
    done?: unknown;
    failed?: unknown;
    message?: unknown;
  };
  const pct = typeof a.pct === "number" ? a.pct : 0;
  const downloadedMb = typeof a.downloaded_mb === "number" ? a.downloaded_mb : undefined;
  const totalMb = typeof a.total_mb === "number" ? a.total_mb : undefined;
  const done = a.done === true;
  const failed = a.failed === true;
  const message = typeof a.message === "string" ? a.message : undefined;
  const colorBorder = failed
    ? "border-amber-500/40"
    : done
      ? "border-emerald-500/30"
      : "border-sky-500/30";
  const colorBg = failed
    ? "bg-amber-500/10"
    : done
      ? "bg-emerald-500/5"
      : "bg-sky-500/5";
  const colorText = failed
    ? "text-amber-300/90"
    : done
      ? "text-emerald-300/90"
      : "text-sky-300/90";
  return (
    <div className={`my-2 rounded-lg border ${colorBorder} ${colorBg} px-3 py-2`}>
      <div className={`flex items-center gap-2 text-xs ${colorText}`}>
        {failed ? (
          <AlertTriangle className="size-3" />
        ) : done ? (
          <CheckCircle2 className="size-3" />
        ) : (
          <Download className="size-3 animate-pulse" />
        )}
        <span className="font-medium">
          {message ?? "正在下载向量模型（仅首次）"}
        </span>
        {!failed && <span className="ml-auto tabular-nums opacity-80">{pct}%</span>}
      </div>
      {!failed && (
        <div className="mt-2">
          <Progress value={pct} className="h-1.5" />
          {totalMb ? (
            <div className="mt-1 text-[10px] text-muted-foreground">
              {(downloadedMb ?? 0).toFixed(0)} / {totalMb} MB
            </div>
          ) : null}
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
          if (tc.toolName === MODEL_DOWNLOAD_TOOL) return <ModelProgressBlock part={tc} />;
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
