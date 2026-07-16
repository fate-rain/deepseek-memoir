import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Copy, Lightbulb, Radar } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { ProcessTrace, type TracePart } from "@/components/trace/ProcessTrace";
import type { ReplyItem } from "@/types";

/** 对方实时消息气泡（一条一个，id=rawid）。 */
export type MsgEntry = { kind: "msg"; id: string; text: string; ts?: number };

/** 一轮候选（防抖后生成，id=turn_id）。 */
export type TurnEntry = {
  kind: "turn";
  id: number;
  items: ReplyItem[];
  status: "thinking" | "ready" | "error";
  /** 该轮生成时刻（毫秒）。 */
  ts?: number;
  /** L2：reply=对方收尾的候选回复；followup=我方收尾后的军师点评+接话。默认 reply。 */
  mode?: "reply" | "followup";
  /** 历史归档行 id（复制上报把手）。 */
  historyId?: number;
  /** 复制了第几条候选（历史高亮）。 */
  copiedItem?: number;
  /** 实时生成时的思考 / 取证过程（内存态，不落库；历史还原轮无此字段）。 */
  trace?: TracePart[];
};

/** 时间线条目：消息气泡与候选轮按到达顺序混排。 */
export type Entry = MsgEntry | TurnEntry;

/** 取名字首字做圆形头像（unicode 安全）。 */
function initial(name: string): string {
  const c = Array.from(name.trim())[0];
  return c || "对";
}

