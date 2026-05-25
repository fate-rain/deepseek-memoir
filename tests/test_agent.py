"""测试 analyzer.agent：纯工具函数 + build_system_prompt + TOOLS schema。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from analyzer import agent as agent_mod
from analyzer import paths as paths_mod
from analyzer.members import Member, save_members

# ============================================================
# _truncate
# ============================================================


def test_truncate_short_string_unchanged() -> None:
    assert agent_mod._truncate("hello", n=100) == "hello"


def test_truncate_long_string_cuts_with_marker() -> None:
    s = "x" * 1000
    out = agent_mod._truncate(s, n=100)
    assert len(out) > 100  # 加了截断提示
    assert "结果被截断" in out
    assert "原长 1000" in out


def test_truncate_at_boundary() -> None:
    s = "x" * 100
    assert agent_mod._truncate(s, n=100) == s  # 等长不截


# ============================================================
# _rows_to_dicts
# ============================================================


def test_rows_to_dicts_combines_columns_and_rows() -> None:
    cursor = MagicMock()
    cursor.description = [("name",), ("age",)]
    cursor.fetchall.return_value = [("Alice", 30), ("Bob", 25)]
    rows = agent_mod._rows_to_dicts(cursor)
    assert rows == [{"name": "Alice", "age": 30}, {"name": "Bob", "age": 25}]


def test_rows_to_dicts_respects_limit() -> None:
    cursor = MagicMock()
    cursor.description = [("v",)]
    cursor.fetchmany.return_value = [(1,), (2,)]
    rows = agent_mod._rows_to_dicts(cursor, limit=2)
    cursor.fetchmany.assert_called_once_with(2)
    assert rows == [{"v": 1}, {"v": 2}]


def test_rows_to_dicts_empty_when_no_description() -> None:
    cursor = MagicMock()
    cursor.description = None
    cursor.fetchall.return_value = []
    assert agent_mod._rows_to_dicts(cursor) == []


# ============================================================
# TOOLS schema sanity
# ============================================================


def test_tools_is_nonempty_list_with_function_definitions() -> None:
    """TOOLS 应该是 OpenAI tools schema 标准的 list[dict]。"""
    tools = agent_mod.TOOLS
    assert isinstance(tools, list)
    assert len(tools) >= 5  # 至少 search_l1, query_sql, get_window, get_fact, list_facts
    for t in tools:
        assert t["type"] == "function"
        fn = t["function"]
        assert "name" in fn and isinstance(fn["name"], str)
        assert "description" in fn
        assert "parameters" in fn
        assert fn["parameters"]["type"] == "object"


def test_tools_names_unique() -> None:
    names = [t["function"]["name"] for t in agent_mod.TOOLS]
    assert len(names) == len(set(names)), f"重复工具名：{names}"


def test_tools_have_search_l1_and_query_sql() -> None:
    """V1 §1 壁垒：search_l1 + query_sql + get_fact + list_facts 必须存在。"""
    names = {t["function"]["name"] for t in agent_mod.TOOLS}
    for required in ("search_l1", "query_sql", "get_window", "get_fact", "list_facts"):
        assert required in names, f"必备工具 {required} 缺失"


# ============================================================
# Viewpoint constants
# ============================================================


def test_viewpoints_contains_three_perspectives() -> None:
    assert set(agent_mod.VIEWPOINTS) == {"p1", "p2", "objective"}
    assert agent_mod.DEFAULT_VIEWPOINT == "objective"


# ============================================================
# build_system_prompt（用 tmp persona + mock 资源）
# ============================================================


def _setup_minimal_persona(persona_dir: Path) -> None:
    """在 persona_dir 下建好 build_system_prompt 需要的最小依赖：l5.md + members.json。"""
    (persona_dir / "l5.md").write_text("# 全景档案\n这是 L5 内容", encoding="utf-8")
    save_members(
        Member(id="wxid_p1", name="示例 P1"),
        Member(id="wxid_p2", name="示例 P2"),
        persona="demo",
    )


def test_build_system_prompt_objective_contains_l5(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    _setup_minimal_persona(tmp_persona_dir)
    prompt = agent_mod.build_system_prompt("objective", persona="demo")
    assert "L5 内容" in prompt
    assert "示例 P1" in prompt
    assert "示例 P2" in prompt
    assert "关系全景档案" in prompt


def test_build_system_prompt_p1_uses_p1_as_self(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    _setup_minimal_persona(tmp_persona_dir)
    prompt = agent_mod.build_system_prompt("p1", persona="demo")
    assert "示例 P1" in prompt
    assert "示例 P2" in prompt


def test_build_system_prompt_rejects_unknown_viewpoint(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    _setup_minimal_persona(tmp_persona_dir)
    with pytest.raises(ValueError, match="未知视角"):
        agent_mod.build_system_prompt("alien", persona="demo")  # type: ignore[arg-type]


def test_build_system_prompt_raises_when_l5_missing(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    # 只保存 members，不建 l5.md
    save_members(
        Member(id="wxid_a", name="A"),
        Member(id="wxid_b", name="B"),
        persona="demo",
    )
    with pytest.raises(FileNotFoundError, match="未找到"):
        agent_mod.build_system_prompt("objective", persona="demo")


# ============================================================
# get_month_profile / get_week_profile 路径覆盖
# ============================================================


def test_get_month_profile_returns_error_when_no_l3(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    monkeypatch.setattr(agent_mod, "_l3_caches", {})
    result = json.loads(agent_mod.get_month_profile("2025-01", persona="demo"))
    assert "error" in result
    assert "L3 月度数据不可用" in result["error"]


def test_get_month_profile_returns_hit(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    monkeypatch.setattr(agent_mod, "_l3_caches", {})
    l3 = tmp_persona_dir / "l3.json"
    l3.write_text(
        json.dumps(
            [
                {"month": "2025-01", "summary": "一月画像"},
                {"month": "2025-02", "summary": "二月画像"},
            ]
        ),
        encoding="utf-8",
    )
    result = json.loads(agent_mod.get_month_profile("2025-01", persona="demo"))
    assert result["summary"] == "一月画像"


def test_get_month_profile_hint_for_unknown_month(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    monkeypatch.setattr(agent_mod, "_l3_caches", {})
    (tmp_persona_dir / "l3.json").write_text(json.dumps([{"month": "2025-01"}]), encoding="utf-8")
    result = json.loads(agent_mod.get_month_profile("2099-12", persona="demo"))
    assert "error" in result
    assert "未找到月份" in result["error"]
    assert "2025-01" in result["hint"]
