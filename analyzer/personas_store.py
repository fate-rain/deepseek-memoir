"""data/personas.sqlite —— persona registry（废弃 config/personas.yaml 后的唯一真相源）。

persona 元数据从静态 yaml 迁到可写 sqlite，使 admin 后台能在运行时增删改查、上传语料
登记新 persona（docker 里 config/ 只读，yaml 无法回写）。

registry 存储私聊**双方**（本人 self / 对方 peer）的 wxid / 昵称 / 头像，去重键是
`(self_wxid, peer_wxid)` 这一对——同一个对方对应不同本人（不同微信号 / 不同人导出）时
视为独立 persona。`display_name` 是可手改的展示标签（默认 = 对方昵称 + 本人昵称）。

设计要点：
- **全局跨 persona**：registry 是跨 persona 的全局数据，落 data/ 根（同 auth.sqlite），
  不进 data/personas/<id>/。
- **不 import paths**：路径直接由 settings.data_dir 自算——因为 analyzer/paths.py 的
  load_personas() 等要转发到本模块，若反向 import paths 会成循环依赖。
- **空库兜底**：表为空时返回硬编码 demo（display_name=示例对象, default=demo），
  等价旧 yaml-missing 兜底，保全新部署 / docker 首启首屏 demo 体验。
- **进程级缓存**：list_all() 结果缓存，写操作后失效（比 yaml 的 lru_cache 语义更准，
  改动即时生效不靠重启）。
- **幂等列升级**：`peer_wxid` 由旧 `weflow_talker` 列改名而来，`_get_con()` 建表后检测
  存量库缺列并 RENAME + ADD COLUMN 补齐，无需独立迁移脚本；存量 persona 的 id 不回填哈希。

线程模型：单例 sqlite3.Connection(check_same_thread=False) + 模块级 _lock 串行写。
"""

from __future__ import annotations

import sqlite3
import threading
import time

from .config import settings

# 空库兜底（等价旧 config/personas.yaml missing 时的 demo 单 persona）。
_FALLBACK_ID = "demo"
_FALLBACK_DISPLAY_NAME = "示例对象"

_con: sqlite3.Connection | None = None
_lock = threading.Lock()
_cache: dict[str, dict] | None = None


def _now() -> int:
    return int(time.time())


