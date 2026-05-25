/** Context + `useAuth()` hook 单独拆文件，避免与 `AuthProvider` 同文件
 * 触发 `react-refresh/only-export-components` 规则。
 */
import { createContext, useContext } from "react";

import type { MeResp } from "./api";

export interface AuthContextValue {
  /** 当前身份；auth disabled 时仍是非空的"匿名"占位。 */
  me: MeResp;
  /** 当前 user 是否真正登录（!anonymous）。 */
  isAuthed: boolean;
  /** 当前 user 是否 host 角色（用于 admin tab 显示）。 */
  isHost: boolean;
  /** 当前 user 是否 viewer（强制 objective 视角）。 */
  isViewer: boolean;
  /** 退出（清 cookie + 跳引导页）。 */
  logout: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth() 必须在 <AuthProvider> 内使用");
  return ctx;
}
