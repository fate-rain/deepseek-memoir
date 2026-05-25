"""FastAPI · 把 analyzer/agent.py 的事件流暴露给 Web 前端。

端点：
- POST /api/chat                       { messages, self? } → text/event-stream (SSE)
- GET  /api/meta                       → { has_l5, l5_mtime, persona_id, display_name, members, viewpoints, default_viewpoint }
- GET  /api/healthz                    → { ok }
- POST /api/login                      { k } → 写 cookie + 返身份（P3-1）
- GET  /api/me                         → 当前身份；未登录且 auth_enabled() 时 401
- POST /api/logout                     → 清 cookie

`self` ∈ {"p1","p2","objective"}，缺省 "objective"。

P1-5 后所有数据按 persona 路由：
- `_resolve_persona(request)` 优先用 cookie 里的 `user.persona_id`
- cookie 缺失或 `WEFLOW_AUTH_ENABLED=0` 时回退到 `config/personas.yaml:default`
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sse_starlette.sse import EventSourceResponse

from analyzer import auth_store
from analyzer.agent import (
    DEFAULT_VIEWPOINT,
    VIEWPOINTS,
    build_system_prompt,
    stream_chat,
)
from analyzer.auth_store import User
from analyzer.members import load_members
from analyzer.paths import default_persona, l5_path, load_personas, members_path
from analyzer.storage import health_check

from . import admin as admin_module
from . import admin_users as admin_users_module
from . import auth as auth_module

app = FastAPI(title="deepseek-memoir API", version="0.3.0")

# 复用 uvicorn 的 logger，启动日志与 "Application startup complete." 同款 INFO:/WARNING: 前缀
_log = logging.getLogger("uvicorn")

# P3-1：cookie 鉴权要求 `allow_credentials=True`，与 `allow_origins=["*"]` 互斥。
# 用正则放行本机 dev 场景（localhost / 127.0.0.1 / 内网 IP），
# 生产单域名部署（P3-3）走同源，不会跨 CORS 这条路。
# 额外 origins 可通过 env `WEFLOW_CORS_ORIGINS=https://a.com,https://b.com` 加白。
_extra_origins = [
    o.strip() for o in os.environ.get("WEFLOW_CORS_ORIGINS", "").split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_extra_origins,
    allow_origin_regex=(
        r"^http://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|"
        r"192\.168\.\d+\.\d+|100\.\d+\.\d+\.\d+|198\.18\.\d+\.\d+)"
        r"(:\d+)?$"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# P3-1：挂 starlette SessionMiddleware（签名 cookie，仅存 user_id），
# 并装一个全局 401 守卫；二者都受 WEFLOW_AUTH_ENABLED 控制（默认关，向后兼容）。
#
# 注意安装顺序：starlette 中间件栈是「后 add 的在外层」，请求方向为外层→内层。
# guard 内部要读 request.session，必须让 SessionMiddleware 先跑（更外层），
# 因此 guard 先 install（内层）、session 后 install（外层）。
auth_module.install_auth_guard(app)
auth_module.install_session_middleware(app)

app.include_router(admin_module.router)
app.include_router(admin_users_module.router)


@app.on_event("startup")
def _run_health_check() -> None:
    """启动自检产物健康度（遍历所有 persona），发现问题打印 warning（不阻断启动）。"""
    warnings = health_check()
    if warnings:
        _log.warning("存储健康度自检发现 %d 个问题：", len(warnings))
        for w in warnings:
            _log.warning("  %s", w)
    else:
        _log.info("存储健康度自检通过")


# ============================================================
# 单点 persona 解析
# ============================================================


def _resolve_persona(request: Request) -> str:
    """P3-1 后：先看 cookie 里的登录用户 → 用 `user.persona_id`；
    无 cookie / 未登录 → 退回 `config/personas.yaml:default`。

    cookie 缺失时不报错而是 fallback，使得 `WEFLOW_AUTH_ENABLED=0`
    向后兼容场景下整套业务端点零改动。
    """
    user = auth_module.get_current_user(request)
    if user is not None:
        return user.persona_id
    return default_persona()


# ============================================================
# Models
# ============================================================


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    messages: list[dict[str, Any]] = Field(
        ...,
        description="只包含 user 与历史 assistant/tool 消息。系统消息由服务端从最新 L5 构造。",
    )
    self_id: Literal["p1", "p2", "objective"] = Field(
        default=DEFAULT_VIEWPOINT,
        alias="self",
        description="对话视角：p1 / p2 / objective（默认）。",
    )


class LoginRequest(BaseModel):
    """`POST /api/login` 入参。"""

    k: str = Field(..., min_length=8, max_length=200, description="链接 token 明文")


# ============================================================
# Routes
# ============================================================


@app.get("/api/healthz")
def healthz() -> dict:
    return {"ok": True}


# ============================================================
# P3-1：链接 token 认证
# ============================================================


@app.post("/api/login")
def login(req: LoginRequest, request: Request) -> dict:
    """用分享链接里的 `?k=<token>` 明文登录。

    成功 → 写 session cookie + 返身份；失败 → 401（不暴露具体原因）。
    """
    user = auth_store.verify_token(req.k)
    if user is None:
        raise HTTPException(status_code=401, detail="无效或已吊销的链接")
    auth_module.login_session(request, user)
    return auth_module.user_payload(user)


@app.get("/api/me")
def me(request: Request, user: User | None = Depends(auth_module.require_login)) -> dict:
    """返当前身份（用于前端启动时探测登录态）。

    `auth_enabled()` 关闭时 `user` 可能为 None，此时返"匿名"占位
    （persona 走 default），让旧前端零改动继续工作。
    """
    enabled = auth_module.auth_enabled()
    if user is not None:
        return {**auth_module.user_payload(user), "auth_enabled": enabled, "anonymous": False}
    return {
        "user_id": None,
        "display_name": "匿名",
        "role": None,
        "member_id": None,
        "persona_id": default_persona(),
        "auth_enabled": enabled,
        "anonymous": True,
    }


@app.post("/api/logout")
def logout(request: Request) -> dict:
    auth_module.logout_session(request)
    return {"ok": True}


@app.get("/api/meta")
def meta(request: Request) -> dict:
    persona = _resolve_persona(request)
    personas = load_personas()
    display_name = personas.get(persona, {}).get("display_name", persona)

    members_block: dict | None = None
    mp = members_path(persona)
    if mp.exists():
        try:
            p1, p2 = load_members(persona)
            members_block = {"p1": asdict(p1), "p2": asdict(p2)}
        except Exception:
            members_block = None

    l5p = l5_path(persona)
    return {
        "persona_id": persona,
        "display_name": display_name,
        "has_l5": l5p.exists(),
        "l5_mtime": l5p.stat().st_mtime if l5p.exists() else None,
        "members": members_block,
        "viewpoints": list(VIEWPOINTS),
        "default_viewpoint": DEFAULT_VIEWPOINT,
    }


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """SSE 流：每个事件以 `data: <json>\\n\\n` 推送。

    服务端始终用最新的 L5 构造 system message，
    前端只需传 user / assistant / tool 历史；视角由请求体 `self` 决定。
    persona 由 server 端 `_resolve_persona` 单点解析，前端不参与。

    P3-1：viewer 角色不允许选 p1/p2 视角，服务端无条件改写为 objective
    （对应 ROADMAP 验收"viewer 即使带 self=p1 入参也走 objective"）。
    """
    persona = _resolve_persona(request)

    self_id = req.self_id
    user = auth_module.get_current_user(request)
    if user is not None and user.role == "viewer" and self_id != "objective":
        self_id = "objective"

    try:
        system_prompt = build_system_prompt(self_id, persona=persona)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e))

    incoming = [m for m in req.messages if m.get("role") != "system"]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        *incoming,
    ]

    def event_gen():
        try:
            for ev in stream_chat(messages, persona=persona):
                yield {"data": json.dumps(ev, ensure_ascii=False)}
        except Exception as e:
            yield {
                "data": json.dumps({"type": "error", "message": f"server: {e}"}, ensure_ascii=False)
            }

    return EventSourceResponse(event_gen(), media_type="text/event-stream")


# ============================================================
# 一体化生产部署：挂 web/dist 静态文件 + SPA fallback（O3-1）
# ============================================================
#
# 必须在所有 /api/* 路由注册后挂载，否则 catch-all 会 shadow 掉 API。
# 开发模式下 web/dist 可能不存在（直接 `npm run dev`），此时 catch-all 返回 503
# 提示构建命令，避免无意义 404。

_WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


def _web_dist_exists() -> bool:
    return (_WEB_DIST / "index.html").is_file()


if _web_dist_exists():
    # /assets/* 直接走 StaticFiles，命中 vite 产物 hash 文件
    app.mount(
        "/assets",
        StaticFiles(directory=str(_WEB_DIST / "assets")),
        name="assets",
    )
    _log.info("已挂载前端静态资源: %s", _WEB_DIST)


@app.get("/{full_path:path}", include_in_schema=False, response_model=None)
def _spa_fallback(full_path: str) -> FileResponse | PlainTextResponse:
    """SPA fallback：所有非 /api、非 /assets 的 GET 都返回 index.html。

    React Router 的客户端路由（/admin / /chat 等）刷新时仍能渲染。
    web/dist 不存在时返回 503 + 构建提示，避免开发场景下空 404。
    """
    if full_path.startswith("api/") or full_path == "api":
        # 不太可能命中（API 路由会先匹配），兜底 404
        raise HTTPException(status_code=404, detail="Not Found")
    if not _web_dist_exists():
        return PlainTextResponse(
            "web/dist 不存在。开发模式请用 `cd web && npm run dev`；"
            "一体化模式请先 `bash scripts/build_web.sh` 构建前端。",
            status_code=503,
        )
    # 任意路径都回 index.html，由前端路由处理
    return FileResponse(_WEB_DIST / "index.html")


# ============================================================
# 开发期：直接 `python -m server.app`（不走 server/run.py 的 env 化入口）
# ============================================================

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server.app:app",
        host="0.0.0.0",
        port=8787,
        reload=False,
    )
