/** 引导页：未登录 / 登录失败时全屏渲染，不暴露任何 API 数据。 */
import { ShieldAlert } from "lucide-react";

interface WelcomeProps {
  reason?: string;
}

export function Welcome({ reason }: WelcomeProps) {
  return (
    <div className="flex h-full w-full items-center justify-center bg-background px-6">
      <div className="max-w-md text-center">
        <div className="mb-4 flex justify-center">
          <div className="flex size-12 items-center justify-center rounded-full bg-muted text-muted-foreground">
            <ShieldAlert className="size-6" />
          </div>
        </div>
        <h1 className="text-base font-semibold">需要分享链接才能访问</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          这是一个针对私聊关系档案的本地化系统。
          请通过被授权人发给你的<strong>专属链接</strong>打开。
        </p>
        {reason && (
          <p className="mt-4 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {reason}
          </p>
        )}
        <p className="mt-6 text-[11px] text-muted-foreground">
          如果你刚刚点开了链接但仍看到这个页面，可能是链接已被吊销或过期。
          请联系发链接给你的人重新生成。
        </p>
      </div>
    </div>
  );
}
