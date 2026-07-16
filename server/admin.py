"""本地管理后台后端：收口运维 / 数据 / 评估。

挂载点（include_router 后）：
- POST   /api/pipeline/runs               触发一次 pipeline run（同 persona 串行）
                                          mode=rerun（默认，重跑现有 full）/ mode=sync（先拉 WeFlow 增量再蒸馏）
- GET    /api/pipeline/runs               历史运行列表
- GET    /api/pipeline/runs/{id}          单 run 详情
- DELETE /api/pipeline/runs/{id}          协作式取消正在跑的 run
- GET    /api/pipeline/runs/{id}/sse      实时事件 SSE（已存事件全量 replay + tail 新增）
- GET    /api/pipeline/status             各层产物 mtime / size / n_items + 消息时间跨度
- GET    /api/evals                       evals/runs/*.json 历史 meta+metrics 列表
- POST   /api/evals                       触发一次评估（后台线程，单并发）
- GET    /api/evals/job                   当前评估任务状态（前端轮询）

persona 路由：admin 端点统一接受可选 `?persona=`（显式指定要查看 / 操作的
persona）；缺省回退 `_resolve_persona(request)`（default persona），向后兼容。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from analyzer.config import settings
from analyzer.paths import (
    chunks_path,
    duckdb_path,
    l1_path,
    l2_path,
    l3_path,
    l4_path,
    l5_core_path,
    l5_dynamic_path,
    l5_path,
    load_personas,
    raws_dir,
    weflow_talker,
)
from analyzer.pipeline import (
    PipelineCancelled,
    PipelineEvent,
    RawsInputError,
    resolve_persona_inputs,
    run_pipeline,
)

from . import eval_runs, pipeline_runs
from .run_locks import get_run_lock

router = APIRouter()

REPO_ROOT = Path(__file__).resolve().parent.parent
EVALS_RUNS_DIR = REPO_ROOT / "evals" / "runs"

# run_id → 取消事件；DELETE 时 set()，run worker 线程在 step 边界 / 进度节拍轮询。
# server 重启会丢（in-memory）——但重启后正在跑的 run 也已随进程消亡，无需持久化。
_cancel_events: dict[str, threading.Event] = {}


# ============================================================
# 请求模型
# ============================================================


class TriggerRunBody(BaseModel):
    # mode=rerun：对已有 full_*.jsonl 重跑蒸馏（默认，现状）
    # mode=sync ：先拉 WeFlow 增量 + merge 入库，再跑蒸馏（仅配了 weflow_talker 且有 token 的 persona）
    mode: Literal["rerun", "sync"] = "rerun"
    from_step: str = Field(default="preprocess")
    workers: int = Field(default=8, ge=1, le=64)
    skip_vector: bool = False
    rebuild_l5_core: bool = False
    force_rebuild: bool = False
    allow_test: bool = False  # 极少用，但留给本地调试


# ============================================================
# Observer：把 PipelineEvent 写入 sqlite + 控制 step_progress 频率
# ============================================================


class _SqliteObserver:
    """把事件持久化到 pipeline_runs.sqlite，step_progress 做 batch+debounce 合并。

    线程模型：pipeline 跑在 worker 线程，observer 也在该线程被同步调用；
    内部用 threading.Lock 保护 buffer，flush 时调 sqlite append（pipeline_runs 内有锁）。
    """

    BUFFER_LIMIT = 20
    DEBOUNCE_SEC = 0.5

    def __init__(self, persona: str, run_id: str):
        self.persona = persona
        self.run_id = run_id
        self._buf: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._last_flush = time.monotonic()

    def __call__(self, ev: PipelineEvent) -> None:
        if ev.type == "step_progress":
            with self._lock:
                self._buf.append(_event_to_row(ev))
                now = time.monotonic()
                if (
                    len(self._buf) >= self.BUFFER_LIMIT
                    or (now - self._last_flush) >= self.DEBOUNCE_SEC
                ):
                    self._flush_locked()
        else:
            # 任何非 progress 事件先 flush 已积压 progress，再立即落库（保证顺序）
            with self._lock:
                self._flush_locked()
            pipeline_runs.append_event(
                self.persona,
                self.run_id,
                ts=ev.ts,
                type_=ev.type,
                step=ev.step,
                payload=ev.payload,
            )

    def _flush_locked(self) -> None:
        """内部使用，调用方需持 self._lock。"""
        if not self._buf:
            return
        rows = self._buf
        self._buf = []
        self._last_flush = time.monotonic()
        pipeline_runs.append_events_batch(self.persona, self.run_id, rows)

    def final_flush(self) -> None:
        """run 终止后调一次，把残余 progress 兜底落库。"""
        with self._lock:
            self._flush_locked()


def _event_to_row(ev: PipelineEvent) -> dict[str, Any]:
    return {
        "ts": ev.ts,
        "type": ev.type,
        "step": ev.step,
        "payload": dict(ev.payload),
    }


# ============================================================
# POST /api/pipeline/runs
# ============================================================


def _resolve_persona(request: Request) -> str:
    """复用 server/app.py:_resolve_persona 的语义；这里 import 避免循环。"""
    from .app import _resolve_persona as _r

    return _r(request)


def _admin_persona(request: Request, persona: str | None) -> str:
    """管理端 persona 解析：显式 `?persona=` 优先（校验存在），否则回退 default。"""
    if persona:
        if persona not in load_personas():
            raise HTTPException(status_code=400, detail=f"未知 persona {persona!r}")
        return persona
    return _resolve_persona(request)


def _can_sync(persona: str) -> bool:
    """该 persona 是否可 WeFlow 增量同步：配了 weflow_talker 且有非空 WEFLOW_API_TOKEN。"""
    return bool(weflow_talker(persona)) and bool(settings.weflow_api_token)


def _run_in_background(
    persona: str,
    run_id: str,
    jsonl: list[str],
    body: TriggerRunBody,
    cancel_ev: threading.Event,
) -> None:
    """worker 线程入口：跑 run_pipeline 并把事件写 sqlite，最后 finalize_run。"""
    observer = _SqliteObserver(persona, run_id)
    try:
        run_pipeline(
            persona,
            jsonl,
            from_step=body.from_step,  # type: ignore[arg-type]
            workers=body.workers,
            skip_vector=body.skip_vector,
            rebuild_l5_core=body.rebuild_l5_core,
            force_rebuild=body.force_rebuild,
            on_event=observer,
            should_cancel=cancel_ev.is_set,
        )
        observer.final_flush()
        pipeline_runs.finalize_run(persona, run_id, status="succeeded")
    except PipelineCancelled:
        observer.final_flush()
        pipeline_runs.finalize_run(persona, run_id, status="cancelled")
    except Exception as e:
        observer.final_flush()
        pipeline_runs.finalize_run(
            persona,
            run_id,
            status="failed",
            error=f"{type(e).__name__}: {e}",
        )
    finally:
        _cancel_events.pop(run_id, None)


def _emit_step(observer: _SqliteObserver, type_: str, step: str, payload: dict[str, Any]) -> None:
    """编排层手动发一条 PipelineEvent（pull / merge 前置步骤用）。"""
    observer(
        PipelineEvent(type=type_, step=step, ts=time.time(), payload=payload)  # type: ignore[arg-type]
    )


def _run_sync_in_background(
    persona: str,
    run_id: str,
    talker: str,
    body: TriggerRunBody,
    cancel_ev: threading.Event,
) -> None:
    """WeFlow 增量同步 worker：pull → merge → run_pipeline，pull/merge 作为前置 step 发事件。

    与 scripts/watch_weflow.sync_once 逻辑对齐，但把 pull/merge 拆成可观测步骤，
    并复用 run_pipeline 的 observer 事件。watermark 在 merge 成功后立即落盘
    （即便后续 pipeline 失败/取消，增量已安全写进 full，下次不重拉）。
    """
    from analyzer.importer_weflow import pull_session, resolve_since, write_watermark
    from analyzer.storage import atomic_write_text
    from scripts.merge_raws import merge
    from scripts.pull_weflow import build_incr_lines, incr_filename

    observer = _SqliteObserver(persona, run_id)
    t0 = time.time()
    # 追踪当前阶段：pull/merge 阶段的异常需编排层补发 step_failed；
    # 进入 run_pipeline 后由其内部发 step_failed，这里不再补发。
    phase: str = "pull"
    try:
        # ---- step: pull ----
        _emit_step(observer, "step_start", "pull", {})
        since = resolve_since(persona)
        meta, members, messages, watermark = pull_session(
            settings.weflow_api_base,
            settings.weflow_api_token,
            talker,
            since,
            transcribe_voice=True,
        )
        lines = build_incr_lines(meta, members, messages)

        if not lines:
            # 无新消息：推进 watermark，标注跳过，直接成功收尾（不跑 merge 及 10 步）。
            write_watermark(persona, talker=talker, watermark=watermark)
            _emit_step(observer, "step_done", "pull", {"n_msgs": 0, "skipped": True})
            observer(
                PipelineEvent(
                    type="done",
                    step=None,
                    ts=time.time(),
                    payload={
                        "duration_ms": int((time.time() - t0) * 1000),
                        "succeeded": True,
                        "no_new_messages": True,
                    },
                )
            )
            observer.final_flush()
            pipeline_runs.finalize_run(persona, run_id, status="succeeded")
            return

        incr = raws_dir(persona) / incr_filename(messages)
        atomic_write_text(incr, "\n".join(lines) + "\n")
        _emit_step(observer, "step_done", "pull", {"n_msgs": len(messages)})

        # ---- step: merge ----
        phase = "merge"
        _emit_step(observer, "step_start", "merge", {})
        rc = merge(persona, incr, apply=True)
        if rc != 0:
            raise RuntimeError(f"merge 失败（rc={rc}），watermark 不推进")
        # merge 成功即落 watermark：增量已安全写进 full，下次不重拉。
        write_watermark(persona, talker=talker, watermark=watermark)
        _emit_step(observer, "step_done", "merge", {})

        # ---- 10 步蒸馏（复用 run_pipeline + 同一 observer）----
        phase = "pipeline"
        run_pipeline(
            persona,
            resolve_persona_inputs(persona),
            from_step="preprocess",
            workers=body.workers,
            skip_vector=body.skip_vector,
            rebuild_l5_core=body.rebuild_l5_core,
            force_rebuild=body.force_rebuild,
            on_event=observer,
            should_cancel=cancel_ev.is_set,
        )
        observer.final_flush()
        pipeline_runs.finalize_run(persona, run_id, status="succeeded")
    except PipelineCancelled:
        observer.final_flush()
        pipeline_runs.finalize_run(persona, run_id, status="cancelled")
    except Exception as e:
        # pull/merge 阶段异常没经过 _run_one_step，补发 step_failed 便于前端定位；
        # pipeline 阶段异常由 run_pipeline 内部已发 step_failed，这里不重复发。
        if phase in ("pull", "merge"):
            _emit_step(observer, "step_failed", phase, {"error": f"{type(e).__name__}: {e}"})
        observer.final_flush()
        pipeline_runs.finalize_run(
            persona,
            run_id,
            status="failed",
            error=f"{type(e).__name__}: {e}",
        )
    finally:
        _cancel_events.pop(run_id, None)


@router.post("/api/pipeline/runs", status_code=202)
async def trigger_run(
    body: TriggerRunBody,
    request: Request,
    persona: str | None = Query(None),
) -> dict[str, Any]:
    persona = _admin_persona(request, persona)
    lock = get_run_lock(persona)
    if lock.locked():
        raise HTTPException(
            status_code=409,
            detail=f"persona={persona} 已有 pipeline run 在跑，请等其完成或刷新「运行」tab",
        )

    cancel_ev = threading.Event()

    if body.mode == "sync":
        talker = weflow_talker(persona)
        if not talker or not settings.weflow_api_token:
            raise HTTPException(
                status_code=400,
                detail=f"persona={persona} 未配 weflow_talker 或缺 WEFLOW_API_TOKEN，无法 WeFlow 同步",
            )
        # sync 模式不预定位 jsonl：首次同步时 full 可能尚不存在，由 merge 生成/更新。
        args = body.model_dump()
        run_id = pipeline_runs.create_run(persona, args)
        _cancel_events[run_id] = cancel_ev

        async def _sync_runner() -> None:
            async with lock:
                await asyncio.to_thread(
                    _run_sync_in_background, persona, run_id, talker, body, cancel_ev
                )

        asyncio.create_task(_sync_runner())
        return {"run_id": run_id, "persona_id": persona}

    try:
        jsonl = resolve_persona_inputs(persona, allow_test=body.allow_test)
    except RawsInputError as e:
        raise HTTPException(status_code=400, detail=str(e))

    args = body.model_dump()
    args["jsonl"] = jsonl
    run_id = pipeline_runs.create_run(persona, args)
    _cancel_events[run_id] = cancel_ev

    async def _runner() -> None:
        async with lock:
            await asyncio.to_thread(_run_in_background, persona, run_id, jsonl, body, cancel_ev)

    asyncio.create_task(_runner())
    return {"run_id": run_id, "persona_id": persona}


# ============================================================
# GET /api/pipeline/runs
# ============================================================


@router.get("/api/pipeline/runs")
def list_runs_endpoint(
    request: Request,
    limit: int = Query(20, ge=1, le=200),
    persona: str | None = Query(None),
) -> dict[str, Any]:
    persona = _admin_persona(request, persona)
    return {
        "persona_id": persona,
        "runs": pipeline_runs.list_runs(persona, limit=limit),
    }


@router.get("/api/pipeline/runs/{run_id}")
def get_run_endpoint(
    run_id: str, request: Request, persona: str | None = Query(None)
) -> dict[str, Any]:
    persona = _admin_persona(request, persona)
    run = pipeline_runs.get_run(persona, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return {"persona_id": persona, "run": run}


@router.delete("/api/pipeline/runs/{run_id}", status_code=202)
def cancel_run_endpoint(
    run_id: str, request: Request, persona: str | None = Query(None)
) -> dict[str, Any]:
    """协作式取消：set 取消事件，worker 在 step 边界 / 进度节拍发现后停。

    取消是「最终一致」的——返回 202 表示信号已送达，真正停止要等当前 step 的下一个
    检查点（L1/L2/L3/L4 是进度节拍，preprocess/facts/episodes/duckdb/vector 是
    step 结束）。run 状态由 worker 线程改成 cancelled。
    """
    persona = _admin_persona(request, persona)
    run = pipeline_runs.get_run(persona, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run["status"] != "running":
        raise HTTPException(status_code=409, detail=f"run 已是 {run['status']}，无法取消")
    ev = _cancel_events.get(run_id)
    if ev is None:
        raise HTTPException(
            status_code=409,
            detail="找不到该 run 的取消句柄（server 可能已重启，run 实际已不在运行）",
        )
    ev.set()
    return {"ok": True, "run_id": run_id}


# ============================================================
# GET /api/pipeline/runs/{run_id}/sse
# ============================================================


@router.get("/api/pipeline/runs/{run_id}/sse")
async def sse_run(run_id: str, request: Request, persona: str | None = Query(None)):
    persona = _admin_persona(request, persona)
    run = pipeline_runs.get_run(persona, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")

    async def gen():
        last_id = 0
        while True:
            if await request.is_disconnected():
                break
            batch = pipeline_runs.events_since(persona, run_id, last_id, limit=500)
            for ev in batch:
                last_id = ev["id"]
                yield {"data": json.dumps(ev, ensure_ascii=False)}
            run_now = pipeline_runs.get_run(persona, run_id)
            if run_now and run_now["status"] != "running" and not batch:
                # 已终止 + 没新事件可读 → 关流
                yield {
                    "data": json.dumps(
                        {"type": "stream_end", "run": run_now},
                        ensure_ascii=False,
                    )
                }
                break
            await asyncio.sleep(0.25)

    return EventSourceResponse(gen(), media_type="text/event-stream")


# ============================================================
# GET /api/pipeline/status
# ============================================================


def _file_meta(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False}
    st = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size": st.st_size,
        "mtime": st.st_mtime,
    }


def _json_n_items(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(v, list):
            return len(v)
    except Exception:
        return None
    return None


def _jsonl_n_items(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    except Exception:
        return None


def _msgs_span(persona: str) -> dict[str, Any] | None:
    db = duckdb_path(persona)
    if not db.exists():
        return None
    try:
        con = duckdb.connect(str(db), read_only=True)
        try:
            row = con.execute("SELECT MIN(dt), MAX(dt), COUNT(*) FROM msgs").fetchone()
        finally:
            con.close()
    except Exception:
        return None
    if not row:
        return None
    min_dt, max_dt, n = row
    return {
        "min_ts": str(min_dt) if min_dt else None,
        "max_ts": str(max_dt) if max_dt else None,
        "n_msgs": int(n or 0),
    }


@router.get("/api/pipeline/status")
def pipeline_status(request: Request, persona: str | None = Query(None)) -> dict[str, Any]:
    persona = _admin_persona(request, persona)

    raws_path = raws_dir(persona)
    raws_files = []
    if raws_path.exists():
        for p in sorted(raws_path.glob("*.jsonl")):
            raws_files.append(_file_meta(p))

    artifacts: dict[str, dict[str, Any]] = {}
    layers: list[tuple[str, Path, str]] = [
        ("chunks", chunks_path(persona), "json_array"),
        ("l1", l1_path(persona), "jsonl"),
        ("l2", l2_path(persona), "json_array"),
        ("l3", l3_path(persona), "json_array"),
        ("l4", l4_path(persona), "json_array"),
        ("l5", l5_path(persona), "md"),
    ]
    for name, p, kind in layers:
        meta = _file_meta(p)
        if kind == "json_array":
            n = _json_n_items(p)
            if n is not None:
                meta["n_items"] = n
        elif kind == "jsonl":
            n = _jsonl_n_items(p)
            if n is not None:
                meta["n_items"] = n
        artifacts[name] = meta

    return {
        "persona_id": persona,
        "raws": raws_files,
        "artifacts": artifacts,
        "msg_span": _msgs_span(persona),
        "can_sync": _can_sync(persona),
    }


# ============================================================
# GET /api/evals
# ============================================================


@router.get("/api/evals")
def list_evals(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    """扫 evals/runs/*.json，每条只返 meta+metrics。

    全局共享（不区分 persona），与 scripts/eval.py 现有目录布局对齐。
    """
    if not EVALS_RUNS_DIR.exists():
        return {"runs": []}
    files = sorted(EVALS_RUNS_DIR.glob("*.json"), reverse=True)[:limit]
    out: list[dict[str, Any]] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta = data.get("meta") or {}
        metrics = data.get("metrics") or {}
        out.append(
            {
                "file": f.name,
                "ts": meta.get("ts"),
                "git_commit": meta.get("git_commit"),
                "model": meta.get("model"),
                "prompt_version": meta.get("prompt_version"),
                "n": meta.get("n"),
                "metrics": metrics,
            }
        )
    return {"runs": out}


# ============================================================
# POST /api/evals · 触发评估 + GET /api/evals/job · 轮询状态
# ============================================================


class TriggerEvalBody(BaseModel):
    workers: int = Field(default=2, ge=1, le=16)
    limit: int | None = Field(default=None, ge=1, le=500)
    category: str | None = None


@router.post("/api/evals", status_code=202)
def trigger_eval(
    body: TriggerEvalBody, request: Request, persona: str | None = Query(None)
) -> dict[str, Any]:
    """触发一次评估（后台线程，全局单并发）。结果写 evals/runs/，前端轮询 /api/evals/job。"""
    persona = _admin_persona(request, persona)
    try:
        return eval_runs.start(
            persona,
            workers=body.workers,
            limit=body.limit,
            category=body.category,
        )
    except eval_runs.EvalBusyError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/api/evals/job")
def eval_job() -> dict[str, Any]:
    """当前（或最近一次）评估任务状态。"""
    return eval_runs.current()


# ============================================================
# GET /api/pipeline/preview/* · 数据集在线查看（只读）
#
# 权限：挂 /api/pipeline 前缀，auth_enabled() 时由中间件自动要求管理员。
# 分治：msgs / l1 后端分页（可能上万条）；l2-l4 整份；l5 三份文本。
# 容错：文件/表缺失一律返回空结果，不报 500。
# ============================================================

_PREVIEW_LAYERS = {"l2": l2_path, "l3": l3_path, "l4": l4_path}
# 各层主键（做升序排序键）：字符串字典序即时间升序（2025-W09 / 2025-03 / 季度串）。
_PREVIEW_LAYER_KEY = {"l2": "week", "l3": "month", "l4": "quarter"}


def _layer_sort_key(it: Any, key: str) -> str:
    """取条目主键做排序值；缺失/非串一律回退空串（配合前置的 None 标志排最后）。"""
    if isinstance(it, dict):
        v = it.get(key)
        if isinstance(v, str):
            return v
    return ""


@router.get("/api/pipeline/preview/msgs")
def preview_msgs(
    request: Request,
    persona: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    """分页读 chat.duckdb 的 msgs 表（按 ts 升序）。db 缺失返回空。"""
    persona = _admin_persona(request, persona)
    db = duckdb_path(persona)
    if not db.exists():
        return {"persona_id": persona, "total": 0, "offset": offset, "limit": limit, "rows": []}
    con = duckdb.connect(str(db), read_only=True)
    try:
        total = con.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
        cur = con.execute(
            "SELECT ts, dt, who, type, text, msg_id, reply_to "
            "FROM msgs ORDER BY ts LIMIT ? OFFSET ?",
            [limit, offset],
        )
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        con.close()
    return {
        "persona_id": persona,
        "total": int(total or 0),
        "offset": offset,
        "limit": limit,
        "rows": rows,
    }


@router.get("/api/pipeline/preview/l1")
def preview_l1(
    request: Request,
    persona: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> dict[str, Any]:
    """分页读 l1.jsonl（按行切片）。文件缺失返回空。"""
    persona = _admin_persona(request, persona)
    path = l1_path(persona)
    if not path.exists():
        return {"persona_id": persona, "total": 0, "offset": offset, "limit": limit, "items": []}
    all_items: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            all_items.append(json.loads(ln))
        except Exception:
            continue
    # 文件原始顺序无序（id 乱序），按会话起始时间升序展示，再分页（保证跨页连贯）。
    all_items.sort(key=lambda it: (it.get("start_ts") is None, it.get("start_ts")))
    return {
        "persona_id": persona,
        "total": len(all_items),
        "offset": offset,
        "limit": limit,
        "items": all_items[offset : offset + limit],
    }


@router.get("/api/pipeline/preview/chunks")
def preview_chunks(
    request: Request,
    persona: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> dict[str, Any]:
    """分页读 chunks.json（会话切片，JSON 数组）。按 start_ts 升序，文件缺失返回空。"""
    persona = _admin_persona(request, persona)
    path = chunks_path(persona)
    all_items: list[dict[str, Any]] = []
    if path.exists():
        try:
            v = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(v, list):
                all_items = v
        except Exception:
            all_items = []
    all_items.sort(key=lambda it: (it.get("start_ts") is None, it.get("start_ts")))
    return {
        "persona_id": persona,
        "total": len(all_items),
        "offset": offset,
        "limit": limit,
        "items": all_items[offset : offset + limit],
    }


@router.get("/api/pipeline/preview/layer/{name}")
def preview_layer(name: str, request: Request, persona: str | None = Query(None)) -> dict[str, Any]:
    """整份读 l2 / l3 / l4 的 JSON 数组。非法层名 400，文件缺失返回空。"""
    persona = _admin_persona(request, persona)
    path_fn = _PREVIEW_LAYERS.get(name)
    if path_fn is None:
        raise HTTPException(status_code=400, detail=f"未知层 {name!r}（可选：l2/l3/l4）")
    path = path_fn(persona)
    items: list[Any] = []
    if path.exists():
        try:
            v = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(v, list):
                items = v
        except Exception:
            items = []
    # 按主键升序（缺主键的排最后），保证时间顺序展示。
    key = _PREVIEW_LAYER_KEY[name]
    items.sort(
        key=lambda it: (not isinstance(it, dict) or it.get(key) is None, _layer_sort_key(it, key))
    )
    return {"persona_id": persona, "name": name, "items": items}


@router.get("/api/pipeline/preview/l5")
def preview_l5(request: Request, persona: str | None = Query(None)) -> dict[str, Any]:
    """读 l5.md / l5_core.md / l5_dynamic.md 三份文本，缺失字段为 null。"""
    persona = _admin_persona(request, persona)

    def _read(p: Path) -> str | None:
        try:
            return p.read_text(encoding="utf-8") if p.exists() else None
        except Exception:
            return None

    return {
        "persona_id": persona,
        "full": _read(l5_path(persona)),
        "core": _read(l5_core_path(persona)),
        "dynamic": _read(l5_dynamic_path(persona)),
    }


__all__ = ["router"]
