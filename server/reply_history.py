"""回复助手逐轮历史归档（per-persona sqlite）。

为什么持久化：对方消息 / 候选 / opener 需在 server 进程外（刷新 / 重启后）跨会话回看。
为什么 sqlite：逐轮追加、分页 ORDER BY + LIMIT、单文件零依赖，与 llm_calls / pipeline_runs 一致。

schema：entries(id PK AUTOINCREMENT, talker, kind[msg|turn], created_at, ref_id,
              text, turn_mode, items_json, coach, copied_item)
去重：仅 msg 按 rawid（部分唯一索引 talker+ref_id WHERE kind='msg'）；turn 不去重。
best-effort：所有写函数吞异常、绝不上抛（历史是旁路，不打断 SSE / opener）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from analyzer.paths import reply_history_db_path

_cons: dict[str, sqlite3.Connection] = {}
_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()


def _get_con(persona: str) -> sqlite3.Connection:
    """单例 sqlite 连接 + schema 自建（per-persona）。"""
    with _global_lock:
        con = _cons.get(persona)
        if con is None:
            path = reply_history_db_path(persona)
            path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(path), check_same_thread=False)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    talker      TEXT NOT NULL,
                    kind        TEXT NOT NULL,
                    created_at  REAL NOT NULL,
                    ref_id      TEXT,
                    text        TEXT,
                    turn_mode   TEXT,
                    items_json  TEXT,
                    coach       TEXT,
                    copied_item INTEGER
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_entries_talker ON entries(talker, id)")
            con.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_entries_msg_dedup "
                "ON entries(talker, ref_id) WHERE kind='msg'"
            )
            con.commit()
            _cons[persona] = con
            _locks[persona] = threading.Lock()
        return con


def _get_lock(persona: str) -> threading.Lock:
    _get_con(persona)  # 确保 lock 已创建
    return _locks[persona]


def record_msg(persona: str, talker: str, *, rawid: str, text: str, created_at: float) -> None:
    """对方一条消息落一行（按 rawid 去重）。best-effort。"""
    try:
        con = _get_con(persona)
        with _get_lock(persona):
            con.execute(
                "INSERT OR IGNORE INTO entries(talker, kind, created_at, ref_id, text) "
                "VALUES (?, 'msg', ?, ?, ?)",
                (talker, created_at, rawid, text),
            )
            con.commit()
    except Exception:
        pass


def record_turn(
    persona: str,
    talker: str,
    *,
    mode: str,
    items: list[dict],
    coach: str,
    created_at: float,
) -> int | None:
    """一轮候选落一行，返回自增 id（失败返回 None）。best-effort。"""
    try:
        con = _get_con(persona)
        items_json = json.dumps(items, ensure_ascii=False)
        with _get_lock(persona):
            cur = con.execute(
                "INSERT INTO entries(talker, kind, created_at, turn_mode, items_json, coach) "
                "VALUES (?, 'turn', ?, ?, ?, ?)",
                (talker, created_at, mode, items_json, coach),
            )
            con.commit()
            return int(cur.lastrowid or 0) or None
    except Exception:
        return None


def mark_copied(persona: str, *, history_id: int, item_index: int) -> None:
    """回写某轮复制了第几条候选。best-effort。"""
    try:
        con = _get_con(persona)
        with _get_lock(persona):
            con.execute(
                "UPDATE entries SET copied_item = ? WHERE id = ? AND kind = 'turn'",
                (item_index, history_id),
            )
            con.commit()
    except Exception:
        pass


def query(
    persona: str, talker: str, *, before: int | None = None, limit: int = 30
) -> dict[str, Any]:
    """分页拉某 talker 的历史，返回 {entries: 旧→新, next_cursor}。缺失 / 损坏自愈当空。"""
    try:
        con = _get_con(persona)
        cols = (
            "SELECT id, kind, created_at, text, turn_mode, items_json, coach, copied_item, ref_id "
            "FROM entries WHERE talker = ?"
        )
        with _get_lock(persona):
            if before is None:
                rows = con.execute(cols + " ORDER BY id DESC LIMIT ?", (talker, limit)).fetchall()
            else:
                rows = con.execute(
                    cols + " AND id < ? ORDER BY id DESC LIMIT ?", (talker, before, limit)
                ).fetchall()
    except Exception:
        return {"entries": [], "next_cursor": None}
    entries = [_row_to_entry(r) for r in reversed(rows)]
    next_cursor = entries[0]["id"] if len(rows) == limit and entries else None
    return {"entries": entries, "next_cursor": next_cursor}


def _row_to_entry(row: tuple) -> dict[str, Any]:
    rid, kind, created_at, text, turn_mode, items_json, coach, copied_item, ref_id = row
    if kind == "msg":
        # rawid 供前端与实时 SSE 消息统一生成稳定 id，跨「历史/实时」两源去重
        return {
            "id": int(rid),
            "kind": "msg",
            "created_at": created_at,
            "text": text or "",
            "rawid": ref_id,
        }
    return {
        "id": int(rid),
        "kind": "turn",
        "created_at": created_at,
        "turn_mode": turn_mode,
        "items": json.loads(items_json) if items_json else [],
        "coach": coach or "",
        "copied_item": copied_item,
    }