def _get_con() -> sqlite3.Connection:
    """单例连接 + idempotent 建表。"""
    global _con
    if _con is not None:
        return _con
    with _lock:
        if _con is not None:
            return _con
        path = settings.data_dir / "personas.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS personas (
                id            TEXT PRIMARY KEY,
                display_name  TEXT NOT NULL,
                self_wxid     TEXT,
                self_name     TEXT,
                self_avatar   TEXT,
                peer_wxid     TEXT,
                peer_name     TEXT,
                peer_avatar   TEXT,
                is_default    INTEGER NOT NULL DEFAULT 0,
                reply_enabled INTEGER NOT NULL DEFAULT 0,
                sync_enabled  INTEGER NOT NULL DEFAULT 0,
                created_at    INTEGER NOT NULL,
                updated_at    INTEGER NOT NULL
            )
            """
        )
        _upgrade_schema(con)
        con.commit()
        _con = con
        return con


def _upgrade_schema(con: sqlite3.Connection) -> None:
    """幂等升级存量库：weflow_talker → peer_wxid，补齐双方字段列。

    早期 registry 只有 (display_name, weflow_talker)，即只存了对方。这里把 weflow_talker
    列改名 peer_wxid，并补 self_wxid/self_name/self_avatar/peer_name/peer_avatar 五列。
    存量 persona 的 id 不动（沿用旧值，避免破坏已存在的 data/personas/<id>/ 目录）。
    """
    cols = {r["name"] for r in con.execute("PRAGMA table_info(personas)").fetchall()}
    if "weflow_talker" in cols and "peer_wxid" not in cols:
        con.execute("ALTER TABLE personas RENAME COLUMN weflow_talker TO peer_wxid")
        cols.discard("weflow_talker")
        cols.add("peer_wxid")
    for col in ("self_wxid", "self_name", "self_avatar", "peer_wxid", "peer_name", "peer_avatar"):
        if col not in cols:
            con.execute(f"ALTER TABLE personas ADD COLUMN {col} TEXT")
    if "reply_enabled" not in cols:
        con.execute("ALTER TABLE personas ADD COLUMN reply_enabled INTEGER NOT NULL DEFAULT 0")
    if "sync_enabled" not in cols:
        con.execute("ALTER TABLE personas ADD COLUMN sync_enabled INTEGER NOT NULL DEFAULT 0")


def reset_con_for_tests() -> None:
    """测试隔离用：关闭单例连接 + 清缓存，下次访问重连（含 WEFLOW_DATA_DIR 切换后）。"""
    global _con, _cache
    with _lock:
        if _con is not None:
            _con.close()
            _con = None
        _cache = None


def _invalidate_cache() -> None:
    global _cache
    _cache = None


# ============================================================
# 读
# ============================================================


_MEMBER_FIELDS = ("self_wxid", "self_name", "self_avatar", "peer_wxid", "peer_name", "peer_avatar")


def _fallback_entry() -> dict:
    entry: dict[str, str | bool | None] = {"display_name": _FALLBACK_DISPLAY_NAME}
    for f in _MEMBER_FIELDS:
        entry[f] = None
    entry["reply_enabled"] = False
    entry["sync_enabled"] = False
    return entry


def list_all() -> dict[str, dict]:
    """返回 {persona_id: {display_name, self_*, peer_*}}，按 id 排序。

    每条含双方字段：self_wxid/self_name/self_avatar/peer_wxid/peer_name/peer_avatar。
    表为空时返回硬编码 demo 兜底（保首启体验）；一旦登记任何 persona，兜底失效。
    """
    global _cache
    if _cache is not None:
        return dict(_cache)
    con = _get_con()
    rows = con.execute(
        "SELECT id, display_name, self_wxid, self_name, self_avatar, "
        "peer_wxid, peer_name, peer_avatar, reply_enabled, sync_enabled FROM personas ORDER BY id"
    ).fetchall()
    if not rows:
        result = {_FALLBACK_ID: _fallback_entry()}
    else:
        result = {
            r["id"]: {
                "display_name": r["display_name"],
                **{f: r[f] for f in _MEMBER_FIELDS},
                "reply_enabled": bool(r["reply_enabled"]),
                "sync_enabled": bool(r["sync_enabled"]),
            }
            for r in rows
        }
    _cache = result
    return dict(result)


def get_default() -> str:
    """default persona id；表为空时返回兜底 demo。"""
    con = _get_con()
    r = con.execute("SELECT id FROM personas WHERE is_default = 1 LIMIT 1").fetchone()
    if r is not None:
        return r["id"]
    # 无显式 default：取第一个（按 id），全空则兜底 demo。
    r = con.execute("SELECT id FROM personas ORDER BY id LIMIT 1").fetchone()
    return r["id"] if r is not None else _FALLBACK_ID


def count() -> int:
    con = _get_con()
    r = con.execute("SELECT COUNT(*) AS c FROM personas").fetchone()
    return int(r["c"])


def exists(persona_id: str) -> bool:
    con = _get_con()
    r = con.execute("SELECT 1 FROM personas WHERE id = ?", (persona_id,)).fetchone()
    return r is not None


# ============================================================
# 写
# ============================================================


def upsert(
    persona_id: str,
    display_name: str,
    *,
    self_wxid: str | None = None,
    self_name: str | None = None,
    self_avatar: str | None = None,
    peer_wxid: str | None = None,
    peer_name: str | None = None,
    peer_avatar: str | None = None,
) -> None:
    """新建或更新一条 persona。双方字段的空串归一为 NULL。"""
    vals = {
        "self_wxid": self_wxid or None,
        "self_name": self_name or None,
        "self_avatar": self_avatar or None,
        "peer_wxid": peer_wxid or None,
        "peer_name": peer_name or None,
        "peer_avatar": peer_avatar or None,
    }
    con = _get_con()
    now = _now()
    with _lock:
        con.execute(
            """
            INSERT INTO personas(
                id, display_name, self_wxid, self_name, self_avatar,
                peer_wxid, peer_name, peer_avatar, is_default, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                display_name = excluded.display_name,
                self_wxid = excluded.self_wxid,
                self_name = excluded.self_name,
                self_avatar = excluded.self_avatar,
                peer_wxid = excluded.peer_wxid,
                peer_name = excluded.peer_name,
                peer_avatar = excluded.peer_avatar,
                updated_at = excluded.updated_at
            """,
            (
                persona_id,
                display_name,
                vals["self_wxid"],
                vals["self_name"],
                vals["self_avatar"],
                vals["peer_wxid"],
                vals["peer_name"],
                vals["peer_avatar"],
                now,
                now,
            ),
        )
        con.commit()
    _invalidate_cache()


def find_by_pair(self_wxid: str | None, peer_wxid: str | None) -> str | None:
    """按去重键 (self_wxid, peer_wxid) 查已登记 persona id，未命中返回 None。

    self_wxid 缺失时退回「仅按 peer_wxid 匹配」（等价旧的按对方去重口径）。
    peer_wxid 也缺失时无从去重，返回 None。
    """
    peer = peer_wxid or None
    if peer is None:
        return None
    me = self_wxid or None
    for pid, cfg in list_all().items():
        cfg = cfg or {}
        if cfg.get("peer_wxid") != peer:
            continue
        if me is None or cfg.get("self_wxid") == me:
            return pid
    return None


def set_default(persona_id: str) -> None:
    """把 persona_id 设为唯一 default（清旧标志、置新，事务内）。persona 须已存在。"""
    con = _get_con()
    now = _now()
    with _lock:
        con.execute(
            "UPDATE personas SET is_default = 0, updated_at = ? WHERE is_default = 1", (now,)
        )
        con.execute(
            "UPDATE personas SET is_default = 1, updated_at = ? WHERE id = ?", (now, persona_id)
        )
        con.commit()
    _invalidate_cache()


def set_reply_enabled(persona_id: str, enabled: bool) -> None:
    """开/关该 persona 的回复助手白名单。白名单可多选，无需互斥清零。persona 须已存在。"""
    con = _get_con()
    now = _now()
    with _lock:
        con.execute(
            "UPDATE personas SET reply_enabled = ?, updated_at = ? WHERE id = ?",
            (1 if enabled else 0, now, persona_id),
        )
        con.commit()
    _invalidate_cache()


def set_sync_enabled(persona_id: str, enabled: bool) -> None:
    """开/关该 persona 的定时增量蒸馏白名单。白名单可多选，无需互斥清零。persona 须已存在。"""
    con = _get_con()
    now = _now()
    with _lock:
        con.execute(
            "UPDATE personas SET sync_enabled = ?, updated_at = ? WHERE id = ?",
            (1 if enabled else 0, now, persona_id),
        )
        con.commit()
    _invalidate_cache()


def delete(persona_id: str) -> bool:
    """删 registry 条目（不删物理数据）。返回是否删到。"""
    con = _get_con()
    with _lock:
        cur = con.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
        con.commit()
    _invalidate_cache()
    return cur.rowcount > 0


__all__ = [
    "count",
    "delete",
    "exists",
    "find_by_pair",
    "get_default",
    "list_all",
    "reset_con_for_tests",
    "set_default",
    "set_reply_enabled",
    "set_sync_enabled",
    "upsert",
]
