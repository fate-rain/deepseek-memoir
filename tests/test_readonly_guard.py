"""WEFLOW_DEMO_READONLY 只读守卫：公开演示站禁管理/流水线写、放行 chat/读。"""

from __future__ import annotations

import pytest


def _client():
    from fastapi.testclient import TestClient

    from server.app import app

    return TestClient(app)


def test_readonly_blocks_admin_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """只读开启时，管理写端点（建分享）返 403，不进 handler。"""
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "demo_readonly", lambda: True)
    with _client() as c:
        r = c.post("/api/admin/shares", json={})
        assert r.status_code == 403
        assert "只读" in r.json()["detail"]


def test_readonly_blocks_pipeline_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """只读开启时，触发流水线（烧钱）返 403。"""
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "demo_readonly", lambda: True)
    with _client() as c:
        r = c.post("/api/pipeline/runs", json={})
        assert r.status_code == 403


def test_readonly_allows_chat_and_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """只读开启时，chat（POST）与管理读（GET）都不被守卫拦（非 403）。"""
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "demo_readonly", lambda: True)
    with _client() as c:
        # 空 body → 422 校验失败，但关键是没被守卫的 403 拦下
        assert c.post("/api/chat", json={}).status_code != 403
        # GET 是读，不在禁写范围
        assert c.get("/api/admin/shares").status_code != 403


def test_readonly_off_does_not_block_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认（只读关闭）时，管理写端点不被守卫拦（走正常 handler，非 403）。"""
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "demo_readonly", lambda: False)
    with _client() as c:
        # 空 body → 422，但不应是守卫的 403
        assert c.post("/api/admin/shares", json={}).status_code != 403
