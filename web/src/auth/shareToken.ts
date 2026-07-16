/** 分享 token 的 per-tab 存储（sessionStorage）。
 *
 * 关键：用 `sessionStorage` 而非 cookie / localStorage——sessionStorage 按标签页
 * 隔离，所以同一浏览器开多条分享链接（每个标签页一条）彼此独立、互不覆盖，也
 * 不会动到管理员 cookie。每个 API 请求把 token 放进 `X-Weflow-Share` 头带给后端。
 */
const KEY = "weflow:share-token";
export const SHARE_HEADER = "X-Weflow-Share";

export function getShareToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function setShareToken(token: string): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(KEY, token);
  } catch {
    /* ignore */
  }
}

export function clearShareToken(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}

/** 当前标签页的分享请求头（无 token 时返空对象）。 */
export function shareHeaders(): Record<string, string> {
  const t = getShareToken();
  return t ? { [SHARE_HEADER]: t } : {};
}
