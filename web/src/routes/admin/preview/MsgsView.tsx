/** 原始消息（msgs 表）分页查看：后端分页，逐条列表 + 分页器。 */
import { useState } from "react";

import { cn } from "@/lib/utils";

import { fetchMsgs, type MsgRow } from "../api";
import { ErrorState, Loading } from "../components";
import { fmtTs } from "../format";
import { useAsync } from "../useAsync";
import { Pager } from "./Pager";

const PAGE = 100;

/** 双方发送人配色：按 who 稳定映射到两种色调，超过两人回退中性。 */
function whoTone(who: string, roster: string[]): string {
  const i = roster.indexOf(who);
  if (i === 0) return "text-sky-300";
  if (i === 1) return "text-emerald-300";
  return "text-muted-foreground";
}

function MsgLine({ m, roster }: { m: MsgRow; roster: string[] }) {
  return (
    <div className="flex gap-3 border-b border-white/5 py-2 last:border-0">
      <span className="w-32 shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
        {fmtTs(m.ts)}
      </span>
      <span className={cn("w-16 shrink-0 truncate text-xs font-medium", whoTone(m.who, roster))}>
        {m.who}
      </span>
      <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-xs text-foreground/90">
        {m.text || <span className="text-muted-foreground">（无文本 · type {m.type}）</span>}
      </span>
    </div>
  );
}

export function MsgsView({ persona }: { persona: string }) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useAsync(
    () => fetchMsgs(persona, offset, PAGE),
    [persona, offset],
  );

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  if (!data) return null;

  const roster = Array.from(new Set(data.rows.map((r) => r.who)));

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 overflow-auto">
        {data.rows.length === 0 ? (
          <div className="py-8 text-center text-xs text-muted-foreground">无消息</div>
        ) : (
          data.rows.map((m) => <MsgLine key={m.msg_id ?? `${m.ts}-${m.who}`} m={m} roster={roster} />)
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
