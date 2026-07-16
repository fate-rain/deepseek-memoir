"""管理员 / 分享双体系认证 —— cookie 中间件、身份读取、守卫。

两套体系完全独立，且各自的载体不同，互不覆盖：

- **管理员**：starlette `SessionMiddleware` 签名 cookie（`weflow_session`）下的
  `session["admin"] = True`。cookie 跨标签页共享——管理员是部署所有者，单一身份。
- **分享**：**不进 cookie**，而是每个请求由前端在 `X-Weflow-Share` 头里带上分享
  token（前端存在**每标签页独立**的 `sessionStorage`）。每条分享、每个标签页天然
  隔离：同浏览器开多条分享链接互不影响，也不动管理员 cookie。

之所以分享走 header 而非 cookie：cookie 跨标签页共享，单槽会被后开的链接顶掉；
per-tab `sessionStorage` + 每请求 header 才能做到"每条分享独立"。

渐进式启用：`WEFLOW_AUTH_ENABLED=1` 才强制；默认关闭，匿名即可用 chat/admin，
与本地 dev / 单测向后兼容。`WEFLOW_DEMO_READONLY` 与之正交，挡公开演示站的写操作。
"""

from __future__ import annotations

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from analyzer import auth_store
from analyzer.auth_store import Share
from analyzer.config import settings

SESSION_COOKIE = "weflow_session"
SESSION_MAX_AGE = 90 * 86400  # 90d

# 分享 token 携带头（前端从 per-tab sessionStorage 取值放进来）。
SHARE_HEADER = "x-weflow-share"

# 管理后台前缀：`auth_enabled()` 时必须是管理员（`is_admin`）才放行。
_ADMIN_PREFIXES = ("/api/admin", "/api/pipeline", "/api/evals")
# 永远豁免登录/守卫的精确路径（登录入口本身 + 健康检查 + 启动上下文）。
_EXEMPT_EXACT = {
    "/api/healthz",
    "/api/me",
    "/api/admin/login",
    "/api/admin/logout",
    "/api/share/open",
}

# 只读模式下禁写的路径前缀（管理 + 流水线 + 评估触发）。chat / 登录 / 退出不在此列。
# 注：只拦写方法（POST/DELETE/...），GET /api/evals 等读操作不受影响。
_READONLY_PROTECTED_PREFIXES = ("/api/admin", "/api/pipeline", "/api/evals")
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def auth_enabled() -> bool:
    """`WEFLOW_AUTH_ENABLED=1` 才启用强制鉴权。默认关闭，向后兼容。"""
    return settings.auth_enabled


def cookie_secure() -> bool:
    """生产 https 必开（缺省关，避免本地 http 开发时 cookie 不发送）。"""
    return settings.cookie_secure


def demo_readonly() -> bool:
    """`WEFLOW_DEMO_READONLY=1` 时公开演示站只读：拦管理/流水线写操作。"""
    return settings.demo_readonly


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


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


def install_readonly_guard(app) -> None:
    """注册全局 HTTP middleware：`demo_readonly()` 开启时，对受保护前缀的写方法返 403。

    公开演示站专用——任何访客都能浏览/对话，但管理分享、触发流水线一律禁用。
    与 auth guard 独立（本地 dev 关 auth 时不受影响）。
    """

    @app.middleware("http")
    async def _readonly(request: Request, call_next):
        if demo_readonly() and request.method in _MUTATING_METHODS:
            if _under(request.url.path, _READONLY_PROTECTED_PREFIXES):
                return JSONResponse(
                    {"detail": "演示站为只读模式，已禁用该操作"},
                    status_code=status.HTTP_403_FORBIDDEN,
                )
        return await call_next(request)


def install_auth_guard(app) -> None:
    """注册全局 HTTP middleware（仅 `auth_enabled()` 生效）：

    - 管理后台前缀（`_ADMIN_PREFIXES`）：非管理员 → 401。
    - 其余 `/api/*`（chat / meta 等）：既非管理员、又无有效分享 → 401。
    - 豁免：登录入口、健康检查、启动上下文。
    """

    @app.middleware("http")
    async def _guard(request: Request, call_next):
        if not auth_enabled():
            return await call_next(request)
        # CORS preflight 必须放行（guard 在 CORSMiddleware 内层）。
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if not path.startswith("/api/") or path in _EXEMPT_EXACT:
            return await call_next(request)
        if _under(path, _ADMIN_PREFIXES):
            if not is_admin(request):
                return JSONResponse(
                    {"detail": "需要管理员令牌"},
                    status_code=status.HTTP_401_UNAUTHORIZED,
                )
        elif not (is_admin(request) or current_share(request) is not None):
            return JSONResponse(
                {"detail": "需要分享链接才能访问"},
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        return await call_next(request)


# ============================================================
# 身份读取（纯读，不抛）
# ============================================================


def _session(request: Request) -> dict | None:
    """安全拿 session；SessionMiddleware 未挂载（纯单测）时返 None。"""
    try:
        return request.session
    except (AssertionError, AttributeError):
        return None


def is_admin(request: Request) -> bool:
    s = _session(request)
    return bool(s and s.get("admin") is True)


def current_share(request: Request) -> Share | None:
    """从 `X-Weflow-Share` 头解析当前分享（per-tab token）；无头/失效返 None。

    每条分享独立：身份只在请求头里、不进 cookie，故同浏览器多标签页互不影响，
    也不会与管理员 cookie 相互覆盖。
    """
    token = request.headers.get(SHARE_HEADER)
    if not token:
        return None
    return auth_store.peek_share(token)


# ============================================================
# 管理员身份写入（cookie）
# ============================================================


def admin_login_session(request: Request) -> None:
    request.session["admin"] = True


def admin_logout_session(request: Request) -> None:
    request.session.pop("admin", None)
    request.session.pop("persona", None)


def admin_selected_persona(request: Request) -> str | None:
    """管理员在 session 里选中的 persona（多 persona 切换）；未选过返 None。

    与 `session["admin"]` 同机制（签名 cookie，跨标签页共享）。合法性（persona
    是否仍存在于 yaml）由调用方 `_resolve_persona` 校验，这里只做纯读。
    """
    s = _session(request)
    if not s:
        return None
    val = s.get("persona")
    return val if isinstance(val, str) and val else None


def set_admin_persona(request: Request, persona_id: str) -> None:
    """把管理员选中的 persona 写进 session。调用方须先校验 persona 合法且就绪。"""
    request.session["persona"] = persona_id
