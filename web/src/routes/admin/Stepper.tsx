/** 流水线运行进度步骤条（垂直）。
 *
 * 把整条 pipeline 的 10 个 step 一次性铺出来，用状态点 + 连接线表达「走到哪了」，
 * 比只渲染已开始的 step（旧实现）更直观：未开始的灰、跑完的绿、当前的高亮带进度条。
 */
import { Ban, Check, Loader2, Minus, X } from "lucide-react";

import { Progress } from "@/components/ui/progress";
import { cn } from "@/lib/utils";

export type StepStatus =
  | "pending"
  | "running"
  | "done"
  | "failed"
  | "skipped"
  | "cancelled";

export interface StepView {
  key: string;
  label: string;
  status: StepStatus;
  done?: number;
  total?: number;
  cacheHit?: number;
  durationMs?: number;
  error?: string;
}

function fmtDuration(ms?: number): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.floor((ms % 60_000) / 1000);
  return `${m}m${s}s`;
}

function StatusDot({ status }: { status: StepStatus }) {
  const base =
    "flex size-6 shrink-0 items-center justify-center rounded-full border transition-colors";
  switch (status) {
    case "done":
      return (
        <span className={cn(base, "border-emerald-500/40 bg-emerald-500/15 text-emerald-500")}>
          <Check className="size-3.5" />
        </span>
      );
    case "running":
      return (
        <span className={cn(base, "border-primary/50 bg-primary/15 text-primary")}>
          <Loader2 className="size-3.5 animate-spin" />
        </span>
      );
    case "failed":
      return (
        <span className={cn(base, "border-destructive/50 bg-destructive/15 text-destructive")}>
          <X className="size-3.5" />
        </span>
      );
    case "cancelled":
      return (
        <span className={cn(base, "border-border bg-muted text-muted-foreground")}>
          <Ban className="size-3.5" />
        </span>
      );
    case "skipped":
      return (
        <span className={cn(base, "border-border bg-muted/50 text-muted-foreground")}>
          <Minus className="size-3.5" />
        </span>
      );
    default:
      return <span className={cn(base, "border-border bg-card text-muted-foreground")} />;
  }
}

function StepDetail({ s }: { s: StepView }) {
  if (s.status === "running") {
    const hasTotal = (s.total ?? 0) > 0;
    return (
      <span className="text-muted-foreground">
        {hasTotal ? `${s.done}/${s.total}` : "运行中…"}
        {s.cacheHit ? ` · 缓存命中 ${s.cacheHit}` : ""}
      </span>
    );
  }
  if (s.status === "done") {
    return <span className="text-muted-foreground">完成 · {fmtDuration(s.durationMs)}</span>;
  }
  if (s.status === "failed") {
    return <span className="text-destructive">{s.error ?? "失败"}</span>;
  }
  if (s.status === "cancelled") return <span className="text-muted-foreground">已取消</span>;
  if (s.status === "skipped") return <span className="text-muted-foreground">跳过</span>;
  return <span className="text-muted-foreground/60">等待</span>;
}

export function Stepper({ steps }: { steps: StepView[] }) {
  return (
    <ol className="space-y-0">
      {steps.map((s, i) => {
        const isLast = i === steps.length - 1;
        const pct = (s.total ?? 0) > 0 ? Math.min(100, ((s.done ?? 0) / s.total!) * 100) : 0;
        const isActive = s.status === "running" || s.status === "failed";
        return (
          <li key={s.key} className="relative flex gap-3 pb-4 last:pb-0">
            {/* 连接线 */}
            {!isLast && (
              <span
                className={cn(
                  "absolute left-3 top-6 h-full w-px -translate-x-1/2",
                  s.status === "done" ? "bg-emerald-500/40" : "bg-border",
                )}
              />
            )}
            <StatusDot status={s.status} />
            <div className="min-w-0 flex-1 pt-0.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span
                  className={cn(
                    "truncate font-medium",
                    isActive ? "text-foreground" : "text-muted-foreground",
                  )}
                >
                  {s.label}
                </span>
                <span className="shrink-0 tabular-nums">
                  <StepDetail s={s} />
                </span>
              </div>
              {s.status === "running" && (s.total ?? 0) > 0 && (
                <Progress value={pct} className="mt-1.5 h-1.5" />
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