/** 智能相对时间：今天只显时分，昨天带「昨天」，今年更早带月日，跨年带年份。 */
function formatTime(ts: number): string {
  const d = new Date(ts);
  const now = new Date();
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const sameDay = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate();
  if (sameDay(d, now)) return hm;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameDay(d, yesterday)) return `昨天 ${hm}`;
  const md = `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  if (d.getFullYear() === now.getFullYear()) return `${md} ${hm}`;
  return `${d.getFullYear()}-${md} ${hm}`;
}

/** 小号灰字时间戳（对方消息左对齐 / 候选轮右对齐）。 */
function TimeLabel({ ts, align }: { ts?: number; align: "left" | "right" }) {
  if (ts == null) return null;
  return (
    <span
      className={`px-0.5 text-[11px] tabular-nums text-muted-foreground/70 ${
        align === "right" ? "text-right" : "text-left"
      }`}
    >
      {formatTime(ts)}
    </span>
  );
}

/** 对方头像：首字圆形。 */
function PeerAvatar({ name }: { name: string }) {
  return (
    <div
      className="flex size-8 shrink-0 select-none items-center justify-center rounded-full bg-muted text-xs font-medium text-foreground/80"
      aria-hidden
    >
      {initial(name)}
    </div>
  );
}

/** 军师头像：复用品牌雷达渐变标记。 */
function CoachAvatar() {
  return (
    <div className="chat-mark shrink-0" aria-hidden>
      <Radar className="size-4" />
    </div>
  );
}

export function SessionTimeline({
  entries,
  coach,
  talkerName,
  hasMore = false,
  loadingMore = false,
  onCopied,
}: {
  entries: Entry[];
  coach: string;
  /** 对方名（左侧头像首字）。 */
  talkerName: string;
  /** 顶部还有更早历史可上滑加载（cursor != null）。 */
  hasMore?: boolean;
  /** 正在上滑加载更早。 */
  loadingMore?: boolean;
  /** 复制成功回调：上报「某历史轮复制了第几条候选」。 */
  onCopied?: (historyId: number, itemIndex: number) => void;
}) {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // 军师主线折叠态：默认折叠；首次出现（空→有）保持折叠，已有主线后内容再变化才自动展开
  const [coachOpen, setCoachOpen] = useState(false);
  const lastCoachRef = useRef<string>("");
  useEffect(() => {
    if (coach && coach !== lastCoachRef.current) {
      if (lastCoachRef.current) setCoachOpen(true);
      lastCoachRef.current = coach;
    }
  }, [coach]);

  const onCopy = useCallback(async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1500);
    } catch {
      /* 剪贴板不可用时静默 */
    }
  }, []);

  return (
    <>
      {/* 顶部：还有更早历史时提示上滑加载（滚动控制在 Assist） */}
      {hasMore && (
        <p className="text-center text-[11px] text-muted-foreground">
          {loadingMore ? "加载中…" : "上滑加载更早"}
        </p>
      )}

      {/* 军师主线（吸顶常驻、可折叠：默认折叠一行预览，点头部展开；内容更新时自动展开） */}
      {coach && (
        <div className="sticky top-0 z-10 -mt-1 bg-background/95 pb-1 pt-1 backdrop-blur">
          <Card className="border-primary/30 bg-primary/5">
            <span
              className="absolute inset-y-0 left-0 w-0.5 bg-primary shadow-[0_0_10px_1px_oklch(0.78_0.16_200/0.6)]"
              aria-hidden
            />
            <CardContent className="p-0">
              {coachOpen ? (
                <button
                  type="button"
                  onClick={() => setCoachOpen(false)}
                  aria-expanded
                  className="flex w-full items-start gap-2 px-3 py-2.5 text-left"
                >
                  <Lightbulb className="mt-0.5 size-3.5 shrink-0 text-primary" />
                  <div className="min-w-0 flex-1">
                    <div className="mb-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.22em] text-primary">
                      军师主线
                    </div>
                    <p className="whitespace-pre-wrap text-sm leading-relaxed">{coach}</p>
                  </div>
                  <ChevronUp className="mt-0.5 size-3.5 shrink-0 text-primary/60" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setCoachOpen(true)}
                  aria-expanded={false}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left"
                >
                  <Lightbulb className="size-3.5 shrink-0 text-primary" />
                  <p className="min-w-0 flex-1 truncate text-[13px] leading-snug text-muted-foreground">
                    {coach}
                  </p>
                  <ChevronDown className="size-3.5 shrink-0 text-primary/60" />
                </button>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* 微信式左右气泡时间线：对方消息靠左灰气泡，候选回复靠右青气泡 */}
      <div className="flex flex-col gap-3">
        {entries.map((entry) =>
          entry.kind === "msg" ? (
            <div
              key={`m-${entry.id}`}
              className="flex items-start gap-2 chat-rise-l"
            >
              <PeerAvatar name={talkerName} />
              <div className="flex max-w-[76%] flex-col items-start gap-0.5">
                <div className="rounded-2xl rounded-tl-md bg-muted px-3.5 py-2.5">
                  <p className="whitespace-pre-wrap text-[15px] leading-relaxed">
                    {entry.text || "（新消息）"}
                  </p>
                </div>
                <TimeLabel ts={entry.ts} align="left" />
              </div>
            </div>
          ) : (
            <div key={`t-${entry.id}`} className="flex flex-col gap-1.5">
              {/* L2：我方收尾 → 这轮是军师点评 + 接话 */}
              {entry.mode === "followup" &&
                entry.status === "ready" &&
                entry.items.length > 0 && (
                  <p className="text-center text-[11px] text-muted-foreground">
                    你已回复 · 军师点评 / 接话
                  </p>
                )}
              <div className="flex flex-row-reverse items-start gap-2">
                <CoachAvatar />
                <div className="flex min-w-0 flex-col items-end gap-2">
                  {/* 思考 / 取证执行过程（实时；折叠块自管展开） */}
                  {entry.trace && entry.trace.length > 0 && (
                    <div className="w-full min-w-0 max-w-md">
                      <ProcessTrace
                        parts={entry.trace}
                        running={entry.status === "thinking"}
                      />
                    </div>
                  )}
                  {/* 占位：仅在还没有过程 / 候选时（等待首个事件） */}
                  {entry.status === "thinking" &&
                    entry.items.length === 0 &&
                    !(entry.trace && entry.trace.length > 0) && (
                      <div className="flex items-center gap-1 rounded-2xl rounded-br-md border border-primary/20 bg-primary/10 px-4 py-3">
                        {[0, 150, 300].map((d) => (
                          <span
                            key={d}
                            className="size-1.5 animate-pulse rounded-full bg-primary/70"
                            style={{ animationDelay: `${d}ms` }}
                          />
                        ))}
                      </div>
                    )}
                  {entry.status === "error" && (
                    <p className="text-[11px] text-destructive">
                      生成失败，点右上齿轮「帮我起个话头」重试
                    </p>
                  )}
                  {entry.status === "ready" && entry.items.length === 0 && (
                    <p className="text-[11px] text-muted-foreground">
                      没找到合适的话头，换个时机再试试
                    </p>
                  )}

                  {entry.items.map((it, idx) => {
                    const key = `${entry.id}-${idx}`;
                    const hasBubbles = !!it.bubbles && it.bubbles.length >= 2;
                    const isCopied = entry.copiedItem === idx;
                    const showCopied = copiedKey === key || isCopied;
                    const report = () => {
                      if (entry.historyId != null) onCopied?.(entry.historyId, idx);
                    };
                    return (
                      <div
                        key={key}
                        className="flex max-w-[80%] flex-col items-end gap-1 chat-rise-r"
                        style={{ animationDelay: `${idx * 60}ms` }}
                      >
                        {/* 组头：tone + 序号 / 已复制 */}
                        <div className="flex items-center gap-1.5 pr-0.5">
                          {it.tone && (
                            <span className="inline-flex items-center rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-primary/90">
                              {it.tone}
                            </span>
                          )}
                          <span className="flex items-center gap-1 text-[10px] tabular-nums text-primary/50">
                            {showCopied ? (
                              <Check className="size-3 text-primary" />
                            ) : (
                              `${idx + 1}/${entry.items.length}`
                            )}
                          </span>
                        </div>

                        {hasBubbles ? (
                          <>
                            {it.bubbles!.map((bubble, bIdx) => {
                              const bKey = `${key}-b${bIdx}`;
                              return (
                                <button
                                  key={bKey}
                                  type="button"
                                  title="点按复制这句"
                                  onClick={() => {
                                    void onCopy(bubble, bKey);
                                    report();
                                  }}
                                  className={`group max-w-full rounded-2xl rounded-br-md border bg-primary/10 px-3.5 py-2 text-left transition hover:border-primary/50 ${
                                    copiedKey === bKey
                                      ? "border-primary/60 ring-1 ring-primary/50"
                                      : "border-primary/20"
                                  }`}
                                >
                                  <p className="whitespace-pre-wrap text-[15px] leading-relaxed">
                                    {bubble}
                                  </p>
                                </button>
                              );
                            })}
                            <button
                              type="button"
                              onClick={() => {
                                void onCopy(it.bubbles!.join("\n"), key);
                                report();
                              }}
                              className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-muted-foreground transition hover:text-primary"
                            >
                              {copiedKey === key ? (
                                <>
                                  <Check className="size-3" /> 已复制全部
                                </>
                              ) : (
                                <>
                                  <Copy className="size-3" /> 复制全部
                                </>
                              )}
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            title="点按复制"
                            onClick={() => {
                              void onCopy(it.text, key);
                              report();
                            }}
                            className={`group relative max-w-full rounded-2xl rounded-br-md border bg-primary/10 px-3.5 py-2.5 text-left transition hover:border-primary/50 ${
                              showCopied ? "border-primary/60 ring-1 ring-primary/40" : "border-primary/20"
                            }`}
                          >
                            <p className="whitespace-pre-wrap text-[15px] leading-relaxed">
                              {it.text}
                            </p>
                            <Copy className="absolute -left-5 top-1/2 size-3.5 -translate-y-1/2 text-primary/40 opacity-0 transition group-hover:opacity-100" />
                          </button>
                        )}

                        {it.why && (
                          <p className="flex max-w-full items-start gap-1.5 pr-0.5 text-[11px] leading-relaxed text-muted-foreground">
                            <Lightbulb
                              className="mt-0.5 size-3 shrink-0 text-primary/40"
                              aria-hidden
                            />
                            <span>为什么这么回：{it.why}</span>
                          </p>
                        )}
                      </div>
                    );
                  })}
                  {entry.status === "ready" && entry.items.length > 0 && (
                    <TimeLabel ts={entry.ts} align="right" />
                  )}
                </div>
              </div>
            </div>
          ),
        )}
      </div>
    </>
  );
}
