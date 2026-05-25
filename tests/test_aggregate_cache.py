"""测试 analyzer.aggregate_cache：L2/L3/L4 业务级增量缓存的纯函数。"""

from __future__ import annotations

import json
from pathlib import Path

from analyzer import aggregate_cache as cache_mod

# ============================================================
# compute_input_key
# ============================================================


def test_compute_input_key_order_insensitive() -> None:
    """入参顺序不影响 hash（内部 sort）。"""
    k1 = cache_mod.compute_input_key(["a", "b", "c"])
    k2 = cache_mod.compute_input_key(["c", "a", "b"])
    assert k1 == k2


def test_compute_input_key_differs_for_different_items() -> None:
    assert cache_mod.compute_input_key(["a"]) != cache_mod.compute_input_key(["b"])


def test_compute_input_key_is_hex_sha256() -> None:
    k = cache_mod.compute_input_key(["x"])
    assert len(k) == 64  # sha256 hex
    int(k, 16)  # 应该是合法 hex


# ============================================================
# compute_result_hash
# ============================================================


def test_compute_result_hash_key_order_insensitive() -> None:
    h1 = cache_mod.compute_result_hash({"a": 1, "b": 2})
    h2 = cache_mod.compute_result_hash({"b": 2, "a": 1})
    assert h1 == h2  # sort_keys=True


def test_compute_result_hash_differs_for_different_content() -> None:
    h1 = cache_mod.compute_result_hash({"x": 1})
    h2 = cache_mod.compute_result_hash({"x": 2})
    assert h1 != h2


# ============================================================
# compute_prompt_version
# ============================================================


def test_compute_prompt_version_combines_parts() -> None:
    v1 = cache_mod.compute_prompt_version("template", "P1", "P2")
    v2 = cache_mod.compute_prompt_version("template", "P1", "P2")
    assert v1 == v2


def test_compute_prompt_version_differs_when_any_part_changes() -> None:
    base = cache_mod.compute_prompt_version("t", "P1", "P2")
    assert base != cache_mod.compute_prompt_version("t2", "P1", "P2")
    assert base != cache_mod.compute_prompt_version("t", "P_x", "P2")
    assert base != cache_mod.compute_prompt_version("t", "P1", "P_y")


# ============================================================
# load_cache / save_cache
# ============================================================


def test_load_cache_missing_returns_empty_skeleton(tmp_path: Path) -> None:
    cache = cache_mod.load_cache(tmp_path / "missing.json")
    assert cache == {
        "version": cache_mod.CACHE_SCHEMA_VERSION,
        "prompt_version": "",
        "entries": {},
    }


def test_load_cache_corrupted_returns_empty_skeleton(tmp_path: Path) -> None:
    p = tmp_path / "broken.json"
    p.write_text("not json", encoding="utf-8")
    cache = cache_mod.load_cache(p)
    assert cache["entries"] == {}


def test_load_cache_missing_entries_key_returns_empty_skeleton(tmp_path: Path) -> None:
    """schema 不对的（缺 entries）也兜底成空骨架。"""
    p = tmp_path / "wrong-schema.json"
    p.write_text(json.dumps({"version": 1}), encoding="utf-8")
    cache = cache_mod.load_cache(p)
    assert cache["entries"] == {}


def test_save_then_load_cache_roundtrip(tmp_path: Path) -> None:
    p = tmp_path / "cache.json"
    entries = {
        "2026-W19": {
            "input_key": "abc",
            "result_hash": "def",
            "result": {"summary": "本周聊天"},
        }
    }
    cache_mod.save_cache(p, prompt_version="v-test", entries=entries)
    loaded = cache_mod.load_cache(p)
    assert loaded["prompt_version"] == "v-test"
    assert loaded["entries"] == entries
    assert loaded["version"] == cache_mod.CACHE_SCHEMA_VERSION


def test_save_cache_atomic_no_dangling_tmp(tmp_path: Path) -> None:
    p = tmp_path / "cache.json"
    cache_mod.save_cache(p, prompt_version="x", entries={})
    assert list(tmp_path.glob("*.tmp")) == []
