import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AssistantRuntimeProvider, useLocalRuntime } from "@assistant-ui/react";
import { KeyRound, Menu, Radar, X } from "lucide-react";
import { createChatAdapter } from "./adapter";
import { useAuth } from "./auth/useAuth";
import { shareHeaders } from "./auth/shareToken";
import { API_BASE } from "./config";
import { Thread } from "./components/Thread";
import { ThreadSidebar } from "./components/ThreadSidebar";
import { PersonaSwitcher } from "./components/PersonaSwitcher";
import {
  deleteThread as apiDeleteThread,
  getThread as apiGetThread,
  listThreads as apiListThreads,
  renameThread as apiRenameThread,
  rawToThreadMessages,
} from "./chatThreads";
import { getChatPersonas, selectPersona, type PersonaView } from "./auth/api";
import type { ChatThreadMeta, MetaResp, RawMessage, Viewpoint } from "./types";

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
  // 管理员多 persona 切换：就绪 persona 列表（非管理员为空 → 下拉退回只读 pill）
  const [personas, setPersonas] = useState<PersonaView[]>([]);
  // 持久化多会话：列表 + 当前激活会话 id（threadIdRef 供 adapter 随体上传）
  const [threads, setThreads] = useState<ChatThreadMeta[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<number | null>(null);
  const threadIdRef = useRef<number | null>(null);
  // 每轮回答后由 server 补发的追问建议；新提问 / 清空 / 切视角时归零
  const [followups, setFollowups] = useState<string[]>([]);
  // 首屏开场问题：进页面 / 切视角时按 persona+视角向 /api/openers 拉取（加载中显示骨架，不再用静态默认）
  const [openers, setOpeners] = useState<string[]>([]);
  const [openersLoading, setOpenersLoading] = useState(false);

  useEffect(() => {
    viewpointRef.current = viewpoint;
    const pid = personaIdRef.current;
    if (typeof window !== "undefined" && pid) {
      window.localStorage.setItem(viewpointStorageKey(pid), viewpoint);
    }
  }, [viewpoint]);

  // 会话列表刷新（定义在 adapter 之前：useMemo 工厂首帧即引用，避免 TDZ）
  const refreshThreads = useCallback(() => {
    apiListThreads()
      .then((d) => setThreads(Array.isArray(d.threads) ? d.threads : []))
      .catch(() => setThreads([]));
  }, [setThreads]);

  const adapter = useMemo(
    () =>
      createChatAdapter({
        rawHistory,
        viewpoint: viewpointRef,
        threadId: threadIdRef,
        onFollowups: setFollowups,
        // 服务端懒创建了会话：回填激活 id 并刷新列表（拿服务端真实标题 / 时间戳）
        onThreadCreated: (id) => {
          setActiveThreadId(id);
          refreshThreads();
        },
      }),
    [refreshThreads],
  );
  const runtime = useLocalRuntime(adapter);

  // 拉取当前 persona 的 meta（display_name / members / 视角）；切 persona 后需重跑
  const reloadMeta = useCallback(() => {
    fetch(`${API_BASE}/api/meta`, { credentials: "include", headers: shareHeaders() })
      .then((r) => r.json())
      .then((m: MetaResp) => {
        setMeta(m);
        personaIdRef.current = m.persona_id;
        // 从该 persona 的 localStorage 恢复 viewpoint；不在允许范围（分享白名单）
        // 或没存过则用服务端给的 default（已按分享 clamp）
        const stored = loadViewpointFor(m.persona_id);
        const fallback = m.default_viewpoint ?? DEFAULT_VIEWPOINT;
        const next = m.viewpoints?.includes(stored) ? stored : fallback;
        if (next !== viewpointRef.current) {
          setViewpoint(next);
        }
      })
      .catch(() => setMeta(null));
  }, [setMeta, setViewpoint]);

  useEffect(() => {
    reloadMeta();
  }, [reloadMeta]);

  // 管理员：拉就绪 persona 列表（非管理员返回空 → 下拉退回只读 pill）
  useEffect(() => {
    if (!auth.isAdmin) {
      setPersonas([]);
      return;
    }
    getChatPersonas()
      .then((d) => setPersonas(Array.isArray(d.personas) ? d.personas : []))
      .catch(() => setPersonas([]));
  }, [auth.isAdmin]);

  // 首屏开场问题：L5 就绪时按当前 persona+视角拉取；切 persona / 切视角都会重拉
  // 加载中显示骨架，失败 / 关闭开关则为空（不渲染）
  useEffect(() => {
    if (!meta?.has_l5) {
      setOpeners([]);
      setOpenersLoading(false);
      return;
    }
    let cancelled = false;
    setOpeners([]);
    setOpenersLoading(true);
    fetch(`${API_BASE}/api/openers?self=${viewpoint}`, {
      credentials: "include",
      headers: shareHeaders(),
    })
      .then((r) => r.json())
      .then((d: { items?: string[] }) => {
        if (!cancelled) setOpeners(Array.isArray(d.items) ? d.items : []);
      })
      .catch(() => {
        if (!cancelled) setOpeners([]);
      })
      .finally(() => {
        if (!cancelled) setOpenersLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [viewpoint, meta?.has_l5, meta?.persona_id]);

  // 会话列表：进页面 / 切 persona 时拉取
  useEffect(() => {
    if (!meta?.persona_id) return;
    refreshThreads();
  }, [meta?.persona_id, refreshThreads]);

  // 新对话：清空当前会话态，回到未选中（下一轮由服务端懒创建补 id）
  const newThread = useCallback(() => {
    rawHistory.current = [];
    threadIdRef.current = null;
    setActiveThreadId(null);
    runtime.thread.reset([]);
    setFollowups([]);
    setSidebarOpen(false);
  }, [runtime]);

  // 管理员切换 persona：写 session → 重拉 meta / 会话列表 → 回到该 persona 的空会话
  const switchPersona = useCallback(
    async (id: string) => {
      if (id === personaIdRef.current) return;
      try {
        await selectPersona(id);
      } catch {
        return; // 切换失败（如权限）静默；保持当前 persona
      }
      reloadMeta();
      refreshThreads();
      newThread();
    },
    [reloadMeta, refreshThreads, newThread],
  );

  // 载入某条历史会话：反构 → reset 种入 → 同步 rawHistory / 视角 / 激活 id
  const selectThread = useCallback(
    async (id: number) => {
      try {
        const detail = await apiGetThread(id);
        rawHistory.current = detail.messages;
        threadIdRef.current = id;
        runtime.thread.reset(rawToThreadMessages(detail.messages));
        setActiveThreadId(id);
        setViewpoint(detail.viewpoint);
        setFollowups([]);
        setSidebarOpen(false);
      } catch {
        /* 载入失败静默；用户可重试 */
      }
    },
    [runtime],
  );

  const renameThreadHandler = useCallback((id: number, title: string) => {
    setThreads((prev) => prev.map((t) => (t.id === id ? { ...t, title } : t)));
    void apiRenameThread(id, title).catch(() => {});
  }, [setThreads]);

  const deleteThreadHandler = useCallback(
    (id: number) => {
      if (!window.confirm("删除这条对话？不可恢复。")) return;
      setThreads((prev) => prev.filter((t) => t.id !== id));
      void apiDeleteThread(id).catch(() => {});
      if (id === threadIdRef.current) newThread();
    },
    [newThread, setThreads],
  );

  const onReset = () => newThread();

  // 切视角：会话绑定创建时的视角，故切视角 = 起一条该视角的新对话（不销毁旧会话）
  const onSwitchViewpoint = (v: Viewpoint) => {
    if (v === viewpoint) return;
    setViewpoint(v);
    newThread();
  };

  const currentLabel = viewpointLabel(viewpoint, meta);
  const viewpoints: Viewpoint[] = meta?.viewpoints ?? ["p1", "p2", "objective"];
  const showViewpointSwitcher = viewpoints.length > 1;

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="chat-shell flex h-full w-full overflow-hidden">
        {/* 桌面会话列表侧栏 */}
        <aside className="hidden w-64 shrink-0 flex-col border-r border-border sm:flex">
          <ThreadSidebar
            threads={threads}
            activeThreadId={activeThreadId}
            viewpointLabel={(v) => viewpointLabel(v, meta)}
            onSelect={(id) => void selectThread(id)}
            onNew={newThread}
            onRename={renameThreadHandler}
            onDelete={deleteThreadHandler}
          />
        </aside>

        <main className="flex h-full min-w-0 flex-1 flex-col">
          <header className="chat-header relative z-10 flex items-center gap-2.5 px-3 py-2 sm:gap-3 sm:px-4">
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              className="flex size-9 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground sm:hidden"
              aria-label="切换侧栏"
            >
              <Menu className="size-5" />
            </button>
            <div className="chat-mark shrink-0" aria-hidden>
              <Radar className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="chat-wordmark hidden sm:block">deepseek · memoir</p>
              <div className="flex items-center gap-2">
                <h1 className="truncate text-[15px] font-semibold leading-tight tracking-tight">
                  关系全景顾问
                </h1>
                {meta?.display_name && (
                  <PersonaSwitcher
                    personas={personas}
                    currentId={meta.persona_id}
                    displayName={meta.display_name}
                    onSelect={(id) => void switchPersona(id)}
                  />
                )}
              </div>
              <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <span
                  className={`size-1.5 shrink-0 rounded-full ${
                    meta?.has_l5
                      ? "bg-primary shadow-[0_0_6px_1px_var(--color-primary)]"
                      : "bg-amber-400"
                  }`}
                  aria-hidden
                />
                {meta?.has_l5 ? (
                  <span className="min-w-0 truncate">
                    档案已就绪
                    <span className="px-1 text-muted-foreground/40">·</span>
                    视角 <span className="text-foreground/85">{currentLabel}</span>
                  </span>
                ) : (
                  <span className="min-w-0 truncate">
                    档案未就绪，请先运行 run_pipeline.py
                  </span>
                )}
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
                        ? "chat-vp-active bg-primary text-primary-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {viewpointLabel(v, meta)}
                  </button>
                );
              })}
            </div>
            )}

            {auth.isAdmin && (
              <a
                href="/assist"
                className="hidden rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground sm:block"
              >
                回复助手
              </a>
            )}
            {auth.isAdmin && (
              <a
                href="/admin"
                className="hidden rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground sm:block"
              >
                管理后台
              </a>
            )}
            {auth.share && (
              <button
                type="button"
                onClick={() => void auth.exitShare()}
                className="hidden rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground sm:block"
              >
                退出分享
              </button>
            )}

            <button
              type="button"
              onClick={onReset}
              className="hidden rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground sm:block"
            >
              新对话
            </button>
          </header>

          {meta && meta.llm_key_configured === false && (
            <div className="flex items-start gap-2 border-b border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200/90 sm:px-4">
              <KeyRound className="mt-0.5 size-3.5 shrink-0" />
              <span>
                未配置 LLM API Key
                {meta.llm_key_env ? `（${meta.llm_key_env}）` : ""}
                ：当前可浏览 demo 档案，在 <code className="rounded bg-black/30 px-1">.env</code>{" "}
                填入后重启容器即可对话。
              </span>
            </div>
          )}

          <div className="min-h-0 flex-1">
            <Thread
              followups={followups}
              openers={openers}
              openersLoading={openersLoading}
            />
          </div>
        </main>

        {sidebarOpen && (
          <div
            className="fixed inset-0 z-40 sm:hidden"
            onClick={() => setSidebarOpen(false)}
          >
            <div className="absolute inset-0 bg-black/60" />
            <div
              className="absolute left-0 top-0 flex h-full w-[85%] max-w-sm flex-col bg-background shadow-xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-border px-4 py-2">
                <span className="text-sm font-medium">对话</span>
                <button
                  type="button"
                  onClick={() => setSidebarOpen(false)}
                  className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                  aria-label="关闭"
                >
                  <X className="size-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <ThreadSidebar
                  threads={threads}
                  activeThreadId={activeThreadId}
                  viewpointLabel={(v) => viewpointLabel(v, meta)}
                  onSelect={(id) => void selectThread(id)}
                  onNew={newThread}
                  onRename={renameThreadHandler}
                  onDelete={deleteThreadHandler}
                />
              </div>
              {showViewpointSwitcher && (
              <div className="border-t border-border px-4 py-3">
                <div className="text-[11px] uppercase tracking-wide text-muted-foreground">
                  新对话视角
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
                            ? "chat-vp-active bg-primary text-primary-foreground"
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
              {(auth.isAdmin || auth.share) && (
                <nav className="flex flex-col gap-1.5 border-t border-border px-4 py-3">
                  {auth.isAdmin && (
                    <a
                      href="/assist"
                      className="rounded-md border border-border px-3 py-2 text-sm text-muted-foreground hover:text-foreground"
                    >
                      回复助手
                    </a>
                  )}
                  {auth.isAdmin && (
                    <a
                      href="/admin"
                      className="rounded-md border border-border px-3 py-2 text-sm text-muted-foreground hover:text-foreground"
                    >
                      管理后台
                    </a>
                  )}
                  {auth.share && (
                    <button
                      type="button"
                      onClick={() => void auth.exitShare()}
                      className="rounded-md border border-border px-3 py-2 text-left text-sm text-muted-foreground hover:text-foreground"
                    >
                      退出分享
                    </button>
                  )}
                </nav>
              )}
            </div>
          </div>
        )}
      </div>
    </AssistantRuntimeProvider>
  );
}
