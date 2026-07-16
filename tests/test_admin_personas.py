"""测试 server.admin_personas：persona registry CRUD + 语料上传。

auth 默认关闭，端点无需登录即可命中（本地 dev 语义）。registry + DATA_DIR 都隔离到 tmp。
"""

from __future__ import annotations

import io
import json
import re

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def api(tmp_persona_dir, monkeypatch: pytest.MonkeyPatch):
    """DATA_DIR + registry 同指 tmp，返回 (TestClient, personas_store)。

    显式关 auth / demo_readonly：本机 suite 里 test_config 调 reload_settings() 可能
    泄漏鉴权态，这里强制关闭使端点测试确定命中（本地单用户语义）。
    """
    from analyzer import paths as paths_mod
    from analyzer import personas_store
    from server import auth as auth_mod

    monkeypatch.setattr(auth_mod, "auth_enabled", lambda: False)
    monkeypatch.setattr(auth_mod, "demo_readonly", lambda: False)

    data_dir = tmp_persona_dir.parent.parent
    monkeypatch.setattr(paths_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(personas_store.settings, "data_dir", data_dir)
    personas_store.reset_con_for_tests()

    from server.app import app

    with TestClient(app) as c:
        yield c, personas_store
    personas_store.reset_con_for_tests()


def test_list_empty_returns_demo_fallback(api) -> None:
    c, _ = api
    r = c.get("/api/admin/personas")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["id"] == "demo"
    assert data[0]["is_default"] is True  # 空库 default 兜底 demo


def test_create_persona(api) -> None:
    c, store = api
    r = c.post("/api/admin/personas", json={"id": "weiwei", "display_name": "薇薇薇"})
    assert r.status_code == 201
    body = r.json()
    assert body["id"] == "weiwei"
    assert body["is_default"] is True  # 首条真实登记自动设默认
    assert store.exists("weiwei")


def test_create_rejects_bad_id(api) -> None:
    c, _ = api
    r = c.post("/api/admin/personas", json={"id": "Bad Id!", "display_name": "x"})
    assert r.status_code == 400


def test_create_rejects_duplicate(api) -> None:
    c, store = api
    store.upsert("weiwei", "薇")
    r = c.post("/api/admin/personas", json={"id": "weiwei", "display_name": "薇薇"})
    assert r.status_code == 409


def test_update_persona(api) -> None:
    c, store = api
    store.upsert("weiwei", "薇")
    r = c.patch(
        "/api/admin/personas/weiwei",
        json={"display_name": "薇薇薇 & 我", "peer_wxid": "wxid_abc", "self_wxid": "wxid_me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["peer_wxid"] == "wxid_abc"
    assert body["self_wxid"] == "wxid_me"
    assert store.list_all()["weiwei"]["display_name"] == "薇薇薇 & 我"


def test_update_missing_404(api) -> None:
    c, _ = api
    r = c.patch("/api/admin/personas/nope", json={"display_name": "x"})
    assert r.status_code == 404


def test_set_default(api) -> None:
    c, store = api
    store.upsert("a", "A")
    store.upsert("b", "B")
    r = c.post("/api/admin/personas/b/default")
    assert r.status_code == 200
    assert store.get_default() == "b"


def test_reply_enabled_defaults_false_in_detail(api) -> None:
    c, store = api
    store.upsert("a", "A", peer_wxid="wxid_a")
    r = c.get("/api/admin/personas")
    assert r.status_code == 200
    detail = next(d for d in r.json() if d["id"] == "a")
    assert detail["reply_enabled"] is False


def test_set_reply_enabled_toggle(api) -> None:
    c, store = api
    store.upsert("a", "A", peer_wxid="wxid_a")
    r = c.post("/api/admin/personas/a/reply-enabled", json={"enabled": True})
    assert r.status_code == 200
    assert r.json()["reply_enabled"] is True
    assert store.list_all()["a"]["reply_enabled"] is True
    r = c.post("/api/admin/personas/a/reply-enabled", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["reply_enabled"] is False


def test_set_reply_enabled_missing_404(api) -> None:
    c, _ = api
    r = c.post("/api/admin/personas/nope/reply-enabled", json={"enabled": True})
    assert r.status_code == 404


def test_sync_enabled_defaults_false_in_detail(api) -> None:
    c, store = api
    store.upsert("a", "A", peer_wxid="wxid_a")
    r = c.get("/api/admin/personas")
    assert r.status_code == 200
    detail = next(d for d in r.json() if d["id"] == "a")
    assert detail["sync_enabled"] is False


def test_set_sync_enabled_toggle(api) -> None:
    c, store = api
    store.upsert("a", "A", peer_wxid="wxid_a")
    r = c.post("/api/admin/personas/a/sync-enabled", json={"enabled": True})
    assert r.status_code == 200
    assert r.json()["sync_enabled"] is True
    assert store.list_all()["a"]["sync_enabled"] is True
    r = c.post("/api/admin/personas/a/sync-enabled", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["sync_enabled"] is False


def test_set_sync_enabled_missing_404(api) -> None:
    c, _ = api
    r = c.post("/api/admin/personas/nope/sync-enabled", json={"enabled": True})
    assert r.status_code == 404


def test_delete_persona_keeps_data(api, tmp_persona_dir) -> None:
    c, store = api
    store.upsert("demo", "示例对象")
    # demo 物理目录（tmp_persona_dir）在，删 registry 不应动它
    r = c.delete("/api/admin/personas/demo")
    assert r.status_code == 204
    assert not store.exists("demo")
    assert tmp_persona_dir.exists()  # 物理数据保留


def test_delete_missing_404(api) -> None:
    c, _ = api
    r = c.delete("/api/admin/personas/nope")
    assert r.status_code == 404


# ============================================================
# 上传原始语料
# ============================================================


def _jsonl(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


_HEADER = '{"_type": "header", "version": "1.0"}'
_MSG = '{"_type": "message", "timestamp": 1740787200, "content": "hi"}'


def test_upload_raws_ok(api) -> None:
    c, store = api
    store.upsert("weiwei", "薇")
    files = {"file": ("full_x.jsonl", io.BytesIO(_jsonl(_HEADER, _MSG)), "application/json")}
    r = c.post("/api/admin/personas/weiwei/raws", files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["n_lines"] == 2
    assert body["filename"].startswith("full_")
    # 落盘校验
    from analyzer.paths import raws_dir

    written = list(raws_dir("weiwei").glob("full_*.jsonl"))
    assert len(written) == 1


def test_upload_missing_persona_404(api) -> None:
    c, _ = api
    files = {"file": ("f.jsonl", io.BytesIO(_jsonl(_HEADER, _MSG)), "application/json")}
    r = c.post("/api/admin/personas/nope/raws", files=files)
    assert r.status_code == 404


def test_upload_rejects_no_header(api) -> None:
    c, store = api
    store.upsert("weiwei", "薇")
    files = {"file": ("f.jsonl", io.BytesIO(_jsonl(_MSG)), "application/json")}
    r = c.post("/api/admin/personas/weiwei/raws", files=files)
    assert r.status_code == 400
    assert "header" in r.json()["detail"]


def test_upload_rejects_bad_json(api) -> None:
    c, store = api
    store.upsert("weiwei", "薇")
    files = {"file": ("f.jsonl", io.BytesIO(b"not json\n"), "application/json")}
    r = c.post("/api/admin/personas/weiwei/raws", files=files)
    assert r.status_code == 400


def test_upload_replaces_old_full(api) -> None:
    """约定每 persona 仅一份 full_*.jsonl，二次上传应替换而非并存。"""
    c, store = api
    store.upsert("weiwei", "薇")
    from analyzer.paths import raws_dir

    old = raws_dir("weiwei") / "full_old.jsonl"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("stale\n", encoding="utf-8")

    files = {"file": ("f.jsonl", io.BytesIO(_jsonl(_HEADER, _MSG)), "application/json")}
    r = c.post("/api/admin/personas/weiwei/raws", files=files)
    assert r.status_code == 200
    remaining = list(raws_dir("weiwei").glob("full_*.jsonl"))
    assert len(remaining) == 1
    assert remaining[0].name != "full_old.jsonl"


# ============================================================
# 上传语料自动解析（POST /parse）
# ============================================================


def _private_chat(
    *,
    owner: str = "wxid_owner",
    other: str = "wxid_other",
    name: str = "徐顺丽",
    self_name: str = "成雨",
    self_member_name: str = "我",
    chat_type: str = "private",
    n_msg: int = 2,
) -> bytes:
    """构造一份私聊语料。owner 的 member 名默认是微信占位「我」，但其消息行带真实
    昵称 self_name（成雨）——模拟真实导出，parse 应从消息流把「我」还原为真名。
    """
    rows = [
        {"_type": "header", "meta": {"name": name, "type": chat_type, "ownerId": owner}},
        {"_type": "member", "platformId": owner, "accountName": self_member_name},
        {"_type": "member", "platformId": other, "accountName": name},
    ]
    for i in range(n_msg):
        is_owner = i % 2 == 1
        rows.append(
            {
                "_type": "message",
                "sender": owner if is_owner else other,
                "accountName": self_name if is_owner else name,
                "timestamp": 1779023775 + i * 86400,
                "type": 0,
                "content": f"m{i}",
            }
        )
    return ("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n").encode("utf-8")


def _parse(c, data: bytes):
    files = {"file": ("full.jsonl", io.BytesIO(data), "application/json")}
    return c.post("/api/admin/personas/parse", files=files)


def test_parse_ok(api) -> None:
    c, _ = api
    r = _parse(c, _private_chat())
    assert r.status_code == 200
    body = r.json()
    assert body["suggested_id"].startswith("p_")  # 双方 wxid 哈希
    assert body["display_name"] == "徐顺丽 & 成雨"  # 对方 & 本人（占位「我」已还原真名）
    assert body["self_wxid"] == "wxid_owner"
    assert body["self_name"] == "成雨"  # member 表是占位「我」，从消息流还原
    assert body["self_identified"] is True
    assert body["peer_wxid"] == "wxid_other"
    assert body["peer_name"] == "徐顺丽"
    assert body["n_messages"] == 2
    assert body["date_range"]  # 有日期范围
    assert body["existing"] is None


def test_parse_dedup_hits_existing(api) -> None:
    c, store = api
    store.upsert("xsl", "徐顺丽 & 我", self_wxid="wxid_owner", peer_wxid="wxid_other")
    r = _parse(c, _private_chat())
    assert r.status_code == 200
    existing = r.json()["existing"]
    assert existing == {"id": "xsl", "display_name": "徐顺丽 & 我"}


def test_parse_same_peer_diff_self_not_dedup(api) -> None:
    """同一个对方、不同本人导出 → 不判 existing、id 也不同（双方去重的核心）。"""
    c, store = api
    # 已登记：别的本人跟同一对方的私聊
    store.upsert("other_self", "徐顺丽 & 张三", self_wxid="wxid_zhangsan", peer_wxid="wxid_other")
    r = _parse(c, _private_chat())  # 本人是 wxid_owner
    assert r.status_code == 200
    body = r.json()
    assert body["existing"] is None
    # 与已登记那条的 id 不同（不同 self_wxid → 不同哈希）
    from server.admin_personas import _pair_id

    assert body["suggested_id"] != _pair_id("wxid_zhangsan", "wxid_other")


def test_parse_rejects_group(api) -> None:
    c, _ = api
    r = _parse(c, _private_chat(chat_type="group"))
    assert r.status_code == 400
    assert "private" in r.json()["detail"]


def test_parse_rejects_no_header(api) -> None:
    c, _ = api
    r = _parse(c, b"not json\nalso not json\n")
    assert r.status_code == 400


def test_parse_id_deterministic(api) -> None:
    c, _ = api
    data = _private_chat()
    a = _parse(c, data).json()["suggested_id"]
    b = _parse(c, data).json()["suggested_id"]
    assert a == b


def test_parse_then_create_and_upload(api) -> None:
    """端到端：parse → create → raws，registry + raws 双落地。"""
    c, store = api
    data = _private_chat()
    preview = _parse(c, data).json()
    pid = preview["suggested_id"]

    r = c.post(
        "/api/admin/personas",
        json={
            "id": pid,
            "display_name": preview["display_name"],
            "self_wxid": preview["self_wxid"],
            "self_name": preview["self_name"],
            "peer_wxid": preview["peer_wxid"],
            "peer_name": preview["peer_name"],
        },
    )
    assert r.status_code == 201
    files = {"file": ("full.jsonl", io.BytesIO(data), "application/json")}
    r = c.post(f"/api/admin/personas/{pid}/raws", files=files)
    assert r.status_code == 200

    assert store.exists(pid)
    from analyzer.paths import raws_dir

    assert len(list(raws_dir(pid).glob("full_*.jsonl"))) == 1


def test_parse_overwrite_existing_no_new(api) -> None:
    """命中 existing → 只覆盖 raws，persona 数不变。"""
    c, store = api
    store.upsert("xsl", "徐顺丽 & 我", self_wxid="wxid_owner", peer_wxid="wxid_other")
    before = store.count()
    data = _private_chat()
    existing = _parse(c, data).json()["existing"]

    files = {"file": ("full.jsonl", io.BytesIO(data), "application/json")}
    r = c.post(f"/api/admin/personas/{existing['id']}/raws", files=files)
    assert r.status_code == 200
    assert store.count() == before  # 未新建


# ============================================================
# _pair_id：双方 wxid 确定性哈希
# ============================================================


def test_pair_id_deterministic_and_prefixed(api) -> None:
    from server.admin_personas import _pair_id

    a = _pair_id("wxid_me", "wxid_a")
    b = _pair_id("wxid_me", "wxid_a")
    assert a == b
    assert a.startswith("p_")
    # 通过 id 校验（小写字母/数字/下划线/连字符）
    assert re.match(r"^[a-z0-9_-]+$", a)


def test_pair_id_distinguishes_self(api) -> None:
    """同一对方、不同本人 → 不同 id。"""
    from server.admin_personas import _pair_id

    assert _pair_id("wxid_me", "wxid_a") != _pair_id("wxid_other", "wxid_a")


def test_pair_id_self_missing_uses_peer_only(api) -> None:
    """self_wxid 缺失时只喂 peer，等价「仅按对方」的稳定 id。"""
    from server.admin_personas import _pair_id

    assert _pair_id(None, "wxid_a") == _pair_id("", "wxid_a")
