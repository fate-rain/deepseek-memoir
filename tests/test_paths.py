"""测试 analyzer.paths：persona 路径函数 + registry 转发（personas_store）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from analyzer import paths as paths_mod


def test_default_persona_empty_db_falls_back_demo(personas_db) -> None:
    """空 registry 时 default 兜底 demo。"""
    assert paths_mod.default_persona() == "demo"


def test_load_personas_empty_db_has_demo(personas_db) -> None:
    """空 registry 时 load_personas 兜底含 demo。"""
    personas = paths_mod.load_personas()
    assert "demo" in personas
    assert "display_name" in personas["demo"]


def test_default_persona_reads_registry(personas_db) -> None:
    """登记后 default 跟随 registry 的 is_default。"""
    personas_db.upsert("weiwei", "薇薇薇")
    personas_db.upsert("xsl", "徐顺丽")
    personas_db.set_default("xsl")
    assert paths_mod.default_persona() == "xsl"
    assert set(paths_mod.load_personas()) == {"weiwei", "xsl"}


def test_require_persona_accepts_known(personas_db) -> None:
    personas_db.upsert("weiwei", "薇薇薇")
    assert paths_mod.require_persona("weiwei") == "weiwei"


def test_require_persona_rejects_unknown(personas_db) -> None:
    personas_db.upsert("weiwei", "薇薇薇")
    with pytest.raises(ValueError, match="未知 persona"):
        paths_mod.require_persona("not-exist-xyz")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("", set()),
        ("   ", set()),
        ("demo", {"demo"}),
        ("a, b ,", {"a", "b"}),
        ("demo,demo", {"demo"}),
    ],
)
def test_hidden_personas_parsing(
    raw: str, expected: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """逗号分隔解析：空串→空集、去空白、去重。"""
    monkeypatch.setattr(paths_mod.settings, "hidden_personas", raw)
    assert paths_mod.hidden_personas() == expected


def test_persona_dir_no_mkdir_by_default(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """persona_dir() 默认不 mkdir。"""
    new_id = "fresh-id"
    # 由于 DATA_DIR 是模块加载时 capture 的，需要 patch 一下
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    p = paths_mod.persona_dir(new_id, create=False)
    assert not p.exists()


def test_persona_dir_create_makes_directory(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    p = paths_mod.persona_dir("fresh-id", create=True)
    assert p.is_dir()


def test_path_helpers_under_persona_dir(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """各 layer 路径都在 persona_dir 下。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    pid = "demo"
    base = paths_mod.persona_dir(pid)
    assert paths_mod.chunks_path(pid).parent == base
    assert paths_mod.l1_path(pid).parent == base
    assert paths_mod.l5_core_path(pid).parent == base
    assert paths_mod.duckdb_path(pid).name == "chat.duckdb"
    assert paths_mod.facts_db_path(pid).name == "facts.duckdb"
    assert paths_mod.members_path(pid).name == "members.json"


