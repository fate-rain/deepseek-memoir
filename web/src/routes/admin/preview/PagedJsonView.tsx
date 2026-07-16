/** 后端分页 + JSON 条目通用视图：供 L1 / chunks 复用（同构：#id · 时间段 + 折叠 JSON）。 */
import { useState } from "react";

import type { PagedItems } from "../api";
import { ErrorState, Loading } from "../components";
import { useAsync } from "../useAsync";
import { JsonItem } from "./JsonView";
import { Pager } from "./Pager";

const PAGE = 50;

function str(v: unknown): string | undefined {
  return typeof v === "string" ? v : undefined;
}

/** 标题：#id · start → end（缺字段自动降级）。 */
function itemTitle(it: Record<string, unknown>): React.ReactNode {
  const start = str(it.start);
  const end = str(it.end);
  const range = start && end ? `${start} → ${end}` : start || "";
  return `#${it.id ?? "?"}${range ? ` · ${range}` : ""}`;
}

export function PagedJsonView({
  persona,
  fetcher,
  subtitleKey,
  emptyText,
}: {
  persona: string;
  fetcher: (persona: string, offset: number, limit: number) => Promise<PagedItems>;
  /** 摘要副标题取哪个字段（如 L1 的 summary、chunks 的 text）。 */
  subtitleKey: string;
  emptyText: string;
}) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useAsync<PagedItems>(
    () => fetcher(persona, offset, PAGE),
    [persona, offset],
  );

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 space-y-2 overflow-auto pb-2">
        {data.items.length === 0 ? (
          <div className="py-8 text-center text-xs text-muted-foreground">{emptyText}</div>
        ) : (
          data.items.map((it, i) => (
            <JsonItem
              key={(it.id as number) ?? offset + i}
              title={itemTitle(it)}
              subtitle={str(it[subtitleKey])}
              value={it}
            />
          ))
        )}
      </div>
      <Pager
        offset={data.offset}
        limit={data.limit}
        total={data.total}
        onOffset={setOffset}
        disabled={loading}
      />
    </div>
  );
}
