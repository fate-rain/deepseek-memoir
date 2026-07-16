/** SSE 客户端：用 XHR + onprogress 接收流式 `data: <json>\n\n` 事件。
 *
 * 之所以不用 fetch + ReadableStream：部分受控浏览器（Playwright/CDP）
 * 与某些跨域场景下，fetch 的响应体会被缓冲到结束才释放。XHR.onprogress 在
 * 所有现代浏览器与 CDP 下都按预期增量回调，最稳。
 */

import type { ServerEvent } from "./types";

export interface SseStreamOptions {
  url: string;
  body: unknown;
  signal?: AbortSignal;
  onEvent: (ev: ServerEvent) => void;
  /** 额外请求头（如 per-tab 分享 token 的 X-Weflow-Share）。 */
  headers?: Record<string, string>;
}

export function postSseStream({
  url,
  body,
  signal,
  onEvent,
  headers,
}: SseStreamOptions): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let lastIndex = 0;
    let buf = "";

    const consume = (chunk: string) => {
      buf += chunk;
      while (true) {
        const m = /\r?\n\r?\n/.exec(buf);
        if (!m) break;
        const block = buf.slice(0, m.index);
        buf = buf.slice(m.index + m[0].length);
        const ev = parseBlock(block);
        if (ev) onEvent(ev);
      }
    };

    const onAbort = () => {
      try {
        xhr.abort();
      } catch {
        /* ignore */
      }
    };
    signal?.addEventListener("abort", onAbort);

    xhr.open("POST", url, true);
    xhr.setRequestHeader("Content-Type", "application/json");
    for (const [k, v] of Object.entries(headers ?? {})) {
      xhr.setRequestHeader(k, v);
    }
    // P3-1：cookie 鉴权要求带 credentials；同源时 no-op，跨源（如 dev 5173→8787）必须显式开
    xhr.withCredentials = true;
    xhr.responseType = "text";

    xhr.onreadystatechange = () => {
      if (xhr.readyState >= 3) {
        const next = xhr.responseText.slice(lastIndex);
        lastIndex = xhr.responseText.length;
        if (next) consume(next);
      }
    };
    xhr.onprogress = () => {
      const next = xhr.responseText.slice(lastIndex);
      lastIndex = xhr.responseText.length;
      if (next) consume(next);
    };
    xhr.onerror = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(new Error("XHR network error"));
    };
    xhr.onabort = () => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    };
    xhr.onload = () => {
      const next = xhr.responseText.slice(lastIndex);
      lastIndex = xhr.responseText.length;
      if (next) consume(next);
      signal?.removeEventListener("abort", onAbort);
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve();
      } else {
        reject(new Error(`HTTP ${xhr.status}: ${xhr.responseText.slice(0, 200)}`));
      }
    };

    xhr.send(JSON.stringify(body));
  });
}

export interface GetSseOptions {
  url: string;
  signal?: AbortSignal;
  /** 事件类型不限于 ServerEvent（回复助手有自己的事件族），故为 unknown。 */
  onEvent: (ev: unknown) => void;
  headers?: Record<string, string>;
}

/** GET 版流式订阅（回复助手用）：与 postSseStream 共用 XHR 增量解析 + parseBlock。 */
export function getSseStream({
  url,
  signal,
  onEvent,
  headers,
}: GetSseOptions): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let lastIndex = 0;
    let buf = "";

    const consume = (chunk: string) => {
      buf += chunk;
      while (true) {
        const m = /\r?\n\r?\n/.exec(buf);
        if (!m) break;
        const block = buf.slice(0, m.index);
        buf = buf.slice(m.index + m[0].length);
        const ev = parseBlock(block);
        if (ev) onEvent(ev);
      }
    };

    const onAbort = () => {
      try {
        xhr.abort();
      } catch {
        /* ignore */
      }
    };
    signal?.addEventListener("abort", onAbort);

    xhr.open("GET", url, true);
    for (const [k, v] of Object.entries(headers ?? {})) {
      xhr.setRequestHeader(k, v);
    }
    xhr.withCredentials = true;
    xhr.responseType = "text";

    const pump = () => {
      const next = xhr.responseText.slice(lastIndex);
      lastIndex = xhr.responseText.length;
      if (next) consume(next);
    };
    xhr.onreadystatechange = () => {
      if (xhr.readyState >= 3) pump();
    };
    xhr.onprogress = pump;
    xhr.onerror = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(new Error("XHR network error"));
    };
    xhr.onabort = () => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    };
    xhr.onload = () => {
      pump();
      signal?.removeEventListener("abort", onAbort);
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve();
      } else {
        reject(new Error(`HTTP ${xhr.status}: ${xhr.responseText.slice(0, 200)}`));
      }
    };

    xhr.send();
  });
}

function parseBlock(block: string): ServerEvent | null {
  const lines = block.split(/\r?\n/);
  const dataLines: string[] = [];
  for (const line of lines) {
    if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).replace(/^ /, ""));
    }
  }
  if (dataLines.length === 0) return null;
  const text = dataLines.join("\n");
  try {
    return JSON.parse(text) as ServerEvent;
  } catch {
    return null;
  }
}