def test_raws_dir_outside_personas(tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """raws_dir 在 data/raws/<pid>/，不在 personas/ 下。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    p = paths_mod.raws_dir("demo")
    assert p.name == "demo"
    assert p.parent.name == "raws"


def test_list_existing_personas_scans_dir(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    # 创建几个 persona 目录
    base = tmp_persona_dir.parent
    (base / "demo").mkdir(exist_ok=True)
    (base / "another").mkdir()
    # 也建一个非目录文件，应被忽略
    (base / "random.txt").write_text("not a persona", encoding="utf-8")
    found = paths_mod.list_existing_personas()
    assert "demo" in found
    assert "another" in found
    assert "random.txt" not in found


def test_list_existing_personas_empty_when_no_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_path / "nonexistent")
    assert paths_mod.list_existing_personas() == []


def test_weflow_talker_reads_registry(personas_db) -> None:
    personas_db.upsert("demo", "示例")
    personas_db.upsert("weiwei", "薇", peer_wxid="wxid_abc")
    assert paths_mod.weflow_talker("weiwei") == "wxid_abc"
    assert paths_mod.weflow_talker("demo") is None


def test_weflow_sync_path_under_raws(tmp_persona_dir) -> None:
    from analyzer.paths import raws_dir, weflow_sync_path

    p = weflow_sync_path("demo")
    assert p == raws_dir("demo") / ".weflow_sync.json"


def test_weflow_sessions_only_includes_configured_talkers(monkeypatch):
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            "demo": {"display_name": "示例对象"},
            "xsl": {"display_name": "徐顺丽", "peer_wxid": "wxid_a"},
            "weiwei": {"display_name": "薇薇薇"},
            "bob": {"display_name": "鲍勃", "peer_wxid": "wxid_b"},
        },
    )
    sessions = paths.weflow_sessions()
    assert sessions == [
        ("bob", "wxid_b", "鲍勃"),
        ("xsl", "wxid_a", "徐顺丽"),
    ]


def test_weflow_sessions_falls_back_display_name_to_persona_id(monkeypatch):
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            "x": {"peer_wxid": "wxid_x"},
        },
    )
    assert paths.weflow_sessions() == [("x", "wxid_x", "x")]


def test_reply_enabled_sessions_filters_by_whitelist(monkeypatch):
    """回复助手白名单：只列 reply_enabled=1 且配了 peer_wxid 的会话。"""
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            # 配了 talker 但未开白名单 → 不入列
            "xsl": {"display_name": "徐顺丽", "peer_wxid": "wxid_a", "reply_enabled": False},
            # 开了白名单且配了 talker → 入列
            "bob": {"display_name": "鲍勃", "peer_wxid": "wxid_b", "reply_enabled": True},
            # 开了白名单但没配 talker → 不入列（无从监听）
            "noalk": {"display_name": "无对方", "reply_enabled": True},
        },
    )
    assert paths.reply_enabled_sessions() == [("bob", "wxid_b", "鲍勃")]


def test_reply_enabled_sessions_does_not_affect_weflow_sessions(monkeypatch):
    """weflow_sessions 不受白名单影响（保护 scheduler 增量蒸馏全量消费）。"""
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            "xsl": {"display_name": "徐顺丽", "peer_wxid": "wxid_a", "reply_enabled": False},
        },
    )
    # 白名单为空，但 weflow_sessions 仍全量列出
    assert paths.reply_enabled_sessions() == []
    assert paths.weflow_sessions() == [("xsl", "wxid_a", "徐顺丽")]


def test_sync_enabled_sessions_filters_by_whitelist(monkeypatch):
    """定时蒸馏白名单：只列 sync_enabled=1 且配了 peer_wxid 的会话。"""
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            # 配了 talker 但未开白名单 → 不入列
            "xsl": {"display_name": "徐顺丽", "peer_wxid": "wxid_a", "sync_enabled": False},
            # 开了白名单且配了 talker → 入列
            "bob": {"display_name": "鲍勃", "peer_wxid": "wxid_b", "sync_enabled": True},
            # 开了白名单但没配 talker → 不入列（无从同步）
            "noalk": {"display_name": "无对方", "sync_enabled": True},
        },
    )
    assert paths.sync_enabled_sessions() == [("bob", "wxid_b", "鲍勃")]


def test_sync_enabled_sessions_does_not_affect_weflow_sessions(monkeypatch):
    """weflow_sessions 不受白名单影响（保护手动 sync 反查全量消费）。"""
    import analyzer.paths as paths

    monkeypatch.setattr(
        paths,
        "load_personas",
        lambda: {
            "xsl": {"display_name": "徐顺丽", "peer_wxid": "wxid_a", "sync_enabled": False},
        },
    )
    # 白名单为空，但 weflow_sessions 仍全量列出
    assert paths.sync_enabled_sessions() == []
    assert paths.weflow_sessions() == [("xsl", "wxid_a", "徐顺丽")]
