import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  Database,
  FlaskConical,
  History,
  ListChecks,
  Menu,
  Share2,
  ShieldAlert,
  Users,
} from "lucide-react";

import { listPersonas, type PersonaView } from "@/auth/api";
import { useAuth } from "@/auth/useAuth";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { ErrorState } from "./components";
import {
  PersonaContext,
  loadStoredPersona,
  storePersona,
  usePersona,
} from "./persona";
import SharesTab from "./SharesTab";
import DatasetTab from "./DatasetTab";
import PersonasTab from "./PersonasTab";
import RunsTab from "./RunsTab";
import EvalsTab from "./EvalsTab";

const NAV = [
  { key: "personas", label: "档案", desc: "persona 登记与语料上传", icon: Users },
  { key: "dataset", label: "数据集", desc: "原始语料与五层蒸馏产物", icon: Database },
  { key: "runs", label: "运行", desc: "离线流水线触发与实时追踪", icon: History },
  { key: "evals", label: "评估", desc: "golden 评估趋势与明细", icon: ListChecks },
  { key: "shares", label: "分享", desc: "访问链接与视角白名单", icon: Share2 },
] as const;

type TabKey = (typeof NAV)[number]["key"];

// ============================================================
// persona 上下文 Provider（贯通 dataset / runs / evals / shares）
// ============================================================

