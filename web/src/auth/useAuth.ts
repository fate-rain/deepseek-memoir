/** Context + `useAuth()` hook 单独拆文件，避免与 `AuthProvider` 同文件
 * 触发 `react-refresh/only-export-components` 规则。
 */
import { createContext, useContext } from "react";

import type { MeResp, ShareCtx } from "./api";
import type { Viewpoint } from "../types";

export interface AuthContextValue {
  /** 启动上下文（鉴权开关 + 是否管理员 + 当前分享）。 */
  me: MeResp;
  /** 是否启用了强制鉴权（WEFLOW_AUTH_ENABLED）。 */
  authEnabled: boolean;
  /** 是否管理员（admin session 有效）。 */
  isAdmin: boolean;
  /** 当前打开的分享档案；无则 null。 */
  share: ShareCtx | null;
  /** 分享允许的视角白名单；null = 不受限（管理员/匿名）。 */
  allowedViewpoints: Viewpoint[] | null;
  /** 退出管理员登录（清 admin session）。 */
  adminLogout: () => Promise<void>;
  /** 退出当前分享视图（清 share session）。 */
  exitShare: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth() 必须在 <AuthProvider> 内使用");
  return ctx;
}
