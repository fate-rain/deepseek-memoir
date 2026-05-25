import { useEffect, useRef, useState } from "react";
import { Eye, Play, RefreshCw, Square } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import {
  fetchRuns,
  subscribeRunEvents,
  triggerRun,
  type PipelineEvent,
  type RunSummary,
  type StepName,
  type TriggerRunBody,
} from "./api";

const STEP_LABELS: Record<StepName, string> = {
  preprocess: "1/10 预处理",
  l1: "2/10 L1 蒸馏",
  facts: "3/10 长期事实库",
  episodes: "4/10 时序图谱",
  l2: "5/10 L2 周聚合",
  l3: "6/10 L3 月聚合",
  l4: "7/10 L4 季度聚合",
  l5: "8/10 L5 全景档案",
  duckdb: "9/10 DuckDB 索引",
  vector: "10/10 向量索引",
};

const FROM_STEPS: StepName[] = [
  "preprocess",
  "l1",
  "facts",
  "episodes",
  "l2",
  "l3",
  "l4",
  "l5",
  "duckdb",
  "vector",
];

interface StepState {
  step: StepName;
  status: "running" | "done" | "failed";
  done: number;
  total: number;
  cache_hit: number;
  duration_ms?: number;
  error?: string;
}

function fmtTs(t: number | null): string {
  if (!t) return "-";
  return new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
}

function fmtDuration(ms?: number | null): string {
  if (ms == null) return "-";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.floor((ms % 60_000) / 1000);
  return `${m}m${s}s`;
}

function StatusBadge({ status }: { status: RunSummary["status"] }) {
  const variant = (
    {
      running: "info",
      succeeded: "success",
      failed: "destructive",
      cancelled: "secondary",
    } as const
  )[status];
  return <Badge variant={variant}>{status}</Badge>;
}

function StepProgress({ s }: { s: StepState }) {
  const pct = s.total > 0 ? Math.min(100, (s.done / s.total) * 100) : 0;
  // Progress 用 primary 色，failed 时换红色（通过 [&>*]:bg-destructive 改 indicator）
  const indicatorClass =
    s.status === "failed"
      ? "[&>*]:bg-destructive"
      : s.status === "done"
        ? "[&>*]:bg-emerald-500"
        : "";

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="font-mono text-foreground">{STEP_LABELS[s.step]}</span>
        <span className="text-muted-foreground">
          {s.status === "done" && <>done · 耗时 {fmtDuration(s.duration_ms)}</>}
          {s.status === "failed" && (
            <span className="text-destructive">{s.error ?? "failed"}</span>
          )}
          {s.status === "running" && (
            <>
              {s.total > 0 ? `${s.done}/${s.total}` : "running..."}
              {s.cache_hit > 0 ? ` · 缓存命中 ${s.cache_hit}` : ""}
            </>
          )}
        </span>
      </div>
      {s.total > 0 || s.status === "done" ? (
        <Progress value={s.status === "done" ? 100 : pct} className={indicatorClass} />
      ) : null}
    </div>
  );
}

