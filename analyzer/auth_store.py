"""data/auth.sqlite —— 管理员令牌 + 分享凭证（解耦重构后）。

两套完全独立的体系，共用本 store（都跨 persona，不进 data/personas/<id>/）：

- **管理员体系** `admin_tokens`：部署所有者的登录令牌。明文仅创建时一次性返，
  落库只存 sha256。`verify_admin_token()` 给 `server/auth.py` 做管理员登录校验。
- **分享体系** `shares`：把"一份 persona 档案"分享出去的访问凭证。一条 share 绑
  `persona_id` + `allowed_viewpoints`（视角白名单，空=全部允许，访客自选）。
  分享凭证**不是用户账号**，与管理员令牌互不相干。

线程模型：单例 `sqlite3.Connection(check_same_thread=False)` + 模块级 `_lock` 串行写。
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

from .config import settings
from .paths import auth_db_path

VALID_VIEWPOINTS = ("p1", "p2", "objective")
TOKEN_PREFIX_LEN = 6


@dataclass(frozen=True)
class AdminToken:
    id: int
    token_prefix: str
    label: str | None
    last_used_at: int | None
    revoked_at: int | None
    created_at: int


@dataclass(frozen=True)
class Share:
    id: int
    persona_id: str
    allowed_viewpoints: list[str]  # 空列表 = 全部视角允许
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
            CREATE TABLE IF NOT EXISTS admin_tokens (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                token_sha256  BLOB NOT NULL UNIQUE,
                token_prefix  TEXT NOT NULL,
                label         TEXT,
                last_used_at  INTEGER,
                revoked_at    INTEGER,
                created_at    INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS shares (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                persona_id         TEXT NOT NULL,
                allowed_viewpoints TEXT NOT NULL DEFAULT '',
                token_sha256       BLOB NOT NULL UNIQUE,
                token_prefix       TEXT NOT NULL,
                label              TEXT,
                last_used_at       INTEGER,
                revoked_at         INTEGER,
                created_at         INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_shares_persona ON shares(persona_id);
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
    if settings.secret_key:
        return settings.secret_key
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
# allowed_viewpoints 序列化
# ============================================================


def _ser_viewpoints(vps: list[str] | None) -> str:
    """规整为受控子集的 csv；None/空 → ''（表示全部允许）。"""
    if not vps:
        return ""
    bad = [v for v in vps if v not in VALID_VIEWPOINTS]
    if bad:
        raise ValueError(f"非法视角 {bad}；仅 {list(VALID_VIEWPOINTS)}")
    # 去重并按 VALID_VIEWPOINTS 顺序输出，稳定
    ordered = [v for v in VALID_VIEWPOINTS if v in set(vps)]
    return ",".join(ordered)


def _parse_viewpoints(s: str | None) -> list[str]:
    if not s:
        return []
    return [v for v in s.split(",") if v in VALID_VIEWPOINTS]


# ============================================================
# Row → dataclass
# ============================================================


def _row_to_admin_token(r: sqlite3.Row) -> AdminToken:
    return AdminToken(
        id=r["id"],
        token_prefix=r["token_prefix"],
        label=r["label"],
        last_used_at=r["last_used_at"],
        revoked_at=r["revoked_at"],
        created_at=r["created_at"],
    )


def _row_to_share(r: sqlite3.Row) -> Share:
    return Share(
        id=r["id"],
        persona_id=r["persona_id"],
        allowed_viewpoints=_parse_viewpoints(r["allowed_viewpoints"]),
        token_prefix=r["token_prefix"],
        label=r["label"],
        last_used_at=r["last_used_at"],
        revoked_at=r["revoked_at"],
        created_at=r["created_at"],
    )


# ============================================================
# 管理员令牌
# ============================================================


def create_admin_token(label: str | None = None) -> str:
    """铸造一条管理员令牌，返回明文（仅此一次）。"""
    con = get_con()
    token = generate_token()
    with _lock:
        con.execute(
            "INSERT INTO admin_tokens(token_sha256, token_prefix, label, created_at) "
            "VALUES (?, ?, ?, ?)",
            (_hash(token), _prefix(token), label, _now()),
        )
        con.commit()
    return token


def verify_admin_token(token: str) -> bool:
    """管理员登录校验：sha256 查 + 未吊销 → 更 last_used_at → True。"""
    if not token:
        return False
    con = get_con()
    with _lock:
        r = con.execute(
            "SELECT id FROM admin_tokens WHERE token_sha256 = ? AND revoked_at IS NULL",
            (_hash(token),),
        ).fetchone()
        if r is None:
            return False
        con.execute("UPDATE admin_tokens SET last_used_at = ? WHERE id = ?", (_now(), r["id"]))
        con.commit()
    return True


def list_admin_tokens() -> list[AdminToken]:
    con = get_con()
    rows = con.execute("SELECT * FROM admin_tokens ORDER BY id").fetchall()
    return [_row_to_admin_token(r) for r in rows]


def count_active_admin_tokens() -> int:
    """未吊销的管理员令牌数（init_admin idempotent 判定用）。"""
    con = get_con()
    r = con.execute("SELECT COUNT(*) AS c FROM admin_tokens WHERE revoked_at IS NULL").fetchone()
    return r["c"]


def revoke_admin_token(token_id: int) -> bool:
    con = get_con()
    with _lock:
        cur = con.execute(
            "UPDATE admin_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_now(), token_id),
        )
        con.commit()
    return cur.rowcount > 0


def revoke_all_admin_tokens() -> int:
    """吊销所有未吊销管理员令牌，返回条数（init_admin --reset 用）。"""
    con = get_con()
    with _lock:
        cur = con.execute(
            "UPDATE admin_tokens SET revoked_at = ? WHERE revoked_at IS NULL",
            (_now(),),
        )
        con.commit()
    return cur.rowcount


# ============================================================
# 分享凭证
# ============================================================


def create_share(
    *,
    persona_id: str,
    allowed_viewpoints: list[str] | None = None,
    label: str | None = None,
) -> tuple[int, str]:
    """新建一条分享凭证，返回 `(share_id, 明文 token)`，明文仅此一次。"""
    if not persona_id:
        raise ValueError("persona_id 不能为空")
    vps = _ser_viewpoints(allowed_viewpoints)
    con = get_con()
    token = generate_token()
    now = _now()
    with _lock:
        cur = con.execute(
            "INSERT INTO shares(persona_id, allowed_viewpoints, token_sha256, token_prefix, "
            "label, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (persona_id, vps, _hash(token), _prefix(token), label, now),
        )
        share_id = cur.lastrowid
        con.commit()
    return share_id, token


def verify_share(token: str) -> Share | None:
    """`/api/share/open` 用：sha256 查 + 未吊销 → 更 last_used_at → 返 Share。"""
    if not token:
        return None
    con = get_con()
    with _lock:
        r = con.execute(
            "SELECT * FROM shares WHERE token_sha256 = ? AND revoked_at IS NULL",
            (_hash(token),),
        ).fetchone()
        if r is None:
            return None
        con.execute("UPDATE shares SET last_used_at = ? WHERE id = ?", (_now(), r["id"]))
        con.commit()
        return _row_to_share(r)


def peek_share(token: str) -> Share | None:
    """只读解析：sha256 查 + 未吊销 → 返 Share，**不**更新 last_used_at。

    给 `server/auth.py` 每请求解析当前分享用（避免每次 chat/meta 都写库）。
    """
    if not token:
        return None
    con = get_con()
    r = con.execute(
        "SELECT * FROM shares WHERE token_sha256 = ? AND revoked_at IS NULL",
        (_hash(token),),
    ).fetchone()
    return _row_to_share(r) if r else None


def get_share(share_id: int) -> Share | None:
    """按 id 取 share（含已吊销，吊销态由调用方判断）。"""
    con = get_con()
    r = con.execute("SELECT * FROM shares WHERE id = ?", (share_id,)).fetchone()
    return _row_to_share(r) if r else None


def list_shares(persona_id: str | None = None) -> list[Share]:
    con = get_con()
    if persona_id:
        rows = con.execute(
            "SELECT * FROM shares WHERE persona_id = ? ORDER BY id DESC", (persona_id,)
        ).fetchall()
    else:
        rows = con.execute("SELECT * FROM shares ORDER BY id DESC").fetchall()
    return [_row_to_share(r) for r in rows]


def revoke_share(share_id: int) -> bool:
    con = get_con()
    with _lock:
        cur = con.execute(
            "UPDATE shares SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_now(), share_id),
        )
        con.commit()
    return cur.rowcount > 0
