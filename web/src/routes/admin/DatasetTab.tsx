import { useEffect, useState } from "react";
import { CheckCircle2, RefreshCw, XCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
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

import { fetchStatus, type ArtifactMeta, type PipelineStatus } from "./api";

const ARTIFACT_ORDER = ["chunks", "l1", "l2", "l3", "l4", "l5"] as const;

function fmtSize(bytes?: number): string {
  if (bytes == null) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function fmtMtime(mtime?: number): string {
  if (!mtime) return "-";
  return new Date(mtime * 1000).toLocaleString("zh-CN", { hour12: false });
}

function shortPath(p: string): string {
  const idx = p.indexOf("/personas/");
  if (idx >= 0) return p.slice(idx + 1);
  const idx2 = p.indexOf("/raws/");
  if (idx2 >= 0) return p.slice(idx2 + 1);
  return p;
}

function ArtifactRow({ name, meta }: { name: string; meta: ArtifactMeta }) {
  return (
    <TableRow>
      <TableCell className="font-mono text-xs uppercase">{name}</TableCell>
      <TableCell className="text-xs text-muted-foreground" title={meta.path}>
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
        {meta.n_items != null ? meta.n_items.toLocaleString() : "-"}
      </TableCell>
      <TableCell className="text-right text-xs tabular-nums">{fmtSize(meta.size)}</TableCell>
      <TableCell className="text-xs">{fmtMtime(meta.mtime)}</TableCell>
    </TableRow>
  );
}

export default function DatasetTab() {
  const [data, setData] = useState<PipelineStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchStatus()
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
    load();
  }, []);

  if (loading) return <div className="text-sm text-muted-foreground">加载中...</div>;
  if (error)
    return (
      <Card>
        <CardContent className="flex items-center gap-3 p-4">
          <span className="text-sm text-destructive">加载失败：{error}</span>
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="size-3" />
            重试
          </Button>
        </CardContent>
      </Card>
    );
  if (!data) return null;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <div className="space-y-1">
            <CardTitle className="text-sm">
              persona <code className="text-primary">{data.persona_id}</code>
            </CardTitle>
            {data.msg_span && (
              <p className="text-xs text-muted-foreground">
                消息跨度 {data.msg_span.min_ts ?? "-"} → {data.msg_span.max_ts ?? "-"}
                <span className="mx-2 opacity-50">·</span>
                <span className="tabular-nums">
                  {data.msg_span.n_msgs.toLocaleString()}
                </span>{" "}
                条
              </p>
            )}
          </div>
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="size-3" />
            刷新
          </Button>
        </CardHeader>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
            原始 jsonl
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>路径</TableHead>
                <TableHead className="text-right">大小</TableHead>
                <TableHead>修改时间</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.raws.length === 0 ? (
                <TableRow>
                  <TableCell
                    colSpan={3}
                    className="py-6 text-center text-xs text-muted-foreground"
                  >
                    无 raws 文件
                  </TableCell>
                </TableRow>
              ) : (
                data.raws.map((r) => (
                  <TableRow key={r.path}>
                    <TableCell className="font-mono text-xs">{shortPath(r.path)}</TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {fmtSize(r.size)}
                    </TableCell>
                    <TableCell className="text-xs">{fmtMtime(r.mtime)}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
            蒸馏产物
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>层级</TableHead>
                <TableHead>路径</TableHead>
                <TableHead>状态</TableHead>
                <TableHead className="text-right">条数</TableHead>
                <TableHead className="text-right">大小</TableHead>
                <TableHead>修改时间</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {ARTIFACT_ORDER.map((name) => {
                const meta = data.artifacts[name];
                if (!meta) return null;
                return <ArtifactRow key={name} name={name} meta={meta} />;
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
