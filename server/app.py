"""FastAPI · 把 analyzer/agent.py 的事件流暴露给 Web 前端。

端点：
- POST /api/chat                       { messages, self? } → text/event-stream (SSE)
- GET  /api/meta                       → { has_l5, persona_id, display_name, members, viewpoints, ... }
- GET  /api/personas                   → { personas: [{id, display_name}], current }（管理员多 persona 切换）
- POST /api/persona                    { id } → 管理员切换正在查看的 persona（写 session）
- GET  /api/healthz                    → { ok }
- POST /api/admin/login                { k } → 写管理员 session
- POST /api/admin/logout               → 清管理员 session
- POST /api/share/open                 { s } → 校验分享 token 并返上下文（不写 cookie）
- GET  /api/share/current              → 当前分享上下文（按 X-Weflow-Share 头）| null
- GET  /api/me                         → 启动上下文 { auth_enabled, is_admin, share }

分享身份不进 cookie：前端把 token 存 per-tab sessionStorage，每请求用
`X-Weflow-Share` 头携带，故每条分享/每个标签页彼此独立、互不覆盖。

`self` ∈ {"p1","p2","objective"}，缺省 "objective"；有分享时 clamp 到白名单。

所有数据按 persona 路由：
- `_resolve_persona(request)` 有分享 → 跟随 `share.persona_id`
- 无分享 / `WEFLOW_AUTH_ENABLED=0` → 回退 `config/personas.yaml:default`
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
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
    suggest_followups,
    suggest_openers,
)
from analyzer.config import settings
from analyzer.members import load_members
from analyzer.paths import (
    default_persona,
    hidden_personas,
    l5_path,
    load_personas,
    members_path,
    reply_enabled_sessions,
)
from analyzer.storage import health_check

from . import admin as admin_module
from . import admin_personas as admin_personas_module
from . import admin_shares as admin_shares_module
from . import auth as auth_module
from . import chat_history as chat_history_module
from . import reply_history as reply_history_module
from . import reply_suggest as reply_suggest_module
from . import scheduler as scheduler_module

app = FastAPI(title="deepseek-memoir API", version=settings.version)

# 复用 uvicorn 的 logger，启动日志与 "Application startup complete." 同款 INFO:/WARNING: 前缀
_log = logging.getLogger("uvicorn")

# P3-1：cookie 鉴权要求 `allow_credentials=True`，与 `allow_origins=["*"]` 互斥。
# 用正则放行本机 dev 场景（localhost / 127.0.0.1 / 内网 IP），
# 生产单域名部署（P3-3）走同源，不会跨 CORS 这条路。
# 额外 origins 可通过 env `WEFLOW_CORS_ORIGINS=https://a.com,https://b.com` 加白。
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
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
# 只读守卫（WEFLOW_DEMO_READONLY）：与 auth 正交，纯 method+path 判断、不读 session，
# 装在最内层即可。公开演示站用它禁掉管理/流水线写操作。
auth_module.install_readonly_guard(app)
auth_module.install_auth_guard(app)
auth_module.install_session_middleware(app)

app.include_router(admin_module.router)
app.include_router(admin_personas_module.router)
app.include_router(admin_shares_module.router)


@app.on_event("startup")
def _bridge_weflow_logging() -> None:
    """把 analyzer/scripts 的 `weflow.*` logger 桥接到 uvicorn 的 handler。

    离线跑 pipeline 时由各入口 `setup_logging()` 自建 handler；server 场景进程由
    uvicorn 起，若不桥接则 `weflow.*` 日志（如定时同步里的 merge/L1/L5 进度）会因
    无 handler 而丢失。这里复用 uvicorn 已装好的 handler，`INFO:` 前缀与 `[sched]`
    视觉一致，且不重复输出。
    """
    from analyzer.logging_setup import setup_logging

    setup_logging(use_uvicorn_handler=True)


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


@app.on_event("startup")
async def _start_scheduler() -> None:
    """按 WEFLOW_SYNC_INTERVAL_MINUTES 起定时增量蒸馏后台任务（未开启则空转）。"""
    scheduler_module.start_scheduler()


@app.on_event("shutdown")
async def _stop_scheduler() -> None:
    """容器停止时取消定时任务，避免刷报错栈。"""
    scheduler_module.stop_scheduler()


# ============================================================
# 单点 persona 解析
# ============================================================


# 仅占位符（如 .env.example 的 sk-xxxxxxxx）视为未配置
_PLACEHOLDER_KEY_RE = re.compile(r"^sk-x+$", re.IGNORECASE)


def _llm_key_status() -> tuple[bool, str]:
    """返回 (是否已配置 chat 所需的 LLM key, 对应 env 变量名)。

    chat 走 `MODEL_PRO`（如 deepseek/deepseek-v4-pro），provider 前缀决定
    LiteLLM 自动读取的 env（DEEPSEEK_API_KEY 等）。只判断"是否填了非占位值"，
    不验证真实有效（验证需真实 API 调用）。
    """
    from analyzer.client import MODEL_PRO

    provider = MODEL_PRO.split("/")[0] if "/" in MODEL_PRO else "deepseek"
    env_name = f"{provider.upper()}_API_KEY"
    val = (os.environ.get(env_name) or "").strip()
    configured = bool(val) and not _PLACEHOLDER_KEY_RE.match(val)
    return configured, env_name


def _resolve_persona(request: Request) -> str:
    """三级优先级解析当前 persona：

    1. 有分享视图 → 跟随 `share.persona_id`（分享锁死，最高优先级；不受 hidden 影响）。
    2. 管理员且 `session["persona"]` 合法且可见 → 跟随该选择（多 persona 切换）。
    3. 其余 → 退回 `config/personas.yaml:default`；default 若被隐藏则落到第一个
       可见且就绪的 persona；一个都没有时返回空串 `""`（无可见档案的空状态）。

    容错：session 里的 persona 若已从 yaml 删除或被隐藏，静默忽略并回退，不报错，
    使 `WEFLOW_AUTH_ENABLED=0` 向后兼容场景下零改动。
    """
    share = auth_module.current_share(request)
    if share is not None:
        return share.persona_id
    hidden = hidden_personas()
    personas = load_personas()
    if auth_module.is_admin(request):
        sel = auth_module.admin_selected_persona(request)
        if sel and sel in personas and sel not in hidden:
            return sel
    d = default_persona()
    if d in personas and d not in hidden:
        return d
    # default 被隐藏 / 已删除 → 落到第一个可见且就绪的 persona；一个都没有则空哨兵
    ready = _ready_personas()
    return ready[0]["id"] if ready else ""


def _owner_key(request: Request) -> str:
    """顾问会话历史的权限隔离键：分享 → "share:<id>"，其余（管理员/关 auth 的本地）→ "admin"。

    与 `_resolve_persona` 正交：persona 决定读哪份档案，owner_key 决定这些会话归谁。
    分享按 share.id 稳定隔离，host 的策略对话不外泄给 party/viewer。
    """
    share = auth_module.current_share(request)
    if share is not None:
        return f"share:{share.id}"
    return "admin"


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
    thread_id: int | None = Field(
        default=None,
        description="持久化会话 id；缺省时服务端懒创建并回发 thread_created 事件。",
    )


class AdminLoginRequest(BaseModel):
    """`POST /api/admin/login` 入参。"""

    k: str = Field(..., min_length=8, max_length=200, description="管理员令牌明文")


class ShareOpenRequest(BaseModel):
    """`POST /api/share/open` 入参。"""

    s: str = Field(..., min_length=8, max_length=200, description="分享凭证明文")


class PersonaSelectRequest(BaseModel):
    """`POST /api/persona` 入参：管理员切换正在查看的 persona。"""

    id: str = Field(..., min_length=1, max_length=200, description="目标 persona id")


class RouteSelectRequest(BaseModel):
    """`POST /api/reply-suggest/route` 入参；route 为空 → checkout 回 main 分支（不删分支）。"""

    talker: str = Field(..., min_length=1, max_length=200)
    route: dict | None = Field(default=None)


class GoalSetRequest(BaseModel):
    """`POST /api/reply-suggest/goal` 入参；goal 为空串 → 清除该会话的长期目标。"""

    talker: str = Field(..., min_length=1, max_length=200)
    goal: str = Field(default="", max_length=500)


class CopyReportRequest(BaseModel):
    """`POST /api/reply-suggest/copy` 入参：上报某轮复制了第几条候选（历史高亮用）。"""

    talker: str = Field(..., min_length=1, max_length=200)
    history_id: int = Field(..., ge=1)
    item: int = Field(..., ge=0)


class ThreadCreateRequest(BaseModel):
    """`POST /api/chat/threads` 入参：建一条空的顾问会话。"""

    viewpoint: Literal["p1", "p2", "objective"] = Field(default=DEFAULT_VIEWPOINT)
    title: str = Field(default="", max_length=200)


class ThreadRenameRequest(BaseModel):
    """`PATCH /api/chat/threads/{id}` 入参：重命名顾问会话。"""

    title: str = Field(..., min_length=1, max_length=200)


# ============================================================
# Routes
# ============================================================


@app.get("/api/healthz")
def healthz() -> dict:
    return {"ok": True}


# ============================================================
# 管理员体系（cookie key: admin）
# ============================================================


@app.post("/api/admin/login")
def admin_login(req: AdminLoginRequest, request: Request) -> dict:
    """用 `?k=<token>` 管理员令牌登录；成功写 admin session（不动 share）。"""
    if not auth_store.verify_admin_token(req.k):
        raise HTTPException(status_code=401, detail="无效或已吊销的管理员令牌")
    auth_module.admin_login_session(request)
    return {"ok": True, "is_admin": True}


@app.post("/api/admin/logout")
def admin_logout(request: Request) -> dict:
    auth_module.admin_logout_session(request)
    return {"ok": True}


# ============================================================
# 分享体系（per-tab token via X-Weflow-Share 头，不进 cookie）
# ============================================================


def _share_ctx(share: auth_store.Share) -> dict:
    display_name = load_personas().get(share.persona_id, {}).get("display_name", share.persona_id)
    return {
        "id": share.id,
        "persona_id": share.persona_id,
        "display_name": display_name,
        "allowed_viewpoints": share.allowed_viewpoints,
    }


@app.post("/api/share/open")
def share_open(req: ShareOpenRequest) -> dict:
    """校验 `?s=<token>` 分享凭证并返上下文（更新 last_used_at）。

    分享身份不写 cookie——前端把该 token 存进 per-tab sessionStorage，后续请求
    用 `X-Weflow-Share` 头携带。每条分享/每个标签页互相独立，互不覆盖。
    """
    share = auth_store.verify_share(req.s)
    if share is None:
        raise HTTPException(status_code=401, detail="无效或已吊销的分享链接")
    return _share_ctx(share)


@app.get("/api/share/current")
def share_current(request: Request) -> dict:
    """按当前请求头里的分享 token 返上下文（前端校验 token 是否仍有效用）。"""
    share = auth_module.current_share(request)
    return {"share": _share_ctx(share) if share is not None else None}


@app.get("/api/me")
def me(request: Request) -> dict:
    """前端启动上下文：鉴权开关 + 是否管理员 + 当前分享（按请求头解析）。

    永远 200（不抛 401），让前端据此决定渲染 Welcome / 管理台 / 对话。
    """
    share = auth_module.current_share(request)
    return {
        "auth_enabled": auth_module.auth_enabled(),
        "is_admin": auth_module.is_admin(request),
        "share": _share_ctx(share) if share is not None else None,
    }


@app.get("/api/meta")
def meta(request: Request) -> dict:
    persona = _resolve_persona(request)
    personas = load_personas()
    # 空哨兵（无可见档案）→ 中性占位，避免 header 空白
    display_name = (
        personas.get(persona, {}).get("display_name", persona) if persona else "（暂无档案）"
    )

    members_block: dict | None = None
    mp = members_path(persona)
    if mp.exists():
        try:
            p1, p2 = load_members(persona)
            members_block = {"p1": asdict(p1), "p2": asdict(p2)}
        except Exception:
            members_block = None

    # 有分享时把可选视角 clamp 到白名单（空=全部）；管理员/匿名走全部
    share = auth_module.current_share(request)
    allowed = list(VIEWPOINTS)
    if share is not None and share.allowed_viewpoints:
        allowed = [v for v in VIEWPOINTS if v in share.allowed_viewpoints]
    default_vp = DEFAULT_VIEWPOINT if DEFAULT_VIEWPOINT in allowed else allowed[0]

    l5p = l5_path(persona)
    key_configured, key_env = _llm_key_status()
    return {
        "version": settings.version,
        "persona_id": persona,
        "display_name": display_name,
        "has_l5": l5p.exists(),
        "l5_mtime": l5p.stat().st_mtime if l5p.exists() else None,
        "members": members_block,
        "viewpoints": allowed,
        "default_viewpoint": default_vp,
        "llm_key_configured": key_configured,
        "llm_key_env": key_env,
    }


def _ready_personas() -> list[dict]:
    """列已就绪（有 L5 档案）的 persona，按 id 排序。"""
    out: list[dict] = []
    hidden = hidden_personas()
    for pid, cfg in sorted(load_personas().items()):
        if pid in hidden:
            continue
        if l5_path(pid).exists():
            out.append({"id": pid, "display_name": str((cfg or {}).get("display_name") or pid)})
    return out


@app.get("/api/personas")
def personas_list(request: Request) -> dict:
    """顾问页 persona 切换器数据源。

    - 管理员：返回全部**已就绪** persona 列表 + 当前选中 `current`。
    - 非管理员（分享 / 匿名）：只返回 `current`（前端据此不渲染下拉），不外泄档案清单。
    """
    current = _resolve_persona(request)
    if not auth_module.is_admin(request):
        return {"personas": [], "current": current}
    return {"personas": _ready_personas(), "current": current}


@app.post("/api/persona")
def persona_select(req: PersonaSelectRequest, request: Request) -> dict:
    """管理员切换正在查看的 persona，写入 session（跨标签页共享）。

    仅管理员可调（非管理员 403）；目标必须是已就绪 persona（否则 400）。
    分享访客即便绕过前端调用，`_resolve_persona` 也永远优先走 share 分支，改不动自己看的档案。
    """
    if not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="仅管理员可切换 persona")
    ready = {p["id"] for p in _ready_personas()}
    if req.id not in ready:
        raise HTTPException(status_code=400, detail=f"未知或未就绪的 persona {req.id!r}")
    auth_module.set_admin_persona(request, req.id)
    return {"ok": True, "persona_id": req.id}


@app.get("/api/openers")
def openers(
    request: Request,
    self_id: str = Query(default=DEFAULT_VIEWPOINT, alias="self"),
) -> dict:
    """首屏开场问题：基于当前 persona 的 L5 + 视角动态生成（fast 档，结果走磁盘缓存）。

    受 `WEFLOW_FOLLOWUPS` 开关控制；关闭 / 无 L5 / 生成失败时返回空列表，
    前端据此回退到静态 PROBES。视角按分享白名单 clamp，与 /api/chat 一致。
    """
    persona = _resolve_persona(request)
    if not settings.followups:
        return {"items": []}

    vp = self_id if self_id in VIEWPOINTS else DEFAULT_VIEWPOINT
    share = auth_module.current_share(request)
    if share is not None and share.allowed_viewpoints and vp not in share.allowed_viewpoints:
        vp = next(v for v in VIEWPOINTS if v in share.allowed_viewpoints)

    return {"items": suggest_openers(persona=persona, self_id=vp)}


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    """SSE 流：每个事件以 `data: <json>\\n\\n` 推送。

    服务端始终用最新的 L5 构造 system message，
    前端只需传 user / assistant / tool 历史；视角由请求体 `self` 决定。
    persona 由 server 端 `_resolve_persona` 单点解析，前端不参与。

    分享视图：`self` 被 clamp 到 share.allowed_viewpoints（空=全部）；
    越界请求落到白名单首个视角（防止访客绕过前端选了未授权视角）。
    """
    persona = _resolve_persona(request)

    self_id = req.self_id
    share = auth_module.current_share(request)
    if share is not None and share.allowed_viewpoints and self_id not in share.allowed_viewpoints:
        self_id = next(v for v in VIEWPOINTS if v in share.allowed_viewpoints)

    try:
        system_prompt = build_system_prompt(self_id, persona=persona)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e))

    incoming = [m for m in req.messages if m.get("role") != "system"]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        *incoming,
    ]

    # 持久化：owner_key 决定会话归谁；无 thread_id 则懒创建一条并回发 thread_created。
    owner_key = _owner_key(request)
    thread_id = req.thread_id
    created_ev: dict[str, Any] | None = None
    if thread_id is None:
        title = chat_history_module.title_from_messages(incoming)
        new_id = chat_history_module.create_thread(
            persona, owner_key, viewpoint=self_id, title=title
        )
        if new_id is not None:
            thread_id = new_id
            created_ev = {
                "type": "thread_created",
                "id": new_id,
                "title": title,
                "viewpoint": self_id,
            }

    def event_gen():
        last_type: str | None = None
        # 先把懒创建的会话 id 告知前端，供后续轮回填 thread_id。
        if created_ev is not None:
            yield {"data": json.dumps(created_ev, ensure_ascii=False)}
        try:
            for ev in stream_chat(messages, persona=persona):
                last_type = ev.get("type")
                yield {"data": json.dumps(ev, ensure_ascii=False)}
            # 仅在正常结束（done）且开关开启时补发追问建议；error / 超限不发。
            # stream_chat 原地 mutate messages，此处已含完整答案。
            if settings.followups and last_type == "done":
                items = suggest_followups(messages, persona=persona, self_id=self_id)
                if items:
                    yield {
                        "data": json.dumps(
                            {"type": "suggestions", "items": items}, ensure_ascii=False
                        )
                    }
        except Exception as e:
            yield {
                "data": json.dumps({"type": "error", "message": f"server: {e}"}, ensure_ascii=False)
            }
        finally:
            # best-effort 整段覆写（含本轮新生成的 assistant/tool 消息）；剥掉 system。
            if thread_id is not None:
                persisted = [m for m in messages if m.get("role") != "system"]
                chat_history_module.overwrite_messages(persona, owner_key, thread_id, persisted)

    return EventSourceResponse(event_gen(), media_type="text/event-stream")


# ============================================================
# 顾问多会话历史（owner_key: admin / share:<id>）
# ============================================================


@app.get("/api/chat/threads")
def chat_threads_list(
    request: Request,
    before: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    """列当前 owner 的顾问会话（新→旧分页，不带 messages）。"""
    persona = _resolve_persona(request)
    return chat_history_module.list_threads(
        persona, _owner_key(request), before=before, limit=limit
    )


@app.post("/api/chat/threads")
def chat_threads_create(req: ThreadCreateRequest, request: Request) -> dict:
    """建一条空会话，返回 {id}。视角越界时 clamp 到分享白名单。"""
    persona = _resolve_persona(request)
    vp = req.viewpoint
    share = auth_module.current_share(request)
    if share is not None and share.allowed_viewpoints and vp not in share.allowed_viewpoints:
        vp = next(v for v in VIEWPOINTS if v in share.allowed_viewpoints)
    tid = chat_history_module.create_thread(
        persona, _owner_key(request), viewpoint=vp, title=req.title
    )
    if tid is None:
        raise HTTPException(status_code=500, detail="创建会话失败")
    return {"id": tid, "viewpoint": vp, "title": req.title}


@app.get("/api/chat/threads/{thread_id}")
def chat_threads_get(thread_id: int, request: Request) -> dict:
    """取单会话（含 messages），owner 不匹配 / 不存在 → 404。"""
    persona = _resolve_persona(request)
    thread = chat_history_module.get_thread(persona, _owner_key(request), thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return thread


@app.patch("/api/chat/threads/{thread_id}")
def chat_threads_rename(thread_id: int, req: ThreadRenameRequest, request: Request) -> dict:
    """重命名会话。"""
    persona = _resolve_persona(request)
    ok = chat_history_module.rename_thread(persona, _owner_key(request), thread_id, req.title)
    if not ok:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@app.delete("/api/chat/threads/{thread_id}")
def chat_threads_delete(thread_id: int, request: Request) -> dict:
    """删除会话。"""
    persona = _resolve_persona(request)
    ok = chat_history_module.delete_thread(persona, _owner_key(request), thread_id)
    if not ok:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@app.get("/api/reply-suggest/stream")
def reply_suggest_stream(
    request: Request,
    depth: str | None = Query(default=None),
    hours: float | None = Query(default=None),
    n: int | None = Query(default=None),
):
    """回复助手 SSE（多会话）：一条连接订阅 WeFlow 全局流，按 sessionId 多路复用，
    覆盖所有在 personas.yaml 配了 weflow_talker 的 persona。仅部署者本人可用。
    """
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    sessions = reply_enabled_sessions()
    resolved_depth = reply_suggest_module.resolve_depth(depth)
    resolved_n = reply_suggest_module.resolve_max_items(n)

    def event_gen():
        if not settings.reply_suggest:
            yield {
                "data": json.dumps(
                    {"type": "error", "message": "回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）"},
                    ensure_ascii=False,
                )
            }
            return
        if not settings.weflow_api_token or not sessions:
            yield {
                "data": json.dumps(
                    {
                        "type": "error",
                        "message": "需配置 WEFLOW_API_TOKEN 且至少一个 persona 设置 weflow_talker",
                    },
                    ensure_ascii=False,
                )
            }
            return
        try:
            for ev in reply_suggest_module.stream_reply_suggestions(
                sessions, depth=resolved_depth, window_hours=hours, max_items=resolved_n
            ):
                yield {"data": json.dumps(ev, ensure_ascii=False)}
        except Exception as e:
            yield {
                "data": json.dumps({"type": "error", "message": f"server: {e}"}, ensure_ascii=False)
            }

    return EventSourceResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/reply-suggest/opener")
def reply_suggest_opener(
    request: Request,
    talker: str = Query(...),
    n: int | None = Query(default=None),
    prior_thread: str = Query(default=""),
):
    """主动发起：对方没新消息时，按会话 talker 一次性生成可发送的开场/接续候选。仅部署者本人可用。

    prior_thread 由前端回传当前会话的「军师主线」，让话头在其基础上增量修正。
    """
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == talker), None)
    if persona is None or not settings.weflow_api_token:
        raise HTTPException(status_code=400, detail="未知 talker 或未配置 WEFLOW_API_TOKEN")
    resolved_n = reply_suggest_module.resolve_max_items(n)
    head, _seq, branches, goal = reply_suggest_module.load_session(
        persona, talker, reply_suggest_module.resolve_window_hours(None)
    )
    active = branches.get(head) or branches["main"]
    directive = reply_suggest_module.compose_directive(goal, active if head != "main" else None)

    def event_gen():
        try:
            for ev in reply_suggest_module.stream_opener_events(
                persona,
                talker,
                max_items=resolved_n,
                prior_thread=prior_thread,
                route_directive=directive,
            ):
                yield {"data": json.dumps(ev, ensure_ascii=False)}
        except Exception as e:
            yield {
                "data": json.dumps({"type": "error", "message": f"server: {e}"}, ensure_ascii=False)
            }

    return EventSourceResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/reply-suggest/history")
def reply_suggest_history(
    request: Request,
    talker: str = Query(...),
    before: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    """分页拉某会话的历史时间线（旧→新 + next_cursor）。仅部署者本人可用。"""
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == talker), None)
    if persona is None:
        raise HTTPException(status_code=400, detail="未知 talker")
    return reply_history_module.query(persona, talker, before=before, limit=limit)


@app.post("/api/reply-suggest/copy")
def reply_suggest_copy(req: CopyReportRequest, request: Request) -> dict:
    """上报某轮复制了第几条候选（历史高亮用）。仅部署者本人可用。"""
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == req.talker), None)
    if persona is None:
        raise HTTPException(status_code=400, detail="未知 talker")
    reply_history_module.mark_copied(persona, history_id=req.history_id, item_index=req.item)
    return {"ok": True}


@app.get("/api/reply-suggest/analyze")
def reply_suggest_analyze(
    request: Request,
    talker: str = Query(...),
    n: int | None = Query(default=None),
):
    """全场景深度分析：按会话 talker 一次性产出判读 + 2~3 条可选聊天路线。仅部署者本人可用。"""
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == talker), None)
    if persona is None or not settings.weflow_api_token:
        raise HTTPException(status_code=400, detail="未知 talker 或未配置 WEFLOW_API_TOKEN")
    max_routes = max(1, min(int(n), 5)) if n else 3
    _h, _s, _b, goal = reply_suggest_module.load_session(
        persona, talker, reply_suggest_module.resolve_window_hours(None)
    )

    def event_gen():
        try:
            for ev in reply_suggest_module.stream_analysis_events(
                persona,
                talker,
                max_routes=max_routes,
                goal=goal,
            ):
                yield {"data": json.dumps(ev, ensure_ascii=False)}
        except Exception as e:
            yield {
                "data": json.dumps({"type": "error", "message": f"server: {e}"}, ensure_ascii=False)
            }

    return EventSourceResponse(event_gen(), media_type="text/event-stream")


@app.post("/api/reply-suggest/route")
def reply_suggest_route(req: RouteSelectRequest, request: Request) -> dict:
    """checkout / 新建某会话的战略分支（影响后续候选与军师主线）。仅部署者本人可用。"""
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == req.talker), None)
    if persona is None:
        raise HTTPException(status_code=400, detail="未知 talker")
    hours = reply_suggest_module.resolve_window_hours(None)
    head = reply_suggest_module.select_branch(persona, req.talker, req.route, window_hours=hours)
    return {"talker": req.talker, "active": req.route is not None, "head": head}


@app.post("/api/reply-suggest/goal")
def reply_suggest_goal(req: GoalSetRequest, request: Request) -> dict:
    """设置 / 清除（空串）某会话的长期目标（北极星，影响深度分析与后续候选）。仅部署者本人可用。"""
    if auth_module.auth_enabled() and not auth_module.is_admin(request):
        raise HTTPException(status_code=403, detail="回复助手仅部署者本人可用")
    if not settings.reply_suggest:
        raise HTTPException(status_code=403, detail="回复助手已关闭（WEFLOW_REPLY_SUGGEST=0）")
    persona = next((p for p, t, _d in reply_enabled_sessions() if t == req.talker), None)
    if persona is None:
        raise HTTPException(status_code=400, detail="未知 talker")
    hours = reply_suggest_module.resolve_window_hours(None)
    goal = reply_suggest_module.set_goal(persona, req.talker, req.goal, window_hours=hours)
    return {"talker": req.talker, "goal": goal}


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
