"""管理 API · 分享凭证 CRUD（解耦重构后，替换 admin_users.py）。

挂在 `/api/admin/*`，由 `server/auth.py` 的 admin guard 统一保证「需管理员令牌」
（`auth_enabled()` 时）；本模块不再各自挂 Depends。

端点（persona 列表已挪到 server/admin_personas.py 的 GET /api/admin/personas）：
- GET    /api/admin/shares?persona_id=   列出分享凭证（可按 persona 过滤）
- POST   /api/admin/shares               新建分享，返一次性 {share_id, token, share_link}
- DELETE /api/admin/shares/{share_id}    吊销分享

分享凭证只绑 persona + 允许视角白名单（空=全部），不是用户账号。
share_link 拼装：优先 env `WEFLOW_BASE_URL`，缺省用请求自身 origin；用 `?s=` 参数。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from analyzer import auth_store
from analyzer.auth_store import VALID_VIEWPOINTS, Share
from analyzer.config import settings
from analyzer.paths import load_personas

router = APIRouter(prefix="/api/admin", tags=["admin-shares"])


# ============================================================
# 请求 / 响应模型
# ============================================================


class CreateShareRequest(BaseModel):
    persona_id: str = Field(..., min_length=1, max_length=64)
    allowed_viewpoints: list[str] | None = Field(
        default=None, description="视角白名单子集 of {p1,p2,objective}；空/None=全部允许"
    )
    label: str | None = Field(default=None, max_length=64)


class ShareView(BaseModel):
    id: int
    persona_id: str
    allowed_viewpoints: list[str]
    token_prefix: str
    label: str | None
    last_used_at: int | None
    revoked_at: int | None
    created_at: int


class CreateShareResponse(BaseModel):
    share_id: int
    token: str = Field(..., description="明文，仅此一次返回")
    share_link: str


# ============================================================
# 工具
# ============================================================


def _to_share_view(s: Share) -> ShareView:
    return ShareView(
        id=s.id,
        persona_id=s.persona_id,
        allowed_viewpoints=s.allowed_viewpoints,
        token_prefix=s.token_prefix,
        label=s.label,
        last_used_at=s.last_used_at,
        revoked_at=s.revoked_at,
        created_at=s.created_at,
    )


def _share_link(token: str, request: Request) -> str:
    base = settings.base_url
    if not base:
        base = f"{request.url.scheme}://{request.url.netloc}"
    return f"{base.rstrip('/')}/?s={token}"


# ============================================================
# Routes
# ============================================================


@router.get("/shares", response_model=list[ShareView])
def list_shares_endpoint(persona_id: str | None = Query(default=None)) -> list[ShareView]:
    return [_to_share_view(s) for s in auth_store.list_shares(persona_id)]


@router.post("/shares", response_model=CreateShareResponse, status_code=status.HTTP_201_CREATED)
def create_share_endpoint(req: CreateShareRequest, request: Request) -> CreateShareResponse:
    if req.persona_id not in load_personas():
        raise HTTPException(400, detail=f"未知 persona {req.persona_id!r}")
    if req.allowed_viewpoints:
        bad = [v for v in req.allowed_viewpoints if v not in VALID_VIEWPOINTS]
        if bad:
            raise HTTPException(400, detail=f"非法视角 {bad}；仅 {list(VALID_VIEWPOINTS)}")
    try:
        share_id, token = auth_store.create_share(
            persona_id=req.persona_id,
            allowed_viewpoints=req.allowed_viewpoints,
            label=req.label,
        )
    except ValueError as e:
        raise HTTPException(400, detail=str(e))
    return CreateShareResponse(
        share_id=share_id,
        token=token,
        share_link=_share_link(token, request),
    )


@router.delete("/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_share_endpoint(share_id: int) -> None:
    if not auth_store.revoke_share(share_id):
        raise HTTPException(404, detail="分享不存在或已吊销")


__all__ = ["router"]
