"""测试 analyzer.personas_store：CRUD + 空库兜底 + 缓存失效。"""

from __future__ import annotations


def test_empty_db_fallback_demo(personas_db) -> None:
    """空 registry：list_all 兜底 demo，get_default 兜底 demo，count=0。"""
    assert personas_db.count() == 0
    assert personas_db.get_default() == "demo"
    all_ = personas_db.list_all()
    assert set(all_) == {"demo"}
    assert all_["demo"]["display_name"] == "示例对象"


_EMPTY_MEMBERS = {
    "self_wxid": None,
    "self_name": None,
    "self_avatar": None,
    "peer_wxid": None,
    "peer_name": None,
    "peer_avatar": None,
}


def test_upsert_insert_and_update(personas_db) -> None:
    personas_db.upsert("weiwei", "薇薇薇")
    assert personas_db.count() == 1
    assert personas_db.list_all()["weiwei"] == {
        "display_name": "薇薇薇",
        **_EMPTY_MEMBERS,
        "reply_enabled": False,
        "sync_enabled": False,
    }
    # 更新同 id：带上双方字段
    personas_db.upsert(
        "weiwei",
        "薇薇 & 我",
        self_wxid="wxid_me",
        self_name="我",
        peer_wxid="wxid_abc",
        peer_name="薇薇",
    )
    assert personas_db.count() == 1
    row = personas_db.list_all()["weiwei"]
    assert row["display_name"] == "薇薇 & 我"
    assert row["self_wxid"] == "wxid_me"
    assert row["self_name"] == "我"
    assert row["peer_wxid"] == "wxid_abc"
    assert row["peer_name"] == "薇薇"


def test_upsert_empty_fields_normalized_to_none(personas_db) -> None:
    personas_db.upsert("x", "X", self_wxid="", peer_wxid="")
    row = personas_db.list_all()["x"]
    assert row["self_wxid"] is None
    assert row["peer_wxid"] is None


def test_find_by_pair(personas_db) -> None:
    personas_db.upsert("p1", "A & 我", self_wxid="wxid_me", peer_wxid="wxid_a")
    # 精确 (self, peer) 命中
    assert personas_db.find_by_pair("wxid_me", "wxid_a") == "p1"
    # 不同本人、同对方 → 不命中（双方去重的核心）
    assert personas_db.find_by_pair("wxid_other", "wxid_a") is None
    # 对方不同 → 不命中
    assert personas_db.find_by_pair("wxid_me", "wxid_z") is None


def test_find_by_pair_self_missing_falls_back_to_peer(personas_db) -> None:
    """self_wxid 缺失时退回仅按 peer_wxid 匹配（等价旧的按对方去重）。"""
    personas_db.upsert("p1", "A & 我", self_wxid="wxid_me", peer_wxid="wxid_a")
    assert personas_db.find_by_pair(None, "wxid_a") == "p1"
    # peer 也缺失 → 无从去重
    assert personas_db.find_by_pair(None, None) is None


def test_set_default_uniqueness(personas_db) -> None:
    personas_db.upsert("a", "A")
    personas_db.upsert("b", "B")
    personas_db.set_default("a")
    assert personas_db.get_default() == "a"
    personas_db.set_default("b")
    assert personas_db.get_default() == "b"
    # 只有一个 default：底层校验没有第二行 is_default=1
    con = personas_db._get_con()
    n = con.execute("SELECT COUNT(*) AS c FROM personas WHERE is_default = 1").fetchone()["c"]
    assert n == 1


def test_get_default_without_flag_returns_first(personas_db) -> None:
    """未显式 set_default 时取按 id 排序的第一个。"""
    personas_db.upsert("zebra", "Z")
    personas_db.upsert("alpha", "A")
    assert personas_db.get_default() == "alpha"


def test_delete(personas_db) -> None:
    personas_db.upsert("a", "A")
    assert personas_db.delete("a") is True
    assert personas_db.count() == 0
    assert personas_db.delete("a") is False


def test_exists(personas_db) -> None:
    assert personas_db.exists("a") is False
    personas_db.upsert("a", "A")
    assert personas_db.exists("a") is True


