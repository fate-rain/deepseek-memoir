import { AuiIf, ComposerPrimitive, MessagePrimitive, ThreadPrimitive } from "@assistant-ui/react";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { FC } from "react";

import { AssistantParts, AssistantPending, UserParts } from "./MessageParts";

const UserMessage: FC = () => (
  <MessagePrimitive.Root className="flex justify-end px-3 sm:px-4">
    <div className="max-w-[85%] rounded-2xl bg-primary px-4 py-2 text-sm text-primary-foreground shadow">
      <UserParts />
    </div>
  </MessagePrimitive.Root>
);

const AssistantMessage: FC = () => (
  <MessagePrimitive.Root className="flex justify-start px-3 sm:px-4">
    <div className="w-full max-w-[92%] rounded-2xl border border-border bg-muted/40 px-4 py-3 text-sm leading-relaxed">
      <MessagePrimitive.If hasContent={false}>
        <AssistantPending />
      </MessagePrimitive.If>
      <AssistantParts />
    </div>
  </MessagePrimitive.Root>
);

const EmptyHint: FC = () => (
  <div className="mt-12 px-6 text-center text-sm text-muted-foreground">
    <div className="mx-auto mb-3 size-10 rounded-full bg-primary/10 text-primary leading-10">
      ●
    </div>
    <p className="text-foreground/90">关系全景顾问已就绪</p>
    <p className="mt-1 text-xs opacity-80">
      问她最近的状态、查某月发生了什么、或者验证档案里的某条事实
    </p>
  </div>
);

export const Thread: FC = () => {
  return (
    <ThreadPrimitive.Root className="flex h-full flex-col">
      <ThreadPrimitive.Viewport className="relative flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-3 py-4">
          <AuiIf condition={(s) => s.thread.isEmpty}>
            <EmptyHint />
          </AuiIf>
          <ThreadPrimitive.Messages>
            {({ message }) =>
              message.role === "user" ? <UserMessage /> : <AssistantMessage />
            }
          </ThreadPrimitive.Messages>
        </div>

        <ThreadPrimitive.ScrollToBottom className="absolute bottom-28 right-4 flex size-9 items-center justify-center rounded-full border border-border bg-background/80 text-muted-foreground shadow backdrop-blur disabled:opacity-0">
          <ArrowDown className="size-4" />
        </ThreadPrimitive.ScrollToBottom>

        <ThreadPrimitive.ViewportFooter className="sticky bottom-0 safe-bottom border-t border-border bg-background/80 backdrop-blur">
          <div className="mx-auto w-full max-w-3xl p-3">
            <ComposerPrimitive.Root className="flex w-full items-end gap-2 rounded-2xl border border-border bg-muted/60 px-3 py-2">
              <ComposerPrimitive.Input
                placeholder="问点什么…（Shift+Enter 换行）"
                className="max-h-40 min-h-7 flex-1 resize-none bg-transparent px-1 py-1 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground/70 focus:outline-none"
                rows={1}
                autoFocus
              />
              <ComposerPrimitive.Send className="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition disabled:cursor-not-allowed disabled:opacity-30">
                <ArrowUp className="size-4" />
              </ComposerPrimitive.Send>
            </ComposerPrimitive.Root>
          </div>
        </ThreadPrimitive.ViewportFooter>
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
  );
};
