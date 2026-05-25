/** 认证 + 管理 API 封装（P3-1）。
 *
 * 所有请求都带 `credentials: 'include'`；401 时抛专用错误，便于上层
 * 弹回引导页。
 */
import { API_BASE } from "../config";

export type Role = "host" | "party" | "viewer";

export interface MeResp {
  user_id: number | null;
  display_name: string;
  role: Role | null;
  member_id: string | null;
  persona_id: string;
  auth_enabled: boolean;
  anonymous: boolean;
}

export interface LoginResp {
  user_id: number;
  display_name: string;
  role: Role;
  member_id: string | null;
  persona_id: string;
}

export interface UserView {
  id: number;
  persona_id: string;
  role: Role;
  member_id: string | null;
  display_name: string;
  disabled: boolean;
  disabled_at: number | null;
  created_at: number;
  updated_at: number;
  tokens_active: number;
  last_used_at: number | null;
}

export interface TokenView {
  id: number;
  user_id: number;
  token_prefix: string;
  label: string | null;
  last_used_at: number | null;
  revoked_at: number | null;
  created_at: number;
}

export interface CreateUserBody {
  persona_id: string;
  role: Role;
  member_id?: string | null;
  display_name: string;
  token_label?: string | null;
}

export interface UpdateUserBody {
  display_name?: string;
  role?: Role;
  member_id?: string | null;
  disabled?: boolean;
}

export interface CreateUserResp {
  user: UserView;
  token: string;
  share_link: string;
}

export interface AddTokenResp {
  token_id: number;
  token: string;
  share_link: string;
}

export class UnauthorizedError extends Error {
  readonly status: 401 | 403;
  constructor(status: 401 | 403) {
    super(status === 401 ? "未登录或会话已过期" : "权限不足");
    this.status = status;
  }
}

async function call<T>(
  path: string,
  init: RequestInit & { _expectStatus?: number | "any" } = {},
): Promise<T> {
  const { _expectStatus, ...rest } = init;
  const r = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      ...(rest.body ? { "Content-Type": "application/json" } : {}),
      ...(rest.headers ?? {}),
    },
    ...rest,
  });
  if (r.status === 401 || r.status === 403) {
    throw new UnauthorizedError(r.status as 401 | 403);
  }
  if (_expectStatus === "any") {
    return undefined as T;
  }
  if (!r.ok) {
    let detail: string;
    try {
      const j = await r.json();
      detail = (j as { detail?: string }).detail ?? "";
    } catch {
      detail = await r.text().catch(() => "");
    }
    throw new Error(`${rest.method ?? "GET"} ${path} → ${r.status}: ${detail.slice(0, 200)}`);
  }
  if (r.status === 204) {
    return undefined as T;
  }
  return (await r.json()) as T;
}

// ============================================================
// 认证
// ============================================================

export function login(token: string): Promise<LoginResp> {
  return call("/api/login", {
    method: "POST",
    body: JSON.stringify({ k: token }),
  });
}

export function logout(): Promise<{ ok: true }> {
  return call("/api/logout", { method: "POST" });
}

/** /api/me 永远 200（auth disabled 时返匿名占位）。专门吞掉 401 → null 让 UI 弹引导页。 */
export async function me(): Promise<MeResp | null> {
  try {
    return await call<MeResp>("/api/me");
  } catch (e) {
    if (e instanceof UnauthorizedError) return null;
    throw e;
  }
}

// ============================================================
// 管理 API（host only）
// ============================================================

export function listUsers(): Promise<UserView[]> {
  return call("/api/admin/users");
}

export function createUser(body: CreateUserBody): Promise<CreateUserResp> {
  return call("/api/admin/users", { method: "POST", body: JSON.stringify(body) });
}

export function updateUser(userId: number, body: UpdateUserBody): Promise<UserView> {
  return call(`/api/admin/users/${userId}`, { method: "PATCH", body: JSON.stringify(body) });
}

export function deleteUser(userId: number): Promise<void> {
  return call(`/api/admin/users/${userId}`, { method: "DELETE" });
}

export function listTokens(userId: number): Promise<TokenView[]> {
  return call(`/api/admin/users/${userId}/tokens`);
}

export function addToken(
  userId: number,
  body: { label?: string | null } = {},
): Promise<AddTokenResp> {
  return call(`/api/admin/users/${userId}/tokens`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function revokeToken(tokenId: number): Promise<void> {
  return call(`/api/admin/tokens/${tokenId}`, { method: "DELETE" });
}
