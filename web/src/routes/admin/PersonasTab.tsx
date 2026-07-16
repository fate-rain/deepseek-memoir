/** 「档案」管理 tab（admin only）。
 *
 * persona registry 的增删改查 + 原始语料上传。元数据存 data/personas.sqlite
 * （已废弃 config/personas.yaml）。上传只负责登记 + 落 raws，蒸馏去「运行」tab 触发。
 */
import { useCallback, useState } from "react";
import { Loader2, Plus, RefreshCw, Star, Trash2, Upload, X } from "lucide-react";

import {
  createPersona,
  deletePersona,
  listPersonas,
  parsePersonaCorpus,
  setDefaultPersona,
  setReplyEnabled,
  setSyncEnabled,
  updatePersona,
  uploadPersonaRaws,
  type ParsePreview,
  type PersonaDetail,
} from "@/auth/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { PanelBody, PanelHeader } from "./components";
import { useAsync } from "./useAsync";

const ID_RE = /^[a-z0-9_-]+$/;

/** 一个圆形头像（无图时用昵称首字母兜底）。 */
function Avatar({ src, name }: { src: string | null; name: string | null }) {
  const initial = (name ?? "?").trim().slice(0, 1) || "?";
  if (src) {
    return (
      <img
        src={src}
        alt={name ?? ""}
        className="size-6 shrink-0 rounded-full object-cover"
        referrerPolicy="no-referrer"
      />
    );
  }
  return (
    <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-medium text-muted-foreground">
      {initial}
    </span>
  );
}

/** 双方（对方 + 本人）头像并排 + 昵称。 */
function PairCell({ persona }: { persona: PersonaDetail }) {
  return (
    <div className="flex flex-col gap-1 text-[11px]">
      <div className="flex items-center gap-1.5">
        <Avatar src={persona.peer_avatar} name={persona.peer_name} />
        <span className="text-foreground">对方 {persona.peer_name ?? "—"}</span>
      </div>
      <div className="flex items-center gap-1.5">
        <Avatar src={persona.self_avatar} name={persona.self_name} />
        <span className="text-muted-foreground">本人 {persona.self_name ?? "—"}</span>
      </div>
    </div>
  );
}

