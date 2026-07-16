/** 全局启动上下文 + URL `?k=`（管理员）/ `?s=`（分享）自动消费。
 *
 * 启动流程：
 * 1. 读 URL 上的 `?k=<token>` / `?s=<token>`：存在则 history.replaceState
 *    立刻抹掉（避免被复制/进 referrer log），再分别 adminLogin / openShare
 * 2. 调 GET /api/me 拉启动上下文（鉴权开关 + 是否管理员 + 当前分享）
 * 3. 若 `auth_enabled` 且既非管理员、又无分享 → 渲染引导页（拦下整个 app）
 * 4. 否则注入 `useAuth()` 给业务组件
 *
 * 两套体系独立：管理员打开分享链接只动 share session，admin 身份不受影响。
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import {
  adminLogin,
  adminLogout as adminLogoutApi,
  me,
  openShare,
  UnauthorizedError,
  type MeResp,
} from "./api";
import { clearShareToken, setShareToken } from "./shareToken";
import { AuthContext, type AuthContextValue } from "./useAuth";
import { Welcome } from "./Welcome";
import type { Viewpoint } from "../types";

interface ProviderProps {
  children: ReactNode;
}

/** 把 URL 上的某个 query 参数抠出来并立刻清掉，避免外泄（用于一次性的 `?k=`）。 */
function consumeUrlParam(name: string): string | null {
  if (typeof window === "undefined") return null;
  const sp = new URLSearchParams(window.location.search);
  const v = sp.get(name);
  if (!v) return null;
  sp.delete(name);
  const next = sp.toString();
  const newUrl =
    window.location.pathname + (next ? `?${next}` : "") + window.location.hash;
  window.history.replaceState({}, "", newUrl);
  return v;
}

/** 只读 query 参数，不改地址栏（`?s=` 一直留着：刷新/书签即可重进同一分享）。 */
function readUrlParam(name: string): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(name) || null;
}

type Phase =
  | { kind: "loading" }
  | { kind: "ready"; me: MeResp }
  | { kind: "failed"; reason: string };

export function AuthProvider({ children }: ProviderProps) {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const bootRef = useRef(false);

  const bootstrap = useCallback(async () => {
    const adminToken = consumeUrlParam("k");
    const shareToken = readUrlParam("s");
    if (adminToken) {
      try {
        await adminLogin(adminToken);
      } catch (e) {
        console.warn("admin login failed", e);
      }
    }
    if (shareToken) {
      // 存进 per-tab sessionStorage（本标签页专属），再校验一次 token 有效性。
      setShareToken(shareToken);
      try {
        await openShare(shareToken);
      } catch (e) {
        console.warn("open share failed", e);
        clearShareToken();
      }
    }
    try {
      const m = await me();
      setPhase({ kind: "ready", me: m });
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        setPhase({ kind: "failed", reason: "会话过期，请重新打开链接" });
        return;
      }
      setPhase({ kind: "failed", reason: e instanceof Error ? e.message : String(e) });
    }
  }, []);

  useEffect(() => {
    if (bootRef.current) return;
    bootRef.current = true;
    void bootstrap();
  }, [bootstrap]);

  const reboot = useCallback(() => {
    setPhase({ kind: "loading" });
    bootRef.current = false;
    void bootstrap();
  }, [bootstrap]);

  if (phase.kind === "loading") {
    return (
      <div className="flex h-full w-full items-center justify-center text-sm text-muted-foreground">
        加载中…
      </div>
    );
  }

  if (phase.kind === "failed") {
    return <Welcome reason={phase.reason} />;
  }

  const m = phase.me;
  // auth_enabled 且既非管理员、又无分享 → 引导页
  if (m.auth_enabled && !m.is_admin && !m.share) {
    return <Welcome />;
  }

  const allowedViewpoints: Viewpoint[] | null =
    m.share && m.share.allowed_viewpoints.length > 0 ? m.share.allowed_viewpoints : null;

  const value: AuthContextValue = {
    me: m,
    authEnabled: m.auth_enabled,
    isAdmin: m.is_admin,
    share: m.share,
    allowedViewpoints,
    adminLogout: async () => {
      try {
        await adminLogoutApi();
      } catch {
        /* ignore */
      }
      reboot();
    },
    exitShare: async () => {
      // 分享身份只在 per-tab sessionStorage，本地清掉即退出，无需服务端往返。
      // 同时抹掉 URL 上的 `?s=`，否则 reboot 会从地址栏把它再读回来。
      clearShareToken();
      consumeUrlParam("s");
      reboot();
    },
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
