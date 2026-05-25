import { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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

import { fetchLlmCalls, type LlmCallsResp } from "./api";

// 直接读 index.css 注入的 CSS 变量，跟全局主题色保持同步。
// recharts 不支持 css var 直接传给 fill/stroke，包一层 helper 取实际值。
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
  cursor: { fill: "rgba(255,255,255,0.04)" },
};

type GroupBy = "model" | "prompt_version" | "day";
type SinceKey = "1d" | "7d" | "30d" | "all";

const GROUP_BY_OPTIONS: { key: GroupBy; label: string }[] = [
  { key: "model", label: "按模型" },
  { key: "prompt_version", label: "按 prompt 版本" },
  { key: "day", label: "按日期" },
];

const SINCE_OPTIONS: { key: SinceKey; label: string; days: number }[] = [
  { key: "1d", label: "近 1 天", days: 1 },
  { key: "7d", label: "近 7 天", days: 7 },
  { key: "30d", label: "近 30 天", days: 30 },
  { key: "all", label: "全部", days: 3650 },
];

function sinceParam(key: SinceKey): string {
  const opt = SINCE_OPTIONS.find((o) => o.key === key)!;
  const d = new Date(Date.now() - opt.days * 86400_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ` +
    `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`
  );
}

function fmtUsd(n: number): string {
  if (n === 0) return "$0";
  if (n < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

export default function LlmCallsTab() {
  const [groupBy, setGroupBy] = useState<GroupBy>("model");
  const [since, setSince] = useState<SinceKey>("7d");
  const [data, setData] = useState<LlmCallsResp | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [chartColors, setChartColors] = useState({
    bar1: "#22d3ee",
    bar2: "#22c55e",
    axis: "#9ca3af",
    grid: "rgba(255,255,255,0.08)",
  });

  // 主题 token 渲染后再读 CSS var（recharts 部分 prop 只接受真颜色）
  useEffect(() => {
    setChartColors({
      bar1: cssVar("--chart-1", "#22d3ee"),
      bar2: cssVar("--chart-2", "#22c55e"),
      axis: cssVar("--muted-foreground", "#9ca3af"),
      grid: cssVar("--border", "rgba(255,255,255,0.08)"),
    });
  }, []);

  const load = (gb: GroupBy, sk: SinceKey) => {
    setLoading(true);
    setError(null);
    fetchLlmCalls({ group_by: gb, since: sinceParam(sk) })
      .then((d) => {
        setData(d);
        setLoading(false);
      })
      .catch((e: Error) => {
        setError(e.message);
        setLoading(false);
      });
  };

  useEffect(() => {
    load(groupBy, since);
  }, [groupBy, since]);

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-4 p-4">
          <div className="space-y-1.5">
            <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
              时间范围
            </div>
            <Select value={since} onValueChange={(v) => setSince(v as SinceKey)}>
              <SelectTrigger className="w-[140px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SINCE_OPTIONS.map((o) => (
                  <SelectItem key={o.key} value={o.key}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
              分组维度
            </div>
            <Select value={groupBy} onValueChange={(v) => setGroupBy(v as GroupBy)}>
              <SelectTrigger className="w-[180px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {GROUP_BY_OPTIONS.map((o) => (
                  <SelectItem key={o.key} value={o.key}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </CardContent>
      </Card>

      {loading && <div className="text-sm text-muted-foreground">加载中...</div>}
      {error && (
        <Card>
          <CardContent className="p-4 text-sm text-destructive">{error}</CardContent>
        </Card>
      )}

      {data && !loading && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="总调用" value={data.total.calls.toLocaleString()} />
            <Stat
              label="缓存命中率"
              value={
                data.total.calls > 0
                  ? `${((data.total.cache_hit / data.total.calls) * 100).toFixed(1)}%`
                  : "-"
              }
              sub={`${data.total.cache_hit.toLocaleString()} / ${data.total.calls.toLocaleString()}`}
            />
            <Stat label="总成本" value={fmtUsd(data.total.cost_usd)} />
            <Stat
              label="平均延迟"
              value={`${Math.round(data.total.avg_latency_ms).toLocaleString()}ms`}
            />
          </div>

          <Card>
            <CardHeader>
              <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
                调用次数 · {GROUP_BY_OPTIONS.find((o) => o.key === groupBy)?.label}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <ResponsiveContainer
                width="100%"
                height={Math.max(180, data.buckets.length * 56 + 40)}
              >
                <BarChart
                  data={data.buckets}
                  layout="vertical"
                  margin={{ top: 4, right: 24, bottom: 4, left: 12 }}
                  barCategoryGap="30%"
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    stroke={chartColors.grid}
                    horizontal={false}
                  />
                  <XAxis
                    type="number"
                    tick={{ fontSize: 11, fill: chartColors.axis }}
                    stroke={chartColors.grid}
                    tickFormatter={(v) => Number(v).toLocaleString()}
                  />
                  <YAxis
                    dataKey="key"
                    type="category"
                    tick={{ fontSize: 11, fill: chartColors.axis }}
                    stroke={chartColors.grid}
                    width={170}
                  />
                  <Tooltip
                    {...TOOLTIP_STYLE}
                    formatter={(v: unknown, n: unknown) => {
                      const name = String(n ?? "");
                      if (name === "调用") return [Number(v).toLocaleString(), "调用"];
                      if (name === "命中") return [Number(v).toLocaleString(), "命中"];
                      return [String(v), name];
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11, color: chartColors.axis }} />
                  <Bar
                    dataKey="calls"
                    fill={chartColors.bar1}
                    name="调用"
                    radius={[0, 4, 4, 0]}
                  />
                  <Bar
                    dataKey="cache_hit"
                    fill={chartColors.bar2}
                    name="命中"
                    radius={[0, 4, 4, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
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
                    <TableHead>key</TableHead>
                    <TableHead className="text-right">调用</TableHead>
                    <TableHead className="text-right">命中</TableHead>
                    <TableHead className="text-right">命中率</TableHead>
                    <TableHead className="text-right">prompt tokens</TableHead>
                    <TableHead className="text-right">completion tokens</TableHead>
                    <TableHead className="text-right">成本</TableHead>
                    <TableHead className="text-right">avg 延迟</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.buckets.map((b) => (
                    <TableRow key={b.key}>
                      <TableCell className="font-mono text-xs">{b.key}</TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {b.calls.toLocaleString()}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {b.cache_hit.toLocaleString()}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {b.calls > 0
                          ? `${((b.cache_hit / b.calls) * 100).toFixed(1)}%`
                          : "-"}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {b.prompt_tokens.toLocaleString()}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {b.completion_tokens.toLocaleString()}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {fmtUsd(b.cost_usd)}
                      </TableCell>
                      <TableCell className="text-right text-xs tabular-nums">
                        {Math.round(b.avg_latency_ms)}ms
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <Card>
      <CardContent className="p-3">
        <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
          {label}
        </div>
        <div className="mt-0.5 text-lg font-semibold tabular-nums">{value}</div>
        {sub && (
          <div className="text-[10px] text-muted-foreground tabular-nums">{sub}</div>
        )}
      </CardContent>
    </Card>
  );
}
