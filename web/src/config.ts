/** API base：默认 same-origin（生产 / 局域网 IP）。
 *
 * 在 Vite dev 下，浏览器同源是 5173；同主机用 8787 端口直连后端，
 * 避免 Vite 代理缓冲 SSE 的已知问题。手机访问时，把 mac 的 IP 填进 .env.local：
 *   VITE_API_BASE=http://192.168.x.x:8787
 */
const envBase = import.meta.env.VITE_API_BASE as string | undefined;

function defaultBase(): string {
  if (envBase) return envBase;
  if (import.meta.env.DEV && typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8787`;
  }
  return "";
}

export const API_BASE = defaultBase();
