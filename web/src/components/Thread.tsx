import { AuiIf, ComposerPrimitive, MessagePrimitive, ThreadPrimitive } from "@assistant-ui/react";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { FC } from "react";

import { AssistantParts, AssistantPending, UserParts } from "./MessageParts";

const UserMessage: FC = () => (
  <MessagePrimitive.Root className="flex justify-end px-3 sm:px-4">
    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-linear-to-br from-primary to-primary/80 px-4 py-2 text-sm text-primary-foreground shadow-lg shadow-primary/20">
      <UserParts />
    </div>
  </MessagePrimitive.Root>
);

const AssistantMessage: FC = () => (
  <MessagePrimitive.Root className="flex justify-start px-3 sm:px-4">
    <div className="w-full max-w-[92%] rounded-2xl rounded-tl-md border border-white/10 bg-muted/30 px-4 py-3 text-sm leading-relaxed shadow-sm backdrop-blur-sm">
      <MessagePrimitive.If hasContent={false}>
        <AssistantPending />
      </MessagePrimitive.If>
      <AssistantParts />
    </div>
  </MessagePrimitive.Root>
);

// 骨架占位条的宽度（逐卡长短不一，模拟真实问题的参差）
const SKELETON_BARS = ["72%", "56%", "82%", "64%"];

const EmptyHint: FC<{ openers: string[]; openersLoading: boolean }> = ({
  openers,
  openersLoading,
}) => (
  <div className="flex flex-col items-center px-6 pb-4 pt-10 text-center sm:pt-16">
    <div className="chat-orb chat-rise" aria-hidden>
      <span className="chat-orb-ring" />
      <span className="chat-orb-ring chat-orb-ring--b" />
      <span className="chat-orb-core" />
    </div>

    <p className="chat-eyebrow chat-rise mt-5" style={{ animationDelay: "60ms" }}>
      关系档案 · 在线
    </p>

    <h2
      className="chat-rise mt-2 text-balance text-2xl font-semibold tracking-tight text-foreground sm:text-[1.75rem]"
      style={{ animationDelay: "120ms" }}
    >
      关系全景顾问已就绪
    </h2>

    <p
      className="chat-rise mt-2 max-w-md text-pretty text-sm leading-relaxed text-muted-foreground"
      style={{ animationDelay: "180ms" }}
    >
      问最近的状态、查某月发生了什么，或者验证档案里的某条事实。
      <br className="hidden sm:block" />
      每个回答都会标注它来自哪段聊天。
    </p>

    {openersLoading ? (
      <div
        className="chat-rise mt-7 grid w-full max-w-lg grid-cols-1 gap-2 sm:grid-cols-2"
        style={{ animationDelay: "240ms" }}
        role="status"
        aria-label="正在生成开场问题"
      >
        {SKELETON_BARS.map((w, i) => (
          <div
            key={i}
            className="chat-probe-skeleton"
            style={{ ["--d" as string]: `${i * 170}ms` }}
            aria-hidden
          >
            <span className="chat-probe-skeleton-bar" style={{ width: w }} />
          </div>
        ))}
      </div>
    ) : openers.length > 0 ? (
      <div
        className="chat-rise mt-7 grid w-full max-w-lg grid-cols-1 gap-2 sm:grid-cols-2"
        style={{ animationDelay: "240ms" }}
      >
        {openers.map((prompt) => (
          <ThreadPrimitive.Suggestion
            key={prompt}
            prompt={prompt}
            className="chat-probe"
          >
            {prompt}
          </ThreadPrimitive.Suggestion>
        ))}
      </div>
    ) : null}
  </div>
);

interface ThreadProps {
  /** 每轮回答后的追问建议（空数组则不渲染）。 */
  followups: string[];
  /** 首屏开场问题（动态生成；空数组且非加载中则不渲染）。 */
  openers: string[];
  /** 开场问题是否正在拉取（true 时首屏渲染骨架占位）。 */
  openersLoading: boolean;
}

export const Thread: FC<ThreadProps> = ({ followups, openers, openersLoading }) => {
  return (
    <ThreadPrimitive.Root className="flex h-full flex-col">
      <ThreadPrimitive.Viewport className="relative flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-3 py-4">
          <AuiIf condition={(s) => s.thread.isEmpty}>
            <EmptyHint openers={openers} openersLoading={openersLoading} />
          </AuiIf>
          <ThreadPrimitive.Messages>
            {({ message }) =>
              message.role === "user" ? <UserMessage /> : <AssistantMessage />
            }
          </ThreadPrimitive.Messages>
        </div>

        <ThreadPrimitive.ScrollToBottom className="absolute bottom-28 right-4 flex size-9 items-center justify-center rounded-full border border-white/10 bg-background/70 text-muted-foreground shadow-lg backdrop-blur transition hover:text-foreground disabled:opacity-0">
          <ArrowDown className="size-4" />
        </ThreadPrimitive.ScrollToBottom>

        <ThreadPrimitive.ViewportFooter className="chat-footer sticky bottom-0 safe-bottom">
          <div className="mx-auto w-full max-w-3xl p-3">
            {followups.length > 0 && (
              <AuiIf condition={(s) => !s.thread.isRunning && !s.thread.isEmpty}>
                <div className="mb-2 flex flex-wrap gap-2">
                  {followups.map((prompt) => (
                    <ThreadPrimitive.Suggestion
                      key={prompt}
                      prompt={prompt}
                      className="rounded-full border border-white/12 bg-muted/40 px-3 py-1.5 text-xs text-muted-foreground transition hover:border-primary/50 hover:text-foreground"
                    >
                      {prompt}
                    </ThreadPrimitive.Suggestion>
                  ))}
                </div>
              </AuiIf>
            )}
            <ComposerPrimitive.Root className="chat-composer flex w-full items-end gap-2 rounded-2xl border border-white/12 bg-muted/50 px-3 py-2 shadow-lg shadow-black/20">
              <ComposerPrimitive.Input
                placeholder="问点什么…（Shift+Enter 换行）"
                className="max-h-40 min-h-7 flex-1 resize-none bg-transparent px-1 py-1 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground/70 focus:outline-none"
                rows={1}
                autoFocus
              />
              <ComposerPrimitive.Send className="chat-send flex size-9 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-30 disabled:shadow-none">
                <ArrowUp className="size-4" />
              </ComposerPrimitive.Send>
            </ComposerPrimitive.Root>
          </div>
        </ThreadPrimitive.ViewportFooter>
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
  );
};
