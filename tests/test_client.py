"""测试 analyzer.client：cache key / models cfg 加载 / json 修复。"""

from __future__ import annotations

from pathlib import Path

import pytest

from analyzer import client as client_mod

# ============================================================
# cache key 稳定性 / 区分性
# ============================================================


def test_cache_key_stable_for_same_input() -> None:
    msgs = [{"role": "user", "content": "hello"}]
    extra = client_mod._build_extra(
        json_mode=False,
        temperature=0.3,
        max_tokens=None,
        thinking=False,
        reasoning_effort=None,
        tools=None,
        tool_choice=None,
    )
    k1 = client_mod._cache_key("deepseek/deepseek-v4-flash", msgs, extra)
    k2 = client_mod._cache_key("deepseek/deepseek-v4-flash", msgs, extra)
    assert k1 == k2


def test_cache_key_differs_by_model() -> None:
    msgs = [{"role": "user", "content": "hi"}]
    extra = client_mod._build_extra(False, 0.3, None, False, None, None, None)
    k1 = client_mod._cache_key("deepseek/deepseek-v4-flash", msgs, extra)
    k2 = client_mod._cache_key("deepseek/deepseek-v4-pro", msgs, extra)
    assert k1 != k2


def test_cache_key_differs_by_messages() -> None:
    extra = client_mod._build_extra(False, 0.3, None, False, None, None, None)
    k1 = client_mod._cache_key("m", [{"role": "user", "content": "a"}], extra)
    k2 = client_mod._cache_key("m", [{"role": "user", "content": "b"}], extra)
    assert k1 != k2


def test_cache_key_differs_by_thinking_flag() -> None:
    msgs = [{"role": "user", "content": "x"}]
    e1 = client_mod._build_extra(False, 0.3, None, False, None, None, None)
    e2 = client_mod._build_extra(False, 0.3, None, True, None, None, None)
    assert client_mod._cache_key("m", msgs, e1) != client_mod._cache_key("m", msgs, e2)


def test_cache_key_unicode_stable() -> None:
    """中文消息内容应能稳定哈希。"""
    msgs = [{"role": "user", "content": "你好，世界"}]
    extra = client_mod._build_extra(False, 0.3, None, False, None, None, None)
    k = client_mod._cache_key("m", msgs, extra)
    assert len(k) == 32  # md5 hex


# ============================================================
# _try_parse_json
# ============================================================


def test_try_parse_json_strict() -> None:
    assert client_mod._try_parse_json('{"a": 1}') == {"a": 1}


def test_try_parse_json_handles_markdown_fence() -> None:
    """LLM 喜欢套 ```json ... ``` fence，应能剥离。"""
    raw = '```json\n{"a": 1, "b": [2, 3]}\n```'
    out = client_mod._try_parse_json(raw)
    assert out == {"a": 1, "b": [2, 3]}


def test_try_parse_json_returns_none_when_unrepairable() -> None:
    assert client_mod._try_parse_json("not json at all") is None


def test_try_parse_json_repairs_trailing_comma() -> None:
    raw = '{"a": 1, "b": [1, 2, 3,],}'
    out = client_mod._try_parse_json(raw)
    assert out is not None and out.get("a") == 1


# ============================================================
# models.yaml 加载
# ============================================================


def test_load_models_cfg_defaults_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缺 config/models.yaml 时退回 DeepSeek 默认值。"""
    monkeypatch.setattr(client_mod, "MODELS_CFG_PATH", tmp_path / "missing.yaml")
    monkeypatch.setattr(client_mod, "_models_cfg", None)
    cfg = client_mod._load_models_cfg()
    assert cfg["fast"].startswith("deepseek/")
    assert cfg["pro"].startswith("deepseek/")


def test_load_models_cfg_merges_user_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """yaml 里的字段会覆盖默认值。"""
    cfg_file = tmp_path / "models.yaml"
    cfg_file.write_text("fast: openai/gpt-4o-mini\n", encoding="utf-8")
    monkeypatch.setattr(client_mod, "MODELS_CFG_PATH", cfg_file)
    monkeypatch.setattr(client_mod, "_models_cfg", None)
    cfg = client_mod._load_models_cfg()
    assert cfg["fast"] == "openai/gpt-4o-mini"
    assert cfg["pro"].startswith("deepseek/")  # 未覆盖，保持默认


def test_module_lazy_attrs_resolve_to_models() -> None:
    """`from analyzer.client import MODEL_FAST` 通过 __getattr__ 拿到 cfg 值。"""
    assert isinstance(client_mod.MODEL_FAST, str)
    assert isinstance(client_mod.MODEL_PRO, str)
    assert "/" in client_mod.MODEL_FAST  # provider/model 格式


def test_module_lazy_attr_unknown_raises() -> None:
    with pytest.raises(AttributeError):
        _ = client_mod.MODEL_NONSENSE  # type: ignore[attr-defined]


# ============================================================
# cache get/put 集成（用 tmp persona 隔离）
# ============================================================


def test_cache_put_then_get_roundtrip(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 清空模块级连接池，强制按新 WEFLOW_DATA_DIR 重建
    monkeypatch.setattr(client_mod, "_cache_cons", {})
    from analyzer import paths as paths_mod

    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)

    client_mod._cache_put("demo", "k1", "test-model", "hello world")
    got = client_mod._cache_get("demo", "k1")
    assert got == "hello world"


def test_cache_delete_removes_entry(tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_mod, "_cache_cons", {})
    from analyzer import paths as paths_mod

    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)

    client_mod._cache_put("demo", "k2", "m", "abc")
    assert client_mod._cache_get("demo", "k2") == "abc"
    assert client_mod._cache_delete("demo", "k2") is True
    assert client_mod._cache_get("demo", "k2") is None
