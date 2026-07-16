/** 管理员 / 分享双体系 API 封装。
 *
 * 所有请求都带 `credentials: 'include'`（管理员 cookie）+ per-tab 分享 token 头；
 * 401/403 时抛专用错误，便于上层弹回引导页。两套体系互不相干：管理员令牌（`?k=`）
 * 写 admin cookie；分享凭证（`?s=`）存 per-tab sessionStorage、靠 `X-Weflow-Share`
 * 头随请求带上，故每条分享/每个标签页彼此独立、互不覆盖。
 */
import { API_BASE } from "../config";
import { shareHeaders } from "./shareToken";
import type { Viewpoint } from "../types";

/** 一份分享档案的访问上下文（persona + 允许视角白名单；空=全部）。 */
export interface ShareCtx {
  id: number;
  persona_id: string;
  display_name: string;
  allowed_viewpoints: Viewpoint[];
}

/** GET /api/me 返回的前端启动上下文。 */
export interface MeResp {
  auth_enabled: boolean;
  is_admin: boolean;
  share: ShareCtx | null;
}

export interface PersonaView {
  id: string;
  display_name: string;
}

/** GET /api/admin/personas 返回：registry 全量档案（含双方身份 / default / 就绪态）。 */
export interface PersonaDetail {
  id: string;
  display_name: string;
  self_wxid: string | null;
  self_name: string | null;
  self_avatar: string | null;
  peer_wxid: string | null;
  peer_name: string | null;
  peer_avatar: string | null;
  is_default: boolean;
  reply_enabled: boolean;
  sync_enabled: boolean;
  ready: boolean;
}

export interface CreatePersonaBody {
  id: string;
  display_name: string;
  self_wxid?: string | null;
  self_name?: string | null;
  self_avatar?: string | null;
  peer_wxid?: string | null;
  peer_name?: string | null;
  peer_avatar?: string | null;
}

export interface UpdatePersonaBody {
  display_name: string;
  self_wxid?: string | null;
  self_name?: string | null;
  self_avatar?: string | null;
  peer_wxid?: string | null;
  peer_name?: string | null;
  peer_avatar?: string | null;
}

export interface UploadRawsResult {
  persona_id: string;
  filename: string;
  n_lines: number;
}

/** POST /api/admin/personas/parse 返回：从语料自动解析出的登记建议（含私聊双方）。 */
export interface ParsePreview {
  suggested_id: string;
  display_name: string;
  self_wxid: string | null;
  self_name: string | null;
  self_avatar: string | null;
  self_identified: boolean;
  peer_wxid: string | null;
  peer_name: string | null;
  peer_avatar: string | null;
  n_messages: number;
  date_range: string | null;
  existing: { id: string; display_name: string } | null;
}

/** GET /api/personas 返回：就绪 persona 列表 + 当前选中（管理员多 persona 切换）。 */
export interface ChatPersonasResp {
  personas: PersonaView[];
  current: string;
}

export interface ShareView {
  id: number;
  persona_id: string;
  allowed_viewpoints: Viewpoint[];
  token_prefix: string;
  label: string | null;
  last_used_at: number | null;
  revoked_at: number | null;
  created_at: number;
}

export interface CreateShareBody {
  persona_id: string;
  allowed_viewpoints?: Viewpoint[] | null;
  label?: string | null;
}

