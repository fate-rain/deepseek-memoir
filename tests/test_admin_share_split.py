"""管理员体系 / 分享体系解耦 + 每条分享独立。

- 管理员走 cookie（`session["admin"]`）；分享走 per-request 头 `X-Weflow-Share`。
- 核心验收：管理员 cookie 与分享头互不影响；多条分享 token 各自独立解析、互不
  覆盖；persona / 视角跟随当前请求头里的分享；吊销即失效；auth 关时维持现状。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

SHARE_HEADER = "X-Weflow-Share"


@pytest.fixture
def auth_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """把 auth.sqlite 指到 tmp，隔离 admin_tokens / shares 两表。"""
    from analyzer import auth_store

    db = tmp_path / "auth.sqlite"
    monkeypatch.setattr(auth_store, "auth_db_path", lambda: db)
    auth_store.reset_con_for_tests()
    yield auth_store
    auth_store.reset_con_for_tests()


@pytest.fixture
def enable_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "auth_enabled", lambda: True)


def _client() -> TestClient:
    from server.app import app

    return TestClient(app)


def _h(token: str) -> dict[str, str]:
    return {SHARE_HEADER: token}


def test_admin_cookie_and_share_header_independent(auth_db, enable_auth) -> None:
    """管理员 cookie 与分享头并存：带 share 头的请求 is_admin 仍 true 且 share 跟随。"""
    admin_token = auth_db.create_admin_token()
    _, share_token = auth_db.create_share(persona_id="weiwei")

    with _client() as c:
        assert c.post("/api/admin/login", json={"k": admin_token}).status_code == 200

        # 不带 share 头：admin 在，share 为空
        me1 = c.get("/api/me").json()
        assert me1["is_admin"] is True and me1["share"] is None

        # 带 share 头：admin 仍在（cookie 未被动），share 跟随（来自头）
        me2 = c.get("/api/me", headers=_h(share_token)).json()
        assert me2["is_admin"] is True
        assert me2["share"]["persona_id"] == "weiwei"


def test_shares_are_independent_per_request(auth_db, enable_auth) -> None:
    """两条分享 token 各自独立：同一 client 不同请求头解析到不同 persona，互不覆盖。"""
    _, tok_a = auth_db.create_share(persona_id="weiwei")
    _, tok_b = auth_db.create_share(persona_id="wmx")
    with _client() as c:
        a = c.get("/api/meta", headers=_h(tok_a)).json()
        b = c.get("/api/meta", headers=_h(tok_b)).json()
        assert a["persona_id"] == "weiwei"
        assert b["persona_id"] == "wmx"
        # 先 b 再 a，仍各自独立（无任何会话级覆盖）
        a2 = c.get("/api/meta", headers=_h(tok_a)).json()
        assert a2["persona_id"] == "weiwei"


def test_no_share_header_falls_back_to_default(auth_db, enable_auth) -> None:
    """带过 share 头后，不带头的请求不残留——证明分享不进会话。"""
    admin_token = auth_db.create_admin_token()
    _, share_token = auth_db.create_share(persona_id="weiwei")
    with _client() as c:
        c.post("/api/admin/login", json={"k": admin_token})
        assert c.get("/api/meta", headers=_h(share_token)).json()["persona_id"] == "weiwei"
        # admin（无 share 头）→ default persona
        assert c.get("/api/meta").json()["persona_id"] == "demo"


def test_meta_viewpoints_clamped_to_allowed(auth_db, enable_auth) -> None:
    _, share_token = auth_db.create_share(persona_id="weiwei", allowed_viewpoints=["p1"])
    with _client() as c:
        meta = c.get("/api/meta", headers=_h(share_token)).json()
        assert meta["viewpoints"] == ["p1"]
        assert meta["default_viewpoint"] == "p1"


def test_revoked_share_invalid(auth_db, enable_auth) -> None:
    share_id, share_token = auth_db.create_share(persona_id="weiwei")
    auth_db.revoke_share(share_id)
    with _client() as c:
        # open 校验失败
        assert c.post("/api/share/open", json={"s": share_token}).status_code == 401
        # 带吊销 token 的头：share 解析为 null，且 auth 开启时被守卫拦
        assert c.get("/api/me", headers=_h(share_token)).json()["share"] is None
        assert c.get("/api/meta", headers=_h(share_token)).status_code == 401


def test_admin_guard_requires_admin(auth_db, enable_auth) -> None:
    """管理端点：非管理员 401；分享头不授予管理权限；登录后放行。"""
    admin_token = auth_db.create_admin_token()
    _, share_token = auth_db.create_share(persona_id="weiwei")
    with _client() as c:
        assert c.get("/api/admin/shares").status_code == 401
        # 分享头不能换管理权限
        assert c.get("/api/admin/shares", headers=_h(share_token)).status_code == 401
        c.post("/api/admin/login", json={"k": admin_token})
        assert c.get("/api/admin/shares").status_code == 200


def test_invalid_admin_token_rejected(auth_db, enable_auth) -> None:
    with _client() as c:
        assert c.post("/api/admin/login", json={"k": "not-a-real-token"}).status_code == 401


def test_share_visitor_can_chat_meta_not_admin(auth_db, enable_auth) -> None:
    _, share_token = auth_db.create_share(persona_id="weiwei")
    with _client() as c:
        assert c.get("/api/meta", headers=_h(share_token)).status_code == 200
        assert c.get("/api/admin/shares", headers=_h(share_token)).status_code == 401
        # 完全匿名（无头无 cookie）→ 被守卫拦
        assert c.get("/api/meta").status_code == 401


def test_auth_disabled_passthrough(auth_db) -> None:
    """auth 关闭（默认）时维持现状：管理端点放行、meta 走 default persona。"""
    with _client() as c:
        assert c.get("/api/admin/shares").status_code == 200
        meta = c.get("/api/meta").json()
        assert meta["persona_id"] == "demo"
        assert meta["viewpoints"] == ["p1", "p2", "objective"]
