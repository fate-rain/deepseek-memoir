import { useEffect, useMemo, useRef, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Ghost, LineChart as LineChartIcon, Loader2, Play, RefreshCw, Target, Wrench } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { fetchEvalJob, fetchEvals, triggerEval, type EvalJob } from "./api";
import {
  EmptyRow,
  EmptyState,
  ErrorState,
  Loading,
  PanelBody,
  PanelHeader,
  StatTile,
} from "./components";
import { pct, shortDate } from "./format";
import { usePersona } from "./persona";
import { useAsync } from "./useAsync";

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name);
  return v.trim() || fallback;
}

const TOOLTIP_STYLE = {
  contentStyle: {
    backgroundColor: "var(--popover)",
    border: "1px solid var(--border)",
    borderRadius: 8,
    fontSize: 12,
    color: "var(--popover-foreground)",
    boxShadow: "0 8px 24px -8px rgba(0,0,0,0.6), 0 2px 8px -2px rgba(0,0,0,0.4)",
  },
  labelStyle: { color: "var(--foreground)", fontWeight: 600, marginBottom: 4 },
  itemStyle: { color: "var(--foreground)" },
  cursor: { stroke: "rgba(255,255,255,0.18)", strokeDasharray: "3 3" },
};

interface ChartPoint {
  ts: string;
  short: string;
  accuracy: number;
  tool_recall: number | null;
  hallucination_rate: number;
  prompt_version: string | null;
  file: string;
  n: number;
}

// ============================================================
// 触发评估的卡片（一键跑 + 进度轮询）
// ============================================================