function PersonaProvider({ children }: { children: ReactNode }) {
  const [personas, setPersonas] = useState<PersonaView[] | null>(null);
  const [persona, setPersonaState] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listPersonas()
      .then((list) => {
        setPersonas(list);
        const stored = loadStoredPersona();
        setPersonaState(
          stored && list.some((p) => p.id === stored) ? stored : (list[0]?.id ?? ""),
        );
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  const setPersona = useCallback((id: string) => {
    storePersona(id);
    setPersonaState(id);
  }, []);

  if (error) {
    return (
      <div className="admin-shell flex h-full w-full items-center justify-center p-6">
        <div className="w-full max-w-md">
          <ErrorState message={error} />
        </div>
      </div>
    );
  }
  if (!personas || !persona) {
    return (
      <div className="admin-shell flex h-full w-full items-center justify-center">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <span className="size-1.5 animate-pulse rounded-full bg-primary" />
          加载 persona…
        </div>
      </div>
    );
  }

  return (
    <PersonaContext.Provider value={{ persona, setPersona, personas }}>
      {children}
    </PersonaContext.Provider>
  );
}

function PersonaSelector() {
  const { persona, setPersona, personas } = usePersona();
  return (
    <Select value={persona} onValueChange={setPersona}>
      <SelectTrigger className="h-9 w-full text-xs">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {personas.map((p) => (
          <SelectItem key={p.id} value={p.id}>
            {p.display_name}
            <span className="ml-2 font-mono text-[10px] text-muted-foreground">{p.id}</span>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function PersonaPill() {
  const { persona, personas } = usePersona();
  const current = personas.find((p) => p.id === persona);
  return (
    <div className="hidden items-center gap-2 rounded-full border border-white/8 bg-white/3 py-1.5 pl-3 pr-3.5 sm:flex">
      <span className="size-1.5 rounded-full bg-emerald-400 shadow-[0_0_8px_0] shadow-emerald-400/70" />
      <span className="text-[11px] text-muted-foreground">当前 persona</span>
      <span className="text-xs font-medium text-foreground">
        {current?.display_name ?? persona}
      </span>
      <span className="font-mono text-[10px] text-muted-foreground">{persona}</span>
    </div>
  );
}

// ============================================================
// 侧边栏 rail（桌面常驻 / 移动端抽屉复用同一组件）
// ============================================================

function Sidebar({
  tab,
  onTab,
  className,
}: {
  tab: TabKey;
  onTab: (k: TabKey) => void;
  className?: string;
}) {
  return (
    <aside
      className={cn(
        "flex w-60 shrink-0 flex-col border-r border-white/8 bg-(--admin-rail) px-3 py-4",
        className,
      )}
    >
      <div className="flex items-center gap-2.5 px-2 pb-5">
        <span className="admin-brand-mark">
          <FlaskConical className="size-4" />
        </span>
        <div className="leading-tight">
          <div className="text-sm font-semibold tracking-tight">deepseek-memoir</div>
          <div className="admin-eyebrow mt-0.5">control deck</div>
        </div>
      </div>

      <nav className="flex flex-col gap-1">
        {NAV.map((n) => {
          const Icon = n.icon;
          const active = n.key === tab;
          return (
            <button
              key={n.key}
              type="button"
              data-active={active}
              onClick={() => onTab(n.key)}
              className="admin-nav"
            >
              <Icon className="size-4 shrink-0" />
              <span className="flex-1 text-left">{n.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="mt-auto space-y-3 px-1 pt-5">
        <div>
          <div className="admin-eyebrow mb-1.5 px-1">persona</div>
          <PersonaSelector />
        </div>
        <Link to="/" className="admin-back">
          <ArrowLeft className="size-3.5" />
          返回对话页
        </Link>
      </div>
    </aside>
  );
}

// ============================================================
// Admin 主体
// ============================================================

function AdminShell() {
  const [tab, setTab] = useState<TabKey>("personas");
  const [navOpen, setNavOpen] = useState(false);
  const current = NAV.find((n) => n.key === tab)!;

  const selectTab = (k: TabKey) => {
    setTab(k);
    setNavOpen(false);
  };

  return (
    <TooltipProvider delayDuration={150}>
      <div className="admin-shell flex h-full w-full overflow-hidden text-foreground">
        <Sidebar tab={tab} onTab={selectTab} className="hidden md:flex" />

        {/* 移动端抽屉 */}
        {navOpen && (
          <div className="fixed inset-0 z-50 md:hidden" onClick={() => setNavOpen(false)}>
            <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" />
            <div
              className="absolute left-0 top-0 h-full"
              onClick={(e) => e.stopPropagation()}
            >
              <Sidebar tab={tab} onTab={selectTab} className="h-full shadow-2xl" />
            </div>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-white/8 bg-background/70 px-4 py-3 backdrop-blur sm:px-6 lg:px-8">
            <button
              type="button"
              onClick={() => setNavOpen(true)}
              className="flex size-9 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-white/5 hover:text-foreground md:hidden"
              aria-label="打开导航"
            >
              <Menu className="size-5" />
            </button>
            <div className="min-w-0">
              <div className="admin-eyebrow">控制台 · {current.label}</div>
              <h1 className="mt-0.5 flex items-baseline gap-2 truncate text-base font-semibold tracking-tight">
                {current.label}
                <span className="hidden truncate text-xs font-normal text-muted-foreground sm:inline">
                  {current.desc}
                </span>
              </h1>
            </div>
            <div className="ml-auto">
              <PersonaPill />
            </div>
          </header>

          <main className="min-h-0 flex-1 overflow-auto px-4 py-5 sm:px-6 lg:px-8">
            <div
              key={tab}
              className="mx-auto w-full max-w-6xl duration-300 animate-in fade-in-50 slide-in-from-bottom-1"
            >
              {tab === "personas" && <PersonasTab />}
              {tab === "dataset" && <DatasetTab />}
              {tab === "runs" && <RunsTab />}
              {tab === "evals" && <EvalsTab />}
              {tab === "shares" && <SharesTab />}
            </div>
          </main>
        </div>
      </div>
    </TooltipProvider>
  );
}

export default function Admin() {
  const { authEnabled, isAdmin } = useAuth();
  // auth 开启且非管理员（如分享访客误入 /admin）→ 挡在门外。
  // auth 关闭（dev / 公开演示站）时全部可见；写操作由后端 WEFLOW_DEMO_READONLY 兜底。
  if (authEnabled && !isAdmin) {
    return (
      <div className="admin-shell flex h-full w-full flex-col items-center justify-center gap-4 px-6 text-center">
        <div className="admin-brand-mark">
          <ShieldAlert className="size-5" />
        </div>
        <div>
          <h1 className="text-base font-semibold">需要管理员令牌</h1>
          <p className="mt-2 max-w-sm text-sm text-muted-foreground">
            管理后台仅限部署所有者访问。请用管理员令牌链接（<code>?k=</code>）打开。
          </p>
        </div>
        <Link to="/" className="admin-back">
          <ArrowLeft className="size-3.5" />
          返回对话页
        </Link>
      </div>
    );
  }
  return (
    <PersonaProvider>
      <AdminShell />
    </PersonaProvider>
  );
}
