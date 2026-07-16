/** 顾问页 header 的 persona 切换器（仅管理员多档案时渲染成下拉，否则退回只读 pill）。 */

import { useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import type { PersonaView } from "../auth/api";

interface PersonaSwitcherProps {
  /** 就绪 persona 列表（管理员非空、非管理员为空）。 */
  personas: PersonaView[];
  /** 当前查看的 persona id。 */
  currentId: string;
  /** header 已解析好的 display_name（用作只读 / 按钮文案）。 */
  displayName: string;
  /** 选中某个 persona（与当前不同才触发）。 */
  onSelect: (id: string) => void;
}

export function PersonaSwitcher({
  personas,
  currentId,
  displayName,
  onSelect,
}: PersonaSwitcherProps) {
  const [open, setOpen] = useState(false);

  // 无可切换项（非管理员 / 只有一个就绪 persona）→ 退回现有只读 pill，视觉零变化
  if (personas.length <= 1) {
    return <span className="chat-persona-pill shrink-0">{displayName}</span>;
  }

  return (
    <div className="relative shrink-0">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="chat-persona-pill gap-1 hover:brightness-110"
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        {displayName}
        <ChevronDown className="size-3 opacity-70" />
      </button>

      {open && (
        <>
          {/* 点击空白关闭 */}
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />
          <ul
            role="listbox"
            className="absolute left-0 top-full z-50 mt-1 max-h-72 w-44 overflow-y-auto rounded-md border border-border bg-background py-1 shadow-lg"
          >
            {personas.map((p) => {
              const active = p.id === currentId;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={active}
                    onClick={() => {
                      setOpen(false);
                      if (!active) onSelect(p.id);
                    }}
                    className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition hover:bg-muted ${
                      active ? "text-foreground" : "text-muted-foreground"
                    }`}
                  >
                    <span className="truncate">{p.display_name}</span>
                    {active && <Check className="size-3 shrink-0 text-primary" />}
                  </button>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}
