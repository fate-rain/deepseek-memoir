import { useEffect, useMemo, useRef, useState } from "react";
import { AssistantRuntimeProvider, useLocalRuntime } from "@assistant-ui/react";
import { Menu, X } from "lucide-react";
import { createChatAdapter } from "./adapter";
import { useAuth } from "./auth/useAuth";
import { API_BASE } from "./config";
import { Thread } from "./components/Thread";
import type { MetaResp, RawMessage, Viewpoint } from "./types";

const VIEWPOINT_STORAGE_PREFIX = "weflow:viewpoint:";
const DEFAULT_VIEWPOINT: Viewpoint = "objective";

function viewpointStorageKey(personaId: string): string {
  return `${VIEWPOINT_STORAGE_PREFIX}${personaId}`;
}

function loadViewpointFor(personaId: string): Viewpoint {
  if (typeof window === "undefined") return DEFAULT_VIEWPOINT;
  const v = window.localStorage.getItem(viewpointStorageKey(personaId));
  if (v === "p1" || v === "p2" || v === "objective") return v;
  return DEFAULT_VIEWPOINT;
}

function viewpointLabel(v: Viewpoint, meta: MetaResp | null): string {
  if (v === "objective") return "AI 见解";
  const m = meta?.members;
  if (!m) return v;
  return v === "p1" ? m.p1.name : m.p2.name;
}

export default function App() {
  const auth = useAuth();
  const rawHistory = useRef<RawMessage[]>([]);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [meta, setMeta] = useState<MetaResp | null>(null);
  // viewpoint 首屏先用 DEFAULT_VIEWPOINT 占位，等 /api/meta 返回 persona_id 后
  // 再按 persona 维度从 localStorage 取最近选择，避免不同 persona 互相污染
  // viewer 角色锁死 objective，不读不写 localStorage
  const [viewpoint, setViewpoint] = useState<Viewpoint>(DEFAULT_VIEWPOINT);
  const viewpointRef = useRef<Viewpoint>(viewpoint);
  const personaIdRef = useRef<string | null>(null);
  const [resetTick, setResetTick] = useState(0);

  useEffect(() => {
    viewpointRef.current = viewpoint;
    const pid = personaIdRef.current;
    if (typeof window !== "undefined" && pid && !auth.isViewer) {
      window.localStorage.setItem(viewpointStorageKey(pid), viewpoint);
    }
  }, [viewpoint, auth.isViewer]);

  const adapter = useMemo(
    () => createChatAdapter({ rawHistory, viewpoint: viewpointRef }),
    [],
  );
  const runtime = useLocalRuntime(adapter);

  useEffect(() => {
    fetch(`${API_BASE}/api/meta`, { credentials: "include" })
      .then((r) => r.json())
      .then((m: MetaResp) => {
        setMeta(m);
        personaIdRef.current = m.persona_id;
        // viewer：服务端已经强制 objective，前端也锁死，避免误展示别的视角
        if (auth.isViewer) {
          if (viewpointRef.current !== "objective") {
            setViewpoint("objective");
          }
          return;
        }
        // 从该 persona 的 localStorage 恢复 viewpoint；不合法或没存过则用 default
        const stored = loadViewpointFor(m.persona_id);
        const fallback = m.default_viewpoint ?? DEFAULT_VIEWPOINT;
        const next = m.viewpoints?.includes(stored) ? stored : fallback;
        if (next !== viewpointRef.current) {
          setViewpoint(next);
        }
      })
      .catch(() => setMeta(null));
  }, [resetTick, auth.isViewer]);

  const onReset = () => {
    rawHistory.current = [];
    void runtime.threads.switchToNewThread();
    setSidebarOpen(false);
    setResetTick((t) => t + 1);
  };

  const onSwitchViewpoint = (v: Viewpoint) => {
    if (v === viewpoint) return;
    setViewpoint(v);
    rawHistory.current = [];
    void runtime.threads.switchToNewThread();
    setResetTick((t) => t + 1);
  };

  const currentLabel = viewpointLabel(viewpoint, meta);
  const viewpoints: Viewpoint[] = meta?.viewpoints ?? ["p1", "p2", "objective"];
  const showViewpointSwitcher = !auth.isViewer;

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="flex h-full w-full overflow-hidden">
        <main className="flex h-full min-w-0 flex-1 flex-col">
          <header className="flex items-center gap-3 border-b border-border px-3 py-2 sm:px-4">
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              className="flex size-9 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground sm:hidden"
              aria-label="切换侧栏"
            >
              <Menu className="size-5" />
            </button>
            <div className="min-w-0 flex-1">
              <h1 className="truncate text-sm font-semibold">
                deepseek-memoir · 关系全景顾问
                {meta?.display_name && (
                  <span className="ml-2 text-muted-foreground">
                    · {meta.display_name}
                  </span>
                )}
              </h1>
              <p className="truncate text-[11px] text-muted-foreground">
                {meta?.has_l5
                  ? `L5 已加载 · 视角：${currentLabel}`
                  : "L5 未就绪，请先运行 run_pipeline.py"}
              </p>
            </div>

            {showViewpointSwitcher && (
            <div
              className="hidden items-center rounded-md border border-border p-0.5 text-xs sm:flex"
              role="tablist"
              aria-label="对话视角"
            >
              {viewpoints.map((v) => {
                const active = v === viewpoint;
                return (
                  <button
                    key={v}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => onSwitchViewpoint(v)}
                    className={`rounded px-2 py-1 transition ${
                      active
                        ? "bg-primary text-primary-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {viewpointLabel(v, meta)}
                  </button>
                );
              })}
            </div>
            )}

            <button
              type="button"
              onClick={onReset}
              className="hidden rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground sm:block"
            >
              清空对话
            </button>
          </header>

          <div className="min-h-0 flex-1">
            <Thread />
          </div>
        </main>

        {sidebarOpen && (
          <div
            className="fixed inset-0 z-40 sm:hidden"
            onClick={() => setSidebarOpen(false)}
          >
            <div className="absolute inset-0 bg-black/60" />
            <div
              className="absolute right-0 top-0 h-full w-[85%] max-w-sm bg-background shadow-xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-border px-4 py-2">
                <span className="text-sm font-medium">设置</span>
                <button
                  type="button"
                  onClick={() => setSidebarOpen(false)}
                  className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                  aria-label="关闭"
                >
                  <X className="size-4" />
                </button>
              </div>
              {showViewpointSwitcher && (
              <div className="border-b border-border px-4 py-3">
                <div className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  对话视角
                </div>
                <div className="mt-2 flex items-center gap-1 rounded-md border border-border p-0.5 text-xs">
                  {viewpoints.map((v) => {
                    const active = v === viewpoint;
                    return (
                      <button
                        key={v}
                        type="button"
                        onClick={() => {
                          onSwitchViewpoint(v);
                          setSidebarOpen(false);
                        }}
                        className={`flex-1 rounded px-2 py-1 transition ${
                          active
                            ? "bg-primary text-primary-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {viewpointLabel(v, meta)}
                      </button>
                    );
                  })}
                </div>
              </div>
              )}
              <div className="space-y-2 px-4 py-3">
                <button
                  type="button"
                  onClick={onReset}
                  className="w-full rounded-md border border-border px-3 py-2 text-xs text-muted-foreground hover:text-foreground"
                >
                  清空对话
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </AssistantRuntimeProvider>
  );
}
