"""P3-1 管理 API（host only）—— 用户与 token 的 CRUD。

7 个端点（全部挂在 `/api/admin/*`，全部 `Depends(require_host)`）：

- GET    /api/admin/users                 列出用户（含 tokens_active 数 + last_used_at）
- POST   /api/admin/users                 新建用户 + 一条 token，返一次性 share_link
- PATCH  /api/admin/users/{user_id}       改 display_name | role | member_id | disabled_at
- DELETE /api/admin/users/{user_id}       硬删（cascade 删 tokens）
- GET    /api/admin/users/{user_id}/tokens
- POST   /api/admin/users/{user_id}/tokens 给已有用户新增 token（轮换/备用），返一次性 share_link
- DELETE /api/admin/tokens/{token_id}     软吊销 token

Self-lockout 防御：
- DELETE 自己 → 拒绝（403）
- PATCH 自己的 role / disabled_at → 拒绝（host 改名可以，禁止自废武功）
- 仍允许给自己「新增 token」，让用户先拿到新链接再吊销旧链接

Share link 拼装：
- 优先 env `WEFLOW_BASE_URL`（生产域名，比如 https://weflow.your-domain.com）
- 缺省时用请求自身的 origin（dev 与本机访问一致）
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from analyzer import auth_store
from analyzer.auth_store import VALID_ROLES, Token, User

from . import auth as auth_module

router = APIRouter(prefix="/api/admin", tags=["admin-users"])


# ============================================================
# 请求 / 响应模型
# ============================================================


class CreateUserRequest(BaseModel):
    persona_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(..., description="host / party / viewer")
    member_id: str | None = Field(default=None, max_length=16)
    display_name: str = Field(..., min_length=1, max_length=64)
    token_label: str | None = Field(default="主链接", max_length=32)


class UpdateUserRequest(BaseModel):
    """全部字段可选；persona_id 不在此（由 schema 强制不可改）。"""

    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    role: str | None = Field(default=None)
    member_id: str | None = Field(default=None, max_length=16)
    disabled: bool | None = Field(
        default=None, description="True=禁用 / False=启用；映射到 disabled_at"
    )


class AddTokenRequest(BaseModel):
    label: str | None = Field(default=None, max_length=32)


class TokenView(BaseModel):
    id: int
    user_id: int
    token_prefix: str
    label: str | None
    last_used_at: int | None
    revoked_at: int | None
    created_at: int


class UserView(BaseModel):
    id: int
    persona_id: str
    role: str
    member_id: str | None
    display_name: str
    disabled: bool
    disabled_at: int | None
    created_at: int
    updated_at: int
    tokens_active: int
    last_used_at: int | None


class CreateUserResponse(BaseModel):
    user: UserView
    token: str = Field(..., description="明文，仅此一次返回")
    share_link: str


class AddTokenResponse(BaseModel):
    token_id: int
    token: str = Field(..., description="明文，仅此一次返回")
    share_link: str


# ============================================================
# 工具
# ============================================================


def _to_user_view(u: User) -> UserView:
    tokens = auth_store.list_tokens(u.id)
    last = max((t.last_used_at for t in tokens if t.last_used_at), default=None)
    active = sum(1 for t in tokens if t.revoked_at is None)
    return UserView(
        id=u.id,
        persona_id=u.persona_id,
        role=u.role,
        member_id=u.member_id,
        display_name=u.display_name,
        disabled=u.disabled_at is not None,
        disabled_at=u.disabled_at,
        created_at=u.created_at,
        updated_at=u.updated_at,
        tokens_active=active,
        last_used_at=last,
    )


def _to_token_view(t: Token) -> TokenView:
    return TokenView(
        id=t.id,
        user_id=t.user_id,
        token_prefix=t.token_prefix,
        label=t.label,
        last_used_at=t.last_used_at,
        revoked_at=t.revoked_at,
        created_at=t.created_at,
    )


def _share_link(token: str, request: Request) -> str:
    base = os.environ.get("WEFLOW_BASE_URL")
    if not base:
        # 优先用 request.url 推（兼顾 X-Forwarded-* by uvicorn proxy_headers）
        base = f"{request.url.scheme}://{request.url.netloc}"
    return f"{base.rstrip('/')}/?k={token}"


def _require_user(user_id: int) -> User:
    u = auth_store.get_user(user_id)
    if u is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"用户 {user_id} 不存在")
    return u


def _no_self_lockout(actor_user_id: int | None, target_user_id: int, action: str) -> None:
    """禁止 host 删 / 改自己 role / 禁用自己。"""
    if actor_user_id is None:
        return  # auth disabled，跳过
    if actor_user_id == target_user_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"为防自锁定，不允许 {action} 自己；如需轮换 token 请用「新增 token」",
        )


# ============================================================
# Routes
# ============================================================


@router.get("/users", response_model=list[UserView])
def list_users(_: User | None = Depends(auth_module.require_host)) -> list[UserView]:
    return [_to_user_view(u) for u in auth_store.list_users()]


@router.post("/users", response_model=CreateUserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    req: CreateUserRequest,
    request: Request,
    _: User | None = Depends(auth_module.require_host),
) -> CreateUserResponse:
    if req.role not in VALID_ROLES:
        raise HTTPException(400, detail=f"role 必须是 {sorted(VALID_ROLES)} 之一")
    try:
        user_id, token = auth_store.create_user(
            persona_id=req.persona_id,
            role=req.role,
            display_name=req.display_name,
            member_id=req.member_id,
            token_label=req.token_label,
        )
    except ValueError as e:
        raise HTTPException(400, detail=str(e))
    user = auth_store.get_user(user_id)
    assert user is not None
    return CreateUserResponse(
        user=_to_user_view(user),
        token=token,
        share_link=_share_link(token, request),
    )


@router.patch("/users/{user_id}", response_model=UserView)
def update_user(
    user_id: int,
    req: UpdateUserRequest,
    actor: User | None = Depends(auth_module.require_host),
) -> UserView:
    _require_user(user_id)
    actor_id = actor.id if actor else None

    fields: dict = {}
    if req.display_name is not None:
        fields["display_name"] = req.display_name
    if req.role is not None:
        if req.role not in VALID_ROLES:
            raise HTTPException(400, detail=f"role 必须是 {sorted(VALID_ROLES)} 之一")
        _no_self_lockout(actor_id, user_id, "改自己的 role")
        fields["role"] = req.role
    if req.member_id is not None:
        # member_id 改成空串视为清空（适配前端表单）
        fields["member_id"] = req.member_id or None
    if req.disabled is not None:
        if req.disabled:
            _no_self_lockout(actor_id, user_id, "禁用自己")
            import time

            fields["disabled_at"] = int(time.time())
        else:
            fields["disabled_at"] = None

    if not fields:
        raise HTTPException(400, detail="没有可更新的字段")

    try:
        ok = auth_store.update_user(user_id, **fields)
    except ValueError as e:
        raise HTTPException(400, detail=str(e))
    if not ok:
        raise HTTPException(404, detail="用户不存在或字段未生效")

    u = auth_store.get_user(user_id)
    assert u is not None
    return _to_user_view(u)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: int,
    actor: User | None = Depends(auth_module.require_host),
) -> None:
    _require_user(user_id)
    actor_id = actor.id if actor else None
    _no_self_lockout(actor_id, user_id, "删除")
    if not auth_store.delete_user(user_id):
        raise HTTPException(404, detail="用户不存在")


@router.get("/users/{user_id}/tokens", response_model=list[TokenView])
def list_user_tokens(
    user_id: int, _: User | None = Depends(auth_module.require_host)
) -> list[TokenView]:
    _require_user(user_id)
    return [_to_token_view(t) for t in auth_store.list_tokens(user_id)]


@router.post(
    "/users/{user_id}/tokens",
    response_model=AddTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_user_token(
    user_id: int,
    req: AddTokenRequest,
    request: Request,
    _: User | None = Depends(auth_module.require_host),
) -> AddTokenResponse:
    _require_user(user_id)
    token = auth_store.add_token(user_id, label=req.label)
    # 取新 token 的 id：刚 insert 的那条（按 id 倒序第一条且未吊销 + 前缀匹配）
    new_id = max(t.id for t in auth_store.list_tokens(user_id))
    return AddTokenResponse(token_id=new_id, token=token, share_link=_share_link(token, request))


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(token_id: int, _: User | None = Depends(auth_module.require_host)) -> None:
    if not auth_store.revoke_token(token_id):
        raise HTTPException(404, detail="token 不存在或已吊销")
