"""测试 analyzer.storage：原子写入 + 启动自检。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analyzer import paths as paths_mod
from analyzer import storage as storage_mod

# ============================================================
# atomic_write_*
# ============================================================


def test_atomic_write_text_creates_parent_dir(tmp_path: Path) -> None:
    p = tmp_path / "deep" / "nested" / "file.txt"
    storage_mod.atomic_write_text(p, "hello")
    assert p.read_text(encoding="utf-8") == "hello"


def test_atomic_write_json_pretty_default(tmp_path: Path) -> None:
    p = tmp_path / "data.json"
    storage_mod.atomic_write_json(p, {"a": 1, "中文": "ok"})
    text = p.read_text(encoding="utf-8")
    # default indent=2 + ensure_ascii=False
    assert "\n" in text
    assert "中文" in text
    assert json.loads(text) == {"a": 1, "中文": "ok"}


def test_atomic_write_text_overwrites_existing(tmp_path: Path) -> None:
    p = tmp_path / "x.txt"
    p.write_text("old", encoding="utf-8")
    storage_mod.atomic_write_text(p, "new")
    assert p.read_text(encoding="utf-8") == "new"


def test_atomic_write_no_dangling_tmp(tmp_path: Path) -> None:
    p = tmp_path / "y.json"
    storage_mod.atomic_write_json(p, [1, 2, 3])
    tmps = list(tmp_path.glob("*.tmp"))
    assert tmps == []


def test_atomic_write_bytes(tmp_path: Path) -> None:
    p = tmp_path / "data.bin"
    storage_mod.atomic_write_bytes(p, b"\x00\x01\x02")
    assert p.read_bytes() == b"\x00\x01\x02"


# ============================================================
# l5_core mock 检测
# ============================================================


def test_l5_core_is_mock_when_too_small(tmp_path: Path) -> None:
    p = tmp_path / "l5_core.md"
    p.write_text("tiny", encoding="utf-8")  # < 200 bytes
    assert storage_mod._l5_core_is_mock(p) is True


def test_l5_core_is_mock_when_marker_present(tmp_path: Path) -> None:
    p = tmp_path / "l5_core.md"
    big = "x" * 300 + storage_mod.MOCK_MARKER + "y" * 100
    p.write_text(big, encoding="utf-8")
    assert storage_mod._l5_core_is_mock(p) is True


def test_l5_core_not_mock_when_real(tmp_path: Path) -> None:
    p = tmp_path / "l5_core.md"
    p.write_text("正常的 l5 core 画像内容" * 50, encoding="utf-8")
    assert storage_mod._l5_core_is_mock(p) is False


def test_l5_core_not_mock_when_missing(tmp_path: Path) -> None:
    """文件不存在不算 mock，让 health_check 走 missing 分支报警。"""
    assert storage_mod._l5_core_is_mock(tmp_path / "missing.md") is False


# ============================================================
# JSON 解析检查
# ============================================================


def test_check_json_parseable_ok(tmp_path: Path) -> None:
    p = tmp_path / "good.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    assert storage_mod._check_json_parseable(p) is None


def test_check_json_parseable_bad(tmp_path: Path) -> None:
    p = tmp_path / "bad.json"
    p.write_text('{"a": ', encoding="utf-8")  # 半截
    err = storage_mod._check_json_parseable(p)
    assert err is not None and "JSON 解析失败" in err


# ============================================================
# L1 id 唯一性
# ============================================================


def test_check_l1_id_uniqueness_detects_dups(tmp_path: Path) -> None:
    p = tmp_path / "l1.jsonl"
    rows = [
        {"id": 1, "summary": "a"},
        {"id": 2, "summary": "b"},
        {"id": 2, "summary": "duplicate"},  # dup
        {"id": 3, "summary": "c"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    total, dups = storage_mod._check_l1_id_uniqueness(p)
    assert total == 4
    assert dups == {2: 2}


def test_check_l1_id_uniqueness_clean(tmp_path: Path) -> None:
    p = tmp_path / "l1.jsonl"
    p.write_text(
        json.dumps({"id": 1}) + "\n" + json.dumps({"id": 2}) + "\n",
        encoding="utf-8",
    )
    total, dups = storage_mod._check_l1_id_uniqueness(p)
    assert total == 2
    assert dups == {}


# ============================================================
# health_check 集成
# ============================================================


def test_health_check_empty_when_no_personas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """首次部署 / 没有 persona 目录时返回 []（不报警）。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_path / "empty")
    assert storage_mod.health_check() == []


def test_health_check_warns_missing_products(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有 persona 目录但缺产物时报警 (≥1 个 warning per missing artifact)。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    ws = storage_mod.health_check("demo")
    # 6 个产物（chunks/l1/l2/l3/l4/l5）全缺
    assert any("缺失产物" in w for w in ws)
    assert len([w for w in ws if "缺失产物" in w]) >= 5
