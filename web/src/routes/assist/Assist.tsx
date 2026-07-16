import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, Menu, MessageSquare, Radar, RefreshCw, Settings, ShieldAlert, Sparkles, Target, Telescope, X } from "lucide-react";
import { API_BASE } from "@/config";
import { getSseStream } from "@/sse";
import { shareHeaders } from "@/auth/shareToken";
import { useAuth } from "@/auth/useAuth";
import { Button } from "@/components/ui/button";
import type {
  AssistEvent,
  BranchMeta,
  ChatRoute,
  ReplyDepth,
  ReplyItem,
  SessionMeta,
} from "@/types";
import type { TracePart } from "@/components/trace/ProcessTrace";
import { SessionTimeline, type Entry } from "./SessionTimeline";
import { SceneAnalysisPanel, type AnalysisState } from "./SceneAnalysisPanel";

/** 宽松解析工具返回的 JSON 串；失败原样返回字符串。 */
function tryParseJSON(s: string): unknown {
  try {
    return JSON.parse(s);
  } catch {
    return s;
  }
}

/** reasoning 增量：并入末尾 reasoning 片段，否则新起一段。 */
function appendReasoning(parts: TracePart[], text: string): TracePart[] {
  const last = parts[parts.length - 1];
  if (last && last.type === "reasoning") {
    return [...parts.slice(0, -1), { ...last, text: last.text + text }];
  }
  return [...parts, { type: "reasoning", text }];
}

function addToolCall(
  parts: TracePart[],
  id: string,
  name: string,
  args?: Record<string, unknown>,
): TracePart[] {
  return [...parts, { type: "tool", id, name, args }];
}

function setToolResult(parts: TracePart[], id: string, result: unknown): TracePart[] {
  return parts.map((p) => (p.type === "tool" && p.id === id ? { ...p, result } : p));
}

const DEPTHS: { id: ReplyDepth; label: string; hint: string }[] = [
  { id: "l5", label: "快", hint: "仅 L5，几秒出候选" },
  { id: "facts", label: "准", hint: "L5 + 事实摘要" },
  { id: "tools", label: "最准", hint: "L5 + 现查历史，较慢" },
];

const DEPTH_KEY = "weflow:reply-depth";

function loadDepth(): ReplyDepth {
  if (typeof window === "undefined") return "l5";
  const v = window.localStorage.getItem(DEPTH_KEY);
  return v === "facts" || v === "tools" || v === "l5" ? v : "l5";
}

const COUNTS = [3, 5, 8] as const;
const COUNT_KEY = "weflow:reply-count";

function loadCount(): number {
  if (typeof window === "undefined") return 5;
  const v = Number(window.localStorage.getItem(COUNT_KEY));
  return COUNTS.includes(v as (typeof COUNTS)[number]) ? v : 5;
}

type Status =
  | { kind: "connecting" }
  | { kind: "ready" }
  | { kind: "thinking" }
  | { kind: "error"; message: string };

/** 后端 /history 返回的单行原始结构。 */
type HistoryRow = {
  id: number;
  kind: "msg" | "turn";
  created_at: number;
  text?: string;
  rawid?: string | null;
  turn_mode?: string;
  items?: ReplyItem[];
  coach?: string;
  copied_item?: number | null;
};

/** 对方消息 → 稳定 id：有 rawid 用 `r-<rawid>`（与实时 SSE 统一，跨源去重），否则回落 db id。 */
function msgEntryId(rawid: string | null | undefined, dbId: number): string {
  return rawid ? `r-${rawid}` : `h-${dbId}`;
}

/** 后端历史行 → 前端时间线 Entry（turn 用 db id 当 historyId）。 */
function toEntry(row: HistoryRow): Entry {
  // created_at 为 Unix 秒，前端统一用毫秒喂给 Date
  const ts = row.created_at ? row.created_at * 1000 : undefined;
  if (row.kind === "msg") {
    return { kind: "msg", id: msgEntryId(row.rawid, row.id), text: row.text || "", ts };
  }
  return {
    kind: "turn",
    id: row.id,
    items: Array.isArray(row.items) ? row.items : [],
    status: "ready",
    mode: row.turn_mode === "followup" ? "followup" : "reply",
    historyId: row.id,
    copiedItem: row.copied_item ?? undefined,
    ts,
  };
}

/** 单个会话的前端态；单会话只是 sessions 长度为 1 的特例。 */
type SessionState = {
  meta: SessionMeta;
  entries: Entry[]; // 消息气泡 + 候选轮，按到达顺序混排
  coach: string; // = HEAD 分支 thread（派生，供 Timeline/Inbox/opener 复用）
  head: string;
  branches: BranchMeta[];
  goal: string; // 长期目标（北极星），与分支正交

  unread: number; // 非激活态累计未读消息数
  lastActivityAt: number; // 收件箱排序用
  status: "idle" | "thinking" | "ready";
  analysis: AnalysisState | null; // 全场景深度分析（按需触发）

  cursor: number | null; // 上滑加载更早的游标（null=没有更早）
  historyLoaded: boolean; // 是否已拉过历史首页（每会话只拉一次）
  historyLoading: boolean; // 上滑加载中（防重复触发）
};

/** 守卫壳：auth 开启且非管理员时挡在门外，其余渲染工作区。
 * 与 /admin 行为一致（authEnabled && !isAdmin 才拦，dev/demo 关 auth 时放行）。 */