function RunEvalCard({ onFinished }: { onFinished: () => void }) {
  const { persona } = usePersona();
  const [job, setJob] = useState<EvalJob | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const prevStatus = useRef<string | undefined>(undefined);

  useEffect(() => {
    fetchEvalJob()
      .then(setJob)
      .catch(() => {
        /* ignore */
      });
  }, []);

  // 轮询：运行中每 2s 拉一次；从 running → 终态时刷新结果列表。
  useEffect(() => {
    if (job?.status !== "running") {
      if (prevStatus.current === "running") onFinished();
      prevStatus.current = job?.status;
      return;
    }
    prevStatus.current = "running";
    const t = window.setTimeout(() => {
      fetchEvalJob()
        .then(setJob)
        .catch(() => {
          /* ignore */
        });
    }, 2000);
    return () => window.clearTimeout(t);
  }, [job, onFinished]);

  const running = job?.status === "running";

  const onRun = async () => {
    setStarting(true);
    setError(null);
    try {
      const j = await triggerEval(persona, {});
      setJob(j);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const pctVal = job && job.total > 0 ? Math.min(100, (job.done / job.total) * 100) : 0;

  return (
    <Card>
      <PanelHeader
        eyebrow="evaluation"
        title={
          <span className="inline-flex items-center gap-1.5">
            触发评估
            <code className="font-mono text-xs text-primary">{persona}</code>
          </span>
        }
        desc="跑 golden 评估集（每题打 LLM，全局单并发），结果落 evals/runs/ 后自动刷新下方趋势。"
        actions={
          <Button size="sm" onClick={onRun} disabled={running || starting} className="gap-1.5">
            {running || starting ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Play className="size-3.5" />
            )}
            {running ? "评估中..." : starting ? "启动中..." : "运行评估"}
          </Button>
        }
      />
      {(running || error || job?.status === "failed") && (
        <PanelBody className="space-y-2">
          {error && (
            <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}
          {job?.status === "failed" && !error && (
            <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              评估失败：{job.error}
            </div>
          )}
          {running && (
            <div className="space-y-1.5">
              <div className="flex justify-between text-xs text-muted-foreground">
                <span>评估进行中（persona {job?.persona_id}）</span>
                <span className="tabular-nums">
                  {job?.total ? `${job.done}/${job.total}` : "准备中..."}
                </span>
              </div>
              {!!job?.total && <Progress value={pctVal} className="h-1.5" />}
            </div>
          )}
        </PanelBody>
      )}
    </Card>
  );
}

// ============================================================
// 主体
// ============================================================

export default function EvalsTab() {
  const { data, error, loading, reload } = useAsync(() => fetchEvals(50), []);
  const runs = useMemo(() => data?.runs ?? [], [data]);

  const [chartColors, setChartColors] = useState({
    accuracy: "#22c55e",
    toolRecall: "#22d3ee",
    hallucination: "#ef4444",
    axis: "#9ca3af",
    grid: "rgba(255,255,255,0.08)",
  });

  useEffect(() => {
    // 主题色只能在挂载后读 DOM CSS 变量，故在 effect 里一次性同步。
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setChartColors({
      accuracy: cssVar("--chart-2", "#22c55e"),
      toolRecall: cssVar("--chart-1", "#22d3ee"),
      hallucination: cssVar("--chart-4", "#ef4444"),
      axis: cssVar("--muted-foreground", "#9ca3af"),
      grid: cssVar("--border", "rgba(255,255,255,0.08)"),
    });
  }, []);

  const chartData = useMemo<ChartPoint[]>(() => {
    return [...runs]
      .filter((r) => !!r.ts)
      .reverse()
      .map((r) => ({
        ts: r.ts!,
        short: shortDate(r.ts),
        accuracy: r.metrics.accuracy ?? 0,
        tool_recall: r.metrics.tool_recall,
        hallucination_rate: r.metrics.hallucination_rate ?? 0,
        prompt_version: r.prompt_version,
        file: r.file,
        n: r.metrics.n,
      }));
  }, [runs]);

  const latest = runs[0];

  if (error) return <ErrorState message={error} onRetry={reload} />;

  return (
    <div className="space-y-5">
      <RunEvalCard onFinished={reload} />

      {latest && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <StatTile
            label="准确率"
            value={pct(latest.metrics.accuracy)}
            sub={`最近一次 · n=${latest.metrics.n}`}
            icon={Target}
            tone="success"
          />
          <StatTile
            label="工具召回"
            value={pct(latest.metrics.tool_recall)}
            sub={`命中 ${latest.metrics.tool_hit}/${latest.metrics.tool_eligible}`}
            icon={Wrench}
            tone="primary"
          />
          <StatTile
            label="幻觉率"
            value={pct(latest.metrics.hallucination_rate)}
            sub={`${latest.metrics.hallucinated} 题幻觉`}
            icon={Ghost}
            tone={latest.metrics.hallucination_rate > 0 ? "destructive" : "success"}
          />
        </div>
      )}

      <Card>
        <PanelHeader
          eyebrow="trend"
          title="趋势"
          desc={`最近 ${runs.length} 次评估`}
          actions={
            <Button variant="outline" size="sm" onClick={reload}>
              <RefreshCw className="size-3" />
              刷新
            </Button>
          }
        />
        <PanelBody>
          {loading && !data ? (
            <Loading />
          ) : chartData.length === 0 ? (
            <EmptyState
              icon={LineChartIcon}
              title="还没有评估数据"
              hint={
                <>
                  点上方「运行评估」或跑{" "}
                  <code className="rounded bg-muted px-1.5 py-0.5">python scripts/eval.py</code>{" "}
                  后再看趋势。
                </>
              }
            />
          ) : (
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={chartData} margin={{ top: 16, right: 24, bottom: 8, left: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartColors.grid} />
                <XAxis
                  dataKey="short"
                  tick={{ fontSize: 10, fill: chartColors.axis }}
                  stroke={chartColors.grid}
                />
                <YAxis
                  tickFormatter={(v) => `${(v * 100).toFixed(0)}%`}
                  domain={[0, 1]}
                  tick={{ fontSize: 11, fill: chartColors.axis }}
                  stroke={chartColors.grid}
                />
                <Tooltip
                  {...TOOLTIP_STYLE}
                  formatter={(v: unknown) => (typeof v === "number" ? pct(v) : "-")}
                  labelFormatter={(label, items) => {
                    const item = items?.[0]?.payload as ChartPoint | undefined;
                    if (!item) return label;
                    return `${item.short} · pv=${item.prompt_version ?? "-"} · n=${item.n}`;
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 11, color: chartColors.axis }} />
                <Line
                  type="monotone"
                  dataKey="accuracy"
                  name="准确率"
                  stroke={chartColors.accuracy}
                  strokeWidth={2}
                  dot={{ r: 3, fill: chartColors.accuracy, strokeWidth: 0 }}
                  activeDot={{ r: 5 }}
                />
                <Line
                  type="monotone"
                  dataKey="tool_recall"
                  name="工具召回"
                  stroke={chartColors.toolRecall}
                  strokeWidth={2}
                  dot={{ r: 3, fill: chartColors.toolRecall, strokeWidth: 0 }}
                  activeDot={{ r: 5 }}
                  connectNulls
                />
                <Line
                  type="monotone"
                  dataKey="hallucination_rate"
                  name="幻觉率"
                  stroke={chartColors.hallucination}
                  strokeWidth={2}
                  dot={{ r: 3, fill: chartColors.hallucination, strokeWidth: 0 }}
                  activeDot={{ r: 5 }}
                />
              </LineChart>
            </ResponsiveContainer>
          )}
        </PanelBody>
      </Card>

      <Card>
        <PanelHeader eyebrow="detail" title="明细" desc="历次评估逐行指标" />
        <PanelBody className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>时间</TableHead>
                <TableHead>git</TableHead>
                <TableHead>prompt_version</TableHead>
                <TableHead className="text-right">题数</TableHead>
                <TableHead className="text-right">准确率</TableHead>
                <TableHead className="text-right">工具召回</TableHead>
                <TableHead className="text-right">幻觉率</TableHead>
                <TableHead className="text-right">复合题</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.length === 0 ? (
                <EmptyRow colSpan={8}>暂无数据</EmptyRow>
              ) : (
                runs.map((r) => (
                  <TableRow key={r.file}>
                    <TableCell className="text-xs">{shortDate(r.ts)}</TableCell>
                    <TableCell className="font-mono text-[10px]">
                      {r.git_commit ? r.git_commit.slice(0, 7) : "-"}
                    </TableCell>
                    <TableCell className="font-mono text-[10px]">
                      {r.prompt_version ?? "-"}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {r.metrics.n}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {pct(r.metrics.accuracy)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {pct(r.metrics.tool_recall)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {pct(r.metrics.hallucination_rate)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {pct(r.metrics.composite_accuracy)}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </PanelBody>
      </Card>
    </div>
  );
}
