"""data/auth.sqlite —— 链接 token 认证 + 用户/角色管理（P3-1）。

为什么单独一个 store：
- 账号系统**跨 persona**，不进 `data/personas/<id>/`
- token 仅存 sha256 BLOB（明文只在创建时一次性返）；前缀 6 位用于 admin UI 辨识
- 提供 `verify_token()` 给 `server/auth.py` 做登录校验
- 提供 admin CRUD 给 `server/app.py` 的 `/api/admin/*` 端点

线程模型：单例 `sqlite3.Connection(check_same_thread=False)` + 模块级 `_lock` 串行写。
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any

from .paths import auth_db_path

VALID_ROLES = {"host", "party", "viewer"}
TOKEN_PREFIX_LEN = 6


@dataclass(frozen=True)
class User:
    id: int
    persona_id: str
    role: str
    member_id: str | None
    display_name: str
    disabled_at: int | None
    created_at: int
    updated_at: int


@dataclass(frozen=True)
class Token:
    id: int
    user_id: int
    token_prefix: str
    label: str | None
    last_used_at: int | None
    revoked_at: int | None
    created_at: int


# ============================================================
# 单例连接
# ============================================================

_con: sqlite3.Connection | None = None
_lock = threading.Lock()


def _now() -> int:
    return int(time.time())


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _prefix(token: str) -> str:
    return token[:TOKEN_PREFIX_LEN]


def generate_token() -> str:
    """生成 32 字节 url-safe token 明文。"""
    return secrets.token_urlsafe(32)


def get_con() -> sqlite3.Connection:
    """单例连接 + idempotent 建表。"""
    global _con
    if _con is not None:
        return _con
    with _lock:
        if _con is not None:
            return _con
        path = auth_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                persona_id    TEXT NOT NULL,
                role          TEXT NOT NULL CHECK (role IN ('host','party','viewer')),
                member_id     TEXT,
                display_name  TEXT NOT NULL,
                disabled_at   INTEGER,
                created_at    INTEGER NOT NULL,
                updated_at    INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tokens (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_sha256  BLOB NOT NULL UNIQUE,
                token_prefix  TEXT NOT NULL,
                label         TEXT,
                last_used_at  INTEGER,
                revoked_at    INTEGER,
                created_at    INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(user_id);
            CREATE TABLE IF NOT EXISTS meta (
                key    TEXT PRIMARY KEY,
                value  TEXT NOT NULL
            );
            """
        )
        con.commit()
        _con = con
        return con


def get_or_create_secret_key() -> str:
    """会话签名密钥；存 `meta(key='session_secret')`，首次启动随机生成并落库。

    优先读 env `WEFLOW_SECRET_KEY`（生产环境推荐显式注入）；
    缺省则用 sqlite 持久化的随机值，保证重启不踢用户下线。
    """
    import os

    env = os.environ.get("WEFLOW_SECRET_KEY")
    if env:
        return env
    con = get_con()
    with _lock:
        r = con.execute("SELECT value FROM meta WHERE key = 'session_secret'").fetchone()
        if r is not None:
            return r["value"]
        secret = secrets.token_urlsafe(48)
        con.execute("INSERT INTO meta(key, value) VALUES ('session_secret', ?)", (secret,))
        con.commit()
    return secret


def reset_con_for_tests() -> None:
    """测试隔离用：关闭单例连接，下次 get_con() 重连（含 WEFLOW_DATA_DIR 切换后）。"""
    global _con
    with _lock:
        if _con is not None:
            _con.close()
            _con = None


# ============================================================
# 校验
# ============================================================


def _validate(role: str, member_id: str | None) -> None:
    if role not in VALID_ROLES:
        raise ValueError(f"role 必须是 {sorted(VALID_ROLES)} 之一，收到 {role!r}")
    if role == "party" and not member_id:
        raise ValueError("party 角色必须填 member_id")
    if role == "viewer" and member_id:
        raise ValueError("viewer 角色不允许填 member_id")


# ============================================================
# Row → dataclass
# ============================================================


