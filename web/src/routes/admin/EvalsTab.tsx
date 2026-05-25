import { useEffect, useMemo, useState } from "react";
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
import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { fetchEvals, type EvalRunSummary } from "./api";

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
    boxShadow:
      "0 8px 24px -8px rgba(0,0,0,0.6), 0 2px 8px -2px rgba(0,0,0,0.4)",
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

function shortDate(s?: string | null): string {
  if (!s) return "-";
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  if (m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
  return s.slice(0, 16);
}

function pct(n: number | null | undefined): string {
  if (n == null) return "-";
  return `${(n * 100).toFixed(1)}%`;
}

export default function EvalsTab() {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chartColors, setChartColors] = useState({
    accuracy: "#22c55e",
    toolRecall: "#22d3ee",
    hallucination: "#ef4444",
    axis: "#9ca3af",
    grid: "rgba(255,255,255,0.08)",
  });

  useEffect(() => {
    setChartColors({
      accuracy: cssVar("--chart-2", "#22c55e"),
      toolRecall: cssVar("--chart-1", "#22d3ee"),
      hallucination: cssVar("--chart-4", "#ef4444"),
      axis: cssVar("--muted-foreground", "#9ca3af"),
      grid: cssVar("--border", "rgba(255,255,255,0.08)"),
    });
  }, []);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchEvals(50)
      .then((d) => {
        setRuns(d.runs);
        setLoading(false);
      })
      .catch((e: Error) => {
        setError(e.message);
        setLoading(false);
      });
  };

  useEffect(() => {
    load();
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

  if (loading) return <div className="text-sm text-muted-foreground">加载中...</div>;
  if (error)
    return (
      <Card>
        <CardContent className="flex items-center gap-3 p-4">
          <span className="text-sm text-destructive">{error}</span>
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="size-3" />
            重试
          </Button>
        </CardContent>
      </Card>
    );

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-sm">趋势（最近 {runs.length} 次评估）</CardTitle>
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="size-3" />
            刷新
          </Button>
        </CardHeader>
        <CardContent>
          {chartData.length === 0 ? (
            <div className="rounded-md border border-dashed border-border px-3 py-8 text-center text-xs text-muted-foreground">
              还没有评估数据。跑一次{" "}
              <code className="rounded bg-muted px-1.5 py-0.5">
                python scripts/eval.py
              </code>{" "}
              后再回来看。
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={280}>
              <LineChart
                data={chartData}
                margin={{ top: 16, right: 24, bottom: 8, left: 8 }}
              >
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
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
            明细
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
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
                <TableRow>
                  <TableCell
                    colSpan={8}
                    className="py-6 text-center text-xs text-muted-foreground"
                  >
                    暂无数据
                  </TableCell>
                </TableRow>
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
        </CardContent>
      </Card>
    </div>
  );
}
