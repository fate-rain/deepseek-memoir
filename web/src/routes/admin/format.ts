/** Admin 后台共享格式化工具（从各 tab 去重收口）。 */

/** 字节数 → 人类可读（B/KB/MB/GB）。 */
export function fmtSize(bytes?: number | null): string {
  if (bytes == null) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

/** epoch 秒 → 本地时间字符串（24h）。 */
export function fmtTs(t?: number | null): string {
  if (!t) return "-";
  return new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
}

/** 毫秒 → 紧凑时长（ms / s / m s）。 */
export function fmtDuration(ms?: number | null): string {
  if (ms == null) return "-";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.floor((ms % 60_000) / 1000);
  return `${m}m${s}s`;
}

/** 0~1 小数 → 百分比字符串。 */
export function pct(n?: number | null): string {
  if (n == null) return "-";
  return `${(n * 100).toFixed(1)}%`;
}

/** ISO 时间串 → 紧凑「MM-DD HH:mm」。 */
export function shortDate(s?: string | null): string {
  if (!s) return "-";
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  if (m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
  return s.slice(0, 16);
}

/** 产物绝对路径 → 从 personas/ 或 raws/ 起的相对片段（更短易读）。 */
export function shortPath(p: string): string {
  const idx = p.indexOf("/personas/");
  if (idx >= 0) return p.slice(idx + 1);
  const idx2 = p.indexOf("/raws/");
  if (idx2 >= 0) return p.slice(idx2 + 1);
  return p;
}
