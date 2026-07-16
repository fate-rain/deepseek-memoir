/** 数据集查看抽屉：按目标层类型分发到对应视图。 */
import {
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";

import { fetchChunks, fetchL1, type LayerName } from "../api";
import { L5View } from "./L5View";
import { LayerView } from "./LayerView";
import { MsgsView } from "./MsgsView";
import { PagedJsonView } from "./PagedJsonView";

/** 抽屉查看目标：raws → msgs 表；chunks/l1/l2/l3/l4/l5 → 对应产物。 */
export type PreviewTarget = "msgs" | "chunks" | "l1" | "l2" | "l3" | "l4" | "l5";

const TITLES: Record<PreviewTarget, { title: string; desc: string }> = {
  msgs: { title: "原始消息", desc: "chat.duckdb · msgs 表（按时间升序分页）" },
  chunks: { title: "会话切片", desc: "chunks.json · 预处理切出的会话片段（按时间升序）" },
  l1: { title: "L1 会话摘要", desc: "l1.jsonl · 每条一个会话切片的结构化摘要" },
  l2: { title: "L2 周报", desc: "l2.json · 逐周聚合" },
  l3: { title: "L3 月度画像", desc: "l3.json · 逐月聚合" },
  l4: { title: "L4 阶段画像", desc: "l4.json · 逐季/阶段聚合" },
  l5: { title: "L5 叙事画像", desc: "l5.md / l5_core.md / l5_dynamic.md" },
};

export function PreviewSheet({
  target,
  persona,
  onClose,
}: {
  target: PreviewTarget | null;
  persona: string;
  onClose: () => void;
}) {
  const meta = target ? TITLES[target] : null;
  return (
    <Sheet open={target !== null} onOpenChange={(o) => !o && onClose()}>
      <SheetContent>
        {target && meta && (
          <>
            <SheetHeader>
              <SheetTitle>{meta.title}</SheetTitle>
              <SheetDescription>
                {meta.desc} · persona <code className="font-mono text-primary">{persona}</code>
              </SheetDescription>
            </SheetHeader>
            <SheetBody>
              {target === "msgs" && <MsgsView persona={persona} />}
              {target === "chunks" && (
                <PagedJsonView
                  persona={persona}
                  fetcher={fetchChunks}
                  subtitleKey="text"
                  emptyText="无会话切片"
                />
              )}
              {target === "l1" && (
                <PagedJsonView
                  persona={persona}
                  fetcher={fetchL1}
                  subtitleKey="summary"
                  emptyText="无 L1 摘要"
                />
              )}
              {(target === "l2" || target === "l3" || target === "l4") && (
                <LayerView persona={persona} name={target as LayerName} />
              )}
              {target === "l5" && <L5View persona={persona} />}
            </SheetBody>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