export interface CreateShareResp {
  share_id: number;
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
      ...shareHeaders(),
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
// 启动上下文
// ============================================================

/** /api/me 永远 200（auth disabled 时返匿名上下文）。 */
export function me(): Promise<MeResp> {
  return call<MeResp>("/api/me");
}

// ============================================================
// 管理员体系
// ============================================================

export function adminLogin(token: string): Promise<{ ok: true; is_admin: true }> {
  return call("/api/admin/login", {
    method: "POST",
    body: JSON.stringify({ k: token }),
  });
}

export function adminLogout(): Promise<{ ok: true }> {
  return call("/api/admin/logout", { method: "POST" });
}

// ============================================================
// 分享体系
// ============================================================

/** 校验分享 token（更新 last_used_at）。token 由调用方存进 per-tab sessionStorage。 */
export function openShare(token: string): Promise<ShareCtx> {
  return call("/api/share/open", {
    method: "POST",
    body: JSON.stringify({ s: token }),
  });
}

// ============================================================
// 顾问页 persona 切换（管理员多 persona）
// ============================================================

/** 顾问页 persona 切换器数据源：管理员得就绪列表 + current；非管理员只有 current。 */
export function getChatPersonas(): Promise<ChatPersonasResp> {
  return call("/api/personas");
}

/** 管理员切换正在查看的 persona（写 session，跨标签页共享）。 */
export function selectPersona(id: string): Promise<{ ok: true; persona_id: string }> {
  return call("/api/persona", { method: "POST", body: JSON.stringify({ id }) });
}

// ============================================================
// 管理 API · 分享凭证（admin only）
// ============================================================

export function listPersonas(): Promise<PersonaDetail[]> {
  return call("/api/admin/personas");
}

export function createPersona(body: CreatePersonaBody): Promise<PersonaDetail> {
  return call("/api/admin/personas", { method: "POST", body: JSON.stringify(body) });
}

export function updatePersona(id: string, body: UpdatePersonaBody): Promise<PersonaDetail> {
  return call(`/api/admin/personas/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function setDefaultPersona(id: string): Promise<PersonaDetail> {
  return call(`/api/admin/personas/${encodeURIComponent(id)}/default`, { method: "POST" });
}

export function setReplyEnabled(id: string, enabled: boolean): Promise<PersonaDetail> {
  return call(`/api/admin/personas/${encodeURIComponent(id)}/reply-enabled`, {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
}

export function setSyncEnabled(id: string, enabled: boolean): Promise<PersonaDetail> {
  return call(`/api/admin/personas/${encodeURIComponent(id)}/sync-enabled`, {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
}

export function deletePersona(id: string): Promise<void> {
  return call(`/api/admin/personas/${encodeURIComponent(id)}`, {
    method: "DELETE",
    _expectStatus: "any",
  });
}

/** 只解析不落盘：上传语料拿到自动登记建议（multipart，不走 JSON call 包装）。 */
export async function parsePersonaCorpus(file: File): Promise<ParsePreview> {
  const form = new FormData();
  form.append("file", file);
  const r = await fetch(`${API_BASE}/api/admin/personas/parse`, {
    method: "POST",
    credentials: "include",
    headers: { ...shareHeaders() },
    body: form,
  });
  if (r.status === 401 || r.status === 403) {
    throw new UnauthorizedError(r.status as 401 | 403);
  }
  if (!r.ok) {
    let detail: string;
    try {
      detail = ((await r.json()) as { detail?: string }).detail ?? "";
    } catch {
      detail = await r.text().catch(() => "");
    }
    throw new Error(`解析失败 → ${r.status}: ${detail.slice(0, 200)}`);
  }
  return (await r.json()) as ParsePreview;
}

/** 上传 full_*.jsonl 原始语料（multipart，不走 JSON call 包装）。 */
export async function uploadPersonaRaws(id: string, file: File): Promise<UploadRawsResult> {
  const form = new FormData();
  form.append("file", file);
  const r = await fetch(`${API_BASE}/api/admin/personas/${encodeURIComponent(id)}/raws`, {
    method: "POST",
    credentials: "include",
    headers: { ...shareHeaders() },
    body: form,
  });
  if (r.status === 401 || r.status === 403) {
    throw new UnauthorizedError(r.status as 401 | 403);
  }
  if (!r.ok) {
    let detail: string;
    try {
      detail = ((await r.json()) as { detail?: string }).detail ?? "";
    } catch {
      detail = await r.text().catch(() => "");
    }
    throw new Error(`上传失败 → ${r.status}: ${detail.slice(0, 200)}`);
  }
  return (await r.json()) as UploadRawsResult;
}

export function listShares(personaId?: string): Promise<ShareView[]> {
  const q = personaId ? `?persona_id=${encodeURIComponent(personaId)}` : "";
  return call(`/api/admin/shares${q}`);
}

export function createShare(body: CreateShareBody): Promise<CreateShareResp> {
  return call("/api/admin/shares", { method: "POST", body: JSON.stringify(body) });
}

export function revokeShare(shareId: number): Promise<void> {
  return call(`/api/admin/shares/${shareId}`, { method: "DELETE" });
}
