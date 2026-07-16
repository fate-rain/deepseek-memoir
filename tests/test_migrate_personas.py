"""测试 scripts/migrate_personas_to_db：yaml → sqlite 迁移 + 幂等。"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest


@pytest.fixture
def migrate_mod(personas_db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """加载迁移脚本模块，把 _YAML_PATH 指到临时 yaml。"""
    mod = importlib.import_module("scripts.migrate_personas_to_db")
    yaml_path = tmp_path / "personas.yaml"
    yaml_path.write_text(
        "personas:\n"
        "  demo:\n    display_name: 示例对象\n"
        "  weiwei:\n    display_name: 薇薇薇\n    weflow_talker: wxid_abc\n"
        "default: weiwei\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "_YAML_PATH", yaml_path)
    # argparse 读 sys.argv；默认给干净 argv，个别用例再覆盖成 --force
    monkeypatch.setattr("sys.argv", ["migrate_personas_to_db.py"])
    return mod


def test_migrate_populates_registry(migrate_mod, personas_db) -> None:
    rc = migrate_mod.main()
    assert rc == 0
    assert personas_db.count() == 2
    all_ = personas_db.list_all()
    assert all_["weiwei"]["display_name"] == "薇薇薇"
    assert all_["weiwei"]["peer_wxid"] == "wxid_abc"
    assert all_["demo"]["peer_wxid"] is None
    assert personas_db.get_default() == "weiwei"


def test_migrate_idempotent_skips_when_populated(migrate_mod, personas_db, capsys) -> None:
    personas_db.upsert("existing", "已有")
    rc = migrate_mod.main()
    assert rc == 0
    # 已有条目 → 跳过，不灌 yaml 内容
    assert personas_db.count() == 1
    assert "跳过" in capsys.readouterr().out


def test_migrate_force_overrides(migrate_mod, personas_db, monkeypatch) -> None:
    personas_db.upsert("existing", "已有")
    monkeypatch.setattr("sys.argv", ["migrate_personas_to_db.py", "--force"])
    rc = migrate_mod.main()
    assert rc == 0
    # force 强灌 yaml（upsert，不删多余）→ existing + demo + weiwei
    assert set(personas_db.list_all()) == {"existing", "demo", "weiwei"}
    assert personas_db.get_default() == "weiwei"


def test_migrate_no_yaml_returns_zero(migrate_mod, personas_db, monkeypatch) -> None:
    monkeypatch.setattr(migrate_mod, "_YAML_PATH", Path("/nonexistent/personas.yaml"))
    assert migrate_mod.main() == 0
    assert personas_db.count() == 0
