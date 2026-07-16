"""关系全景顾问多会话历史存储层（server/chat_history.py）测试。"""

from __future__ import annotations

from typing import ClassVar

import analyzer.paths as paths
import server.chat_history as ch


def _iso(monkeypatch, tmp_path) -> None:
    """把 persona_dir 指到 tmp_path 并清连接单例，避免跨用例串库。"""
    monkeypatch.setattr(paths, "persona_dir", lambda pid, **k: tmp_path / pid)
    ch._cons.clear()
    ch._locks.clear()


def test_create_and_get_roundtrip(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    tid = ch.create_thread("demo", "admin", viewpoint="objective")
    assert isinstance(tid, int) and tid > 0
    msgs = [
        {"role": "user", "content": "她最近为什么冷淡"},
        {"role": "assistant", "content": "从近期看…", "reasoning_content": "思考"},
    ]
    ch.overwrite_messages("demo", "admin", tid, msgs)
    got = ch.get_thread("demo", "admin", tid)
    assert got is not None
    assert got["messages"] == msgs
    assert got["viewpoint"] == "objective"
    # 标题由首条用户提问补上
    assert got["title"] == "她最近为什么冷淡"


def test_title_only_set_once(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    tid = ch.create_thread("demo", "admin", viewpoint="p1")
    ch.overwrite_messages("demo", "admin", tid, [{"role": "user", "content": "第一句"}])
    ch.rename_thread("demo", "admin", tid, "我的自定义标题")
    # 再次覆写不应冲掉已有标题
    ch.overwrite_messages(
        "demo",
        "admin",
        tid,
        [{"role": "user", "content": "第一句"}, {"role": "user", "content": "第二句"}],
    )
    assert ch.get_thread("demo", "admin", tid)["title"] == "我的自定义标题"


def test_owner_isolation(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    tid = ch.create_thread("demo", "admin", viewpoint="objective")
    ch.overwrite_messages("demo", "admin", tid, [{"role": "user", "content": "秘密策略"}])
    # 另一个 owner 读不到
    assert ch.get_thread("demo", "share:7", tid) is None
    assert ch.list_threads("demo", "share:7")["threads"] == []
    # 越权改名 / 删除都不命中
    assert ch.rename_thread("demo", "share:7", tid, "x") is False
    assert ch.delete_thread("demo", "share:7", tid) is False
    # 本人仍在
    assert ch.get_thread("demo", "admin", tid) is not None


def test_list_pagination_newest_first(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    ids = [ch.create_thread("demo", "admin", viewpoint="objective") for _ in range(5)]
    page1 = ch.list_threads("demo", "admin", limit=2)
    assert [t["id"] for t in page1["threads"]] == [ids[4], ids[3]]  # 新→旧
    assert page1["next_cursor"] is not None
    page2 = ch.list_threads("demo", "admin", limit=2, before=page1["next_cursor"])
    assert [t["id"] for t in page2["threads"]] == [ids[2], ids[1]]


def test_delete_removes_thread(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    tid = ch.create_thread("demo", "admin", viewpoint="objective")
    assert ch.delete_thread("demo", "admin", tid) is True
    assert ch.get_thread("demo", "admin", tid) is None


def test_missing_db_returns_empty(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    assert ch.list_threads("nobody", "admin") == {"threads": [], "next_cursor": None}
    assert ch.get_thread("nobody", "admin", 999) is None


# ============================================================
# 端点接线（/api/chat/threads CRUD + owner 隔离）
# ============================================================


def test_chat_threads_crud_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    _iso(monkeypatch, tmp_path)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "_resolve_persona", lambda request: "demo")

    with TestClient(app_mod.app) as client:
        tid = client.post(
            "/api/chat/threads", json={"viewpoint": "objective", "title": "初标题"}
        ).json()["id"]
        assert [t["id"] for t in client.get("/api/chat/threads").json()["threads"]] == [tid]
        got = client.get(f"/api/chat/threads/{tid}").json()
        assert got["messages"] == [] and got["viewpoint"] == "objective"
        assert client.patch(f"/api/chat/threads/{tid}", json={"title": "新名"}).status_code == 200
        assert client.get(f"/api/chat/threads/{tid}").json()["title"] == "新名"
        assert client.delete(f"/api/chat/threads/{tid}").status_code == 200
        assert client.get(f"/api/chat/threads/{tid}").status_code == 404


def test_chat_threads_owner_isolation_endpoint(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    _iso(monkeypatch, tmp_path)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "_resolve_persona", lambda request: "demo")

    with TestClient(app_mod.app) as client:
        # 无分享头 → owner="admin" 建一条
        tid = client.post("/api/chat/threads", json={"viewpoint": "objective"}).json()["id"]

        # 切成分享身份（owner="share:1"）→ 读不到 admin 的会话
        class _Share:
            id = 1
            allowed_viewpoints: ClassVar[list[str]] = []

        monkeypatch.setattr(app_mod.auth_module, "current_share", lambda request: _Share())
        assert client.get("/api/chat/threads").json()["threads"] == []
        assert client.get(f"/api/chat/threads/{tid}").status_code == 404
        assert client.delete(f"/api/chat/threads/{tid}").status_code == 404
