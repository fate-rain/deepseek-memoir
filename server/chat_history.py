"""关系全景顾问多会话历史（per-persona sqlite）。

为什么持久化：顾问对话是「盘算这段关系」的策略记录，刷新/重启后要能回看并续聊。
为什么 sqlite：单文件零依赖，与 reply_history / llm_calls / pipeline_runs 一致。

schema：chat_threads(id PK AUTOINCREMENT, owner_key, viewpoint, title,
        messages_json, created_at, updated_at)

设计要点：
- **单表单 blob**：messages_json 存整段 rawHistory（DeepSeek 原生数组）。顾问对话
  整段读整段写、单话题不无限增长，不需要逐消息行 / 会话内分页（YAGNI）。
- **owner_key 隔离**：admin → "admin"，分享 → "share:<id>"。所有单条读写都带
  `WHERE id=? AND owner_key=?`，越权即当不存在。
- **best-effort**：所有写函数吞异常、绝不上抛（历史是旁路，不打断 SSE）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from analyzer.paths import chat_history_db_path

_cons: dict[str, sqlite3.Connection] = {}
_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()

# 标题从首条用户提问截断的最大长度
_TITLE_MAX = 40


def _get_con(persona: str) -> sqlite3.Connection:
    """单例 sqlite 连接 + schema 自建（per-persona）。"""
    with _global_lock:
        con = _cons.get(persona)
        if con is None:
            path = chat_history_db_path(persona)
            path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(path), check_same_thread=False)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_threads (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_key     TEXT NOT NULL,
                    viewpoint     TEXT NOT NULL,
                    title         TEXT,
                    messages_json TEXT NOT NULL,
                    created_at    REAL NOT NULL,
                    updated_at    REAL NOT NULL
                )
                """
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_chat_threads_owner "
                "ON chat_threads(owner_key, updated_at DESC)"
            )
            con.commit()
            _cons[persona] = con
            _locks[persona] = threading.Lock()
        return con


def _get_lock(persona: str) -> threading.Lock:
    _get_con(persona)  # 确保 lock 已创建
    return _locks[persona]


def title_from_messages(messages: list[dict[str, Any]]) -> str:
    """取首条用户消息文本截断作标题；无则返回空串。"""
    for m in messages:
        if m.get("role") == "user":
            text = str(m.get("content") or "").strip().replace("\n", " ")
            if text:
                return text[:_TITLE_MAX]
    return ""


def create_thread(persona: str, owner_key: str, *, viewpoint: str, title: str = "") -> int | None:
    """建一条空会话，返回自增 id（失败返回 None）。best-effort。"""
    try:
        con = _get_con(persona)
        now = time.time()
        with _get_lock(persona):
            cur = con.execute(
                "INSERT INTO chat_threads"
                "(owner_key, viewpoint, title, messages_json, created_at, updated_at) "
                "VALUES (?, ?, ?, '[]', ?, ?)",
                (owner_key, viewpoint, title or None, now, now),
            )
            con.commit()
            return int(cur.lastrowid or 0) or None
    except Exception:
        return None


def overwrite_messages(
    persona: str, owner_key: str, thread_id: int, messages: list[dict[str, Any]]
) -> None:
    """整段覆写某会话的 rawHistory，bump updated_at；title 为空时用首条用户提问补上。

    带 owner_key 校验（越权无声跳过）。best-effort。
    """
    try:
        con = _get_con(persona)
        messages_json = json.dumps(messages, ensure_ascii=False)
        title = title_from_messages(messages)
        now = time.time()
        with _get_lock(persona):
            con.execute(
                "UPDATE chat_threads "
                "SET messages_json = ?, updated_at = ?, "
                "    title = COALESCE(NULLIF(title, ''), ?) "
                "WHERE id = ? AND owner_key = ?",
                (messages_json, now, title or None, thread_id, owner_key),
            )
            con.commit()
    except Exception:
        pass


def list_threads(
    persona: str, owner_key: str, *, before: int | None = None, limit: int = 30
) -> dict[str, Any]:
    """分页列某 owner 的会话（新→旧，不带 messages），返回 {threads, next_cursor}。

    缺失 / 损坏自愈当空。
    """
    try:
        con = _get_con(persona)
        cols = (
            "SELECT id, viewpoint, title, created_at, updated_at "
            "FROM chat_threads WHERE owner_key = ?"
        )
        with _get_lock(persona):
            if before is None:
                rows = con.execute(
                    cols + " ORDER BY id DESC LIMIT ?", (owner_key, limit)
                ).fetchall()
            else:
                rows = con.execute(
                    cols + " AND id < ? ORDER BY id DESC LIMIT ?",
                    (owner_key, before, limit),
                ).fetchall()
    except Exception:
        return {"threads": [], "next_cursor": None}
    threads = [_row_to_meta(r) for r in rows]
    next_cursor = threads[-1]["id"] if len(rows) == limit and threads else None
    return {"threads": threads, "next_cursor": next_cursor}


def get_thread(persona: str, owner_key: str, thread_id: int) -> dict[str, Any] | None:
    """取单会话（含 messages），owner 不匹配 / 不存在返 None。"""
    try:
        con = _get_con(persona)
        with _get_lock(persona):
            row = con.execute(
                "SELECT id, viewpoint, title, messages_json, created_at, updated_at "
                "FROM chat_threads WHERE id = ? AND owner_key = ?",
                (thread_id, owner_key),
            ).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    meta = _row_to_meta((row[0], row[1], row[2], row[4], row[5]))
    try:
        meta["messages"] = json.loads(row[3]) if row[3] else []
    except Exception:
        meta["messages"] = []
    return meta


def rename_thread(persona: str, owner_key: str, thread_id: int, title: str) -> bool:
    """重命名会话，返回是否命中。best-effort。"""
    try:
        con = _get_con(persona)
        with _get_lock(persona):
            cur = con.execute(
                "UPDATE chat_threads SET title = ? WHERE id = ? AND owner_key = ?",
                (title, thread_id, owner_key),
            )
            con.commit()
            return cur.rowcount > 0
    except Exception:
        return False


def delete_thread(persona: str, owner_key: str, thread_id: int) -> bool:
    """删除会话，返回是否命中。best-effort。"""
    try:
        con = _get_con(persona)
        with _get_lock(persona):
            cur = con.execute(
                "DELETE FROM chat_threads WHERE id = ? AND owner_key = ?",
                (thread_id, owner_key),
            )
            con.commit()
            return cur.rowcount > 0
    except Exception:
        return False


def _row_to_meta(row: tuple) -> dict[str, Any]:
    rid, viewpoint, title, created_at, updated_at = row
    return {
        "id": int(rid),
        "viewpoint": viewpoint,
        "title": title or "",
        "created_at": created_at,
        "updated_at": updated_at,
    }
