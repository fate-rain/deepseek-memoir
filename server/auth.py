"""链接 token 认证（P3-1）—— cookie 中间件、登录态依赖、全局 401 守卫。

设计要点：

- **cookie 用 starlette `SessionMiddleware`**：基于 itsdangerous 签名，
  cookie 内仅存 `{"uid": <user_id>}`；secret 优先 env `WEFLOW_SECRET_KEY`，
  缺省走 `auth.sqlite:meta.session_secret` 持久化（重启不踢用户下线）
- **滑动续期**：starlette 每次响应若 session 非空都会重写 set-cookie
  + max_age=90d，浏览器端的 cookie 过期时间天然滑动
- **渐进式启用**：env `WEFLOW_AUTH_ENABLED=1` 才真正强制；默认关闭，
  与现状（无 cookie 也能用 admin/chat）完全兼容，方便单测和老前端
  在切换到带登录引导页之前继续工作
- **`/api/login` 与 `/api/healthz` 永不要求登录**（chicken-and-egg + 健康检查）

调用契约：

- `install_session_middleware(app)`：在 `app = FastAPI(...)` 之后立即调
- `install_auth_guard(app)`：注册全局 HTTP middleware，按 path 强制 401
- `get_current_user(request) -> User | None`：纯读，不抛
- `Depends(require_login)`：抛 401（auth disabled 时放行返 None）
- `Depends(require_host)`：抛 401（auth disabled 时同 require_login）
"""

from __future__ import annotations

import os

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from analyzer import auth_store
from analyzer.auth_store import User

SESSION_COOKIE = "weflow_session"
SESSION_MAX_AGE = 90 * 86400  # 90d

# 永远不要求登录的路径前缀；其余 /api/* 在 auth_enabled() 时全部 401
_EXEMPT_EXACT = {"/api/login", "/api/healthz"}


def auth_enabled() -> bool:
    """`WEFLOW_AUTH_ENABLED=1` 才启用强制登录。默认关闭，向后兼容。"""
    return os.environ.get("WEFLOW_AUTH_ENABLED", "0") == "1"


def cookie_secure() -> bool:
    """生产 https 必开（缺省关，避免本地 http 开发时 cookie 不发送）。"""
    return os.environ.get("WEFLOW_COOKIE_SECURE", "0") == "1"


# ============================================================
# Middleware 安装
# ============================================================


def install_session_middleware(app) -> None:
    """挂 starlette `SessionMiddleware`。secret 从 auth.sqlite/env 拿。

    必须在 `app = FastAPI(...)` 之后、加路由之前调。
    """
    app.add_middleware(
        SessionMiddleware,
        secret_key=auth_store.get_or_create_secret_key(),
        session_cookie=SESSION_COOKIE,
        max_age=SESSION_MAX_AGE,
        same_site="lax",
        https_only=cookie_secure(),
    )


def install_auth_guard(app) -> None:
    """注册全局 HTTP middleware：未登录访问保护路径返 401（仅 `auth_enabled()` 生效）。

    用 path-based 黑名单（除豁免路径外的所有 `/api/*`）。
    """

    @app.middleware("http")
    async def _guard(request: Request, call_next):
        if not auth_enabled():
            return await call_next(request)
        # CORS preflight (OPTIONS) 必须放行：guard 在 CORSMiddleware 内层，
        # 拦下 OPTIONS 会导致浏览器跨域 POST 永远完不成 preflight。
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if path.startswith("/api/") and path not in _EXEMPT_EXACT:
            if get_current_user(request) is None:
                return JSONResponse(
                    {"detail": "未登录或会话已过期"},
                    status_code=status.HTTP_401_UNAUTHORIZED,
                )
        return await call_next(request)


# ============================================================
# 身份读取
# ============================================================


def get_current_user(request: Request) -> User | None:
    """从 session 拿 user，不存在/已禁用/已被删一律返 None；不抛。"""
    try:
        uid = request.session.get("uid")
    except (AssertionError, AttributeError):
        # SessionMiddleware 未挂载（如纯单测场景）→ 当作未登录
        return None
    if not uid:
        return None
    try:
        user = auth_store.get_user(int(uid))
    except (ValueError, TypeError):
        return None
    if user is None or user.disabled_at is not None:
        return None
    return user


def login_session(request: Request, user: User) -> None:
    """把 user.id 写入 session（cookie 由 SessionMiddleware 自动续）。"""
    request.session["uid"] = user.id


def logout_session(request: Request) -> None:
    request.session.clear()


# ============================================================
# Dependencies（FastAPI Depends 用）
# ============================================================


def require_login(request: Request) -> User | None:
    """需登录的 dependency。

    - `auth_enabled()` 为真：未登录抛 401
    - `auth_enabled()` 为假：放行；如果碰巧有 cookie 也返对应 user，否则 None

    业务端点签名按 `Optional[User]` 写即可。
    """
    user = get_current_user(request)
    if not auth_enabled():
        return user
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或会话已过期",
        )
    return user


def require_host(request: Request) -> User | None:
    """需 host 角色的 dependency（admin 端点用）。

    - `auth_enabled()` 为假：等同 `require_login`，不强制 host
    - `auth_enabled()` 为真：未登录或非 host 一律 401
    """
    user = get_current_user(request)
    if not auth_enabled():
        return user
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="未登录")
    if user.role != "host":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="需要 host 权限")
    return user


# ============================================================
# 工具：返给前端的身份 payload
# ============================================================


def user_payload(user: User) -> dict:
    """`/api/login` 与 `/api/me` 的统一返回格式。"""
    return {
        "user_id": user.id,
        "display_name": user.display_name,
        "role": user.role,
        "member_id": user.member_id,
        "persona_id": user.persona_id,
    }
