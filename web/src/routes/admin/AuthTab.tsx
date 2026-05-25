/** 「授权」管理 tab（host only · P3-1）。
 *
 * 一张主用户表 + 行展开 token 子表。
 * 操作：新建用户 / 编辑 / 启停 / 删除 / 新增 token / 吊销 token。
 * 新生成的 token 通过 ShareLinkModal 仅展示一次。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  UserPlus,
  X,
} from "lucide-react";

import { useAuth } from "@/auth/useAuth";
import {
  addToken,
  createUser,
  deleteUser,
  listTokens,
  listUsers,
  revokeToken,
  updateUser,
  type Role,
  type TokenView,
  type UserView,
} from "@/auth/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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

import { ShareLinkModal } from "./ShareLinkModal";

const ROLE_OPTIONS: { value: Role; label: string; hint: string }[] = [
  { value: "host", label: "host", hint: "管理员，可见全部数据 + 管理用户" },
  { value: "party", label: "party", hint: "聊天双方，绑定 p1/p2 决定默认视角" },
  { value: "viewer", label: "viewer", hint: "只读，强制 objective 视角" },
];

function fmtTs(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
}

function roleBadge(role: Role) {
  const variant: "default" | "secondary" | "outline" =
    role === "host" ? "default" : role === "party" ? "secondary" : "outline";
  return (
    <Badge variant={variant} className="text-[10px] uppercase tracking-wide">
      {role}
    </Badge>
  );
}

interface ShareModalState {
  shareLink: string;
  subject: string;
}

export default function AuthTab() {
  const { me } = useAuth();
  const [users, setUsers] = useState<UserView[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [tokensByUser, setTokensByUser] = useState<Record<number, TokenView[]>>({});
  const [createOpen, setCreateOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<UserView | null>(null);
  const [shareModal, setShareModal] = useState<ShareModalState | null>(null);
  const [busyUser, setBusyUser] = useState<number | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await listUsers();
      setUsers(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 初次加载，与其他 admin tab 一致
    void reload();
  }, [reload]);

  const toggleExpand = async (userId: number) => {
    const next = new Set(expanded);
    if (next.has(userId)) {
      next.delete(userId);
    } else {
      next.add(userId);
      try {
        const tokens = await listTokens(userId);
        setTokensByUser((prev) => ({ ...prev, [userId]: tokens }));
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }
    setExpanded(next);
  };

  const refreshTokens = async (userId: number) => {
    const tokens = await listTokens(userId);
    setTokensByUser((prev) => ({ ...prev, [userId]: tokens }));
  };

  const onAddToken = async (userId: number, displayName: string) => {
    setBusyUser(userId);
    try {
      const r = await addToken(userId, { label: "轮换链接" });
      setShareModal({
        shareLink: r.share_link,
        subject: `为 ${displayName} 新增 token`,
      });
      await refreshTokens(userId);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  const onRevokeToken = async (userId: number, tokenId: number) => {
    if (!confirm("吊销此 token 后，对应的分享链接立刻失效（不可恢复）。继续？")) {
      return;
    }
    setBusyUser(userId);
    try {
      await revokeToken(tokenId);
      await refreshTokens(userId);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  const onToggleDisabled = async (u: UserView) => {
    setBusyUser(u.id);
    try {
      await updateUser(u.id, { disabled: !u.disabled });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  const onDelete = async (u: UserView) => {
    if (!confirm(`硬删除用户「${u.display_name}」（${u.role}）？\n\n此操作会级联吊销其所有 token，且不可恢复。`)) {
      return;
    }
    setBusyUser(u.id);
    try {
      await deleteUser(u.id);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyUser(null);
    }
  };

  const myUserId = me.user_id;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-sm">授权管理</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              管理可访问该 persona 的用户与分享链接。明文 token 仅在生成时显示一次。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" onClick={reload} disabled={loading} className="gap-1.5">
              <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新
            </Button>
            <Button size="sm" onClick={() => setCreateOpen(true)} className="gap-1.5">
              <UserPlus className="size-3.5" />
              新建用户
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {error && (
            <div className="mb-3 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}
          {loading && !users ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" /> 加载中…
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-6" />
                  <TableHead>display_name</TableHead>
                  <TableHead>persona</TableHead>
                  <TableHead>role</TableHead>
                  <TableHead>member</TableHead>
                  <TableHead className="text-right">激活 token</TableHead>
                  <TableHead>最近访问</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users && users.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={9} className="py-6 text-center text-xs text-muted-foreground">
                      还没有用户。点右上「新建用户」开始。
                    </TableCell>
                  </TableRow>
                )}
                {users?.map((u) => {
                  const isExpanded = expanded.has(u.id);
                  const isSelf = myUserId === u.id;
                  const tokens = tokensByUser[u.id];
                  return (
                    <UserRow
                      key={u.id}
                      user={u}
                      isExpanded={isExpanded}
                      isSelf={isSelf}
                      tokens={tokens}
                      busy={busyUser === u.id}
                      onToggleExpand={() => void toggleExpand(u.id)}
                      onEdit={() => setEditTarget(u)}
                      onAddToken={() => void onAddToken(u.id, u.display_name)}
                      onRevokeToken={(tokenId) => void onRevokeToken(u.id, tokenId)}
                      onToggleDisabled={() => void onToggleDisabled(u)}
                      onDelete={() => void onDelete(u)}
                    />
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <CreateUserModal
        open={createOpen}
        defaultPersona={me.persona_id}
        onClose={() => setCreateOpen(false)}
        onCreated={(shareLink, subject) => {
          setCreateOpen(false);
          setShareModal({ shareLink, subject });
          void reload();
        }}
      />

      {editTarget && (
        <EditUserModal
          user={editTarget}
          isSelf={myUserId === editTarget.id}
          onClose={() => setEditTarget(null)}
          onSaved={() => {
            setEditTarget(null);
            void reload();
          }}
        />
      )}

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
// 用户行
// ============================================================

interface UserRowProps {
  user: UserView;
  isExpanded: boolean;
  isSelf: boolean;
  tokens: TokenView[] | undefined;
  busy: boolean;
  onToggleExpand: () => void;
  onEdit: () => void;
  onAddToken: () => void;
  onRevokeToken: (tokenId: number) => void;
  onToggleDisabled: () => void;
  onDelete: () => void;
}

function UserRow({
  user,
  isExpanded,
  isSelf,
  tokens,
  busy,
  onToggleExpand,
  onEdit,
  onAddToken,
  onRevokeToken,
  onToggleDisabled,
  onDelete,
}: UserRowProps) {
  return (
    <>
      <TableRow className={user.disabled ? "opacity-60" : ""}>
        <TableCell>
          <button
            type="button"
            onClick={onToggleExpand}
            className="flex size-5 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label={isExpanded ? "收起" : "展开"}
          >
            {isExpanded ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          </button>
        </TableCell>
        <TableCell className="text-sm font-medium">
          {user.display_name}
          {isSelf && (
            <Badge variant="outline" className="ml-2 text-[10px]">
              我
            </Badge>
          )}
        </TableCell>
        <TableCell className="font-mono text-xs">{user.persona_id}</TableCell>
        <TableCell>{roleBadge(user.role)}</TableCell>
        <TableCell className="font-mono text-xs text-muted-foreground">
          {user.member_id ?? "—"}
        </TableCell>
        <TableCell className="text-right tabular-nums">{user.tokens_active}</TableCell>
        <TableCell className="text-xs text-muted-foreground">
          {fmtTs(user.last_used_at)}
        </TableCell>
        <TableCell>
          {user.disabled ? (
            <Badge variant="destructive" className="text-[10px]">
              已禁用
            </Badge>
          ) : (
            <Badge variant="success" className="text-[10px]">
              启用
            </Badge>
          )}
        </TableCell>
        <TableCell>
          <div className="flex items-center justify-end gap-1">
            <Button
              size="sm"
              variant="ghost"
              onClick={onEdit}
              disabled={busy}
              className="h-7 px-2 text-xs"
            >
              <Pencil className="size-3" />
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={onAddToken}
              disabled={busy}
              className="h-7 px-2 text-xs"
              title="新增 token（轮换链接）"
            >
              <Plus className="size-3" />
            </Button>
            {!isSelf && (
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={onToggleDisabled}
                  disabled={busy}
                  className="h-7 px-2 text-[11px]"
                >
                  {user.disabled ? "启用" : "禁用"}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={onDelete}
                  disabled={busy}
                  className="h-7 px-2 text-xs text-destructive hover:text-destructive"
                >
                  <Trash2 className="size-3" />
                </Button>
              </>
            )}
          </div>
        </TableCell>
      </TableRow>

      {isExpanded && (
        <TableRow className="bg-muted/30 hover:bg-muted/30">
          <TableCell />
          <TableCell colSpan={8} className="py-2">
            <TokenSubTable
              tokens={tokens}
              onRevoke={onRevokeToken}
              busy={busy}
            />
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

// ============================================================
// Token 子表
// ============================================================

function TokenSubTable({
  tokens,
  onRevoke,
  busy,
}: {
  tokens: TokenView[] | undefined;
  onRevoke: (tokenId: number) => void;
  busy: boolean;
}) {
  if (!tokens) {
    return (
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <Loader2 className="size-3 animate-spin" /> 加载 token 中…
      </div>
    );
  }
  if (tokens.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">没有 token（用户无法登录）。</p>
    );
  }
  return (
    <div className="rounded-md border border-border bg-background">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-32 text-[11px]">前缀</TableHead>
            <TableHead className="text-[11px]">label</TableHead>
            <TableHead className="text-[11px]">创建时间</TableHead>
            <TableHead className="text-[11px]">最近使用</TableHead>
            <TableHead className="text-[11px]">状态</TableHead>
            <TableHead className="text-right text-[11px]">操作</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {tokens.map((t) => (
            <TableRow key={t.id}>
              <TableCell className="font-mono text-[11px]">{t.token_prefix}…</TableCell>
              <TableCell className="text-xs text-muted-foreground">{t.label ?? "—"}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{fmtTs(t.created_at)}</TableCell>
              <TableCell className="text-xs text-muted-foreground">{fmtTs(t.last_used_at)}</TableCell>
              <TableCell>
                {t.revoked_at ? (
                  <Badge variant="destructive" className="text-[10px]">
                    已吊销 {fmtTs(t.revoked_at)}
                  </Badge>
                ) : (
                  <Badge variant="success" className="text-[10px]">
                    有效
                  </Badge>
                )}
              </TableCell>
              <TableCell className="text-right">
                {t.revoked_at ? (
                  <span className="text-[11px] text-muted-foreground">—</span>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => onRevoke(t.id)}
                    disabled={busy}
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
    </div>
  );
}

// ============================================================
// 新建用户表单
// ============================================================

interface CreateUserModalProps {
  open: boolean;
  defaultPersona: string;
  onClose: () => void;
  onCreated: (shareLink: string, subject: string) => void;
}

function CreateUserModal({ open, defaultPersona, onClose, onCreated }: CreateUserModalProps) {
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<Role>("party");
  const [memberId, setMemberId] = useState("");
  const [tokenLabel, setTokenLabel] = useState("主链接");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- 模态框打开时重置表单
      setDisplayName("");
      setRole("party");
      setMemberId("");
      setTokenLabel("主链接");
      setErr(null);
    }
  }, [open]);

  const memberHelp = useMemo(() => {
    if (role === "party") return "p1 或 p2（必填）。决定默认对话视角。";
    return "host / viewer 不需要 member_id。";
  }, [role]);

  if (!open) return null;

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (!displayName.trim()) {
      setErr("display_name 不能为空");
      return;
    }
    if (role === "party" && memberId !== "p1" && memberId !== "p2") {
      setErr("party 必须填 member_id = p1 或 p2");
      return;
    }
    setSubmitting(true);
    try {
      const r = await createUser({
        persona_id: defaultPersona,
        role,
        display_name: displayName.trim(),
        member_id: role === "party" ? memberId : null,
        token_label: tokenLabel.trim() || null,
      });
      onCreated(r.share_link, `新建用户「${r.user.display_name}」`);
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
          <h2 className="text-sm font-semibold">新建用户</h2>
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
          <Label htmlFor="cu-name">display_name</Label>
          <Input
            id="cu-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="如：示例对象"
            autoFocus
          />
        </div>

        <div className="space-y-1">
          <Label>persona</Label>
          <Input value={defaultPersona} disabled className="font-mono text-xs" />
          <p className="text-[11px] text-muted-foreground">用户绑定的 persona 不可修改。</p>
        </div>

        <div className="space-y-1">
          <Label>role</Label>
          <Select value={role} onValueChange={(v) => setRole(v as Role)}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROLE_OPTIONS.map((r) => (
                <SelectItem key={r.value} value={r.value}>
                  <span className="font-mono">{r.label}</span>
                  <span className="ml-2 text-xs text-muted-foreground">{r.hint}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {role === "party" && (
          <div className="space-y-1">
            <Label>member_id</Label>
            <Select value={memberId} onValueChange={setMemberId}>
              <SelectTrigger>
                <SelectValue placeholder="选择 p1 或 p2" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="p1">p1（聊天双方之一）</SelectItem>
                <SelectItem value="p2">p2（聊天双方之一）</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-[11px] text-muted-foreground">{memberHelp}</p>
          </div>
        )}

        <div className="space-y-1">
          <Label htmlFor="cu-token-label">token 备注（可选）</Label>
          <Input
            id="cu-token-label"
            value={tokenLabel}
            onChange={(e) => setTokenLabel(e.target.value)}
            placeholder="如：主链接 / iPad / 老婆手机"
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

// ============================================================
// 编辑用户表单
// ============================================================

interface EditUserModalProps {
  user: UserView;
  isSelf: boolean;
  onClose: () => void;
  onSaved: () => void;
}

function EditUserModal({ user, isSelf, onClose, onSaved }: EditUserModalProps) {
  const [displayName, setDisplayName] = useState(user.display_name);
  const [role, setRole] = useState<Role>(user.role);
  const [memberId, setMemberId] = useState(user.member_id ?? "");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (!displayName.trim()) {
      setErr("display_name 不能为空");
      return;
    }
    if (role === "party" && memberId !== "p1" && memberId !== "p2") {
      setErr("party 必须填 member_id = p1 或 p2");
      return;
    }
    setSubmitting(true);
    try {
      const patch: {
        display_name?: string;
        role?: Role;
        member_id?: string | null;
      } = {};
      if (displayName.trim() !== user.display_name) patch.display_name = displayName.trim();
      if (!isSelf && role !== user.role) patch.role = role;
      const newMember = role === "party" ? memberId : "";
      const oldMember = user.member_id ?? "";
      if (newMember !== oldMember) patch.member_id = newMember || null;
      if (Object.keys(patch).length === 0) {
        onClose();
        return;
      }
      await updateUser(user.id, patch);
      onSaved();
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
          <h2 className="text-sm font-semibold">
            编辑用户
            {isSelf && (
              <span className="ml-2 text-xs font-normal text-muted-foreground">（你自己）</span>
            )}
          </h2>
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
          <Label htmlFor="eu-name">display_name</Label>
          <Input
            id="eu-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label>persona</Label>
          <Input value={user.persona_id} disabled className="font-mono text-xs" />
        </div>

        <div className="space-y-1">
          <Label>role</Label>
          <Select
            value={role}
            onValueChange={(v) => setRole(v as Role)}
            disabled={isSelf}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROLE_OPTIONS.map((r) => (
                <SelectItem key={r.value} value={r.value}>
                  <span className="font-mono">{r.label}</span>
                  <span className="ml-2 text-xs text-muted-foreground">{r.hint}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {isSelf && (
            <p className="text-[11px] text-muted-foreground">为防自锁定，不能改自己的 role。</p>
          )}
        </div>

        {role === "party" && (
          <div className="space-y-1">
            <Label>member_id</Label>
            <Select value={memberId} onValueChange={setMemberId}>
              <SelectTrigger>
                <SelectValue placeholder="选择 p1 或 p2" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="p1">p1</SelectItem>
                <SelectItem value="p2">p2</SelectItem>
              </SelectContent>
            </Select>
          </div>
        )}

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
            保存
          </Button>
        </div>
      </form>
    </div>
  );
}
