/** 一次性 share link 弹窗（P3-1）：只展示一次明文 token，关闭后丢失。 */
import { useEffect, useState } from "react";
import { Check, Copy, X } from "lucide-react";

import { Button } from "@/components/ui/button";

interface ShareLinkModalProps {
  open: boolean;
  shareLink: string;
  /** "新建用户 张三" / "新增 token" 之类的副标题 */
  subject?: string;
  /** 自动关闭倒计时秒数；0 = 不自动关闭 */
  countdownSec?: number;
  onClose: () => void;
}

export function ShareLinkModal({
  open,
  shareLink,
  subject,
  countdownSec = 60,
  onClose,
}: ShareLinkModalProps) {
  const [copied, setCopied] = useState(false);
  const [remaining, setRemaining] = useState(countdownSec);

  useEffect(() => {
    if (!open) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 弹窗打开时重置倒计时
    setRemaining(countdownSec);
    setCopied(false);
    if (countdownSec <= 0) return;
    const t = setInterval(() => {
      setRemaining((r) => {
        if (r <= 1) {
          clearInterval(t);
          onClose();
          return 0;
        }
        return r - 1;
      });
    }, 1000);
    return () => clearInterval(t);
  }, [open, countdownSec, onClose]);

  if (!open) return null;

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(shareLink);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 退化方案：选中文本让用户手动 copy
      const ta = document.createElement("textarea");
      ta.value = shareLink;
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      } finally {
        document.body.removeChild(ta);
      }
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-lg border border-border bg-background p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold">一次性分享链接</h2>
            {subject && (
              <p className="mt-0.5 truncate text-xs text-muted-foreground">{subject}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="关闭"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-700 dark:text-amber-300">
          关闭此对话框后，明文链接将永久丢失（数据库只存 sha256）。
          请<strong>立刻复制</strong>并通过安全渠道发给被授权人。
        </div>

        <div className="mt-3 break-all rounded-md border border-border bg-muted/40 px-3 py-2 font-mono text-[11px]">
          {shareLink}
        </div>

        <div className="mt-3 flex items-center justify-between gap-3">
          <span className="text-[11px] text-muted-foreground">
            {countdownSec > 0
              ? `${remaining}s 后自动关闭`
              : "请妥善保管后手动关闭"}
          </span>
          <Button
            type="button"
            size="sm"
            onClick={onCopy}
            className="gap-1.5"
          >
            {copied ? (
              <>
                <Check className="size-3.5" />
                已复制
              </>
            ) : (
              <>
                <Copy className="size-3.5" />
                复制链接
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  );
}
