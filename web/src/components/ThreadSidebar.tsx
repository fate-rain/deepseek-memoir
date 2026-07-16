import { useState } from "react";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import type { ChatThreadMeta, Viewpoint } from "../types";

/** 相对时间：秒级时间戳 → 刚刚 / N分钟前 / N小时前 / N天前 / 月-日。 */
function relativeTime(sec: number): string {
  if (!sec) return "";
  const diff = Date.now() / 1000 - sec;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)} 天前`;
  const d = new Date(sec * 1000);
  return `${d.getMonth() + 1}-${d.getDate()}`;
}

interface ThreadSidebarProps {
  threads: ChatThreadMeta[];
  activeThreadId: number | null;
  viewpointLabel: (v: Viewpoint) => string;
  onSelect: (id: number) => void;
  onNew: () => void;
  onRename: (id: number, title: string) => void;
  onDelete: (id: number) => void;
}

export function ThreadSidebar({
  threads,
  activeThreadId,
  viewpointLabel,
  onSelect,
  onNew,
  onRename,
  onDelete,
}: ThreadSidebarProps) {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState("");

  const startEdit = (t: ChatThreadMeta) => {
    setEditingId(t.id);
    setDraft(t.title || "");
  };

  const commitEdit = () => {
    if (editingId != null) {
      const title = draft.trim();
      if (title) onRename(editingId, title);
    }
    setEditingId(null);
  };

  return (
    <div className="flex h-full flex-col">
      <div className="p-2">
        <button
          type="button"
          onClick={onNew}
          className="flex w-full items-center justify-center gap-1.5 rounded-md border border-border px-3 py-2 text-xs text-muted-foreground transition hover:border-primary/40 hover:text-foreground"
        >
          <Plus className="size-3.5" />
          新对话
        </button>
      </div>

      {threads.length === 0 ? (
        <p className="px-3 py-2 text-xs text-muted-foreground/60">还没有历史对话</p>
      ) : (
        <ul className="min-h-0 flex-1 overflow-y-auto">
          {threads.map((t) => {
            const isActive = t.id === activeThreadId;
            const isEditing = t.id === editingId;
            return (
              <li key={t.id}>
                <div
                  className={`group relative flex flex-col gap-1 border-b border-border px-3 py-2.5 transition ${
                    isActive ? "bg-primary/8" : "hover:bg-muted/50"
                  }`}
                >
                  {isActive && (
                    <span
                      className="absolute inset-y-0 left-0 w-0.5 bg-primary shadow-[0_0_8px_1px_oklch(0.78_0.16_200/0.6)]"
                      aria-hidden
                    />
                  )}
                  {!isEditing && (
                    <button
                      type="button"
                      onClick={() => onSelect(t.id)}
                      className="absolute inset-0 z-0 cursor-pointer"
                      aria-label={`打开对话：${t.title || "新对话"}`}
                    />
                  )}
                  {isEditing ? (
                    <div className="relative z-10 flex items-center gap-1">
                      <input
                        value={draft}
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") commitEdit();
                          if (e.key === "Escape") setEditingId(null);
                        }}
                        maxLength={200}
                        autoFocus
                        className="min-w-0 flex-1 rounded border border-border bg-background px-1.5 py-1 text-xs outline-none focus:border-primary/50"
                      />
                      <button
                        type="button"
                        onClick={commitEdit}
                        className="flex size-6 items-center justify-center rounded text-muted-foreground hover:text-foreground"
                        aria-label="确认重命名"
                      >
                        <Check className="size-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        className="flex size-6 items-center justify-center rounded text-muted-foreground hover:text-foreground"
                        aria-label="取消"
                      >
                        <X className="size-3.5" />
                      </button>
                    </div>
                  ) : (
                    <span className="pointer-events-none relative z-10 block truncate text-sm font-medium">
                      {t.title || "新对话"}
                    </span>
                  )}
                  {!isEditing && (
                    <div className="pointer-events-none relative z-10 flex items-center gap-2 text-[11px] text-muted-foreground">
                      <span className="rounded-full border border-border px-1.5 py-0.5">
                        {viewpointLabel(t.viewpoint)}
                      </span>
                      <span>{relativeTime(t.updated_at)}</span>
                      <span className="pointer-events-auto ml-auto flex items-center gap-0.5 opacity-0 transition group-hover:opacity-100">
                        <button
                          type="button"
                          onClick={() => startEdit(t)}
                          className="flex size-6 items-center justify-center rounded hover:text-foreground"
                          aria-label="重命名"
                        >
                          <Pencil className="size-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => onDelete(t.id)}
                          className="flex size-6 items-center justify-center rounded hover:text-red-400"
                          aria-label="删除"
                        >
                          <Trash2 className="size-3" />
                        </button>
                      </span>
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
