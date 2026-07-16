"""管理员多 persona 切换：/api/personas 列就绪档案 + /api/persona 切换。

核心验收：
- 只列已就绪（有 l5.md）的 persona；管理员得完整列表，非管理员只得 current。
- 切换写 session、meta 跟随；切未就绪 / 未知 persona 被拒。
- 非管理员无权切换（403）。
- 分享视图优先级最高：即便管理员选了别的 persona，带 share 头仍锁死 share.persona_id。
- session 里的 persona 失效（yaml 删除）时静默回退 default。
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
def ready_data(tmp_persona_dir, monkeypatch: pytest.MonkeyPatch):
    """DATA_DIR 指到 tmp，registry 登记 demo/weiwei/wmx，并把 demo+weiwei 标记就绪（l5.md）。

    wmx 登记但不写 l5.md（故意不就绪）。registry 落到同一 tmp data_dir。
    """
    from analyzer import paths as paths_mod
    from analyzer import personas_store

    data_dir = tmp_persona_dir.parent.parent  # tmp_path/data
    monkeypatch.setattr(paths_mod, "DATA_DIR", data_dir)
    # personas_store 读它自己持有的 settings（import 期绑定的原始单例），指到同一 tmp。
    monkeypatch.setattr(personas_store.settings, "data_dir", data_dir)
    personas_store.reset_con_for_tests()
    personas_store.upsert("demo", "示例对象")
    personas_store.upsert("weiwei", "薇薇薇")
    personas_store.upsert("wmx", "王某某")
    personas_store.set_default("demo")

    (tmp_persona_dir / "l5.md").write_text("# demo L5", encoding="utf-8")
    weiwei = data_dir / "personas" / "weiwei"
    weiwei.mkdir(parents=True, exist_ok=True)
    (weiwei / "l5.md").write_text("# weiwei L5", encoding="utf-8")
    yield data_dir
    personas_store.reset_con_for_tests()


def _client() -> TestClient:
    from server.app import app

    return TestClient(app)


def _h(token: str) -> dict[str, str]:
    return {SHARE_HEADER: token}


def _login(c: TestClient, auth_db) -> None:
    token = auth_db.create_admin_token()
    assert c.post("/api/admin/login", json={"k": token}).status_code == 200


def test_admin_lists_only_ready_personas(auth_db, ready_data) -> None:
    with _client() as c:
        _login(c, auth_db)
        d = c.get("/api/personas").json()
        ids = {p["id"] for p in d["personas"]}
        assert ids == {"demo", "weiwei"}  # wmx/lzg/xsl 无 l5 → 不入列
        assert d["current"] == "demo"  # 默认 persona


def test_admin_switch_persona_meta_follows(auth_db, ready_data) -> None:
    with _client() as c:
        _login(c, auth_db)
        r = c.post("/api/persona", json={"id": "weiwei"})
        assert r.status_code == 200 and r.json()["persona_id"] == "weiwei"
        # meta 与 personas.current 都跟随
        assert c.get("/api/meta").json()["persona_id"] == "weiwei"
        assert c.get("/api/personas").json()["current"] == "weiwei"


def test_switch_unready_or_unknown_rejected(auth_db, ready_data) -> None:
    with _client() as c:
        _login(c, auth_db)
        assert c.post("/api/persona", json={"id": "wmx"}).status_code == 400  # 未就绪
        assert c.post("/api/persona", json={"id": "nope"}).status_code == 400  # 未知
        # 被拒后 current 未变
        assert c.get("/api/personas").json()["current"] == "demo"


def test_non_admin_cannot_switch(auth_db, ready_data) -> None:
    """auth 关闭 + 未登录：非管理员切换 403，列表只得 current。"""
    with _client() as c:
        assert c.post("/api/persona", json={"id": "weiwei"}).status_code == 403
        d = c.get("/api/personas").json()
        assert d["personas"] == []
        assert d["current"] == "demo"


@pytest.fixture
def enable_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    import server.auth as auth_mod

    monkeypatch.setattr(auth_mod, "auth_enabled", lambda: True)


def test_share_view_locked_despite_admin_selection(auth_db, ready_data, enable_auth) -> None:
    """分享优先级最高：管理员选了 weiwei，但带 share 头的请求仍锁死 share.persona_id。"""
    _, share_tok = auth_db.create_share(persona_id="demo")
    with _client() as c:
        _login(c, auth_db)
        c.post("/api/persona", json={"id": "weiwei"})
        # 无 share 头 → 跟随管理员选择
        assert c.get("/api/meta").json()["persona_id"] == "weiwei"
        # 带 share 头 → share 分支优先
        assert c.get("/api/meta", headers=_h(share_tok)).json()["persona_id"] == "demo"


def test_invalid_session_persona_falls_back_to_default(
    auth_db, ready_data, monkeypatch: pytest.MonkeyPatch
) -> None:
    """session 里的 persona 从 yaml 删除后，_resolve_persona 静默回退 default。"""
    with _client() as c:
        _login(c, auth_db)
        c.post("/api/persona", json={"id": "weiwei"})
        assert c.get("/api/meta").json()["persona_id"] == "weiwei"
        # 模拟 weiwei 从 personas.yaml 删除
        monkeypatch.setattr(
            "server.app.load_personas", lambda: {"demo": {"display_name": "示例对象"}}
        )
        assert c.get("/api/meta").json()["persona_id"] == "demo"


# ============================================================
# WEFLOW_HIDDEN_PERSONAS：prod 隐藏示例对象（demo）
# ============================================================


@pytest.fixture
def hide_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 demo 加进隐藏名单（等价 prod 的 WEFLOW_HIDDEN_PERSONAS=demo）。"""
    from analyzer import paths as paths_mod

    monkeypatch.setattr(paths_mod.settings, "hidden_personas", "demo")