export default function PersonasTab() {
  const { data: personas, error, loading, reload } = useAsync(listPersonas, []);
  const [createOpen, setCreateOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [opErr, setOpErr] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const onSetDefault = async (p: PersonaDetail) => {
    setBusyId(p.id);
    setOpErr(null);
    try {
      await setDefaultPersona(p.id);
      reload();
    } catch (e) {
      setOpErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onToggleReply = async (p: PersonaDetail) => {
    setBusyId(p.id);
    setOpErr(null);
    try {
      await setReplyEnabled(p.id, !p.reply_enabled);
      reload();
    } catch (e) {
      setOpErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onToggleSync = async (p: PersonaDetail) => {
    setBusyId(p.id);
    setOpErr(null);
    try {
      await setSyncEnabled(p.id, !p.sync_enabled);
      reload();
    } catch (e) {
      setOpErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onDelete = async (p: PersonaDetail) => {
    if (
      !confirm(
        `删除 persona「${p.display_name}」(${p.id}) 的登记？\n物理数据（data/personas/${p.id}/ 与 raws）保留，可重新登记恢复。`,
      )
    )
      return;
    setBusyId(p.id);
    setOpErr(null);
    try {
      await deletePersona(p.id);
      reload();
    } catch (e) {
      setOpErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-5">
      <Card>
        <PanelHeader
          eyebrow="persona"
          title="档案管理"
          desc="上传语料自动登记 persona（识别对方昵称 / wxid），或手动新建空档。上传语料后去「运行」tab 触发蒸馏。"
          actions={
            <>
              <Button
                size="sm"
                variant="outline"
                onClick={reload}
                disabled={loading}
                className="gap-1.5"
              >
                <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
                刷新
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setCreateOpen(true)}
                className="gap-1.5"
              >
                <Plus className="size-3.5" />
                新建空档
              </Button>
              <Button size="sm" onClick={() => setUploadOpen(true)} className="gap-1.5">
                <Upload className="size-3.5" />
                上传语料
              </Button>
            </>
          }
        />
        <PanelBody className="p-0">
          {(error || opErr) && (
            <div className="px-5 pt-5">
              <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {opErr ?? error}
              </div>
            </div>
          )}
          {loading && !personas ? (
            <div className="flex items-center gap-2 px-5 py-6 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" /> 加载中…
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>名称</TableHead>
                  <TableHead>双方</TableHead>
                  <TableHead className="w-32">id</TableHead>
                  <TableHead className="w-20">默认</TableHead>
                  <TableHead className="w-24">回复助手</TableHead>
                  <TableHead className="w-24">定时蒸馏</TableHead>
                  <TableHead className="w-20">档案</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {personas && personas.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={8} className="py-6 text-center text-xs text-muted-foreground">
                      还没有 persona。点右上「新建 persona」开始。
                    </TableCell>
                  </TableRow>
                )}
                {personas?.map((p) => (
                  <PersonaRow
                    key={p.id}
                    persona={p}
                    busy={busyId === p.id}
                    onSetDefault={() => void onSetDefault(p)}
                    onToggleReply={() => void onToggleReply(p)}
                    onToggleSync={() => void onToggleSync(p)}
                    onDelete={() => void onDelete(p)}
                    onChanged={reload}
                    onError={setOpErr}
                  />
                ))}
              </TableBody>
            </Table>
          )}
        </PanelBody>
      </Card>

      <CreatePersonaModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={() => {
          setCreateOpen(false);
          reload();
        }}
      />

      <UploadPersonaModal
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onDone={() => {
          setUploadOpen(false);
          reload();
        }}
      />
    </div>
  );
}

// ============================================================
// 单行：展示 + 行内编辑（名称 / talker）+ 上传 + 设默认 + 删除
// ============================================================

function PersonaRow({
  persona,
  busy,
  onSetDefault,
  onToggleReply,
  onToggleSync,
  onDelete,
  onChanged,
  onError,
}: {
  persona: PersonaDetail;
  busy: boolean;
  onSetDefault: () => void;
  onToggleReply: () => void;
  onToggleSync: () => void;
  onDelete: () => void;
  onChanged: () => void;
  onError: (msg: string | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(persona.display_name);
  const [peerWxid, setPeerWxid] = useState(persona.peer_wxid ?? "");
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);

  const onSave = async () => {
    if (!name.trim()) {
      onError("名称不能为空");
      return;
    }
    setSaving(true);
    onError(null);
    try {
      // 只改展示名与对方 wxid；双方身份（self_*/peer_name/头像）保持登记时的值。
      await updatePersona(persona.id, {
        display_name: name.trim(),
        self_wxid: persona.self_wxid,
        self_name: persona.self_name,
        self_avatar: persona.self_avatar,
        peer_wxid: peerWxid.trim() || null,
        peer_name: persona.peer_name,
        peer_avatar: persona.peer_avatar,
      });
      setEditing(false);
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const onUpload = async (file: File) => {
    setUploading(true);
    onError(null);
    try {
      const r = await uploadPersonaRaws(persona.id, file);
      alert(`上传成功：${r.filename}（${r.n_lines} 行）。去「运行」tab 触发蒸馏。`);
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
    }
  };

  if (editing) {
    return (
      <TableRow>
        <TableCell>
          <Input value={name} onChange={(e) => setName(e.target.value)} className="h-8 text-xs" />
        </TableCell>
        <TableCell colSpan={5}>
          <Input
            value={peerWxid}
            onChange={(e) => setPeerWxid(e.target.value)}
            placeholder="对方 wxid_…（可空）"
            className="h-8 font-mono text-xs"
          />
        </TableCell>
        <TableCell colSpan={2} className="text-right">
          <div className="flex justify-end gap-1">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void onSave()}
              disabled={saving}
              className="h-7 px-2 text-[11px]"
            >
              {saving && <Loader2 className="size-3 animate-spin" />}
              保存
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setEditing(false);
                setName(persona.display_name);
                setPeerWxid(persona.peer_wxid ?? "");
              }}
              disabled={saving}
              className="h-7 px-2 text-[11px] text-muted-foreground"
            >
              取消
            </Button>
          </div>
        </TableCell>
      </TableRow>
    );
  }

  return (
    <TableRow>
      <TableCell>
        <button
          type="button"
          onClick={() => setEditing(true)}
          className="text-xs font-medium hover:underline"
        >
          {persona.display_name}
        </button>
      </TableCell>
      <TableCell>
        <PairCell persona={persona} />
      </TableCell>
      <TableCell className="font-mono text-xs text-muted-foreground">{persona.id}</TableCell>
      <TableCell>
        {persona.is_default ? (
          <Badge variant="success" className="text-[10px]">
            默认
          </Badge>
        ) : (
          <span className="text-[11px] text-muted-foreground">—</span>
        )}
      </TableCell>
      <TableCell>
        {persona.peer_wxid ? (
          <Button
            size="sm"
            variant={persona.reply_enabled ? "default" : "ghost"}
            onClick={onToggleReply}
            disabled={busy}
            className="h-6 px-2 text-[10px]"
          >
            {persona.reply_enabled ? "已启用" : "未启用"}
          </Button>
        ) : (
          <span
            className="text-[11px] text-muted-foreground"
            title="未配置对方 wxid，无法参与回复助手"
          >
            —
          </span>
        )}
      </TableCell>
      <TableCell>
        {persona.peer_wxid ? (
          <Button
            size="sm"
            variant={persona.sync_enabled ? "default" : "ghost"}
            onClick={onToggleSync}
            disabled={busy}
            className="h-6 px-2 text-[10px]"
          >
            {persona.sync_enabled ? "已启用" : "未启用"}
          </Button>
        ) : (
          <span
            className="text-[11px] text-muted-foreground"
            title="未配置对方 wxid，无法参与定时增量蒸馏"
          >
            —
          </span>
        )}
      </TableCell>
      <TableCell>
        {persona.ready ? (
          <Badge variant="success" className="text-[10px]">
            就绪
          </Badge>
        ) : (
          <Badge variant="secondary" className="text-[10px]">
            未蒸馏
          </Badge>
        )}
      </TableCell>
      <TableCell className="text-right">
        <div className="flex justify-end gap-0.5">
          <label className="inline-flex cursor-pointer items-center">
            <input
              type="file"
              accept=".jsonl"
              className="hidden"
              disabled={uploading}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void onUpload(f);
                e.target.value = "";
              }}
            />
            <span className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-[11px] text-muted-foreground hover:bg-white/5 hover:text-foreground">
              {uploading ? (
                <Loader2 className="size-3 animate-spin" />
              ) : (
                <Upload className="size-3" />
              )}
              上传语料
            </span>
          </label>
          {!persona.is_default && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onSetDefault}
              disabled={busy}
              className="h-7 gap-1 px-2 text-[11px] text-muted-foreground"
            >
              <Star className="size-3" />
              设默认
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={onDelete}
            disabled={busy}
            className="h-7 gap-1 px-2 text-[11px] text-destructive hover:text-destructive"
          >
            <Trash2 className="size-3" />
            删除
          </Button>
        </div>
      </TableCell>
    </TableRow>
  );
}

// ============================================================
// 新建 persona 表单
// ============================================================

function CreatePersonaModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [peerWxid, setPeerWxid] = useState("");
  const [peerName, setPeerName] = useState("");
  const [selfWxid, setSelfWxid] = useState("");
  const [selfName, setSelfName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const reset = useCallback(() => {
    setId("");
    setName("");
    setPeerWxid("");
    setPeerName("");
    setSelfWxid("");
    setSelfName("");
    setErr(null);
  }, []);

  if (!open) return null;

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (!ID_RE.test(id)) {
      setErr("id 仅允许小写字母 / 数字 / 下划线 / 连字符");
      return;
    }
    if (!name.trim()) {
      setErr("请填名称");
      return;
    }
    setSubmitting(true);
    try {
      await createPersona({
        id,
        display_name: name.trim(),
        self_wxid: selfWxid.trim() || null,
        self_name: selfName.trim() || null,
        peer_wxid: peerWxid.trim() || null,
        peer_name: peerName.trim() || null,
      });
      reset();
      onCreated();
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
          <h2 className="text-sm font-semibold">新建 persona</h2>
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
          <Label htmlFor="cp-id">id</Label>
          <Input
            id="cp-id"
            value={id}
            onChange={(e) => setId(e.target.value)}
            placeholder="如 weiwei（小写字母/数字/_/-）"
            className="font-mono"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="cp-name">展示名</Label>
          <Input
            id="cp-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="如 薇薇薇 & 我"
          />
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <Label htmlFor="cp-peer-name">对方昵称</Label>
            <Input
              id="cp-peer-name"
              value={peerName}
              onChange={(e) => setPeerName(e.target.value)}
              placeholder="对方昵称（可选）"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cp-peer-wxid">对方 wxid</Label>
            <Input
              id="cp-peer-wxid"
              value={peerWxid}
              onChange={(e) => setPeerWxid(e.target.value)}
              placeholder="wxid_…（实时同步用）"
              className="font-mono"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cp-self-name">本人昵称</Label>
            <Input
              id="cp-self-name"
              value={selfName}
              onChange={(e) => setSelfName(e.target.value)}
              placeholder="本人昵称（可选）"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cp-self-wxid">本人 wxid</Label>
            <Input
              id="cp-self-wxid"
              value={selfWxid}
              onChange={(e) => setSelfWxid(e.target.value)}
              placeholder="wxid_…（去重用）"
              className="font-mono"
            />
          </div>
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
            创建
          </Button>
        </div>
      </form>
    </div>
  );
}

// ============================================================
// 上传语料 → 自动解析 → 确认登记
// ============================================================

function UploadPersonaModal({
  open,
  onClose,
  onDone,
}: {
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [parsing, setParsing] = useState(false);
  const [preview, setPreview] = useState<ParsePreview | null>(null);
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const reset = useCallback(() => {
    setFile(null);
    setParsing(false);
    setPreview(null);
    setId("");
    setName("");
    setSubmitting(false);
    setErr(null);
  }, []);

  const close = () => {
    reset();
    onClose();
  };

  if (!open) return null;

  const onPick = async (f: File) => {
    setFile(f);
    setPreview(null);
    setErr(null);
    setParsing(true);
    try {
      const p = await parsePersonaCorpus(f);
      setPreview(p);
      setId(p.existing ? p.existing.id : p.suggested_id);
      setName(p.existing ? p.existing.display_name : p.display_name);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setParsing(false);
    }
  };

  const onConfirm = async () => {
    if (!file || !preview) return;
    setErr(null);
    if (!preview.existing && !ID_RE.test(id)) {
      setErr("id 仅允许小写字母 / 数字 / 下划线 / 连字符");
      return;
    }
    if (!name.trim()) {
      setErr("请填名称");
      return;
    }
    setSubmitting(true);
    try {
      let targetId = id;
      if (preview.existing) {
        targetId = preview.existing.id;
      } else {
        // 双方身份原样带入 registry（去重键 = self_wxid + peer_wxid）。
        await createPersona({
          id,
          display_name: name.trim(),
          self_wxid: preview.self_wxid,
          self_name: preview.self_name,
          self_avatar: preview.self_avatar,
          peer_wxid: preview.peer_wxid,
          peer_name: preview.peer_name,
          peer_avatar: preview.peer_avatar,
        });
      }
      const r = await uploadPersonaRaws(targetId, file);
      alert(`已登记「${name.trim()}」，语料 ${r.filename}（${r.n_lines} 行）。去「运行」tab 触发蒸馏。`);
      onDone();
      reset();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 px-4"
      onClick={close}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-3 rounded-lg border border-border bg-background p-5 shadow-xl"
      >
        <div className="flex items-start justify-between">
          <h2 className="text-sm font-semibold">上传语料（自动登记）</h2>
          <button
            type="button"
            onClick={close}
            className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="关闭"
          >
            <X className="size-4" />
          </button>
        </div>

        {!preview ? (
          <label className="flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-dashed border-border px-4 py-8 text-center hover:bg-white/5">
            <input
              type="file"
              accept=".jsonl"
              className="hidden"
              disabled={parsing}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void onPick(f);
                e.target.value = "";
              }}
            />
            {parsing ? (
              <>
                <Loader2 className="size-5 animate-spin text-muted-foreground" />
                <span className="text-xs text-muted-foreground">解析中…</span>
              </>
            ) : (
              <>
                <Upload className="size-5 text-muted-foreground" />
                <span className="text-xs text-muted-foreground">
                  点击选择 WeFlow 导出的 full_*.jsonl
                </span>
              </>
            )}
          </label>
        ) : (
          <div className="space-y-3">
            <div className="rounded-md border border-border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
              识别到一段私聊，共{" "}
              <span className="font-medium text-foreground">{preview.n_messages}</span> 条消息
              {preview.date_range ? `，${preview.date_range}` : ""}
            </div>

            <div className="flex flex-col gap-2 rounded-md border border-border px-3 py-2">
              <div className="flex items-center gap-2 text-xs">
                <Avatar src={preview.peer_avatar} name={preview.peer_name} />
                <span className="text-muted-foreground">对方</span>
                <span className="font-medium text-foreground">{preview.peer_name ?? "—"}</span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {preview.peer_wxid ?? "无 wxid"}
                </span>
              </div>
              <div className="flex items-center gap-2 text-xs">
                <Avatar src={preview.self_avatar} name={preview.self_name} />
                <span className="text-muted-foreground">本人</span>
                <span className="font-medium text-foreground">{preview.self_name ?? "—"}</span>
                <span className="font-mono text-[11px] text-muted-foreground">
                  {preview.self_wxid ?? "无 wxid"}
                </span>
              </div>
            </div>

            {!preview.self_identified && (
              <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-600 dark:text-amber-400">
                未能识别本人 wxid（语料缺 ownerId），去重将仅按对方进行。
              </div>
            )}

            {preview.existing && (
              <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-600 dark:text-amber-400">
                这段私聊已登记为「{preview.existing.display_name}」({preview.existing.id})，确认后将
                <b>覆盖其语料</b>（不新建）。
              </div>
            )}

            <div className="space-y-1">
              <Label htmlFor="up-id">id</Label>
              <Input
                id="up-id"
                value={id}
                onChange={(e) => setId(e.target.value)}
                disabled={!!preview.existing}
                className="font-mono"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="up-name">展示名</Label>
              <Input id="up-name" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
          </div>
        )}

        {err && (
          <div className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {err}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" variant="outline" size="sm" onClick={close} disabled={submitting}>
            取消
          </Button>
          {preview && (
            <Button
              type="button"
              size="sm"
              onClick={() => void onConfirm()}
              disabled={submitting}
              className="gap-1.5"
            >
              {submitting && <Loader2 className="size-3.5 animate-spin" />}
              {preview.existing ? "覆盖语料" : "确认登记"}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
