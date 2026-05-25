/** 全局登录态 + URL `?k=` 自动登录（P3-1）。
 *
 * 启动流程：
 * 1. 读 URL 上的 `?k=<token>`：若存在 → POST /api/login → history.replaceState
 *    立刻把 `k` 从地址栏抹掉（避免被复制/进 referrer log）
 * 2. 调 GET /api/me 拉当前身份
 * 3. 若 `auth_enabled=true` 且 `anonymous=true` → 渲染引导页（拦下整个 app）
 * 4. 否则注入 `useAuth()` 给业务组件
 *
 * 这里把"是否已登录"和"是否启用了 auth"分开：
 * - auth disabled（dev / 老前端）：me() 返匿名占位，照常进 app
 * - auth enabled + 已登录：me() 返真身份
 * - auth enabled + 未登录：me() 返匿名 → 引导页
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { login, logout as logoutApi, me, type MeResp } from "./api";
import { AuthContext, type AuthContextValue } from "./useAuth";
import { Welcome } from "./Welcome";

interface ProviderProps {
  children: ReactNode;
}

/** 把 URL 上的 `?k=...` 抠出来并立刻清掉，避免外泄。 */
function consumeUrlToken(): string | null {
  if (typeof window === "undefined") return null;
  const sp = new URLSearchParams(window.location.search);
  const k = sp.get("k");
  if (!k) return null;
  sp.delete("k");
  const next = sp.toString();
  const newUrl =
    window.location.pathname +
    (next ? `?${next}` : "") +
    window.location.hash;
  window.history.replaceState({}, "", newUrl);
  return k;
}

type Phase =
  | { kind: "loading" }
  | { kind: "ready"; me: MeResp }
  | { kind: "login_failed"; reason: string };

export function AuthProvider({ children }: ProviderProps) {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const bootRef = useRef(false);

  const bootstrap = useCallback(async () => {
    const urlToken = consumeUrlToken();
    if (urlToken) {
      try {
        await login(urlToken);
      } catch (e) {
        // login 失败：依然继续 me()，让 server 决定是匿名还是 401
        console.warn("login failed", e);
      }
    }
    try {
      const m = await me();
      if (m === null) {
        setPhase({ kind: "login_failed", reason: "会话过期，请重新打开链接" });
        return;
      }
      setPhase({ kind: "ready", me: m });
    } catch (e) {
      setPhase({
        kind: "login_failed",
        reason: e instanceof Error ? e.message : String(e),
      });
    }
  }, []);

  useEffect(() => {
    if (bootRef.current) return;
    bootRef.current = true;
    void bootstrap();
  }, [bootstrap]);

  if (phase.kind === "loading") {
    return (
      <div className="flex h-full w-full items-center justify-center text-sm text-muted-foreground">
        加载中…
      </div>
    );
  }

  if (phase.kind === "login_failed") {
    return <Welcome reason={phase.reason} />;
  }

  const m = phase.me;
  // auth_enabled 且匿名 → 引导页（无效/过期/未登录）
  if (m.auth_enabled && m.anonymous) {
    return <Welcome />;
  }

  const value: AuthContextValue = {
    me: m,
    isAuthed: !m.anonymous,
    isHost: m.role === "host",
    isViewer: m.role === "viewer",
    logout: async () => {
      try {
        await logoutApi();
      } catch {
        /* ignore */
      }
      // 退出后回到登录态：再跑一遍 bootstrap（auth_enabled 时会跳引导页）
      setPhase({ kind: "loading" });
      bootRef.current = false;
      void bootstrap();
    },
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
