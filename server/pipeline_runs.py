"""Pipeline 运行历史持久化（per-persona sqlite）。

为什么要持久化：
- admin 后台的「历史运行」列表 / 实时事件回放 都需要在 server 进程外（重启后）依然可见
- 比把 PipelineEvent 放内存稳定得多

为什么用 sqlite 而不是 JSON：
- 单 run 的事件可能上千条（L1 step_progress 每完成一段就一条），JSON 追加写不友好
- 列表 / 过滤需要 ORDER BY + LIMIT
- 单文件 + 零依赖，与 llm_calls.sqlite 风格一致

schema：
- runs(id PK, started_at, finished_at, status, args_json, exit_error, duration_ms)
- events(id PK AUTOINCREMENT, run_id FK, ts REAL, type, step, payload_json)
- INDEX events(run_id, id) 给"按 run 拉所有事件 / tail since last_id"用

线程模型：
- 每个 persona 一个 sqlite 连接（懒加载），check_same_thread=False + 自带 Lock
- step_progress 写入用 batch+debounce：调用方（admin.py）攒缓冲，定期 flush
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any

from analyzer.paths import pipeline_runs_db_path

_cons: dict[str, sqlite3.Connection] = {}
_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()


def _get_con(persona: str) -> sqlite3.Connection:
    """单例 sqlite 连接 + schema 自建（per-persona）。"""
    with _global_lock:
        con = _cons.get(persona)
        if con is None:
            path = pipeline_runs_db_path(persona)
            path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(path), check_same_thread=False)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id           TEXT PRIMARY KEY,
                    started_at   REAL NOT NULL,
                    finished_at  REAL,
                    status       TEXT NOT NULL,
                    args_json    TEXT NOT NULL,
                    exit_error   TEXT,
                    duration_ms  INTEGER
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id       TEXT NOT NULL,
                    ts           REAL NOT NULL,
                    type         TEXT NOT NULL,
                    step         TEXT,
                    payload_json TEXT NOT NULL
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id)")
            con.commit()
            _cons[persona] = con
            _locks[persona] = threading.Lock()
        return con


def _get_lock(persona: str) -> threading.Lock:
    _get_con(persona)  # 确保 lock 已创建
    return _locks[persona]


# ============================================================
# runs 表
# ============================================================


def create_run(persona: str, args: dict[str, Any]) -> str:
    """开新 run，返回 run_id（uuid4 hex）。"""
    run_id = uuid.uuid4().hex
    now = time.time()
    con = _get_con(persona)
    with _get_lock(persona):
        con.execute(
            "INSERT INTO runs(id, started_at, status, args_json) VALUES (?, ?, ?, ?)",
            (run_id, now, "running", json.dumps(args, ensure_ascii=False, sort_keys=True)),
        )
        con.commit()
    return run_id


def finalize_run(
    persona: str,
    run_id: str,
    *,
    status: str,
    error: str | None = None,
) -> None:
    """关闭 run：写 finished_at / status / duration_ms / exit_error。

    status ∈ {succeeded, failed, cancelled}。
    """
    con = _get_con(persona)
    with _get_lock(persona):
        row = con.execute("SELECT started_at FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return
        started_at = row[0]
        finished_at = time.time()
        duration_ms = int((finished_at - started_at) * 1000)
        con.execute(
            """
            UPDATE runs
            SET finished_at = ?, status = ?, duration_ms = ?, exit_error = ?
            WHERE id = ?
            """,
            (finished_at, status, duration_ms, error, run_id),
        )
        con.commit()


def list_runs(persona: str, limit: int = 20) -> list[dict[str, Any]]:
    """最近 N 条 run，按 started_at desc。"""
    con = _get_con(persona)
    with _get_lock(persona):
        rows = con.execute(
            """
            SELECT id, started_at, finished_at, status, args_json, exit_error, duration_ms
            FROM runs ORDER BY started_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [_row_to_run(r) for r in rows]


def get_run(persona: str, run_id: str) -> dict[str, Any] | None:
    con = _get_con(persona)
    with _get_lock(persona):
        row = con.execute(
            """
            SELECT id, started_at, finished_at, status, args_json, exit_error, duration_ms
            FROM runs WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_run(row)


def _row_to_run(row: tuple) -> dict[str, Any]:
    rid, started_at, finished_at, status, args_json, exit_error, duration_ms = row
    return {
        "id": rid,
        "started_at": started_at,
        "finished_at": finished_at,
        "status": status,
        "args": json.loads(args_json) if args_json else {},
        "exit_error": exit_error,
        "duration_ms": duration_ms,
    }


# ============================================================
# events 表
# ============================================================


def append_event(
    persona: str,
    run_id: str,
    *,
    ts: float,
    type_: str,
    step: str | None,
    payload: dict[str, Any],
) -> int:
    """单条事件追加，返回 events.id。"""
    con = _get_con(persona)
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    with _get_lock(persona):
        cur = con.execute(
            """
            INSERT INTO events(run_id, ts, type, step, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, ts, type_, step, payload_json),
        )
        con.commit()
        return int(cur.lastrowid or 0)


def append_events_batch(
    persona: str,
    run_id: str,
    rows: list[dict[str, Any]],
) -> None:
    """批量追加；rows = [{ts, type, step, payload}]。"""
    if not rows:
        return
    con = _get_con(persona)
    payload_rows = [
        (
            run_id,
            r["ts"],
            r["type"],
            r.get("step"),
            json.dumps(r.get("payload") or {}, ensure_ascii=False, sort_keys=True),
        )
        for r in rows
    ]
    with _get_lock(persona):
        con.executemany(
            """
            INSERT INTO events(run_id, ts, type, step, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            payload_rows,
        )
        con.commit()


def events_since(
    persona: str,
    run_id: str,
    last_id: int = 0,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    """读 events.id > last_id 的事件，ASC 顺序，最多 limit 条。"""
    con = _get_con(persona)
    with _get_lock(persona):
        rows = con.execute(
            """
            SELECT id, ts, type, step, payload_json
            FROM events
            WHERE run_id = ? AND id > ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (run_id, last_id, limit),
        ).fetchall()
    return [
        {
            "id": int(r[0]),
            "ts": float(r[1]),
            "type": r[2],
            "step": r[3],
            "payload": json.loads(r[4]) if r[4] else {},
        }
        for r in rows
    ]
