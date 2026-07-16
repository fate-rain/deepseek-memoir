import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, Loader2, Play, RefreshCw, Settings2, Square, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  cancelRun,
  fetchRuns,
  fetchStatus,
  subscribeRunEvents,
  triggerRun,
  type PipelineEvent,
  type RunSummary,
  type StepName,
  type TriggerRunBody,
} from "./api";
import { EmptyRow, PanelBody, PanelHeader, SectionLabel } from "./components";
import { fmtDuration, fmtTs } from "./format";
import { usePersona } from "./persona";
import { Stepper, type StepStatus, type StepView } from "./Stepper";

// step 名称（不含编号）；编号在 buildStepViews 里按计划步骤动态计算（rerun 10 步 / sync 12 步）。
const STEP_LABELS: Record<StepName, string> = {
  pull: "拉取增量",
  merge: "合并入库",
  preprocess: "预处理",
  l1: "L1 蒸馏",
  facts: "长期事实库",
  episodes: "时序图谱",
  l2: "L2 周聚合",
  l3: "L3 月聚合",
  l4: "L4 季度聚合",
  l5: "L5 全景档案",
  duckdb: "DuckDB 索引",
  vector: "向量索引",
};

// 核心 10 步（用于「起始步骤」下拉 + rerun 模式的计划步骤）。
const STEP_ORDER: StepName[] = [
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

// sync 模式在核心 10 步前多两个前置步骤。
const SYNC_PRE_STEPS: StepName[] = ["pull", "merge"];

type RunStatus = RunSummary["status"];

interface StepEntry {
  status: "running" | "done" | "failed";
  done: number;
  total: number;
  cacheHit: number;
  durationMs?: number;
  error?: string;
}

interface ActiveRun {
  id: string;
  args: Record<string, unknown>;
}

function plannedSteps(args: Record<string, unknown>): StepName[] {
  const isSync = args.mode === "sync";
  // sync 恒从 preprocess 起（新增量必须重新切片）；rerun 允许自定义起始步骤。
  const from = (isSync ? "preprocess" : (args.from_step as StepName)) || "preprocess";
  const fromIdx = STEP_ORDER.indexOf(from);
  let steps = STEP_ORDER.slice(fromIdx >= 0 ? fromIdx : 0);
  if (args.skip_vector) steps = steps.filter((s) => s !== "vector");
  return isSync ? [...SYNC_PRE_STEPS, ...steps] : steps;
}

/** 把事件累积出的 stepEntries + 计划步骤 + run 终态，铺成 Stepper 需要的视图。 */
function buildStepViews(
  planned: StepName[],
  entries: Record<string, StepEntry>,
  runStatus: RunStatus | "running",
): StepView[] {
  // 已有事件的最大步骤下标——之前的步骤即便没收到 step_done 也按已完成推断。
  let maxIdx = -1;
  planned.forEach((s, i) => {
    if (entries[s]) maxIdx = Math.max(maxIdx, i);
  });

  return planned.map((s, i) => {
    const e = entries[s];
    let status: StepStatus;
    if (e) {
      if (e.status === "running") {
        status =
          runStatus === "cancelled"
            ? "cancelled"
            : runStatus === "succeeded"
              ? "done"
              : "running";
      } else {
        status = e.status;
      }
    } else if (i < maxIdx) {
      status = "done";
    } else if (runStatus === "cancelled") {
      status = "skipped";
    } else if (runStatus === "failed") {
      status = "skipped";
    } else if (runStatus === "succeeded") {
      // 成功但该步无事件：sync 无新消息时 merge 及后续 10 步被跳过。
      status = "skipped";
    } else {
      status = "pending";
    }
    const total = planned.length;
    return {
      key: s,
      label: `${i + 1}/${total} ${STEP_LABELS[s]}`,
      status,
      done: e?.done,
      total: e?.total,
      cacheHit: e?.cacheHit,
      durationMs: e?.durationMs,
      error: e?.error,
    };
  });
}

function StatusBadge({ status }: { status: RunStatus }) {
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

export default function RunsTab() {
  const { persona } = usePersona();

  const [body, setBody] = useState<TriggerRunBody>({
    mode: "rerun",
    from_step: "preprocess",
    workers: 8,
    skip_vector: false,
    rebuild_l5_core: false,
    force_rebuild: false,
    allow_test: false,
  });
  const [canSync, setCanSync] = useState(false);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [active, setActive] = useState<ActiveRun | null>(null);
  const [entries, setEntries] = useState<Record<string, StepEntry>>({});
  const [runStatus, setRunStatus] = useState<RunStatus | "running">("running");
  const [streamErr, setStreamErr] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const sseRef = useRef<{ close: () => void } | null>(null);

  const refreshRuns = useCallback(() => {
    fetchRuns(persona, 20)
      .then((d) => setRuns(d.runs))
      .catch(() => {
        /* ignore */
      });
  }, [persona]);

  const closeSse = () => {
    if (sseRef.current) {
      sseRef.current.close();
      sseRef.current = null;
    }
  };

  // 切 persona：断流 + 清空当前跟踪（runs 列表由下面的 effect 重拉）。
  // 这是「外部 key 变化时重置本地状态」的预期用法，set-state-in-effect 故意关闭。
  useEffect(() => {
    closeSse();
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setActive(null);
    setEntries({});
    setStreamErr(null);
  }, [persona]);

  // 拉取该 persona 是否可 WeFlow 同步；不可同步时把模式钳回 rerun。
  useEffect(() => {
    let alive = true;
    fetchStatus(persona)
      .then((d) => {
        if (!alive) return;
        setCanSync(d.can_sync);
        if (!d.can_sync) setBody((b) => (b.mode === "sync" ? { ...b, mode: "rerun" } : b));
      })
      .catch(() => {
        if (alive) setCanSync(false);
      });
    return () => {
      alive = false;
    };
  }, [persona]);

  useEffect(() => {
    refreshRuns();
    const t = window.setInterval(refreshRuns, 5000);
    return () => window.clearInterval(t);
  }, [refreshRuns]);

  useEffect(() => () => closeSse(), []);

  const handleEvent = (ev: PipelineEvent) => {
    if (ev.type === "stream_end") {
      const run = (ev.payload as { run?: RunSummary }).run;
      if (run) setRunStatus(run.status);
      return;
    }
    if (ev.type === "step_start" && ev.step) {
      upsert(ev.step, { status: "running" });
    } else if (ev.type === "step_progress" && ev.step) {
      const p = ev.payload as { done?: number; total?: number; cache_hit?: number };
      upsert(ev.step, {
        status: "running",
        done: p.done ?? 0,
        total: p.total ?? 0,
        cacheHit: p.cache_hit ?? 0,
      });
    } else if (ev.type === "step_done" && ev.step) {
      const p = ev.payload as { duration_ms?: number };
      upsert(ev.step, { status: "done", durationMs: p.duration_ms });
    } else if (ev.type === "step_failed" && ev.step) {
      const p = ev.payload as { error?: string };
      upsert(ev.step, { status: "failed", error: p.error });
    } else if (ev.type === "done") {
      const p = ev.payload as { error?: string; succeeded?: boolean; cancelled?: boolean };
      setRunStatus(p.cancelled ? "cancelled" : p.succeeded ? "succeeded" : "failed");
      if (p.succeeded === false && !p.cancelled && p.error) setStreamErr(p.error);
    }
  };

  const upsert = (step: StepName, patch: Partial<StepEntry>) => {
    setEntries((prev) => {
      const cur = prev[step] ?? { status: "running", done: 0, total: 0, cacheHit: 0 };
      return { ...prev, [step]: { ...cur, ...patch } };
    });
  };

  const openSse = (run: ActiveRun) => {
    closeSse();
    setActive(run);
    setEntries({});
    setRunStatus("running");
    setStreamErr(null);
    setCancelling(false);
    sseRef.current = subscribeRunEvents(
      persona,
      run.id,
      handleEvent,
      () => {
        sseRef.current = null;
        refreshRuns();
      },
    );
  };

  const stopTracking = () => {
    closeSse();
    setActive(null);
    setEntries({});
  };

  const onSubmit = async () => {
    setSubmitting(true);
    setStreamErr(null);
    try {
      const r = await triggerRun(persona, body);
      refreshRuns();
      openSse({ id: r.run_id, args: { ...body } });
    } catch (e) {
      setStreamErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  const onCancel = async () => {
    if (!active) return;
    if (!confirm("取消正在运行的 pipeline？已完成的步骤会保留，可断点续跑。")) return;
    setCancelling(true);
    try {
      await cancelRun(persona, active.id);
    } catch (e) {
      setStreamErr(e instanceof Error ? e.message : String(e));
      setCancelling(false);
    }
  };

  const stepViews = active ? buildStepViews(plannedSteps(active.args), entries, runStatus) : [];
  const isLive = active != null && runStatus === "running";
  const isSync = body.mode === "sync";

  return (
    <div className="space-y-5">
      <Card>
        <PanelHeader
          eyebrow="pipeline"
          title={
            <span className="inline-flex items-center gap-1.5">
              触发新运行
              <code className="font-mono text-xs text-primary">{persona}</code>
            </span>
          }
          desc="每个 persona 同时只允许一次运行；进度通过 SSE 实时推送，可随时取消。"
          actions={
            <Button onClick={onSubmit} disabled={submitting} size="sm">
              {submitting ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Play className="size-3.5" />
              )}
              {submitting ? "触发中..." : "触发运行"}
            </Button>
          }
        />
        <PanelBody className="space-y-5">
          <div className="space-y-1.5">
            <SectionLabel>运行模式</SectionLabel>
            <div className="inline-flex rounded-lg border border-white/8 bg-white/2 p-0.5">
              <ModeButton
                active={isSync === false}
                onClick={() => setBody({ ...body, mode: "rerun" })}
                label="普通重跑"
              />
              <ModeButton
                active={isSync}
                disabled={!canSync}
                onClick={() => canSync && setBody({ ...body, mode: "sync" })}
                label="WeFlow 增量同步"
                title={
                  canSync
                    ? undefined
                    : "该 persona 未配 weflow_talker 或缺 WEFLOW_API_TOKEN，无法同步"
                }
              />
            </div>
            {isSync && (
              <p className="text-[11px] text-muted-foreground">
                先拉取 WeFlow 增量并合并入库，再从预处理起重新蒸馏。
              </p>
            )}
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="from-step">起始步骤</Label>
              <Select
                value={isSync ? "preprocess" : body.from_step}
                disabled={isSync}
                onValueChange={(v) => setBody({ ...body, from_step: v as StepName })}
              >
                <SelectTrigger id="from-step">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {STEP_ORDER.map((s) => (
                    <SelectItem key={s} value={s}>
                      {STEP_LABELS[s]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {isSync && (
                <p className="text-[11px] text-muted-foreground/70">同步模式固定从预处理起。</p>
              )}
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
                  setBody({ ...body, workers: Math.max(1, Number(e.target.value || 1)) })
                }
                className="tabular-nums"
              />
            </div>
          </div>

          <div className="space-y-2">
            <SectionLabel className="flex items-center gap-1.5">
              <Settings2 className="size-3" />
              高级选项
            </SectionLabel>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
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
              {!isSync && (
                <CheckboxField
                  id="allow_test"
                  checked={!!body.allow_test}
                  onChange={(v) => setBody({ ...body, allow_test: v })}
                  label="allow_test"
                  hint="改读 test_*.jsonl 而非 full_*.jsonl"
                />
              )}
            </div>
          </div>

          {streamErr && (
            <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {streamErr}
            </div>
          )}
        </PanelBody>
      </Card>

      {active && (
        <Card className="ring-1 ring-primary/20">
          <PanelHeader
            eyebrow={isLive ? "live · 实时进度" : "已结束"}
            title={
              <span className="inline-flex items-center gap-2">
                当前 run
                <code className="font-mono text-xs text-muted-foreground">
                  {active.id.slice(0, 8)}
                </code>
                {runStatus !== "running" && <StatusBadge status={runStatus} />}
                {isLive && (
                  <span className="inline-flex items-center gap-1 text-[11px] font-normal text-primary">
                    <span className="size-1.5 animate-pulse rounded-full bg-primary" />
                    运行中
                  </span>
                )}
              </span>
            }
            actions={
              <>
                {isLive && (
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={onCancel}
                    disabled={cancelling}
                  >
                    {cancelling ? (
                      <Loader2 className="size-3 animate-spin" />
                    ) : (
                      <X className="size-3" />
                    )}
                    {cancelling ? "取消中..." : "取消运行"}
                  </Button>
                )}
                <Button variant="outline" size="sm" onClick={stopTracking}>
                  <Square className="size-3" />
                  停止跟踪
                </Button>
              </>
            }
          />
          <PanelBody>
            {stepViews.length === 0 ? (
              <div className="text-xs text-muted-foreground">等待事件...</div>
            ) : (
              <Stepper steps={stepViews} />
            )}
          </PanelBody>
        </Card>
      )}

      <Card>
        <PanelHeader
          eyebrow="history"
          title="历史运行"
          desc="最近 20 条"
          actions={
            <Button variant="outline" size="sm" onClick={refreshRuns}>
              <RefreshCw className="size-3" />
              刷新
            </Button>
          }
        />
        <PanelBody className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>id</TableHead>
                <TableHead>开始</TableHead>
                <TableHead>结束</TableHead>
                <TableHead>状态</TableHead>
                <TableHead className="text-right">耗时</TableHead>
                <TableHead>参数</TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.length === 0 ? (
                <EmptyRow colSpan={7}>暂无历史运行</EmptyRow>
              ) : (
                runs.map((r) => {
                  const isActive = active?.id === r.id;
                  return (
                    <TableRow key={r.id} className={isActive ? "bg-primary/5" : undefined}>
                      <TableCell className="font-mono text-[11px]">{r.id.slice(0, 8)}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {fmtTs(r.started_at)}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {fmtTs(r.finished_at)}
                      </TableCell>
                      <TableCell>
                        <StatusBadge status={r.status} />
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {fmtDuration(r.duration_ms)}
                      </TableCell>
                      <TableCell className="font-mono text-[10px] text-muted-foreground">
                        {summarizeArgs(r.args)}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => openSse({ id: r.id, args: r.args })}
                          disabled={isActive}
                        >
                          <Eye className="size-3" />
                          {isActive ? "跟踪中" : "查看"}
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        </PanelBody>
      </Card>
    </div>
  );
}

function ModeButton({
  active,
  onClick,
  label,
  disabled,
  title,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  disabled?: boolean;
  title?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      data-active={active}
      className="rounded-md px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-muted-foreground data-[active=true]:bg-primary/15 data-[active=true]:text-primary"
    >
      {label}
    </button>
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
      data-checked={checked}
      className="group flex cursor-pointer items-start gap-2.5 rounded-lg border border-white/8 bg-white/2 p-3 transition-colors hover:border-primary/40 hover:bg-white/4 data-[checked=true]:border-primary/40 data-[checked=true]:bg-primary/8"
    >
      <Checkbox
        id={id}
        checked={checked}
        onCheckedChange={(v) => onChange(v === true)}
        className="mt-0.5"
      />
      <div className="space-y-0.5 text-left">
        <div className="font-mono text-xs text-foreground">{label}</div>
        <div className="text-[10px] leading-relaxed text-muted-foreground">{hint}</div>
      </div>
    </label>
  );
}

function summarizeArgs(args: Record<string, unknown>): string {
  const parts: string[] = [];
  const isSync = args.mode === "sync";
  if (isSync) parts.push("sync");
  if (!isSync && args.from_step && args.from_step !== "preprocess")
    parts.push(`from=${args.from_step}`);
  if (args.workers && args.workers !== 8) parts.push(`w=${args.workers}`);
  if (args.rebuild_l5_core) parts.push("rebuild-l5");
  if (args.force_rebuild) parts.push("force");
  if (args.skip_vector) parts.push("no-vec");
  if (args.allow_test) parts.push("test");
  return parts.length ? parts.join(" · ") : "default";
}