def test_cache_invalidated_after_write(personas_db) -> None:
    """list_all 有缓存；写操作后应看到最新值。"""
    assert set(personas_db.list_all()) == {"demo"}  # 填充兜底缓存
    personas_db.upsert("a", "A")
    assert set(personas_db.list_all()) == {"a"}  # 缓存已失效


def test_upsert_defaults_reply_disabled(personas_db) -> None:
    """新建 persona 默认不参与回复助手（白名单语义）。"""
    personas_db.upsert("a", "A", peer_wxid="wxid_a")
    assert personas_db.list_all()["a"]["reply_enabled"] is False


def test_set_reply_enabled_toggle(personas_db) -> None:
    """开/关往返；白名单可多选（不互斥）。"""
    personas_db.upsert("a", "A", peer_wxid="wxid_a")
    personas_db.upsert("b", "B", peer_wxid="wxid_b")
    personas_db.set_reply_enabled("a", True)
    personas_db.set_reply_enabled("b", True)
    assert personas_db.list_all()["a"]["reply_enabled"] is True
    assert personas_db.list_all()["b"]["reply_enabled"] is True
    personas_db.set_reply_enabled("a", False)
    assert personas_db.list_all()["a"]["reply_enabled"] is False
    assert personas_db.list_all()["b"]["reply_enabled"] is True


def test_reply_enabled_column_backfilled_on_legacy_db(personas_db) -> None:
    """存量库缺 reply_enabled 列时启动幂等补列，默认 0。"""
    con = personas_db._get_con()
    con.execute("ALTER TABLE personas DROP COLUMN reply_enabled")
    con.commit()
    personas_db.reset_con_for_tests()
    # 重连触发 _upgrade_schema 补列
    personas_db.upsert("a", "A")
    assert personas_db.list_all()["a"]["reply_enabled"] is False


def test_upsert_defaults_sync_disabled(personas_db) -> None:
    """新建 persona 默认不参与定时增量蒸馏（白名单语义）。"""
    personas_db.upsert("a", "A", peer_wxid="wxid_a")
    assert personas_db.list_all()["a"]["sync_enabled"] is False


def test_set_sync_enabled_toggle(personas_db) -> None:
    """开/关往返；白名单可多选（不互斥）。"""
    personas_db.upsert("a", "A", peer_wxid="wxid_a")
    personas_db.upsert("b", "B", peer_wxid="wxid_b")
    personas_db.set_sync_enabled("a", True)
    personas_db.set_sync_enabled("b", True)
    assert personas_db.list_all()["a"]["sync_enabled"] is True
    assert personas_db.list_all()["b"]["sync_enabled"] is True
    personas_db.set_sync_enabled("a", False)
    assert personas_db.list_all()["a"]["sync_enabled"] is False
    assert personas_db.list_all()["b"]["sync_enabled"] is True


def test_sync_and_reply_enabled_independent(personas_db) -> None:
    """回复助手与定时蒸馏两个白名单维度正交，互不影响。"""
    personas_db.upsert("a", "A", peer_wxid="wxid_a")
    personas_db.set_reply_enabled("a", True)
    assert personas_db.list_all()["a"]["reply_enabled"] is True
    assert personas_db.list_all()["a"]["sync_enabled"] is False
    personas_db.set_sync_enabled("a", True)
    personas_db.set_reply_enabled("a", False)
    assert personas_db.list_all()["a"]["reply_enabled"] is False
    assert personas_db.list_all()["a"]["sync_enabled"] is True


def test_sync_enabled_column_backfilled_on_legacy_db(personas_db) -> None:
    """存量库缺 sync_enabled 列时启动幂等补列，默认 0。"""
    con = personas_db._get_con()
    con.execute("ALTER TABLE personas DROP COLUMN sync_enabled")
    con.commit()
    personas_db.reset_con_for_tests()
    # 重连触发 _upgrade_schema 补列
    personas_db.upsert("a", "A")
    assert personas_db.list_all()["a"]["sync_enabled"] is False
