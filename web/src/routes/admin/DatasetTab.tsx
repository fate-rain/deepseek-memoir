import { useMemo, useState } from "react";
import {
  CalendarRange,
  CheckCircle2,
  Eye,
  FileText,
  HardDrive,
  Layers,
  MessageSquare,
  RefreshCw,
  XCircle,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { fetchStatus, type ArtifactMeta } from "./api";
import {
  EmptyRow,
  ErrorState,
  Loading,
  PanelBody,
  PanelHeader,
  StatTile,
} from "./components";
import { fmtSize, fmtTs, shortPath } from "./format";
import { usePersona } from "./persona";
import { PreviewSheet, type PreviewTarget } from "./preview/PreviewSheet";
import { useAsync } from "./useAsync";

const ARTIFACT_ORDER = ["chunks", "l1", "l2", "l3", "l4", "l5"] as const;

/** 蒸馏产物层名 → 抽屉查看目标；返回 null 表示该层暂不支持在线查看。 */
function previewTargetOf(name: string): PreviewTarget | null {
  if (
    name === "chunks" ||
    name === "l1" ||
    name === "l2" ||
    name === "l3" ||
    name === "l4" ||
    name === "l5"
  ) {
    return name;
  }
  return null;
}

/** 把 "2025-03-01 04:16:00+00:00" 这类时间串压成日期。 */
function dateOnly(s?: string | null): string {
  if (!s) return "-";
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? `${m[1]}-${m[2]}-${m[3]}` : s.slice(0, 10);
}

/** 估算消息时间跨度天数。 */
function spanDays(min?: string | null, max?: string | null): number | null {
  if (!min || !max) return null;
  const a = Date.parse(min.replace(" ", "T"));
  const b = Date.parse(max.replace(" ", "T"));
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.max(1, Math.round((b - a) / 86_400_000));
}

function ViewButton({ onClick, disabled }: { onClick: () => void; disabled?: boolean }) {
  return (
    <Button
      variant="ghost"
      size="sm"
      className="h-7 gap-1 px-2 text-xs"
      onClick={onClick}
      disabled={disabled}
    >
      <Eye className="size-3" />
      查看
    </Button>
  );
}

function ArtifactRow({
  name,
  meta,
  onView,
}: {
  name: string;
  meta: ArtifactMeta;
  onView?: () => void;
}) {
  return (
    <TableRow>
      <TableCell>
        <span className="rounded bg-white/5 px-1.5 py-0.5 font-mono text-[11px] font-medium uppercase text-foreground">
          {name}
        </span>
      </TableCell>
      <TableCell className="max-w-[280px] truncate font-mono text-[11px] text-muted-foreground" title={meta.path}>
        {shortPath(meta.path)}
      </TableCell>
      <TableCell>
        {meta.exists ? (
          <Badge variant="success" className="gap-1">
            <CheckCircle2 className="size-3" />
            存在
          </Badge>
        ) : (
          <Badge variant="destructive" className="gap-1">
            <XCircle className="size-3" />
            缺失
          </Badge>
        )}
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums">
        {meta.n_items != null ? meta.n_items.toLocaleString() : "—"}
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums text-muted-foreground">
        {fmtSize(meta.size)}
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums text-muted-foreground">
        {fmtTs(meta.mtime)}
      </TableCell>
      <TableCell className="text-right">
        {onView && meta.exists ? <ViewButton onClick={onView} /> : null}
      </TableCell>
    </TableRow>
  );
}

export default function DatasetTab() {
  const { persona } = usePersona();
  const { data, error, loading, reload } = useAsync(() => fetchStatus(persona), [persona]);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);

  const stats = useMemo(() => {
    if (!data) return null;
    const arts = ARTIFACT_ORDER.map((n) => data.artifacts[n]).filter(Boolean) as ArtifactMeta[];
    const present = arts.filter((a) => a.exists);
    const totalSize =
      arts.reduce((s, a) => s + (a.size ?? 0), 0) +
      data.raws.reduce((s, r) => s + (r.size ?? 0), 0);
    return {
      nMsgs: data.msg_span?.n_msgs ?? 0,
      days: spanDays(data.msg_span?.min_ts, data.msg_span?.max_ts),
      minDate: dateOnly(data.msg_span?.min_ts),
      maxDate: dateOnly(data.msg_span?.max_ts),
      presentCount: present.length,
      totalCount: arts.length,
      totalSize,
      nRaws: data.raws.length,
    };
  }, [data]);

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  if (!data || !stats) return null;

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div className="text-xs text-muted-foreground">
          persona <code className="font-mono text-primary">{data.persona_id}</code> 的语料与蒸馏产物概览
        </div>
        <Button variant="outline" size="sm" onClick={reload} disabled={loading}>
          <RefreshCw className={loading ? "size-3 animate-spin" : "size-3"} />
          刷新
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile
          label="消息总数"
          value={stats.nMsgs.toLocaleString()}
          sub={`${stats.nRaws} 个原始 jsonl`}
          icon={MessageSquare}
        />
        <StatTile
          label="时间跨度"
          value={stats.days != null ? `${stats.days} 天` : "—"}
          sub={`${stats.minDate} → ${stats.maxDate}`}
          icon={CalendarRange}
        />
        <StatTile
          label="蒸馏层"
          value={`${stats.presentCount}/${stats.totalCount}`}
          sub="chunks · L1–L5"
          icon={Layers}
          tone={stats.presentCount === stats.totalCount ? "success" : "default"}
        />
        <StatTile
          label="产物总大小"
          value={fmtSize(stats.totalSize)}
          sub="raws + 蒸馏产物"
          icon={HardDrive}
        />
      </div>

      <Card>
        <PanelHeader
          eyebrow="raw corpus"
          title="原始语料"
          desc="参与 pipeline 的 full_*.jsonl"
          actions={
            stats.nMsgs > 0 ? (
              <ViewButton onClick={() => setPreview("msgs")} />
            ) : undefined
          }
        />
        <PanelBody className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>路径</TableHead>
                <TableHead className="text-right">大小</TableHead>
                <TableHead className="text-right">修改时间</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.raws.length === 0 ? (
                <EmptyRow colSpan={3}>无 raws 文件</EmptyRow>
              ) : (
                data.raws.map((r) => (
                  <TableRow key={r.path}>
                    <TableCell className="font-mono text-[11px]" title={r.path}>
                      <span className="inline-flex items-center gap-1.5">
                        <FileText className="size-3 shrink-0 text-muted-foreground" />
                        {shortPath(r.path)}
                      </span>
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {fmtSize(r.size)}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums text-muted-foreground">
                      {fmtTs(r.mtime)}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </PanelBody>
      </Card>

      <Card>
        <PanelHeader
          eyebrow="distilled"
          title="蒸馏产物"
          desc="五层蒸馏逐级落盘的结构化产物"
          actions={
            <Badge variant={stats.presentCount === stats.totalCount ? "success" : "warning"}>
              {stats.presentCount}/{stats.totalCount} 就绪
            </Badge>
          }
        />
        <PanelBody className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>层级</TableHead>
                <TableHead>路径</TableHead>
                <TableHead>状态</TableHead>
                <TableHead className="text-right">条数</TableHead>
                <TableHead className="text-right">大小</TableHead>
                <TableHead className="text-right">修改时间</TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {ARTIFACT_ORDER.map((name) => {
                const meta = data.artifacts[name];
                if (!meta) return null;
                const target = previewTargetOf(name);
                return (
                  <ArtifactRow
                    key={name}
                    name={name}
                    meta={meta}
                    onView={target ? () => setPreview(target) : undefined}
                  />
                );
              })}
            </TableBody>
          </Table>
        </PanelBody>
      </Card>

      <PreviewSheet target={preview} persona={data.persona_id} onClose={() => setPreview(null)} />
    </div>
  );
}
