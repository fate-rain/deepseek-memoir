"""测试 analyzer.store：DuckDB 加载 + L1→text 拼接 + HF 缓存检查。"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from analyzer import paths as paths_mod
from analyzer import store as store_mod

# ============================================================
# _l1_to_text
# ============================================================


def test_l1_to_text_summary_only() -> None:
    item = {"summary": "今天聊了点轻松话题"}
    text = store_mod._l1_to_text(item)
    assert "今天聊了点轻松话题" in text


def test_l1_to_text_combines_all_fields() -> None:
    item = {
        "summary": "讨论加班",
        "topics": ["work", "stress"],
        "events": [{"desc": "决定下周开会"}, {"desc": "约定不再加班"}],
        "key_quotes": [{"text": "我要请假"}],
    }
    text = store_mod._l1_to_text(item)
    assert "讨论加班" in text
    assert "work" in text and "stress" in text
    assert "决定下周开会" in text
    assert "我要请假" in text


def test_l1_to_text_ignores_non_dict_entries() -> None:
    """events / key_quotes 内非 dict 元素应被忽略不抛错。"""
    item = {
        "summary": "ok",
        "events": ["string-not-dict", {"desc": "valid"}],
        "key_quotes": [None, {"text": "valid quote"}],
    }
    text = store_mod._l1_to_text(item)
    assert "valid" in text
    assert "valid quote" in text


# ============================================================
# HF 缓存检查
# ============================================================


def test_hf_local_cache_dir_uses_hf_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """HF_HOME 应该被 _hf_local_cache_dir 尊重。"""
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    p = store_mod._hf_local_cache_dir()
    assert str(tmp_path) in str(p)
    assert p.name == f"models--{store_mod.embedding_model().replace('/', '--')}"


def test_has_complete_local_model_false_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    assert store_mod._has_complete_local_model() is False


def test_has_complete_local_model_true_when_weights_and_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    snap = (
        tmp_path
        / "hub"
        / f"models--{store_mod.embedding_model().replace('/', '--')}"
        / "snapshots"
        / "abc123"
    )
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}", encoding="utf-8")
    (snap / "model.safetensors").write_bytes(b"")
    assert store_mod._has_complete_local_model() is True


# ============================================================
# build_duckdb 端到端
# ============================================================


def test_build_duckdb_loads_messages(
    tmp_persona_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build_duckdb 从 jsonl 把 msgs 表加载到 chat.duckdb。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    # 屏蔽 release_db_connections（agent 模块） — 在 build_duckdb 内被 import
    monkeypatch.setattr(
        "analyzer.agent.release_db_connections", lambda *_, **__: None, raising=False
    )

    jsonl = tmp_path / "raw.jsonl"
    rows = [
        {
            "_type": "message",
            "type": 0,
            "content": "hi",
            "timestamp": 1000,
            "sender": "A",
            "accountName": "Alice",
            "platformMessageId": "m1",
            "replyToMessageId": None,
        },
        {
            "_type": "message",
            "type": 0,
            "content": "hey",
            "timestamp": 2000,
            "sender": "B",
            "accountName": "Bob",
            "platformMessageId": "m2",
            "replyToMessageId": None,
        },
        # 重复 m1，应去重
        {
            "_type": "message",
            "type": 0,
            "content": "hi",
            "timestamp": 1000,
            "sender": "A",
            "accountName": "Alice",
            "platformMessageId": "m1",
            "replyToMessageId": None,
        },
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    store_mod.build_duckdb(jsonl, persona="demo")

    db = paths_mod.duckdb_path("demo")
    assert db.exists()
    con = duckdb.connect(str(db), read_only=True)
    n = con.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
    assert n == 2  # 去重后
    rows_db = con.execute("SELECT text FROM msgs ORDER BY ts").fetchall()
    assert [r[0] for r in rows_db] == ["hi", "hey"]
    con.close()


def test_build_duckdb_rejects_empty_paths() -> None:
    with pytest.raises(ValueError, match="至少一个 jsonl"):
        store_mod.build_duckdb(persona="demo")


# ============================================================
# embedding 向量缓存
# ============================================================


def test_embed_cache_key_deterministic_and_scoped() -> None:
    """同 (model, text) 稳定；换 model 或换 text 都应得到不同 key。"""
    a = store_mod._embed_cache_key("m1", "你好")
    assert a == store_mod._embed_cache_key("m1", "你好")
    assert a != store_mod._embed_cache_key("m2", "你好")
    assert a != store_mod._embed_cache_key("m1", "再见")


def test_embed_cache_round_trip(tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """put 后能按 key 取回向量，未命中的 key 不返回。"""
    import numpy as np

    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    con = store_mod._embed_cache_connect("demo")
    vec = np.asarray([0.1, 0.2, 0.3], dtype=np.float32)
    key = store_mod._embed_cache_key("BAAI/bge-base-zh-v1.5", "示例文本")
    store_mod._embed_cache_put(con, [(key, "BAAI/bge-base-zh-v1.5", 3, vec.tobytes())])

    got = store_mod._embed_cache_get(con, [key, "不存在的key"])
    con.close()

    assert "不存在的key" not in got
    assert key in got
    np.testing.assert_allclose(got[key], vec)
