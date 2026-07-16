/** 通用 JSON 高亮/折叠展示：供 L1/L2/L3/L4 复用。
 *
 * 不为字段写死美化排版——schema 演进时零改动。每个条目一个可折叠块，
 * 展开后用 react-json-view-lite 渲染成可折叠、语法着色的 JSON 树。
 */
import { useState } from "react";
import { ChevronRight } from "lucide-react";
import { JsonView, defaultStyles } from "react-json-view-lite";
import "react-json-view-lite/dist/index.css";

import { cn } from "@/lib/utils";

/** 自定义暗色主题：类名落在 index.css 的 .admin-json-* 下，匹配项目 oklch 色板。
 *  基于 defaultStyles 扩展以补齐库要求的全部字段，只覆盖需要的类名。 */
const jsonStyles: typeof defaultStyles = {
  ...defaultStyles,
  container: "admin-json",
  basicChildStyle: "admin-json-row",
  childFieldsContainer: "admin-json-children",
  label: "admin-json-label",
  clickableLabel: "admin-json-label",
  nullValue: "admin-json-null",
  undefinedValue: "admin-json-null",
  numberValue: "admin-json-number",
  stringValue: "admin-json-string",
  booleanValue: "admin-json-boolean",
  otherValue: "admin-json-other",
  punctuation: "admin-json-punctuation",
  collapseIcon: "admin-json-collapse",
  expandIcon: "admin-json-expand",
  collapsedContent: "admin-json-collapsed",
  noQuotesForStringValues: false,
  quotesForFieldNames: true,
};

/** 顶两层默认展开，更深的嵌套折叠，避免过长（点击可再展开）。 */
function expandTopTwoLevels(level: number): boolean {
  return level < 2;
}

/** 单个 JSON 值渲染成可折叠、着色的树。 */
function Highlight({ value }: { value: unknown }) {
  return (
    <div className="overflow-auto rounded-md bg-black/40 p-3 text-[11px] leading-relaxed">
      <JsonView
        data={value as object}
        style={jsonStyles}
        shouldExpandNode={expandTopTwoLevels}
        clickToExpandNode
      />
    </div>
  );
}

/** 一个可折叠条目块：标题行（摘要） + 展开体（完整 JSON）。 */
export function JsonItem({
  title,
  subtitle,
  value,
  defaultOpen = false,
}: {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  value: unknown;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="overflow-hidden rounded-lg border border-white/8 bg-white/2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition-colors hover:bg-white/3"
      >
        <ChevronRight
          className={cn(
            "size-3.5 shrink-0 text-muted-foreground transition-transform",
            open && "rotate-90",
          )}
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-medium text-foreground">{title}</span>
          {subtitle && (
            <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
              {subtitle}
            </span>
          )}
        </span>
      </button>
      {open && (
        <div className="border-t border-white/5 p-3">
          <Highlight value={value} />
        </div>
      )}
    </div>
  );
}
