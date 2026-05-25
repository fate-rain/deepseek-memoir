"""P2-4 本地管理后台后端：5 个端点收口运维 / 数据 / 评估 数据。

挂载点（include_router 后）：
- POST /api/pipeline/runs                  触发一次 pipeline run（同 persona 串行）
- GET  /api/pipeline/runs                  历史运行列表
- GET  /api/pipeline/runs/{id}             单 run 详情
- GET  /api/pipeline/runs/{id}/sse         实时事件 SSE（已存事件全量 replay + tail 新增）
- GET  /api/pipeline/status                各层产物 mtime / size / n_items + 消息时间跨度
- GET  /api/llm-calls                      P1-2 sqlite 调用账本聚合
- GET  /api/evals                          evals/runs/*.json 历史 meta+metrics 列表

不在本期：
- 多 persona 切换（等 P3-1 cookie；本期沿用 _resolve_persona）
- run cancel / pause（pipeline 是同步阻塞）
- llm-calls 按 task 维度切片（schema 缺 task 字段）
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from analyzer.paths import (
    chunks_path,
    duckdb_path,
    l1_path,
    l2_path,
    l3_path,
    l4_path,
    l5_path,
    llm_calls_db_path,
    raws_dir,
)
from analyzer.pipeline import (
    PipelineEvent,
    RawsInputError,
    resolve_persona_inputs,
    run_pipeline,
)

from . import pipeline_runs

router = APIRouter()

REPO_ROOT = Path(__file__).resolve().parent.parent
EVALS_RUNS_DIR = REPO_ROOT / "evals" / "runs"

# 同 persona 一次只允许一个 run（避免脏写 chunks.json / l1.jsonl 等共享文件）
_run_locks: dict[str, asyncio.Lock] = {}


def _get_run_lock(persona: str) -> asyncio.Lock:
    lock = _run_locks.get(persona)
    if lock is None:
        lock = asyncio.Lock()
        _run_locks[persona] = lock
    return lock


# ============================================================
# 请求模型
# ============================================================


class TriggerRunBody(BaseModel):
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


def _run_in_background(
    persona: str,
    run_id: str,
    jsonl: list[str],
    body: TriggerRunBody,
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
        )
        observer.final_flush()
        pipeline_runs.finalize_run(persona, run_id, status="succeeded")
    except Exception as e:
        observer.final_flush()
        pipeline_runs.finalize_run(
            persona,
            run_id,
            status="failed",
            error=f"{type(e).__name__}: {e}",
        )


@router.post("/api/pipeline/runs", status_code=202)
async def trigger_run(body: TriggerRunBody, request: Request) -> dict[str, Any]:
    persona = _resolve_persona(request)
    lock = _get_run_lock(persona)
    if lock.locked():
        raise HTTPException(
            status_code=409,
            detail=f"persona={persona} 已有 pipeline run 在跑，请等其完成或刷新「运行」tab",
        )

    try:
        jsonl = resolve_persona_inputs(persona, allow_test=body.allow_test)
    except RawsInputError as e:
        raise HTTPException(status_code=400, detail=str(e))

    args = body.model_dump()
    args["jsonl"] = jsonl
    run_id = pipeline_runs.create_run(persona, args)

    async def _runner() -> None:
        async with lock:
            await asyncio.to_thread(_run_in_background, persona, run_id, jsonl, body)

    asyncio.create_task(_runner())
    return {"run_id": run_id, "persona_id": persona}


# ============================================================
# GET /api/pipeline/runs
# ============================================================


@router.get("/api/pipeline/runs")
def list_runs_endpoint(request: Request, limit: int = Query(20, ge=1, le=200)) -> dict[str, Any]:
    persona = _resolve_persona(request)
    return {
        "persona_id": persona,
        "runs": pipeline_runs.list_runs(persona, limit=limit),
    }


@router.get("/api/pipeline/runs/{run_id}")
def get_run_endpoint(run_id: str, request: Request) -> dict[str, Any]:
    persona = _resolve_persona(request)
    run = pipeline_runs.get_run(persona, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return {"persona_id": persona, "run": run}


# ============================================================
# GET /api/pipeline/runs/{run_id}/sse
# ============================================================


@router.get("/api/pipeline/runs/{run_id}/sse")
async def sse_run(run_id: str, request: Request):
    persona = _resolve_persona(request)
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
def pipeline_status(request: Request) -> dict[str, Any]:
    persona = _resolve_persona(request)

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
    }


# ============================================================
# GET /api/llm-calls
# ============================================================


_GROUP_BY_SQL = {
    "model": "model",
    "prompt_version": "prompt_version",
    "day": "strftime('%Y-%m-%d', ts)",
}


@router.get("/api/llm-calls")
def llm_calls(
    request: Request,
    since: str | None = Query(None, description="ISO8601；缺省 7 天前"),
    group_by: str = Query("model"),
) -> dict[str, Any]:
    persona = _resolve_persona(request)
    if group_by not in _GROUP_BY_SQL:
        raise HTTPException(
            status_code=400,
            detail=f"group_by 需 ∈ {sorted(_GROUP_BY_SQL.keys())}",
        )
    if since is None:
        # sqlite 里 ts 是 'YYYY-MM-DD HH:MM:SS' 格式（CURRENT_TIMESTAMP 默认）；
        # 字符串比较前 since 也得保持同形态，避免 ISO8601 带 'T' 时字典序错位
        since = (datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")

    db = llm_calls_db_path(persona)
    if not db.exists():
        return {
            "persona_id": persona,
            "since": since,
            "group_by": group_by,
            "total": _empty_total(),
            "buckets": [],
        }

    con = sqlite3.connect(str(db))
    try:
        total_row = con.execute(
            """
            SELECT COUNT(*) AS calls,
                   SUM(cache_hit) AS cache_hit,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM llm_calls
            WHERE ts >= ?
            """,
            (since,),
        ).fetchone()
        sql_group = _GROUP_BY_SQL[group_by]
        rows = con.execute(
            f"""
            SELECT {sql_group} AS key,
                   COUNT(*) AS calls,
                   SUM(cache_hit) AS cache_hit,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM llm_calls
            WHERE ts >= ?
            GROUP BY 1
            ORDER BY calls DESC
            """,
            (since,),
        ).fetchall()
    finally:
        con.close()

    buckets = [
        {
            "key": str(r[0] or "(unknown)"),
            "calls": int(r[1] or 0),
            "cache_hit": int(r[2] or 0),
            "cost_usd": float(r[3] or 0.0),
            "prompt_tokens": int(r[4] or 0),
            "completion_tokens": int(r[5] or 0),
            "avg_latency_ms": float(r[6] or 0.0),
        }
        for r in rows
    ]
    return {
        "persona_id": persona,
        "since": since,
        "group_by": group_by,
        "total": _row_to_total(total_row),
        "buckets": buckets,
    }


def _empty_total() -> dict[str, Any]:
    return {
        "calls": 0,
        "cache_hit": 0,
        "cost_usd": 0.0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "avg_latency_ms": 0.0,
    }


def _row_to_total(row: tuple | None) -> dict[str, Any]:
    if not row:
        return _empty_total()
    return {
        "calls": int(row[0] or 0),
        "cache_hit": int(row[1] or 0),
        "cost_usd": float(row[2] or 0.0),
        "prompt_tokens": int(row[3] or 0),
        "completion_tokens": int(row[4] or 0),
        "avg_latency_ms": float(row[5] or 0.0),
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


__all__ = ["router"]
