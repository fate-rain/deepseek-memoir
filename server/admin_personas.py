"""管理 API · persona registry CRUD + 原始语料上传。

挂在 `/api/admin/personas`，由 `server/auth.py` 的 admin guard 统一保证「需管理员令牌」
（`auth_enabled()` 时）；本模块不再各自挂 Depends。

persona 元数据存 data/personas.sqlite（见 analyzer/personas_store.py，已废弃
config/personas.yaml），含私聊双方（本人 self / 对方 peer）身份。去重键是
`(self_wxid, peer_wxid)` 这一对，id 由双方 wxid 的确定性哈希生成。
上传只负责「登记 + 落 raws」，蒸馏交给「运行」tab 手动触发。

端点：
- GET    /api/admin/personas             列出全部 persona（id/display_name/weflow_talker/is_default/ready）
- POST   /api/admin/personas             新建/登记 persona
- PATCH  /api/admin/personas/{id}        改 display_name / weflow_talker
- POST   /api/admin/personas/{id}/default 设为默认
- POST   /api/admin/personas/{id}/reply-enabled 开/关回复助手白名单
- POST   /api/admin/personas/parse       只解析不落盘：从 full_*.jsonl 给出登记建议 + dedup
- POST   /api/admin/personas/{id}/raws   上传 full_*.jsonl（校验格式后落 data/raws/<id>/）
- DELETE /api/admin/personas/{id}        删 registry 条目（保留物理数据）
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from analyzer import personas_store
from analyzer.members import derive_pair_fields, parse_private_chat
from analyzer.paths import l5_path, raws_dir
from analyzer.storage import atomic_write_text

router = APIRouter(prefix="/api/admin/personas", tags=["admin-personas"])

_ID_RE = re.compile(r"^[a-z0-9_-]+$")
# WeFlow 导出单文件上限（防误传超大文件撑爆内存）：200MB。
_MAX_UPLOAD_BYTES = 200 * 1024 * 1024


# ============================================================
# 请求 / 响应模型
# ============================================================


class PersonaDetail(BaseModel):
    id: str
    display_name: str
    self_wxid: str | None
    self_name: str | None
    self_avatar: str | None
    peer_wxid: str | None
    peer_name: str | None
    peer_avatar: str | None
    is_default: bool
    reply_enabled: bool  # 是否参与回复助手（白名单）
    sync_enabled: bool  # 是否参与定时增量蒸馏（白名单）
    ready: bool  # 是否已跑出 L5 档案


class CreatePersonaRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=128)
    self_wxid: str | None = Field(default=None, max_length=128)
    self_name: str | None = Field(default=None, max_length=64)
    self_avatar: str | None = Field(default=None)
    peer_wxid: str | None = Field(default=None, max_length=128)
    peer_name: str | None = Field(default=None, max_length=64)
    peer_avatar: str | None = Field(default=None)


class UpdatePersonaRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=128)
    self_wxid: str | None = Field(default=None, max_length=128)
    self_name: str | None = Field(default=None, max_length=64)
    self_avatar: str | None = Field(default=None)
    peer_wxid: str | None = Field(default=None, max_length=128)
    peer_name: str | None = Field(default=None, max_length=64)
    peer_avatar: str | None = Field(default=None)


class ReplyEnabledRequest(BaseModel):
    enabled: bool


class SyncEnabledRequest(BaseModel):
    enabled: bool


class UploadResult(BaseModel):
    persona_id: str
    filename: str
    n_lines: int


class PersonaRef(BaseModel):
    id: str
    display_name: str


class ParsePreview(BaseModel):
    """`POST /parse` 返回：从语料自动解析出的登记建议（不落任何盘）。"""

    suggested_id: str
    display_name: str
    self_wxid: str | None
    self_name: str | None
    self_avatar: str | None
    self_identified: bool  # 本人 wxid 是否成功识别（未识别时去重退回仅按对方）
    peer_wxid: str | None
    peer_name: str | None
    peer_avatar: str | None
    n_messages: int
    date_range: str | None  # "2026-05-01 ~ 2026-07-07"，无消息时 None
    existing: PersonaRef | None  # 按 (self_wxid, peer_wxid) 去重命中的已有 persona


# ============================================================
# 工具
# ============================================================


def _to_detail(pid: str, cfg: dict, default_id: str) -> PersonaDetail:
    return PersonaDetail(
        id=pid,
        display_name=str(cfg.get("display_name") or pid),
        self_wxid=cfg.get("self_wxid"),
        self_name=cfg.get("self_name"),
        self_avatar=cfg.get("self_avatar"),
        peer_wxid=cfg.get("peer_wxid"),
        peer_name=cfg.get("peer_name"),
        peer_avatar=cfg.get("peer_avatar"),
        is_default=(pid == default_id),
        reply_enabled=bool(cfg.get("reply_enabled")),
        sync_enabled=bool(cfg.get("sync_enabled")),
        ready=l5_path(pid).exists(),
    )


def _validate_id(pid: str) -> None:
    if not _ID_RE.match(pid):
        raise HTTPException(
            400, detail=f"非法 persona id {pid!r}；仅允许小写字母 / 数字 / 下划线 / 连字符"
        )


def _pair_id(self_wxid: str | None, peer_wxid: str | None) -> str:
    """由私聊双方 wxid 生成确定性 persona id：`p_<sha1(self\x1fpeer)[:12]>`。

    同一对双方算出同一 id，主键冲突即去重。self_wxid 缺失时只喂 peer_wxid
    （等价「退回仅按对方去重」）。前缀 p_ 保证首字符是字母、通过 id 校验与目录名约束。
    """
    key = f"{self_wxid or ''}\x1f{peer_wxid or ''}"
    return "p_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _fmt_date_range(first_ts: int, last_ts: int) -> str | None:
    if not last_ts:
        return None
    start = datetime.fromtimestamp(first_ts).strftime("%Y-%m-%d") if first_ts else ""
    end = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d")
    if start and start != end:
        return f"{start} ~ {end}"
    return end


def _find_by_pair(self_wxid: str | None, peer_wxid: str | None) -> PersonaRef | None:
    """按去重键 (self_wxid, peer_wxid) 在 registry 里找已登记的同一段私聊（dedup）。"""
    pid = personas_store.find_by_pair(self_wxid, peer_wxid)
    if pid is None:
        return None
    cfg = personas_store.list_all().get(pid) or {}
    return PersonaRef(id=pid, display_name=str(cfg.get("display_name") or pid))


# ============================================================
# Routes
# ============================================================


@router.get("", response_model=list[PersonaDetail])
def list_personas_endpoint() -> list[PersonaDetail]:
    default_id = personas_store.get_default()
    personas = personas_store.list_all()
    return [_to_detail(pid, cfg, default_id) for pid, cfg in sorted(personas.items())]


@router.post("", response_model=PersonaDetail, status_code=status.HTTP_201_CREATED)
def create_persona_endpoint(req: CreatePersonaRequest) -> PersonaDetail:
    _validate_id(req.id)
    if personas_store.exists(req.id):
        raise HTTPException(409, detail=f"persona {req.id!r} 已存在")
    personas_store.upsert(
        req.id,
        req.display_name,
        self_wxid=req.self_wxid,
        self_name=req.self_name,
        self_avatar=req.self_avatar,
        peer_wxid=req.peer_wxid,
        peer_name=req.peer_name,
        peer_avatar=req.peer_avatar,
    )
    # 若这是首条真实登记（此前靠空库兜底），把它设为 default，避免 default 悬空到兜底 demo。
    if personas_store.count() == 1:
        personas_store.set_default(req.id)
    default_id = personas_store.get_default()
    return _to_detail(req.id, personas_store.list_all()[req.id], default_id)


@router.patch("/{persona_id}", response_model=PersonaDetail)
def update_persona_endpoint(persona_id: str, req: UpdatePersonaRequest) -> PersonaDetail:
    if not personas_store.exists(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")
    personas_store.upsert(
        persona_id,
        req.display_name,
        self_wxid=req.self_wxid,
        self_name=req.self_name,
        self_avatar=req.self_avatar,
        peer_wxid=req.peer_wxid,
        peer_name=req.peer_name,
        peer_avatar=req.peer_avatar,
    )
    default_id = personas_store.get_default()
    return _to_detail(persona_id, personas_store.list_all()[persona_id], default_id)


@router.post("/{persona_id}/default", response_model=PersonaDetail)
def set_default_endpoint(persona_id: str) -> PersonaDetail:
    if not personas_store.exists(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")
    personas_store.set_default(persona_id)
    return _to_detail(persona_id, personas_store.list_all()[persona_id], persona_id)


@router.post("/{persona_id}/reply-enabled", response_model=PersonaDetail)
def set_reply_enabled_endpoint(persona_id: str, req: ReplyEnabledRequest) -> PersonaDetail:
    """开/关该 persona 的回复助手白名单。"""
    if not personas_store.exists(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")
    personas_store.set_reply_enabled(persona_id, req.enabled)
    default_id = personas_store.get_default()
    return _to_detail(persona_id, personas_store.list_all()[persona_id], default_id)


@router.post("/{persona_id}/sync-enabled", response_model=PersonaDetail)
def set_sync_enabled_endpoint(persona_id: str, req: SyncEnabledRequest) -> PersonaDetail:
    """开/关该 persona 的定时增量蒸馏白名单。"""
    if not personas_store.exists(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")
    personas_store.set_sync_enabled(persona_id, req.enabled)
    default_id = personas_store.get_default()
    return _to_detail(persona_id, personas_store.list_all()[persona_id], default_id)


@router.delete("/{persona_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_persona_endpoint(persona_id: str) -> None:
    """删 registry 条目，保留物理数据（data/personas/<id>/ 与 data/raws/<id>/）。"""
    if not personas_store.delete(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")


@router.post("/parse", response_model=ParsePreview)
async def parse_corpus_endpoint(file: UploadFile) -> ParsePreview:
    """只解析不落盘：从 full_*.jsonl 识别对方昵称 / wxid，给出登记建议 + dedup 命中。

    前端据此弹确认框预填字段，确认后再走 create + raws 提交。
    """
    raw = await file.read()
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail=f"文件过大（>{_MAX_UPLOAD_BYTES // 1024 // 1024}MB）")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, detail="文件不是 UTF-8 编码")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise HTTPException(400, detail="文件为空")

    try:
        meta = parse_private_chat(lines)
    except ValueError as e:
        raise HTTPException(400, detail=str(e))

    fields = derive_pair_fields(meta)
    self_wxid = fields["self_wxid"]
    peer_wxid = fields["peer_wxid"]
    return ParsePreview(
        suggested_id=_pair_id(self_wxid, peer_wxid),
        display_name=fields["display_name"] or "",
        self_wxid=self_wxid,
        self_name=fields["self_name"],
        self_avatar=fields["self_avatar"],
        self_identified=self_wxid is not None,
        peer_wxid=peer_wxid,
        peer_name=fields["peer_name"],
        peer_avatar=fields["peer_avatar"],
        n_messages=meta.n_messages,
        date_range=_fmt_date_range(meta.first_ts, meta.last_ts),
        existing=_find_by_pair(self_wxid, peer_wxid),
    )


@router.post("/{persona_id}/raws", response_model=UploadResult)
async def upload_raws_endpoint(persona_id: str, file: UploadFile) -> UploadResult:
    """上传 full_*.jsonl：校验每行合法 JSON + 含 header 行 → 落 data/raws/<id>/。

    约定每个 persona 仅一份 full_*.jsonl，重复上传覆盖同名（按语料最后一条消息日期命名）。
    """
    if not personas_store.exists(persona_id):
        raise HTTPException(404, detail=f"persona {persona_id!r} 不存在")

    raw = await file.read()
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail=f"文件过大（>{_MAX_UPLOAD_BYTES // 1024 // 1024}MB）")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, detail="文件不是 UTF-8 编码")

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise HTTPException(400, detail="文件为空")

    has_header = False
    last_ts = 0
    for i, ln in enumerate(lines):
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            raise HTTPException(400, detail=f"第 {i + 1} 行不是合法 JSON")
        if not isinstance(obj, dict):
            raise HTTPException(400, detail=f"第 {i + 1} 行不是 JSON 对象")
        t = obj.get("_type")
        if t == "header":
            has_header = True
        elif t == "message":
            ts = obj.get("timestamp")
            if isinstance(ts, (int, float)):
                last_ts = max(last_ts, int(ts))
    if not has_header:
        raise HTTPException(400, detail='缺少 header 行（应含一行 {"_type": "header", ...}）')

    date = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d") if last_ts else "upload"
    dest_dir = raws_dir(persona_id)
    # 清掉旧 full_*.jsonl（约定仅一份），再写新文件。
    for old in dest_dir.glob("full_*.jsonl"):
        old.unlink()
    filename = f"full_{date}.jsonl"
    atomic_write_text(dest_dir / filename, "\n".join(lines) + "\n")

    return UploadResult(persona_id=persona_id, filename=filename, n_lines=len(lines))


__all__ = ["router"]
