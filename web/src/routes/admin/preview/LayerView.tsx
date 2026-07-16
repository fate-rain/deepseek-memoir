/** L2/L3/L4 整份查看：一次拉取，前端本地分页，每条一个可折叠 JSON 块。 */
import { useMemo, useState } from "react";

import { fetchLayer, type LayerName, type LayerPreview } from "../api";
import { ErrorState, Loading } from "../components";
import { useAsync } from "../useAsync";
import { JsonItem } from "./JsonView";
import { Pager } from "./Pager";

const PAGE = 20;

/** 各层的主键字段（做条目标题）+ 摘要字段。 */
const LAYER_KEY: Record<LayerName, { id: string; summary: string }> = {
  l2: { id: "week", summary: "weekly_summary" },
  l3: { id: "month", summary: "month_summary" },
  l4: { id: "quarter", summary: "main_arc" },
};

function str(v: unknown): string | undefined {
  return typeof v === "string" ? v : undefined;
}

export function LayerView({ persona, name }: { persona: string; name: LayerName }) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useAsync<LayerPreview>(
    () => fetchLayer(persona, name),
    [persona, name],
  );

  const keys = LAYER_KEY[name];
  const page = useMemo(
    () => data?.items.slice(offset, offset + PAGE) ?? [],
    [data, offset],
  );

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 space-y-2 overflow-auto pb-2">
        {data.items.length === 0 ? (
          <div className="py-8 text-center text-xs text-muted-foreground">无 {name.toUpperCase()} 数据</div>
        ) : (
          page.map((it, i) => (
            <JsonItem
              key={str(it[keys.id]) ?? offset + i}
              title={str(it[keys.id]) ?? `#${offset + i + 1}`}
              subtitle={str(it[keys.summary])}
              value={it}
            />
          ))
        )}
      </div>
      <Pager
        offset={offset}
        limit={PAGE}
        total={data.items.length}
        onOffset={setOffset}
        disabled={loading}
      />
    </div>
  );
}
