/** Admin 后台共享展示组件：加载 / 错误 / 空表行 + 统一卡片套件。 */
import type { ComponentType, ReactNode } from "react";
import { Loader2, RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { TableCell, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

export function Loading({ label = "加载中…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      <Loader2 className="size-3.5 animate-spin" />
      {label}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <Card>
      <CardContent className="flex items-center gap-3 p-4">
        <span className="text-sm text-destructive">加载失败：{message}</span>
        {onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw className="size-3" />
            重试
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

export function EmptyRow({
  colSpan,
  children,
}: {
  colSpan: number;
  children: React.ReactNode;
}) {
  return (
    <TableRow>
      <TableCell colSpan={colSpan} className="py-8 text-center text-xs text-muted-foreground">
        {children}
      </TableCell>
    </TableRow>
  );
}

// ============================================================
// 统一卡片套件：所有 tab 共用，保证 eyebrow + 标题 + 操作 的一致结构
// ============================================================

/** 区块小标题：大写等宽 eyebrow（与侧栏/顶栏同一识别语言）。 */
export function SectionLabel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("admin-eyebrow", className)}>{children}</div>;
}

/** 面板表头：eyebrow（可选）+ 标题 + 描述（可选）+ 右侧操作区（可选）。 */
export function PanelHeader({
  eyebrow,
  title,
  desc,
  actions,
  className,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  desc?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 border-b border-white/5 px-5 py-4",
        className,
      )}
    >
      <div className="min-w-0 space-y-1">
        {eyebrow && <SectionLabel>{eyebrow}</SectionLabel>}
        <h3 className="text-sm font-semibold leading-none tracking-tight text-foreground">
          {title}
        </h3>
        {desc && <p className="max-w-prose text-xs leading-relaxed text-muted-foreground">{desc}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/** 面板内容区。表格场景传 className="p-0"。 */
export function PanelBody({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return <div className={cn("p-5", className)}>{children}</div>;
}

/** 概览指标格：大写标签 + 大号数值 + 副文 + 角标图标。 */
export function StatTile({
  label,
  value,
  sub,
  icon: Icon,
  tone = "default",
}: {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  icon?: ComponentType<{ className?: string }>;
  tone?: "default" | "primary" | "success" | "destructive";
}) {
  const valueTone = {
    default: "text-foreground",
    primary: "text-primary",
    success: "text-emerald-400",
    destructive: "text-destructive",
  }[tone];
  return (
    <div className="relative overflow-hidden rounded-xl border border-white/8 bg-white/2 p-4">
      <div className="flex items-center justify-between gap-2">
        <SectionLabel>{label}</SectionLabel>
        {Icon && <Icon className="size-3.5 shrink-0 text-muted-foreground" />}
      </div>
      <div className={cn("mt-2 truncate text-2xl font-semibold tabular-nums tracking-tight", valueTone)}>
        {value}
      </div>
      {sub && <div className="mt-1 truncate text-[11px] text-muted-foreground">{sub}</div>}
    </div>
  );
}

/** 空状态盒（图表/列表无数据时用，比裸文本更克制好看）。 */
export function EmptyState({
  icon: Icon,
  title,
  hint,
}: {
  icon?: ComponentType<{ className?: string }>;
  title: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-white/10 bg-white/1 px-6 py-12 text-center">
      {Icon && (
        <div className="flex size-10 items-center justify-center rounded-full border border-white/8 bg-white/2 text-muted-foreground">
          <Icon className="size-4" />
        </div>
      )}
      <div className="text-sm font-medium text-foreground">{title}</div>
      {hint && <div className="max-w-sm text-xs leading-relaxed text-muted-foreground">{hint}</div>}
    </div>
  );
}