def _row_to_user(r: sqlite3.Row) -> User:
    return User(
        id=r["id"],
        persona_id=r["persona_id"],
        role=r["role"],
        member_id=r["member_id"],
        display_name=r["display_name"],
        disabled_at=r["disabled_at"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _row_to_token(r: sqlite3.Row) -> Token:
    return Token(
        id=r["id"],
        user_id=r["user_id"],
        token_prefix=r["token_prefix"],
        label=r["label"],
        last_used_at=r["last_used_at"],
        revoked_at=r["revoked_at"],
        created_at=r["created_at"],
    )


# ============================================================
# Users CRUD
# ============================================================


def create_user(
    *,
    persona_id: str,
    role: str,
    display_name: str,
    member_id: str | None = None,
    token_label: str | None = None,
) -> tuple[int, str]:
    """新建用户 + 一条 token；返回 `(user_id, 明文 token)`，明文仅此一次。"""
    _validate(role, member_id)
    if not display_name:
        raise ValueError("display_name 不能为空")
    con = get_con()
    now = _now()
    token = generate_token()
    with _lock:
        cur = con.execute(
            "INSERT INTO users(persona_id, role, member_id, display_name, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (persona_id, role, member_id, display_name, now, now),
        )
        user_id = cur.lastrowid
        con.execute(
            "INSERT INTO tokens(user_id, token_sha256, token_prefix, label, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, _hash(token), _prefix(token), token_label, now),
        )
        con.commit()
    return user_id, token


def update_user(user_id: int, **fields: Any) -> bool:
    """允许改：`display_name | role | member_id | disabled_at`。

    `persona_id` **不允许**改（防止 cookie 飘到错误 persona）。
    """
    allowed = {"display_name", "role", "member_id", "disabled_at"}
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"不允许修改字段：{sorted(bad)}（仅 {sorted(allowed)}）")
    if not fields:
        return False
    con = get_con()
    row = con.execute("SELECT role, member_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return False
    if "role" in fields or "member_id" in fields:
        new_role = fields.get("role", row["role"])
        new_member = fields.get("member_id", row["member_id"])
        _validate(new_role, new_member)
    sets = ", ".join(f"{k} = ?" for k in fields) + ", updated_at = ?"
    args = [*fields.values(), _now(), user_id]
    with _lock:
        cur = con.execute(f"UPDATE users SET {sets} WHERE id = ?", args)
        con.commit()
    return cur.rowcount > 0


def delete_user(user_id: int) -> bool:
    """硬删（cascade 删 tokens）。"""
    con = get_con()
    with _lock:
        cur = con.execute("DELETE FROM users WHERE id = ?", (user_id,))
        con.commit()
    return cur.rowcount > 0


def get_user(user_id: int) -> User | None:
    con = get_con()
    r = con.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_user(r) if r else None


def list_users() -> list[User]:
    con = get_con()
    rows = con.execute("SELECT * FROM users ORDER BY id").fetchall()
    return [_row_to_user(r) for r in rows]


def count_hosts() -> int:
    """统计所有 host 用户（含已 disabled 的，用于 init_admin idempotent 判定）。"""
    con = get_con()
    r = con.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'host'").fetchone()
    return r["c"]


# ============================================================
# Tokens CRUD
# ============================================================


def add_token(user_id: int, label: str | None = None) -> str:
    """给已有用户加一条 token，返回明文（仅此一次）。"""
    con = get_con()
    if con.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise ValueError(f"用户 {user_id} 不存在")
    token = generate_token()
    with _lock:
        con.execute(
            "INSERT INTO tokens(user_id, token_sha256, token_prefix, label, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, _hash(token), _prefix(token), label, _now()),
        )
        con.commit()
    return token


def revoke_token(token_id: int) -> bool:
    con = get_con()
    with _lock:
        cur = con.execute(
            "UPDATE tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_now(), token_id),
        )
        con.commit()
    return cur.rowcount > 0


def revoke_user_tokens(user_id: int) -> int:
    """吊销该用户所有未吊销 token，返回吊销条数。"""
    con = get_con()
    with _lock:
        cur = con.execute(
            "UPDATE tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (_now(), user_id),
        )
        con.commit()
    return cur.rowcount


def list_tokens(user_id: int) -> list[Token]:
    con = get_con()
    rows = con.execute("SELECT * FROM tokens WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
    return [_row_to_token(r) for r in rows]


def count_active_tokens(user_id: int) -> int:
    con = get_con()
    r = con.execute(
        "SELECT COUNT(*) AS c FROM tokens WHERE user_id = ? AND revoked_at IS NULL",
        (user_id,),
    ).fetchone()
    return r["c"]


# ============================================================
# 登录校验（给 server/auth.py 用）
# ============================================================


def verify_token(token: str) -> User | None:
    """`/api/login` 用：sha256 查 → 校验 revoked + user.disabled → 更 last_used_at → 返身份。

    校验失败一律返回 None（不区分原因，避免给攻击者侧信道）。
    """
    if not token:
        return None
    con = get_con()
    with _lock:
        r = con.execute(
            """
            SELECT t.id AS token_id, u.*
            FROM tokens t JOIN users u ON u.id = t.user_id
            WHERE t.token_sha256 = ? AND t.revoked_at IS NULL
            """,
            (_hash(token),),
        ).fetchone()
        if r is None:
            return None
        if r["disabled_at"] is not None:
            return None
        con.execute(
            "UPDATE tokens SET last_used_at = ? WHERE id = ?",
            (_now(), r["token_id"]),
        )
        con.commit()
        return _row_to_user(r)