export default function RunsTab() {
  const [body, setBody] = useState<TriggerRunBody>({
    from_step: "preprocess",
    workers: 8,
    skip_vector: false,
    rebuild_l5_core: false,
    force_rebuild: false,
    allow_test: false,
  });
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [steps, setSteps] = useState<StepState[]>([]);
  const [streamErr, setStreamErr] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const sseRef = useRef<{ close: () => void } | null>(null);

  const refreshRuns = () => {
    fetchRuns(20)
      .then((d) => setRuns(d.runs))
      .catch(() => {
        /* ignore */
      });
  };

  useEffect(() => {
    refreshRuns();
    const t = window.setInterval(refreshRuns, 5000);
    return () => window.clearInterval(t);
  }, []);

  const closeSse = () => {
    if (sseRef.current) {
      sseRef.current.close();
      sseRef.current = null;
    }
  };

  // 用户点「停止跟踪」：断流 + 清 UI（卡片消失 + 重置 steps）
  const stopTracking = () => {
    closeSse();
    setActiveRunId(null);
    setSteps([]);
  };

  useEffect(() => {
    return () => closeSse();
  }, []);

  const openSse = (runId: string) => {
    closeSse();
    setActiveRunId(runId);
    setSteps([]);
    setStreamErr(null);

    sseRef.current = subscribeRunEvents(
      runId,
      (ev) => handleEvent(ev),
      () => {
        sseRef.current = null;
        refreshRuns();
      },
    );
  };

  const handleEvent = (ev: PipelineEvent) => {
    if (ev.type === "stream_end") return;
    if (ev.type === "step_start" && ev.step) {
      setSteps((prev) => upsertStep(prev, ev.step!, { status: "running" }));
    } else if (ev.type === "step_progress" && ev.step) {
      const p = ev.payload as { done?: number; total?: number; cache_hit?: number };
      setSteps((prev) =>
        upsertStep(prev, ev.step!, {
          status: "running",
          done: p.done ?? 0,
          total: p.total ?? 0,
          cache_hit: p.cache_hit ?? 0,
        }),
      );
    } else if (ev.type === "step_done" && ev.step) {
      const p = ev.payload as { duration_ms?: number };
      setSteps((prev) =>
        upsertStep(prev, ev.step!, {
          status: "done",
          duration_ms: p.duration_ms,
        }),
      );
    } else if (ev.type === "step_failed" && ev.step) {
      const p = ev.payload as { error?: string };
      setSteps((prev) => upsertStep(prev, ev.step!, { status: "failed", error: p.error }));
    } else if (ev.type === "done") {
      const p = ev.payload as { error?: string; succeeded?: boolean };
      if (p.succeeded === false && p.error) setStreamErr(p.error);
    }
  };

  const onSubmit = async () => {
    setSubmitting(true);
    setStreamErr(null);
    try {
      const r = await triggerRun(body);
      refreshRuns();
      openSse(r.run_id);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStreamErr(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">触发新运行</CardTitle>
          <CardDescription className="text-xs">
            每个 persona 同时只允许一次运行；进度通过 SSE 实时推送。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="from-step">起始步骤</Label>
              <Select
                value={body.from_step}
                onValueChange={(v) =>
                  setBody({ ...body, from_step: v as StepName })
                }
              >
                <SelectTrigger id="from-step">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {FROM_STEPS.map((s) => (
                    <SelectItem key={s} value={s}>
                      {STEP_LABELS[s]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="workers">并发 workers</Label>
              <Input
                id="workers"
                type="number"
                min={1}
                max={32}
                value={body.workers}
                onChange={(e) =>
                  setBody({
                    ...body,
                    workers: Math.max(1, Number(e.target.value || 1)),
                  })
                }
                className="tabular-nums"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <CheckboxField
              id="rebuild_l5_core"
              checked={!!body.rebuild_l5_core}
              onChange={(v) => setBody({ ...body, rebuild_l5_core: v })}
              label="rebuild_l5_core"
              hint="强制重建 L5 长期稳定层"
            />
            <CheckboxField
              id="force_rebuild"
              checked={!!body.force_rebuild}
              onChange={(v) => setBody({ ...body, force_rebuild: v })}
              label="force_rebuild"
              hint="跳过 L2/L3/L4 业务级缓存"
            />
            <CheckboxField
              id="skip_vector"
              checked={!!body.skip_vector}
              onChange={(v) => setBody({ ...body, skip_vector: v })}
              label="skip_vector"
              hint="不建向量索引"
            />
            <CheckboxField
              id="allow_test"
              checked={!!body.allow_test}
              onChange={(v) => setBody({ ...body, allow_test: v })}
              label="allow_test"
              hint="改读 test_*.jsonl 而非 full_*.jsonl"
            />
          </div>

          <div className="flex items-center gap-3">
            <Button onClick={onSubmit} disabled={submitting} size="sm">
              <Play className="size-3.5" />
              {submitting ? "触发中..." : "触发运行"}
            </Button>
            {streamErr && (
              <span className="text-xs text-destructive">{streamErr}</span>
            )}
          </div>
        </CardContent>
      </Card>

      {activeRunId && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle className="text-sm">
                当前 run · <code className="text-xs">{activeRunId.slice(0, 8)}</code>
              </CardTitle>
              <CardDescription className="text-xs">实时事件流</CardDescription>
            </div>
            <Button variant="outline" size="sm" onClick={stopTracking}>
              <Square className="size-3" />
              停止跟踪
            </Button>
          </CardHeader>
          <CardContent>
            {steps.length === 0 ? (
              <div className="text-xs text-muted-foreground">等待事件...</div>
            ) : (
              <div className="space-y-3">
                {steps.map((s) => (
                  <StepProgress key={s.step} s={s} />
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm">历史运行（最近 20 条）</CardTitle>
          <Button variant="outline" size="sm" onClick={refreshRuns}>
            <RefreshCw className="size-3" />
            刷新
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>id</TableHead>
                <TableHead>开始</TableHead>
                <TableHead>结束</TableHead>
                <TableHead>状态</TableHead>
                <TableHead className="text-right">耗时</TableHead>
                <TableHead>参数</TableHead>
                <TableHead>操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.length === 0 ? (
                <TableRow>
                  <TableCell
                    colSpan={7}
                    className="py-6 text-center text-xs text-muted-foreground"
                  >
                    暂无历史运行
                  </TableCell>
                </TableRow>
              ) : (
                runs.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell className="font-mono text-[10px]">
                      {r.id.slice(0, 8)}
                    </TableCell>
                    <TableCell className="text-xs">{fmtTs(r.started_at)}</TableCell>
                    <TableCell className="text-xs">{fmtTs(r.finished_at)}</TableCell>
                    <TableCell>
                      <StatusBadge status={r.status} />
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {fmtDuration(r.duration_ms)}
                    </TableCell>
                    <TableCell className="font-mono text-[10px] text-muted-foreground">
                      {summarizeArgs(r.args)}
                    </TableCell>
                    <TableCell>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => openSse(r.id)}
                      >
                        <Eye className="size-3" />
                        查看
                      </Button>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

function CheckboxField({
  id,
  checked,
  onChange,
  label,
  hint,
}: {
  id: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  hint: string;
}) {
  return (
    <label
      htmlFor={id}
      className="flex cursor-pointer items-start gap-2 rounded-md border border-border bg-card/40 p-2.5 transition-colors hover:border-primary/50"
    >
      <Checkbox
        id={id}
        checked={checked}
        onCheckedChange={(v) => onChange(v === true)}
        className="mt-0.5"
      />
      <div className="space-y-0.5 text-left">
        <div className="font-mono text-xs text-foreground">{label}</div>
        <div className="text-[10px] text-muted-foreground">{hint}</div>
      </div>
    </label>
  );
}

function upsertStep(
  prev: StepState[],
  step: StepName,
  patch: Partial<StepState>,
): StepState[] {
  const idx = prev.findIndex((s) => s.step === step);
  if (idx === -1) {
    return [
      ...prev,
      {
        step,
        status: "running",
        done: 0,
        total: 0,
        cache_hit: 0,
        ...patch,
      },
    ];
  }
  const next = prev.slice();
  next[idx] = { ...next[idx], ...patch };
  return next;
}

function summarizeArgs(args: Record<string, unknown>): string {
  const parts: string[] = [];
  if (args.from_step && args.from_step !== "preprocess") parts.push(`from=${args.from_step}`);
  if (args.workers && args.workers !== 8) parts.push(`w=${args.workers}`);
  if (args.rebuild_l5_core) parts.push("rebuild-l5");
  if (args.force_rebuild) parts.push("force");
  if (args.skip_vector) parts.push("no-vec");
  if (args.allow_test) parts.push("test");
  return parts.length ? parts.join(" · ") : "default";
}