def test_ready_personas_excludes_hidden(auth_db, ready_data, hide_demo) -> None:
    """隐藏 demo 后，/api/personas 列表不含 demo（weiwei 仍在）。"""
    with _client() as c:
        _login(c, auth_db)
        ids = {p["id"] for p in c.get("/api/personas").json()["personas"]}
        assert ids == {"weiwei"}


def test_default_hidden_falls_back_to_first_visible(auth_db, ready_data, hide_demo) -> None:
    """default=demo 被隐藏 + weiwei 可见就绪 → 回退到第一个可见 persona。"""
    with _client() as c:
        _login(c, auth_db)
        assert c.get("/api/meta").json()["persona_id"] == "weiwei"


def test_all_hidden_returns_empty_sentinel(
    auth_db, ready_data, monkeypatch: pytest.MonkeyPatch
) -> None:
    """demo + weiwei 全隐藏 → 无可见档案，persona_id 为空哨兵，display_name 中性占位。"""
    from analyzer import paths as paths_mod

    monkeypatch.setattr(paths_mod.settings, "hidden_personas", "demo,weiwei")
    with _client() as c:
        _login(c, auth_db)
        m = c.get("/api/meta").json()
        assert m["persona_id"] == ""
        assert m["display_name"] == "（暂无档案）"
        assert m["has_l5"] is False


def test_admin_selected_hidden_persona_ignored(
    auth_db, ready_data, monkeypatch: pytest.MonkeyPatch
) -> None:
    """管理员 session 残留选中 demo，随后 demo 被隐藏 → 无视该选择，回退到可见 persona。"""
    from analyzer import paths as paths_mod

    with _client() as c:
        _login(c, auth_db)
        # 隐藏前先把 session 选到 demo
        assert c.post("/api/persona", json={"id": "demo"}).status_code == 200
        assert c.get("/api/meta").json()["persona_id"] == "demo"
        # 隐藏 demo 后，选中被无视，回退到 weiwei
        monkeypatch.setattr(paths_mod.settings, "hidden_personas", "demo")
        assert c.get("/api/meta").json()["persona_id"] == "weiwei"


def test_share_bound_hidden_persona_still_served(
    auth_db, ready_data, hide_demo, enable_auth
) -> None:
    """分享绑定 demo（被隐藏）→ 分享分支优先，仍锁死并放行 demo。"""
    _, share_tok = auth_db.create_share(persona_id="demo")
    with _client() as c:
        assert c.get("/api/meta", headers=_h(share_tok)).json()["persona_id"] == "demo"
