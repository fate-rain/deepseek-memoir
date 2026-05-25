"""测试 analyzer.paths：persona 路径函数 + yaml 加载兜底。"""

from __future__ import annotations

from pathlib import Path

import pytest

from analyzer import paths as paths_mod


@pytest.fixture(autouse=True)
def _reset_personas_cache() -> None:
    """每个 test 之间清掉 _load_personas_cfg 的 lru_cache。"""
    paths_mod._load_personas_cfg.cache_clear()


def test_default_persona_from_real_yaml() -> None:
    """配置文件存在时返回 default 字段。"""
    assert paths_mod.default_persona() == "demo"


def test_load_personas_returns_dict_with_demo() -> None:
    personas = paths_mod.load_personas()
    assert "demo" in personas
    assert "display_name" in personas["demo"]


def test_require_persona_accepts_known() -> None:
    assert paths_mod.require_persona("demo") == "demo"


def test_require_persona_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="未知 persona"):
        paths_mod.require_persona("not-exist-xyz")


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


def test_load_personas_fallback_when_yaml_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置 yaml 缺失时走兜底默认 demo persona。"""
    fake_cfg = tmp_path / "missing.yaml"
    monkeypatch.setattr(paths_mod, "_PERSONAS_CFG_PATH", fake_cfg)
    paths_mod._load_personas_cfg.cache_clear()
    assert paths_mod.default_persona() == "demo"
    assert "demo" in paths_mod.load_personas()


def test_load_personas_raises_when_default_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "personas.yaml"
    bad.write_text(
        "personas:\n  a: {display_name: A}\ndefault: nonexistent\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(paths_mod, "_PERSONAS_CFG_PATH", bad)
    paths_mod._load_personas_cfg.cache_clear()
    with pytest.raises(ValueError, match="不在 personas"):
        paths_mod.default_persona()