export default function Assist() {
  const { authEnabled, isAdmin } = useAuth();
  if (authEnabled && !isAdmin) {
    return (
      <div className="chat-shell flex h-full w-full flex-col items-center justify-center gap-4 px-6 text-center">
        <div className="chat-mark" aria-hidden>
          <ShieldAlert className="size-4" />
        </div>
        <div>
          <h1 className="text-base font-semibold">需要管理员令牌</h1>
          <p className="mt-2 max-w-sm text-sm text-muted-foreground">
            回复助手仅限部署所有者访问。请用管理员令牌链接（
            <code className="rounded bg-black/30 px-1">?k=</code>）打开。
          </p>
        </div>
        <a
          href="/"
          className="flex items-center gap-1 rounded-md border border-border px-3 py-1.5 text-xs text-muted-foreground hover:text-foreground"
        >
          <MessageSquare className="size-3.5" />
          返回对话
        </a>
      </div>
    );
  }
  return <AssistWorkspace />;
}

function AssistWorkspace() {
  const [depth, setDepth] = useState<ReplyDepth>(loadDepth);
  const [count, setCount] = useState<number>(loadCount);
  const [status, setStatus] = useState<Status>({ kind: "connecting" });
  const [sessions, setSessions] = useState<Record<string, SessionState>>({});
  const [activeTalker, setActiveTalker] = useState<string | null>(null);
  const [reconnectTick, setReconnectTick] = useState(0);
  const [inboxOpen, setInboxOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [openerLoading, setOpenerLoading] = useState<Record<string, boolean>>({});
  const [hasNewBelow, setHasNewBelow] = useState(false); // 不贴底时来了新消息 → 右下角提示
  const scrollRef = useRef<HTMLDivElement>(null);
  const pendingScrollComp = useRef<number | null>(null); // 上滚前插时补偿滚动位置
  const pendingScrollBottom = useRef(false); // 首次加载 / 切会话后滚到底
  const isNearBottomRef = useRef(true); // 由 onScroll 更新，供追加时判断是否自动跟随

  // 事件回调里读最新激活值，避免闭包旧值导致未读计数算错
  const activeTalkerRef = useRef<string | null>(null);
  useEffect(() => {
    activeTalkerRef.current = activeTalker;
  }, [activeTalker]);

  // 镜像最新 sessions，供 onScroll / 切会话 effect 读游标而不重建回调
  const sessionsRef = useRef(sessions);
  useEffect(() => {
    sessionsRef.current = sessions;
  }, [sessions]);

  useEffect(() => {
    window.localStorage.setItem(DEPTH_KEY, depth);
  }, [depth]);

  useEffect(() => {
    window.localStorage.setItem(COUNT_KEY, String(count));
  }, [count]);

  // 选中会话：切换激活并清掉它的未读；切换即滚到底（微信打开在底部）
  const selectTalker = useCallback((talker: string) => {
    setActiveTalker(talker);
    setHasNewBelow(false);
    pendingScrollBottom.current = true;
    setSessions((prev) => {
      const s = prev[talker];
      if (!s || s.unread === 0) return prev;
      return { ...prev, [talker]: { ...s, unread: 0 } };
    });
  }, []);

  // 主动发起：调 opener 端点，把结果插成时间线上一条「主动发起」turn
  const requestOpener = useCallback(
    async (talker: string, priorThread: string) => {
      setOpenerLoading((m) => ({ ...m, [talker]: true }));
      const tid = Date.now(); // 客户端生成，避免与流的 turn_id（小整数）相撞
      setSessions((prev) => {
        const s = prev[talker];
        if (!s) return prev;
        return {
          ...prev,
          [talker]: {
            ...s,
            entries: [
              ...s.entries,
              { kind: "turn", id: tid, items: [], status: "thinking", ts: Date.now() },
            ],
            lastActivityAt: Date.now(),
          },
        };
      });
      setSettingsOpen(false);

      // 过程事件无 turn_id（单请求单轮），按闭包里的 tid 归位到这条 opener 轮
      const patchTurn = (fn: (e: Extract<Entry, { kind: "turn" }>) => Entry) =>
        setSessions((prev) => {
          const s = prev[talker];
          if (!s) return prev;
          return {
            ...prev,
            [talker]: {
              ...s,
              entries: s.entries.map((e) =>
                e.kind === "turn" && e.id === tid ? fn(e) : e,
              ),
              lastActivityAt: Date.now(),
            },
          };
        });

      const onEv = (raw: unknown) => {
        const ev = raw as AssistEvent;
        switch (ev.type) {
          case "reasoning_delta":
            patchTurn((e) => ({ ...e, trace: appendReasoning(e.trace ?? [], ev.text) }));
            break;
          case "tool_call":
            patchTurn((e) => ({
              ...e,
              trace: addToolCall(e.trace ?? [], ev.id, ev.name, ev.args),
            }));
            break;
          case "tool_result": {
            const parsed = tryParseJSON(ev.result);
            patchTurn((e) => ({ ...e, trace: setToolResult(e.trace ?? [], ev.id, parsed) }));
            break;
          }
          case "reply_item":
            patchTurn((e) => ({ ...e, items: [...e.items, ev.item] }));
            break;
          case "coach":
            if (ev.text) {
              setSessions((prev) => {
                const s = prev[talker];
                if (!s) return prev;
                return {
                  ...prev,
                  [talker]: {
                    ...s,
                    coach: ev.text,
                    branches: s.branches.map((b) =>
                      b.id === s.head ? { ...b, thread: ev.text } : b,
                    ),
                  },
                };
              });
            }
            break;
          case "suggestions":
            setSessions((prev) => {
              const s = prev[talker];
              if (!s) return prev;
              return {
                ...prev,
                [talker]: {
                  ...s,
                  entries: s.entries.map((e) =>
                    e.kind === "turn" && e.id === tid
                      ? {
                          ...e,
                          items: Array.isArray(ev.items) ? ev.items : [],
                          status: "ready",
                          historyId: ev.history_id,
                        }
                      : e,
                  ),
                  coach: ev.coach ? ev.coach : s.coach,
                  branches: ev.coach
                    ? s.branches.map((b) => (b.id === s.head ? { ...b, thread: ev.coach! } : b))
                    : s.branches,
                },
              };
            });
            break;
          case "error":
            patchTurn((e) => ({ ...e, status: "error" }));
            break;
        }
      };

      try {
        await getSseStream({
          url:
            `${API_BASE}/api/reply-suggest/opener?talker=${encodeURIComponent(talker)}&n=${count}` +
            `&prior_thread=${encodeURIComponent(priorThread)}`,
          headers: shareHeaders(),
          onEvent: onEv,
        });
        // 流正常结束但从未定稿（无候选 / 中途异常）→ 收尾成 ready，避免卡在 thinking
        setSessions((prev) => {
          const s = prev[talker];
          if (!s) return prev;
          return {
            ...prev,
            [talker]: {
              ...s,
              entries: s.entries.map((e) =>
                e.kind === "turn" && e.id === tid && e.status === "thinking"
                  ? { ...e, status: "ready" }
                  : e,
              ),
            },
          };
        });
      } catch {
        patchTurn((e) => (e.status === "thinking" ? { ...e, status: "error" } : e));
      } finally {
        setOpenerLoading((m) => ({ ...m, [talker]: false }));
      }
    },
    [count],
  );

  // 深度分析：流式调 /analyze，取证 + 思考过程实时挂到面板，收尾一次性给判读 + 路线
  const requestAnalysis = useCallback(async (talker: string) => {
    setSessions((prev) => {
      const s = prev[talker];
      if (!s) return prev;
      return {
        ...prev,
        [talker]: { ...s, analysis: { loading: true, data: s.analysis?.data ?? null, trace: [] } },
      };
    });

    // 面板 analysis.trace 随过程增量刷新
    const patchTrace = (fn: (parts: TracePart[]) => TracePart[]) =>
      setSessions((prev) => {
        const s = prev[talker];
        if (!s || !s.analysis) return prev;
        return {
          ...prev,
          [talker]: {
            ...s,
            analysis: { ...s.analysis, trace: fn(s.analysis.trace ?? []) },
          },
        };
      });

    const onEv = (raw: unknown) => {
      const ev = raw as AssistEvent;
      switch (ev.type) {
        case "reasoning_delta":
          patchTrace((parts) => appendReasoning(parts, ev.text));
          break;
        case "tool_call":
          patchTrace((parts) => addToolCall(parts, ev.id, ev.name, ev.args));
          break;
        case "tool_result": {
          const parsed = tryParseJSON(ev.result);
          patchTrace((parts) => setToolResult(parts, ev.id, parsed));
          break;
        }
        case "analysis":
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                analysis: {
                  loading: false,
                  data: {
                    analysis: ev.analysis,
                    routes: Array.isArray(ev.routes) ? ev.routes : [],
                  },
                },
              },
            };
          });
          break;
      }
    };

    try {
      await getSseStream({
        url: `${API_BASE}/api/reply-suggest/analyze?talker=${encodeURIComponent(talker)}`,
        headers: shareHeaders(),
        onEvent: onEv,
      });
      // 流结束仍卡在 loading（无 analysis 事件）→ 收尾，保留旧数据（可能为 null）
      setSessions((prev) => {
        const s = prev[talker];
        if (!s || !s.analysis?.loading) return prev;
        return {
          ...prev,
          [talker]: { ...s, analysis: { loading: false, data: s.analysis.data ?? null } },
        };
      });
    } catch {
      setSessions((prev) => {
        const s = prev[talker];
        if (!s) return prev;
        return { ...prev, [talker]: { ...s, analysis: { loading: false, data: s.analysis?.data ?? null } } };
      });
    }
  }, []);

  // 选中路线 = checkout/新建分支：乐观更新 head + branches + coach 并写后端 store
  const selectRoute = useCallback(async (talker: string, route: ChatRoute | null) => {
    setSessions((prev) => {
      const s = prev[talker];
      if (!s) return prev;
      const head = route ? route.id : "main";
      let branches = s.branches;
      if (route && !branches.some((b) => b.id === route.id)) {
        branches = [
          ...branches,
          {
            id: route.id,
            title: route.title,
            direction: route.direction,
            risk: route.risk,
            thread: "",
          },
        ];
      }
      const active = branches.find((b) => b.id === head);
      return { ...prev, [talker]: { ...s, head, branches, coach: active?.thread ?? "" } };
    });
    setSettingsOpen(false);
    try {
      await fetch(`${API_BASE}/api/reply-suggest/route`, {
        method: "POST",
        credentials: "include",
        headers: { ...shareHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify(route ? { talker, route } : { talker }),
      });
    } catch {
      /* 写入失败静默；下一轮可重选 */
    }
  }, []);

  // 设置 / 清除长期目标（北极星）：乐观更新 goal 并写后端 store
  const setGoal = useCallback(async (talker: string, goal: string) => {
    const trimmed = goal.trim();
    setSessions((prev) => {
      const s = prev[talker];
      if (!s) return prev;
      return { ...prev, [talker]: { ...s, goal: trimmed } };
    });
    try {
      await fetch(`${API_BASE}/api/reply-suggest/goal`, {
        method: "POST",
        credentials: "include",
        headers: { ...shareHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ talker, goal: trimmed }),
      });
    } catch {
      /* 写入失败静默；下次可重设 */
    }
  }, []);

  // 复制上报：写后端 + 乐观把本地 turn 的 copiedItem 置上（历史里可见选了哪条）
  const reportCopy = useCallback(
    (historyId: number, item: number) => {
      const talker = activeTalkerRef.current;
      if (!talker) return;
      void fetch(`${API_BASE}/api/reply-suggest/copy`, {
        method: "POST",
        credentials: "include",
        headers: { ...shareHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ talker, history_id: historyId, item }),
      }).catch(() => {});
      setSessions((prev) => {
        const s = prev[talker];
        if (!s) return prev;
        return {
          ...prev,
          [talker]: {
            ...s,
            entries: s.entries.map((e) =>
              e.kind === "turn" && e.historyId === historyId
                ? { ...e, copiedItem: item }
                : e,
            ),
          },
        };
      });
    },
    [],
  );

  // 历史分页拉取写进对应 session：
  // before=null 首页（历史页 ++ 现有未落库 in-flight 轮，随后滚到底）；
  // before=游标 取更早（前插到头部，滚动位置补偿）。
  const loadHistory = useCallback(async (talker: string, before: number | null) => {
    setSessions((prev) => {
      const s = prev[talker];
      if (!s) return prev;
      return { ...prev, [talker]: { ...s, historyLoading: true } };
    });
    try {
      const url =
        `${API_BASE}/api/reply-suggest/history?talker=${encodeURIComponent(talker)}&limit=30` +
        (before != null ? `&before=${before}` : "");
      const r = await fetch(url, { credentials: "include", headers: shareHeaders() });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = (await r.json()) as { entries: HistoryRow[]; next_cursor: number | null };
      const mapped = (Array.isArray(data.entries) ? data.entries : []).map(toEntry);
      setSessions((prev) => {
        const s = prev[talker];
        if (!s) return prev;
        let entries: Entry[];
        if (before != null) {
          // 前插更早
          entries = [...mapped, ...s.entries];
        } else {
          // 首页合并：历史页权威，只保留现有未落库的 in-flight 轮（thinking/opener 生成中/error）
          const inflight = s.entries.filter(
            (e) => e.kind === "turn" && e.historyId == null,
          );
          entries = [...mapped, ...inflight];
          pendingScrollBottom.current = true;
        }
        return {
          ...prev,
          [talker]: {
            ...s,
            entries,
            cursor: data.next_cursor,
            historyLoaded: true,
            historyLoading: false,
          },
        };
      });
    } catch {
      setSessions((prev) => {
        const s = prev[talker];
        if (!s) return prev;
        return { ...prev, [talker]: { ...s, historyLoading: false } };
      });
    }
  }, []);

  // 切会话：视为贴底；未拉过历史则拉首页（滚到底由 layout effect 统一处理）
  useEffect(() => {
    isNearBottomRef.current = true;
    const t = activeTalker;
    if (!t) return;
    const s = sessionsRef.current[t];
    if (s && !s.historyLoaded) void loadHistory(t, null);
  }, [activeTalker, loadHistory]);

  // 滚动：更新贴底状态 + 上滚到顶加载更早
  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    isNearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    if (isNearBottomRef.current) setHasNewBelow(false);
    const t = activeTalkerRef.current;
    if (!t) return;
    const s = sessionsRef.current[t];
    if (s && !s.historyLoading && s.cursor != null && el.scrollTop < 80) {
      pendingScrollComp.current = el.scrollHeight;
      void loadHistory(t, s.cursor);
    }
  }, [loadHistory]);

  // 平滑滚到底（新消息提示钮 / 追加跟随）
  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    setHasNewBelow(false);
  }, []);

  // 当前激活会话的 entries 变化后：前插补偿 / 首次滚到底 / 追加时按贴底决定跟随或提示
  const activeEntries = activeTalker ? sessions[activeTalker]?.entries : undefined;
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (pendingScrollComp.current != null) {
      el.scrollTop += el.scrollHeight - pendingScrollComp.current;
      pendingScrollComp.current = null;
      return;
    }
    if (pendingScrollBottom.current) {
      pendingScrollBottom.current = false;
      el.scrollTop = el.scrollHeight;
      setHasNewBelow(false);
      return;
    }
    if (isNearBottomRef.current) {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    } else {
      setHasNewBelow(true);
    }
  }, [activeEntries]);

  useEffect(() => {
    const ctrl = new AbortController();
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
    // 重新订阅（切档位 / 手动重连 / 自动重连）即把 UI 清回初始态，避免重连间隙残留旧会话。
    // 这是有意的「外部同步重置」，非 React 反模式，故豁免这三行的 set-state-in-effect 告警。
    /* eslint-disable react-hooks/set-state-in-effect */
    setStatus({ kind: "connecting" });
    setSessions({});
    setActiveTalker(null);
    /* eslint-enable react-hooks/set-state-in-effect */

    const onEvent = (raw: unknown) => {
      const ev = raw as AssistEvent;
      switch (ev.type) {
        case "ready": {
          setStatus({ kind: "ready" });
          const metas = Array.isArray(ev.sessions) ? ev.sessions : [];
          const dict: Record<string, SessionState> = {};
          for (const m of metas) {
            const branches = Array.isArray(m.branches) ? m.branches : [];
            const head = m.head ?? "main";
            const active = branches.find((b) => b.id === head);
            dict[m.talker] = {
              meta: m,
              entries: [],
              coach: active?.thread ?? "",
              head,
              branches,
              goal: m.goal ?? "",
              unread: 0,
              lastActivityAt: 0,
              status: "idle",
              analysis: null,
              cursor: null,
              historyLoaded: false,
              historyLoading: false,
            };
          }
          setSessions(dict);
          // 默认选中第一个会话（仅当尚未选中时）
          if (metas.length > 0) {
            setActiveTalker((cur) => cur ?? metas[0].talker);
          }
          break;
        }
        case "message": {
          // 对方一条消息一到就实时追加一个气泡（一条一个）
          const talker = ev.talker;
          if (!talker) break;
          const id = ev.rawid ? `r-${ev.rawid}` : `${Date.now()}-${Math.random()}`;
          setStatus({ kind: "thinking" });
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev; // 理论不会：talker 不在字典则忽略
            // 已存在同 id（历史已载入 / 断连重放同一条）→ 跳过，避免重复气泡
            if (s.entries.some((e) => e.kind === "msg" && e.id === id)) return prev;
            const isActive = talker === activeTalkerRef.current;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: [
                  ...s.entries,
                  { kind: "msg", id, text: ev.text || "", ts: Date.now() },
                ],
                status: "thinking",
                lastActivityAt: Date.now(),
                unread: isActive ? s.unread : s.unread + 1,
              },
            };
          });
          break;
        }
        case "thinking": {
          // 防抖触发：在最新消息下方挂一个「正在生成候选…」占位轮
          const talker = ev.talker;
          if (!talker) break;
          const id = ev.turn_id ?? Date.now();
          setStatus({ kind: "thinking" });
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: [
                  ...s.entries,
                  { kind: "turn", id, items: [], status: "thinking", ts: Date.now() },
                ],
                status: "thinking",
                lastActivityAt: Date.now(),
              },
            };
          });
          break;
        }
        case "reasoning_delta": {
          const talker = ev.talker;
          const id = ev.turn_id;
          if (!talker || id == null) break;
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: s.entries.map((e) =>
                  e.kind === "turn" && e.id === id
                    ? { ...e, trace: appendReasoning(e.trace ?? [], ev.text) }
                    : e,
                ),
              },
            };
          });
          break;
        }
        case "tool_call": {
          const talker = ev.talker;
          const id = ev.turn_id;
          if (!talker || id == null) break;
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: s.entries.map((e) =>
                  e.kind === "turn" && e.id === id
                    ? { ...e, trace: addToolCall(e.trace ?? [], ev.id, ev.name, ev.args) }
                    : e,
                ),
              },
            };
          });
          break;
        }
        case "tool_result": {
          const talker = ev.talker;
          const id = ev.turn_id;
          if (!talker || id == null) break;
          const parsed = tryParseJSON(ev.result);
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: s.entries.map((e) =>
                  e.kind === "turn" && e.id === id
                    ? { ...e, trace: setToolResult(e.trace ?? [], ev.id, parsed) }
                    : e,
                ),
              },
            };
          });
          break;
        }
        case "reply_item": {
          const talker = ev.talker;
          const id = ev.turn_id;
          if (!talker || id == null) break;
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: s.entries.map((e) =>
                  e.kind === "turn" && e.id === id
                    ? { ...e, items: [...e.items, ev.item] }
                    : e,
                ),
                lastActivityAt: Date.now(),
              },
            };
          });
          break;
        }
        case "coach": {
          const talker = ev.talker;
          if (!talker || !ev.text) break;
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                coach: ev.text,
                branches: s.branches.map((b) =>
                  b.id === s.head ? { ...b, thread: ev.text } : b,
                ),
              },
            };
          });
          break;
        }
        case "suggestions": {
          const talker = ev.talker;
          if (!talker) break;
          const id = ev.turn_id ?? -1;
          setStatus({ kind: "ready" });
          setSessions((prev) => {
            const s = prev[talker];
            if (!s) return prev;
            return {
              ...prev,
              [talker]: {
                ...s,
                entries: s.entries.map((e) =>
                  e.kind === "turn" && e.id === id
                    ? {
                        ...e,
                        items: Array.isArray(ev.items) ? ev.items : [],
                        status: "ready",
                        mode: ev.kind === "followup" ? "followup" : "reply",
                        historyId: ev.history_id,
                      }
                    : e,
                ),
                // 非空才覆盖：空 coach 时后端仍用旧主线，前端也别清
                coach: ev.coach ? ev.coach : s.coach,
                branches: ev.coach
                  ? s.branches.map((b) => (b.id === s.head ? { ...b, thread: ev.coach! } : b))
                  : s.branches,
                status: "ready",
              },
            };
          });
          break;
        }
        case "error":
          setStatus({ kind: "error", message: ev.message || "未知错误" });
          break;
      }
    };

    const url = `${API_BASE}/api/reply-suggest/stream?depth=${depth}&n=${count}`;
    getSseStream({ url, signal: ctrl.signal, headers: shareHeaders(), onEvent }).catch(
      (e: unknown) => {
        if (ctrl.signal.aborted) return;
        setStatus({
          kind: "error",
          message: e instanceof Error ? e.message : "连接断开",
        });
        // 非主动断开 → 3s 后自动重连
        reconnectTimer = setTimeout(() => setReconnectTick((t) => t + 1), 3000);
      },
    );

    return () => {
      ctrl.abort();
      if (reconnectTimer) clearTimeout(reconnectTimer);
    };
  }, [depth, count, reconnectTick]);

  const active = activeTalker ? sessions[activeTalker] : undefined;
  const lastTurn = (active?.entries ?? []).filter((e) => e.kind === "turn").at(-1);
  const itemCount = lastTurn && lastTurn.kind === "turn" ? lastTurn.items.length : 0;

  return (
    <div className="chat-shell flex h-full w-full flex-col">
      {/* 顶部：带状态点的品牌图标 | 状态文案 | 齿轮(档位) + 返回 */}
      <header className="chat-header relative flex items-center gap-3 p-4 sm:px-6">
        <button
          type="button"
          onClick={() => setInboxOpen((v) => !v)}
          className="flex size-9 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground sm:hidden"
          aria-label="切换收件箱"
        >
          <Menu className="size-5" />
        </button>
        <div className="chat-mark-wrap shrink-0">
          <div className="chat-mark" aria-hidden>
            <Radar className="size-4" />
          </div>
          <span
            className={`chat-status-pip chat-status-pip--${statusTone(status)}`}
            aria-hidden
          />
        </div>

        <div className="min-w-0 flex-1 leading-tight">
          {active && (
            <p className="truncate text-[13px] font-semibold tracking-tight text-foreground">
              {active.meta.display_name}
            </p>
          )}
          <InlineStatus
            status={status}
            itemCount={itemCount}
            hasName={!!active}
            onRetry={() => setReconnectTick((t) => t + 1)}
          />
        </div>

        <button
          type="button"
          onClick={() => setSettingsOpen(true)}
          disabled={!activeTalker}
          className="flex shrink-0 items-center gap-1.5 rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground disabled:opacity-40 disabled:pointer-events-none"
          aria-label={`打开设置（当前 ${DEPTHS.find((d) => d.id === depth)?.label}·${count}）`}
        >
          <Settings className="size-3.5" />
          <span className="hidden tabular-nums sm:inline">
            {DEPTHS.find((d) => d.id === depth)?.label}·{count}
          </span>
        </button>
        <a
          href="/"
          className="flex shrink-0 items-center gap-1 rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground"
          aria-label="返回对话"
        >
          <MessageSquare className="size-3.5" />
          <span className="hidden sm:inline">返回对话</span>
        </a>
      </header>

      {/* 主从区：左收件箱 + 右详情 */}
      <div className="flex min-h-0 flex-1">
        {/* 桌面收件箱 */}
        <aside className="hidden w-64 shrink-0 overflow-y-auto border-r border-border sm:block">
          <Inbox
            sessions={sessions}
            activeTalker={activeTalker}
            onSelect={selectTalker}
          />
        </aside>

        {/* 详情：统一时间线（历史 + 实时同一条），右下角新消息提示悬浮不随内容滚动 */}
        <div className="relative min-w-0 flex-1">
          <div ref={scrollRef} onScroll={onScroll} className="h-full overflow-y-auto">
            {activeTalker && sessions[activeTalker] ? (
              <div className="mx-auto flex max-w-2xl flex-col gap-4 p-4 sm:p-6">
                {sessions[activeTalker].entries.length === 0 &&
                !sessions[activeTalker].historyLoading ? (
                  <p className="py-8 text-center text-sm text-muted-foreground">
                    还没有聊天记录（开着助手聊天后开始累积）
                  </p>
                ) : (
                  <SessionTimeline
                    entries={sessions[activeTalker].entries}
                    coach={sessions[activeTalker].coach}
                    talkerName={sessions[activeTalker].meta.display_name}
                    hasMore={sessions[activeTalker].cursor != null}
                    loadingMore={sessions[activeTalker].historyLoading}
                    onCopied={reportCopy}
                  />
                )}
              </div>
            ) : (
              <p className="p-6 text-sm text-muted-foreground">从左侧选择一个会话</p>
            )}
          </div>
          {hasNewBelow && (
            <button
              type="button"
              onClick={() => scrollToBottom(true)}
              className="absolute bottom-4 right-4 z-10 flex items-center gap-1 rounded-full border border-primary/40 bg-background/95 px-3 py-1.5 text-xs text-primary shadow-lg backdrop-blur hover:bg-primary/10"
            >
              有新消息
              <ChevronDown className="size-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* 移动端收件箱抽屉 */}
      {inboxOpen && (
        <div className="fixed inset-0 z-40 sm:hidden" onClick={() => setInboxOpen(false)}>
          <div className="absolute inset-0 bg-black/60" />
          <div
            className="absolute left-0 top-0 flex h-full w-[85%] max-w-sm flex-col bg-background shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-border px-4 py-2">
              <span className="text-sm font-medium">收件箱</span>
              <button
                type="button"
                onClick={() => setInboxOpen(false)}
                className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                aria-label="关闭"
              >
                <X className="size-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <Inbox
                sessions={sessions}
                activeTalker={activeTalker}
                onSelect={(talker) => {
                  selectTalker(talker);
                  setInboxOpen(false);
                }}
              />
            </div>
          </div>
        </div>
      )}

      {/* 设置抽屉（右侧滑出，盖在主区上；桌面 + 移动统一） */}
      {settingsOpen && activeTalker && sessions[activeTalker] && (
        <div className="fixed inset-0 z-40" onClick={() => setSettingsOpen(false)}>
          <div className="absolute inset-0 bg-black/60" />
          <div
            className="absolute right-0 top-0 flex h-full max-h-dvh w-[85%] max-w-md flex-col overflow-hidden bg-background shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex shrink-0 items-center justify-between border-b border-border px-4 py-2">
              <span className="text-sm font-medium">设置</span>
              <button
                type="button"
                onClick={() => setSettingsOpen(false)}
                className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                aria-label="关闭设置"
              >
                <X className="size-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain">
              <div className="flex flex-col gap-4 p-4">
              {/* 1. 深度 + 条数 */}
              <div className="flex flex-wrap items-center gap-3">
                <div
                  className="flex items-center gap-1 rounded-md border border-border p-0.5 text-xs"
                  role="tablist"
                  aria-label="蒸馏深度"
                >
                  {DEPTHS.map((d) => {
                    const isActive = d.id === depth;
                    return (
                      <button
                        key={d.id}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        title={d.hint}
                        onClick={() => setDepth(d.id)}
                        className={`rounded px-2.5 py-1 transition ${
                          isActive
                            ? "bg-primary text-primary-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {d.label}
                      </button>
                    );
                  })}
                </div>

                <div
                  className="flex items-center gap-1 rounded-md border border-border p-0.5 text-xs"
                  role="tablist"
                  aria-label="候选条数"
                >
                  <span className="px-1.5 text-muted-foreground">条数</span>
                  {COUNTS.map((c) => {
                    const isActive = c === count;
                    return (
                      <button
                        key={c}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        onClick={() => setCount(c)}
                        className={`rounded px-2.5 py-1 transition ${
                          isActive
                            ? "bg-primary text-primary-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {c}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 2. 长期目标 */}
              <GoalBar
                key={activeTalker}
                goal={sessions[activeTalker].goal}
                onSave={(g) => void setGoal(activeTalker, g)}
              />

              {/* 3. 操作：深度分析 / 起话头 */}
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-xs"
                  disabled={!!sessions[activeTalker].analysis?.loading}
                  onClick={() => activeTalker && void requestAnalysis(activeTalker)}
                >
                  <Telescope className="size-3.5" />
                  {sessions[activeTalker].analysis?.loading ? "分析中…" : "深度分析"}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-xs"
                  disabled={!!openerLoading[activeTalker]}
                  onClick={() =>
                    activeTalker &&
                    void requestOpener(activeTalker, sessions[activeTalker].coach)
                  }
                >
                  <Sparkles className="size-3.5" />
                  {openerLoading[activeTalker] ? "生成中…" : "帮我起个话头"}
                </Button>
              </div>

              {/* 4. 分支（>1 时） */}
              {sessions[activeTalker].branches.length > 1 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {sessions[activeTalker].branches.map((b) => {
                    const isHead = b.id === sessions[activeTalker].head;
                    const label = b.id === "main" ? "自由判断" : b.title || b.id;
                    return (
                      <button
                        key={b.id}
                        type="button"
                        title={b.direction || undefined}
                        onClick={() =>
                          void selectRoute(
                            activeTalker,
                            b.id === "main"
                              ? null
                              : {
                                  id: b.id,
                                  title: b.title,
                                  direction: b.direction,
                                  why: "",
                                  risk: b.risk,
                                },
                          )
                        }
                        className={`rounded-full border px-3 py-1 text-xs transition ${
                          isHead
                            ? "border-primary/40 bg-primary/10 text-primary"
                            : "border-border text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {isHead ? "● " : ""}
                        {label}
                      </button>
                    );
                  })}
                </div>
              )}

              {/* 5. 分析结果 */}
              {sessions[activeTalker].analysis && (
                <SceneAnalysisPanel
                  state={sessions[activeTalker].analysis!}
                  activeRouteId={sessions[activeTalker].head}
                  onSelect={(route) => void selectRoute(activeTalker, route)}
                  onDismiss={() =>
                    setSessions((prev) => {
                      const s = prev[activeTalker];
                      if (!s) return prev;
                      return { ...prev, [activeTalker]: { ...s, analysis: null } };
                    })
                  }
                />
              )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Inbox({
  sessions,
  activeTalker,
  onSelect,
}: {
  sessions: Record<string, SessionState>;
  activeTalker: string | null;
  onSelect: (talker: string) => void;
}) {
  const list = Object.values(sessions).sort(
    (a, b) => b.lastActivityAt - a.lastActivityAt,
  );

  if (list.length === 0) {
    return <p className="p-4 text-xs text-muted-foreground">暂无会话</p>;
  }

  return (
    <ul>
      {list.map((s) => {
        const talker = s.meta.talker;
        const isActive = talker === activeTalker;
        return (
          <li key={talker}>
            <button
              type="button"
              onClick={() => onSelect(talker)}
              className={`relative flex w-full flex-col gap-1 border-b border-border px-3 py-2.5 text-left transition ${
                isActive ? "bg-primary/8" : "hover:bg-muted/50"
              }`}
            >
              {isActive && (
                <span
                  className="absolute inset-y-0 left-0 w-0.5 bg-primary shadow-[0_0_8px_1px_oklch(0.78_0.16_200/0.6)]"
                  aria-hidden
                />
              )}
              <div className="flex items-center gap-2">
                {s.status === "thinking" && (
                  <span
                    className="size-1.5 shrink-0 rounded-full bg-amber-400"
                    aria-hidden
                  />
                )}
                <span className="min-w-0 flex-1 truncate text-sm font-medium">
                  {s.meta.display_name}
                </span>
                {s.unread > 0 && (
                  <span className="ml-auto inline-flex min-w-4 shrink-0 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-medium leading-4 text-white">
                    {s.unread}
                  </span>
                )}
              </div>
              <p
                className={`truncate text-xs ${
                  s.coach ? "text-muted-foreground" : "text-muted-foreground/50"
                }`}
              >
                {s.coach || "暂无主线"}
              </p>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

const GOAL_PRESETS = ["深入发展", "维持现状", "降温收尾", "设边界"] as const;

/** 长期目标（北极星）编辑条：自由文本框 + 预设 chip（填入不提交）+ 保存/清除。 */
function GoalBar({
  goal,
  onSave,
}: {
  goal: string;
  onSave: (goal: string) => void;
}) {
  const [draft, setDraft] = useState(goal);
  const dirty = draft.trim() !== goal;

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-muted/30 p-3">
      <div className="flex items-center gap-1.5 text-xs font-medium text-foreground">
        <Target className="size-3.5 text-primary" />
        我的长期目标
        {goal && (
          <span className="ml-1 truncate font-normal text-muted-foreground" title={goal}>
            · 当前：{goal}
          </span>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            // Cmd/Ctrl + Enter 保存；普通 Enter 用于换行
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && dirty) {
              e.preventDefault();
              onSave(draft);
            }
          }}
          maxLength={500}
          rows={3}
          placeholder="例：和她发展更深的关系（深度分析与候选都会围绕它）"
          className="min-h-[72px] w-full resize-y rounded-md border border-border bg-background px-2.5 py-1.5 text-xs leading-relaxed outline-none focus:border-primary/50"
        />
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-muted-foreground">
            {draft.length}/500 · ⌘/Ctrl+Enter 保存
          </span>
          <div className="ml-auto flex items-center gap-2">
            {goal && (
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => {
                  setDraft("");
                  onSave("");
                }}
              >
                清除
              </Button>
            )}
            <Button
              size="sm"
              className="h-7 px-3 text-xs"
              disabled={!dirty}
              onClick={() => onSave(draft)}
            >
              保存
            </Button>
          </div>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {GOAL_PRESETS.map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => setDraft(p)}
            className="rounded-full border border-border px-2.5 py-0.5 text-[11px] text-muted-foreground transition hover:border-primary/40 hover:text-foreground"
          >
            {p}
          </button>
        ))}
      </div>
    </div>
  );
}

function statusTone(status: Status): "ready" | "pending" | "error" {
  if (status.kind === "error") return "error";
  if (status.kind === "ready") return "ready";
  return "pending";
  
}

function InlineStatus({
  status,
  itemCount,
  hasName,
  onRetry,
}: {
  status: Status;
  itemCount: number;
  hasName: boolean;
  onRetry: () => void;
}) {
  if (status.kind === "error") {
    return (
      <div className="flex items-center gap-2">
        <span
          className="min-w-0 flex-1 truncate text-[11px] text-amber-300/90"
          title={status.message}
        >
          {status.message}
        </span>
        <button
          type="button"
          onClick={onRetry}
          className="flex shrink-0 items-center gap-1 rounded border border-amber-500/40 px-1.5 py-0.5 text-[11px] text-amber-300/90 hover:bg-amber-500/20"
        >
          <RefreshCw className="size-3" /> 重连
        </button>
      </div>
    );
  }
  const label =
    status.kind === "connecting"
      ? "正在连接…"
      : status.kind === "thinking"
        ? "生成候选中…"
        : itemCount > 0
          ? `已生成 ${itemCount} 条候选`
          : "已连接，等待消息…";
  // 有会话名时状态退居次行（小号弱化）；无会话名时状态即主行（稍大）。
  return (
    <span
      className={
        hasName
          ? "block truncate text-[11px] text-muted-foreground"
          : "block truncate text-[13px] font-medium tracking-tight text-foreground/90"
      }
    >
      {label}
    </span>
  );
}
