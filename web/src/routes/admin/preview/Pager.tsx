/** 简易分页器：首页 / 上一页 / 下一页 / 末页 + 「起-止 / 总数」+ 页码。offset/limit 语义。 */
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react";

import { Button } from "@/components/ui/button";

export function Pager({
  offset,
  limit,
  total,
  onOffset,
  disabled,
}: {
  offset: number;
  limit: number;
  total: number;
  onOffset: (next: number) => void;
  disabled?: boolean;
}) {
  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, total);
  const canPrev = offset > 0;
  const canNext = offset + limit < total;
  // 末页起始 offset：按 limit 对齐到最后一页。
  const lastOffset = total === 0 ? 0 : Math.floor((total - 1) / limit) * limit;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const curPage = Math.floor(offset / limit) + 1;
  return (
    <div className="flex items-center justify-between gap-3 border-t border-white/8 px-1 py-2 text-xs text-muted-foreground">
      <span className="tabular-nums">
        {from}–{to} / {total.toLocaleString()}
        <span className="ml-2 text-muted-foreground/70">
          第 {curPage} / {totalPages} 页
        </span>
      </span>
      <div className="flex items-center gap-1.5">
        <Button
          variant="outline"
          size="sm"
          className="w-8 px-0"
          aria-label="首页"
          disabled={disabled || !canPrev}
          onClick={() => onOffset(0)}
        >
          <ChevronsLeft className="size-3" />
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={disabled || !canPrev}
          onClick={() => onOffset(Math.max(0, offset - limit))}
        >
          <ChevronLeft className="size-3" />
          上一页
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={disabled || !canNext}
          onClick={() => onOffset(offset + limit)}
        >
          下一页
          <ChevronRight className="size-3" />
        </Button>
        <Button
          variant="outline"
          size="sm"
          className="w-8 px-0"
          aria-label="末页"
          disabled={disabled || !canNext}
          onClick={() => onOffset(lastOffset)}
        >
          <ChevronsRight className="size-3" />
        </Button>
      </div>
    </div>
  );
}
