/** 「分享」管理 tab（admin only）。
 *
 * 分享凭证 = 对某 persona 的访问链接（绑 persona + 允许视角白名单，空=全部），
 * 不是用户账号。操作：按 persona 过滤 / 新建 / 吊销 / 复制链接。
 * 新生成的链接通过 ShareLinkModal 仅展示一次。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2, Plus, RefreshCw, X } from "lucide-react";

import {
  createShare,
  listPersonas,
  listShares,
  revokeShare,
  type PersonaView,
  type ShareView,
} from "@/auth/api";
import type { Viewpoint } from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { PanelBody, PanelHeader } from "./components";
import { ShareLinkModal } from "./ShareLinkModal";

const VIEWPOINT_OPTIONS: { value: Viewpoint; label: string }[] = [
  { value: "p1", label: "p1（当事人一）" },
  { value: "p2", label: "p2（当事人二）" },
  { value: "objective", label: "objective（AI 客观视角）" },
];

const ALL_PERSONAS = "__all__";

function fmtTs(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
}

function viewpointsLabel(vps: Viewpoint[]): string {
  if (vps.length === 0) return "全部";
  return vps.join(" / ");
}

interface ShareModalState {
  shareLink: string;
  subject: string;
}

export default function SharesTab() {
  const [personas, setPersonas] = useState<PersonaView[] | null>(null);
  const [filterPersona, setFilterPersona] = useState<string>(ALL_PERSONAS);
  const [shares, setShares] = useState<ShareView[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [shareModal, setShareModal] = useState<ShareModalState | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const counts = useMemo(() => {
    const list = shares ?? [];
    const active = list.filter((s) => !s.revoked_at).length;
    return { active, revoked: list.length - active, total: list.length };
  }, [shares]);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await listShares(
        filterPersona === ALL_PERSONAS ? undefined : filterPersona,
      );
      setShares(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [filterPersona]);

  useEffect(() => {
    listPersonas()
      .then(setPersonas)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 初次加载 / 切 persona 过滤，与其他 admin tab 一致
    void reload();
  }, [reload]);

  const onRevoke = async (s: ShareView) => {
    if (!confirm("吊销此分享后，对应链接立刻失效（不可恢复）。继续？")) return;
    setBusyId(s.id);
    try {
      await revokeShare(s.id);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-5">
      <Card>
        <PanelHeader
          eyebrow="share"
          title={
            <span className="inline-flex items-center gap-2">
              分享管理
              {counts.total > 0 && (
                <span className="inline-flex items-center gap-2 text-[11px] font-normal text-muted-foreground">
                  <Badge variant="success" className="text-[10px]">
                    {counts.active} 有效
                  </Badge>
                  {counts.revoked > 0 && (
                    <Badge variant="secondary" className="text-[10px]">
                      {counts.revoked} 已吊销
                    </Badge>
                  )}
                </span>
              )}
            </span>
          }
          desc="为某个 persona 档案生成访问链接。明文链接仅在生成时显示一次。"
          actions={
            <>
              <Select value={filterPersona} onValueChange={setFilterPersona}>
                <SelectTrigger className="h-8 w-40 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_PERSONAS}>全部 persona</SelectItem>
                  {personas?.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.display_name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void reload()}
                disabled={loading}
                className="gap-1.5"
              >
                <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
                刷新
              </Button>
              <Button size="sm" onClick={() => setCreateOpen(true)} className="gap-1.5">
                <Plus className="size-3.5" />
                新建分享
              </Button>
            </>
          }
        />
        <PanelBody className="p-0">
          {error && (
            <div className="px-5 pt-5">
              <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {error}
              </div>
            </div>
          )}
          {loading && !shares ? (
            <div className="flex items-center gap-2 px-5 py-6 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" /> 加载中…
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>persona</TableHead>
                  <TableHead>允许视角</TableHead>
                  <TableHead>备注</TableHead>
                  <TableHead className="w-28">前缀</TableHead>
                  <TableHead>创建时间</TableHead>
                  <TableHead>最近访问</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shares && shares.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={8} className="py-6 text-center text-xs text-muted-foreground">
                      还没有分享。点右上「新建分享」开始。
                    </TableCell>
                  </TableRow>
                )}
                {shares?.map((s) => (
                  <TableRow key={s.id} className={s.revoked_at ? "opacity-60" : ""}>
                    <TableCell className="font-mono text-xs">{s.persona_id}</TableCell>
                    <TableCell className="text-xs">{viewpointsLabel(s.allowed_viewpoints)}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">{s.label ?? "—"}</TableCell>
                    <TableCell className="font-mono text-[11px]">{s.token_prefix}…</TableCell>
                    <TableCell className="text-xs text-muted-foreground">{fmtTs(s.created_at)}</TableCell>
                    <TableCell className="text-xs text-muted-foreground">{fmtTs(s.last_used_at)}</TableCell>
                    <TableCell>
                      {s.revoked_at ? (
                        <Badge variant="destructive" className="text-[10px]">已吊销</Badge>
                      ) : (
                        <Badge variant="success" className="text-[10px]">有效</Badge>
                      )}
                    </TableCell>
                    <TableCell className="text-right">
                      {s.revoked_at ? (
                        <span className="text-[11px] text-muted-foreground">—</span>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => void onRevoke(s)}
                          disabled={busyId === s.id}
                          className="h-7 px-2 text-[11px] text-destructive hover:text-destructive"
                        >
                          吊销
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </PanelBody>
      </Card>

      <CreateShareModal
        open={createOpen}
        personas={personas ?? []}
        defaultPersona={filterPersona === ALL_PERSONAS ? "" : filterPersona}
        onClose={() => setCreateOpen(false)}
        onCreated={(shareLink, subject) => {
          setCreateOpen(false);
          setShareModal({ shareLink, subject });
          void reload();
        }}
      />

      <ShareLinkModal
        open={!!shareModal}
        shareLink={shareModal?.shareLink ?? ""}
        subject={shareModal?.subject}
        onClose={() => setShareModal(null)}
      />
    </div>
  );
}

// ============================================================
// 新建分享表单
// ============================================================

interface CreateShareModalProps {
  open: boolean;
  personas: PersonaView[];
  defaultPersona: string;
  onClose: () => void;
  onCreated: (shareLink: string, subject: string) => void;
}

function CreateShareModal({
  open,
  personas,
  defaultPersona,
  onClose,
  onCreated,
}: CreateShareModalProps) {
  const [persona, setPersona] = useState(defaultPersona);
  const [vps, setVps] = useState<Set<Viewpoint>>(new Set());
  const [label, setLabel] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- 模态框打开时重置表单
      setPersona(defaultPersona || personas[0]?.id || "");
      setVps(new Set());
      setLabel("");
      setErr(null);
    }
  }, [open, defaultPersona, personas]);

  if (!open) return null;

  const toggleVp = (v: Viewpoint) => {
    setVps((prev) => {
      const next = new Set(prev);
      if (next.has(v)) next.delete(v);
      else next.add(v);
      return next;
    });
  };

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (!persona) {
      setErr("请选择 persona");
      return;
    }
    setSubmitting(true);
    try {
      const allowed = vps.size > 0 ? Array.from(vps) : null;
      const r = await createShare({
        persona_id: persona,
        allowed_viewpoints: allowed,
        label: label.trim() || null,
      });
      onCreated(r.share_link, `为 ${persona} 创建分享`);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 px-4"
      onClick={onClose}
    >
      <form
        onSubmit={onSubmit}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-3 rounded-lg border border-border bg-background p-5 shadow-xl"
      >
        <div className="flex items-start justify-between">
          <h2 className="text-sm font-semibold">新建分享</h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="关闭"
          >
            <X className="size-4" />
          </button>
        </div>

        <div className="space-y-1">
          <Label>persona</Label>
          <Select value={persona} onValueChange={setPersona}>
            <SelectTrigger>
              <SelectValue placeholder="选择要分享的 persona" />
            </SelectTrigger>
            <SelectContent>
              {personas.map((p) => (
                <SelectItem key={p.id} value={p.id}>
                  {p.display_name}
                  <span className="ml-2 font-mono text-xs text-muted-foreground">{p.id}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-1.5">
          <Label>允许视角</Label>
          <p className="text-[11px] text-muted-foreground">
            勾选访客可切换的视角；全部不勾 = 允许全部视角（访客自选）。
          </p>
          <div className="space-y-1.5 pt-1">
            {VIEWPOINT_OPTIONS.map((o) => (
              <label key={o.value} className="flex items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={vps.has(o.value)}
                  onChange={() => toggleVp(o.value)}
                  className="size-3.5 rounded border-border"
                />
                {o.label}
              </label>
            ))}
          </div>
        </div>

        <div className="space-y-1">
          <Label htmlFor="cs-label">备注（可选）</Label>
          <Input
            id="cs-label"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="如：发给老婆 / 演示用"
          />
        </div>

        {err && (
          <div className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {err}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={submitting}>
            取消
          </Button>
          <Button type="submit" size="sm" disabled={submitting} className="gap-1.5">
            {submitting && <Loader2 className="size-3.5 animate-spin" />}
            创建并生成链接
          </Button>
        </div>
      </form>
    </div>
  );
}
