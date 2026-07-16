"""测试 analyzer.agent：纯工具函数 + build_system_prompt + TOOLS schema。"""

from __future__ import annotations

import json
from datetime import datetime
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


# ============================================================
# 时间感知：_humanize_gap + _format_reply_window
# ============================================================


def test_humanize_gap_buckets() -> None:
    assert agent_mod._humanize_gap(30) == "刚刚"
    assert agent_mod._humanize_gap(5 * 60) == "5分钟"
    assert agent_mod._humanize_gap(2 * 3600) == "2小时"
    assert agent_mod._humanize_gap(2 * 3600 + 10 * 60) == "2小时10分钟"
    assert agent_mod._humanize_gap(3 * 86400) == "3天"
    assert agent_mod._humanize_gap(3 * 86400 + 2 * 3600) == "3天2小时"


def test_format_reply_window_injects_time_and_stamps() -> None:
    from zoneinfo import ZoneInfo

    bj = ZoneInfo("Asia/Shanghai")
    now = 1_700_000_000.0
    t_old = now - (3 * 86400 + 2 * 3600)
    t_new = now - 30
    window = [
        {"sender": "wxid_me", "content": "在忙", "timestamp": t_old},
        {"sender": "wxid_her", "content": "在吗", "timestamp": t_new},
    ]
    out = agent_mod._format_reply_window(window, "wxid_me", now=now)
    assert "【当前时刻】" in out
    wd = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][
        datetime.fromtimestamp(now, bj).weekday()
    ]
    assert wd in out
    assert "距最后一条消息已过 刚刚" in out  # 对方刚发
    assert f"[{datetime.fromtimestamp(t_old, bj):%m-%d %H:%M}] 我方(最近)：在忙" in out
    assert f"[{datetime.fromtimestamp(t_new, bj):%m-%d %H:%M}] 对方：在吗" in out


def test_format_reply_window_renders_in_shanghai_tz() -> None:
    # 锁死时区：epoch 1700000000 = UTC 22:13、北京次日 06:13。
    # 默认 WEFLOW_TZ=Asia/Shanghai，故即便在 UTC 机器（如容器/CI）也应出 06:13 而非 22:13。
    out = agent_mod._format_reply_window(
        [{"sender": "wxid_her", "content": "在吗", "timestamp": 1_700_000_000}],
        "wxid_me",
        now=1_700_000_060,
    )
    assert "[11-15 06:13] 对方：在吗" in out
    assert "2023-11-15 周三 06:14" in out


def test_format_reply_window_marks_latest_self_message() -> None:
    now = 1_700_000_000.0
    window = [
        {"sender": "wxid_me", "content": "随便你", "timestamp": now - 300},
        {"sender": "wxid_her", "content": "嗯", "timestamp": now - 200},
        {"sender": "wxid_me", "content": "那算了", "timestamp": now - 100},
        {"sender": "wxid_her", "content": "好难受", "timestamp": now - 10},
    ]
    out = agent_mod._format_reply_window(window, "wxid_me", now=now)
    assert "我方(最近)：那算了" in out  # 只有最后一条我方被标显著
    assert "我方：随便你" in out and "我方(最近)：随便你" not in out  # 早先的我方不标
    assert out.count("我方(最近)") == 1


def test_format_reply_window_no_self_message_has_no_marker() -> None:
    now = 1_700_000_000.0
    window = [{"sender": "wxid_her", "content": "在吗", "timestamp": now - 10}]
    out = agent_mod._format_reply_window(window, "wxid_me", now=now)
    assert "(最近)" not in out


def test_format_reply_window_empty_returns_blank() -> None:
    # 空 rows 与「只有空内容」都返回空串，保住上游判空 guard
    assert agent_mod._format_reply_window([], "wxid_me", now=1.0) == ""
    assert (
        agent_mod._format_reply_window(
            [{"sender": "wxid_me", "content": "   ", "timestamp": 1.0}], "wxid_me", now=2.0
        )
        == ""
    )


def test_format_reply_window_now_defaults_to_walltime() -> None:
    out = agent_mod._format_reply_window(
        [{"sender": "wxid_her", "content": "嗨", "timestamp": 1.0}], "wxid_me"
    )
    assert "【当前时刻】" in out and "对方：嗨" in out


# ============================================================
# 回复助手：chat_reply_suggest prompt + suggest_replies
# ============================================================


def test_chat_reply_suggest_prompt_loads() -> None:
    from analyzer.prompt_loader import load_prompt

    t = load_prompt("chat_reply_suggest")
    s = t.format(
        self_name="阿明",
        other_name="薇",
        n=3,
        persp="视角：你是阿明…",
        self_samples="- 在啊\n- 笑死",
        prev_thread="目标：把约饭敲定到周六",
    )
    assert "薇" in s and "阿明" in s
    assert "suggestions" in s and "coach" in s
    assert "- 在啊" in s and "- 笑死" in s
    assert "把约饭敲定到周六" in s  # 上一轮主线被注入


def _setup_persona_with_l5(tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """统一：DATA_DIR 隔离 + 建 l5.md + members.json（persona=demo）。"""
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    (tmp_persona_dir / "l5.md").write_text("# 全景档案\n这是 L5 内容", encoding="utf-8")
    save_members(
        Member(id="wxid_me", name="阿明"),
        Member(id="wxid_her", name="薇"),
        persona="demo",
    )


def test_suggest_replies_parses_and_sanitizes(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)

    def fake_call_llm_json(messages, **kw):
        assert kw.get("persona")  # persona 必须显式传
        return {
            "suggestions": [
                {"text": "刚看到，咋啦？", "tone": "共情", "why": "先接住情绪"},
                {"text": "", "tone": "x", "why": "空文本应被丢"},
                {"text": "晚点细聊", "tone": "务实", "why": "推进"},
            ]
        }

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    window = [{"sender": "wxid_her", "content": "今天好累", "timestamp": 1, "type": 0}]
    res = agent_mod.suggest_replies(window, owner_id="wxid_me", persona="demo", max_items=3)
    out = res["items"]
    assert [s["text"] for s in out] == ["刚看到，咋啦？", "晚点细聊"]
    assert out[0]["tone"] == "共情" and out[0]["why"]
    assert res["coach"] == ""  # 未给 coach 时降级空串


def test_chat_opener_suggest_prompt_loads() -> None:
    s = agent_mod.load_prompt("chat_opener_suggest").format(
        self_name="我",
        other_name="她",
        n=3,
        persp="（视角说明）",
        prev_thread="（首轮，暂无主线）",
        self_samples="- 在吗",
    )
    assert "主动" in s and "coach" in s


def test_suggest_proactive_openers_works_with_empty_window(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}

    def fake_call_llm_json(messages, **kw):
        assert kw.get("persona")
        captured["user"] = messages[1]["content"]
        return {
            "coach": "现在适合找她",
            "suggestions": [{"text": "在忙不", "tone": "试探", "why": "轻起话头"}],
        }

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    # 空窗口也要能出（主动发起核心差异）
    res = agent_mod.suggest_proactive_openers([], owner_id="wxid_me", persona="demo", max_items=3)
    assert res["coach"] == "现在适合找她"
    assert res["items"] and res["items"][0]["text"] == "在忙不"
    assert "冷启动" in captured["user"]  # 空窗口走冷启动文案
    assert "【当前时刻】" in captured["user"]  # 深夜主动起话头也知道点


def test_suggest_proactive_openers_uses_window_when_present(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["user"] = messages[1]["content"]
        return {"coach": "c", "suggestions": [{"text": "早呀", "tone": "接续", "why": "w"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    # 最后一条是我方也照常出（被动 reply 会短路，opener 不短路）
    window = [{"sender": "wxid_me", "content": "睡了", "timestamp": 1, "type": 0}]
    res = agent_mod.suggest_proactive_openers(window, owner_id="wxid_me", persona="demo")
    assert res["items"][0]["text"] == "早呀"
    assert "最近对话" in captured["user"]  # 有窗口走最近对话文案


def test_suggest_proactive_openers_returns_empty_without_l5(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 只隔离 DATA_DIR、不建 l5.md → 无 L5
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)
    res = agent_mod.suggest_proactive_openers([], owner_id=None, persona="demo")
    assert res == {"coach": "", "items": []}


def test_suggest_replies_injects_route_directive(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"coach": "c", "suggestions": [{"text": "好", "tone": "", "why": ""}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    window = [{"sender": "wxid_her", "content": "在吗", "timestamp": 1, "type": 0}]
    agent_mod.suggest_replies(
        window,
        owner_id="wxid_me",
        persona="demo",
        route_directive="【关心】：轻问近况（注意：别说教）",
    )
    assert "作战指令" in captured["system"]
    assert "轻问近况" in captured["system"]


def test_suggest_replies_no_route_directive_clean(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "", "why": ""}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert "作战指令" not in captured["system"]


def test_suggest_proactive_openers_injects_route_directive(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"coach": "c", "suggestions": [{"text": "嗨", "tone": "", "why": ""}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_proactive_openers(
        [],
        owner_id="wxid_me",
        persona="demo",
        route_directive="【调侃】：接梗（注意：别油）",
    )
    assert "作战指令" in captured["system"]
    assert "接梗" in captured["system"]


def test_parse_reply_result_keeps_multi_bubbles() -> None:
    data = {
        "coach": "c",
        "suggestions": [
            {"text": "在啊", "bubbles": ["在啊", "刚看到", "咋啦"], "tone": "t", "why": "w"}
        ],
    }
    res = agent_mod._parse_reply_result(data, 3)
    assert res["items"][0]["bubbles"] == ["在啊", "刚看到", "咋啦"]
    assert res["items"][0]["text"] == "在啊"


def test_parse_reply_result_drops_single_or_empty_bubbles() -> None:
    data = {
        "suggestions": [
            {"text": "好", "bubbles": ["好"], "tone": "", "why": ""},
            {"text": "嗯", "bubbles": ["", "  "], "tone": "", "why": ""},
        ]
    }
    items = agent_mod._parse_reply_result(data, 5)["items"]
    assert "bubbles" not in items[0]
    assert "bubbles" not in items[1]


def test_parse_reply_result_caps_bubbles_to_four() -> None:
    data = {
        "suggestions": [
            {"text": "a", "bubbles": ["a", "b", "c", "d", "e", "f"], "tone": "", "why": ""}
        ]
    }
    assert agent_mod._parse_reply_result(data, 5)["items"][0]["bubbles"] == ["a", "b", "c", "d"]


def test_parse_reply_result_ignores_non_list_bubbles() -> None:
    data = {"suggestions": [{"text": "好", "bubbles": "在啊刚看到", "tone": "", "why": ""}]}
    assert "bubbles" not in agent_mod._parse_reply_result(data, 5)["items"][0]


def test_suggest_replies_returns_empty_on_error(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("llm down")

    monkeypatch.setattr(agent_mod, "call_llm_json", boom)
    assert agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "hi", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    ) == {"coach": "", "items": []}


def test_suggest_replies_empty_window_returns_empty(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    assert agent_mod.suggest_replies([], owner_id="wxid_me", persona="demo") == {
        "coach": "",
        "items": [],
    }


def test_suggest_replies_facts_depth_injects_facts(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(
        agent_mod,
        "facts_list_keys",
        lambda **k: [{"key": "basic.birthday", "value": "03-14"}],
    )
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["user"] = messages[-1]["content"]
        return {"suggestions": [{"text": "生日记得啦", "tone": "务实", "why": "点出在意"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    res = agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "记得我生日不", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
        depth="facts",
    )
    assert res["items"] and "basic.birthday" in captured["user"]


def test_suggest_replies_invalid_depth_falls_back_to_l5(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(
        agent_mod,
        "call_llm_json",
        lambda m, **k: {"suggestions": [{"text": "嗯", "tone": "x", "why": "y"}]},
    )
    res = agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "hi", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
        depth="不存在的档",
    )
    assert res["items"] and res["items"][0]["text"] == "嗯"  # 非法 depth 不报错，按 l5 跑通


def test_suggest_replies_prefers_l5_core_over_full_l5(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """存在 l5_core.md 时优先用它（省 token），不塞完整 l5.md。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)  # 写了 l5.md「这是 L5 内容」
    (tmp_persona_dir / "l5_core.md").write_text("核心画像标记CORE", encoding="utf-8")
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert "核心画像标记CORE" in captured["system"]
    assert "这是 L5 内容" not in captured["system"]  # 没塞完整 l5


def test_suggest_replies_falls_back_to_full_l5_when_no_core(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无 l5_core.md 时回退完整 l5.md（兼容老 persona）。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)  # 仅 l5.md
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert "这是 L5 内容" in captured["system"]


# ============================================================
# 回复助手：tools 深度档（受限工具循环）
# ============================================================


class _FakeFn:
    def __init__(self, name: str, args: dict):
        self.name = name
        self.arguments = json.dumps(args)


class _FakeToolCall:
    def __init__(self, name: str, args: dict):
        self.id = "tc1"
        self.function = _FakeFn(name, args)


class _FakeMsg:
    def __init__(self, *, tool_calls=None, content=None):
        self.tool_calls = tool_calls
        self.content = content

    def model_dump(self) -> dict:
        d: dict = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            d["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in self.tool_calls
            ]
        return d


class _FakeResp:
    def __init__(self, msg: _FakeMsg):
        self.choices = [type("C", (), {"message": msg})()]


def _fake_tool_call_response(name: str, args: dict) -> _FakeResp:
    return _FakeResp(_FakeMsg(tool_calls=[_FakeToolCall(name, args)]))


def _fake_text_response(text: str) -> _FakeResp:
    return _FakeResp(_FakeMsg(content=text))


def test_suggest_replies_with_tools_runs_bounded_loop(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    calls = {"n": 0}

    def fake_completion(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_tool_call_response("search_l1", {"query": "最近吵架"})
        return _fake_text_response(
            '{"suggestions":[{"text":"我懂你","tone":"共情","why":"接情绪"}]}'
        )

    monkeypatch.setattr(agent_mod.litellm, "completion", fake_completion)
    monkeypatch.setattr(agent_mod, "search_l1", lambda *a, **k: "[]")  # 工具执行打桩

    res = agent_mod.suggest_replies_with_tools(
        [{"sender": "wxid_her", "content": "你根本不在乎我", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
        max_items=3,
    )
    assert res["items"] and res["items"][0]["text"] == "我懂你"
    assert calls["n"] == 2  # 跑了「工具 → JSON」两轮


def test_suggest_replies_with_tools_caps_rounds(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(
        agent_mod.litellm,
        "completion",
        lambda **kw: _fake_tool_call_response("list_facts", {}),
    )
    monkeypatch.setattr(agent_mod, "list_facts", lambda *a, **k: '{"facts":[]}')
    res = agent_mod.suggest_replies_with_tools(
        [{"sender": "wxid_her", "content": "hi", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert res == {"coach": "", "items": []}


# ============================================================
# 全场景军师：analyze_scene（取证工具循环 + 思考模式）
# ============================================================


def test_chat_scene_analyze_prompt_loads() -> None:
    s = agent_mod.load_prompt("chat_scene_analyze").format(
        self_name="我",
        other_name="她",
        n=3,
        persp="（视角）",
        self_samples="- 在吗",
    )
    assert "全场景" in s and "routes" in s and "{{" not in s


def test_parse_scene_result_sanitizes_and_fills_ids() -> None:
    data = {
        "analysis": {"read": " 她在忙 ", "signals": ["证据A", "", "  "], "pitfalls": ["别查岗"]},
        "routes": [
            {
                "title": "轻松接续",
                "direction": "顺着回血梗",
                "why": "熟",
                "risk": "别尬",
                "sample": "回血没",
            },
            {"title": "", "direction": ""},  # 空路线应被丢
            {"direction": "只给方向", "why": "", "risk": ""},  # 无 id → 补 r3
        ],
    }
    out = agent_mod._parse_scene_result(data, 3)
    assert out["analysis"]["read"] == "她在忙"
    assert out["analysis"]["signals"] == ["证据A"]
    assert out["analysis"]["pitfalls"] == ["别查岗"]
    out2 = agent_mod._parse_scene_result(data, 3)
    ids = [r["id"] for r in out["routes"]]
    assert ids == [r["id"] for r in out2["routes"]]  # 内容确定性：同输入同 id
    assert len(set(ids)) == len(ids) == 2  # 两条不同内容 → 两个不同 id
    assert all(isinstance(i, str) and i for i in ids)
    assert out["routes"][0]["sample"] == "回血没"
    assert "sample" not in out["routes"][1]  # 第二条（原第三条）无 sample


def test_parse_scene_result_route_id_is_content_stable() -> None:
    same_a = {"routes": [{"title": "推进亲密", "direction": "借工作话题深入关心"}]}
    same_b = {
        "routes": [{"id": "r1", "title": "推进亲密", "direction": "借工作话题深入关心"}]
    }  # model 给的 id 应被忽略
    diff = {"routes": [{"title": "缓和矛盾", "direction": "先道歉再讲理"}]}
    id_a = agent_mod._parse_scene_result(same_a, 3)["routes"][0]["id"]
    id_b = agent_mod._parse_scene_result(same_b, 3)["routes"][0]["id"]
    id_diff = agent_mod._parse_scene_result(diff, 3)["routes"][0]["id"]
    assert id_a == id_b  # 同策略（含忽略 model id）→ 同分支 id
    assert id_a != id_diff  # 异策略 → 不同分支 id


def test_parse_scene_result_caps_routes_to_max() -> None:
    data = {"routes": [{"title": f"t{i}", "direction": "d"} for i in range(6)]}
    assert len(agent_mod._parse_scene_result(data, 3)["routes"]) == 3


def test_analyze_scene_parses_final_json_without_tools(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    payload = json.dumps(
        {
            "analysis": {"read": "她最近累", "signals": ["昨天说加班"], "pitfalls": ["别催"]},
            "routes": [
                {
                    "id": "r1",
                    "title": "关心",
                    "direction": "轻问近况",
                    "why": "她累",
                    "risk": "别说教",
                }
            ],
        }
    )
    monkeypatch.setattr(
        agent_mod.litellm, "completion", lambda *a, **k: _fake_text_response(payload)
    )
    window = [{"sender": "wxid_her", "content": "今天好累", "timestamp": 1, "type": 0}]
    out = agent_mod.analyze_scene(window, owner_id="wxid_me", persona="demo", max_routes=3)
    assert out["analysis"]["read"] == "她最近累"
    assert out["routes"][0]["title"] == "关心"


def test_with_scene_goal_appends_when_set_and_noop_when_empty() -> None:
    assert agent_mod._with_scene_goal("档案", "") == "档案"
    out = agent_mod._with_scene_goal("档案", "  和她发展更深的关系  ")
    assert "我的长期目标" in out and "和她发展更深的关系" in out


def test_analyze_scene_injects_goal_into_system(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}
    payload = json.dumps(
        {
            "analysis": {"read": "", "signals": [], "pitfalls": []},
            "routes": [{"id": "r1", "title": "推进", "direction": "深入"}],
        }
    )

    def fake_completion(*a, **k):
        captured["system"] = k["messages"][0]["content"]
        return _fake_text_response(payload)

    monkeypatch.setattr(agent_mod.litellm, "completion", fake_completion)
    window = [{"sender": "wxid_her", "content": "今天好累", "timestamp": 1, "type": 0}]
    agent_mod.analyze_scene(
        window, owner_id="wxid_me", persona="demo", max_routes=3, goal="和她发展更深的关系"
    )
    assert "我的长期目标" in captured["system"] and "和她发展更深的关系" in captured["system"]


def test_analyze_scene_empty_window_still_analyzes(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空窗口不再早退：有 L5 就照常分析，user 消息带「暂无近期片段」占位。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    captured = {}
    payload = json.dumps(
        {
            "analysis": {"read": "基于档案判读", "signals": [], "pitfalls": []},
            "routes": [{"id": "r1", "title": "稳", "direction": "稳着来"}],
        }
    )

    def fake_completion(*a, **k):
        captured["user"] = k["messages"][1]["content"]
        return _fake_text_response(payload)

    monkeypatch.setattr(agent_mod.litellm, "completion", fake_completion)
    out = agent_mod.analyze_scene([], owner_id="wxid_me", persona="demo")
    assert out["analysis"]["read"] == "基于档案判读"
    assert out["routes"][0]["title"] == "稳"
    assert "暂无" in captured["user"] and "get_window" in captured["user"]


def test_analyze_scene_uses_scene_tools_with_get_window(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """深度分析放开 get_window：工具集含它，且模型可成功调用。"""
    assert "get_window" in agent_mod._SCENE_TOOL_NAMES
    assert "get_window" in {t["function"]["name"] for t in agent_mod.SCENE_TOOLS}
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    payload = json.dumps(
        {
            "analysis": {"read": "查了最近对话", "signals": ["昨天聊到加班"], "pitfalls": []},
            "routes": [{"id": "r1", "title": "关心", "direction": "轻问近况"}],
        }
    )
    calls = {"n": 0}

    def fake_completion(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_tool_call_response("get_window", {"date": "2026-07-01"})
        return _fake_text_response(payload)

    monkeypatch.setattr(agent_mod.litellm, "completion", fake_completion)
    monkeypatch.setattr(agent_mod, "get_window", lambda *a, **k: "[]")
    window = [{"sender": "wxid_her", "content": "在吗", "timestamp": 1, "type": 0}]
    out = agent_mod.analyze_scene(window, owner_id="wxid_me", persona="demo", max_routes=3)
    assert out["analysis"]["read"] == "查了最近对话"
    assert out["routes"][0]["title"] == "关心"


def test_analyze_scene_no_l5_returns_empty(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths_mod, "DATA_DIR", tmp_persona_dir.parent.parent)  # 不建 l5.md
    window = [{"sender": "wxid_her", "content": "hi", "timestamp": 1, "type": 0}]
    out = agent_mod.analyze_scene(window, owner_id="wxid_me", persona="demo")
    assert out["routes"] == [] and out["analysis"]["read"] == ""


def test_analyze_scene_forces_final_json_after_tool_rounds(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型每轮都调工具、耗尽轮数后，强制一次『不带 tools』的最终调用产出 JSON。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    payload = json.dumps(
        {
            "analysis": {"read": "收尾判读", "signals": ["证据"], "pitfalls": []},
            "routes": [{"id": "r1", "title": "稳", "direction": "稳着来"}],
        }
    )
    calls = {"n": 0}

    def fake_completion(*a, **k):
        calls["n"] += 1
        if k.get("tools"):  # 带工具的轮：继续调工具，逼到超轮
            return _fake_tool_call_response("list_facts", {"prefix": "x"})
        return _fake_text_response(payload)  # 强制最终轮（无 tools）：直接产 JSON

    monkeypatch.setattr(agent_mod.litellm, "completion", fake_completion)
    monkeypatch.setattr(agent_mod, "list_facts", lambda **kw: "[]")  # 工具不真查库
    window = [{"sender": "wxid_her", "content": "在吗", "timestamp": 1, "type": 0}]
    out = agent_mod.analyze_scene(window, owner_id="wxid_me", persona="demo", max_routes=3)
    assert out["analysis"]["read"] == "收尾判读"
    assert out["routes"][0]["title"] == "稳"
    assert calls["n"] == agent_mod.MAX_REPLY_TOOL_ROUNDS + 1  # N 轮工具 + 1 次强制最终


# ============================================================
# 回复助手：_self_style_samples 采样本人真实原话
# ============================================================


class _FakeCursor:
    def __init__(self, rows: list[tuple]):
        self._rows = rows

    def fetchall(self) -> list[tuple]:
        return self._rows


class _FakeCon:
    def __init__(self, rows: list[tuple]):
        self._rows = rows

    def execute(self, *a, **k) -> _FakeCursor:
        return _FakeCursor(self._rows)


def test_self_style_samples_dedups_filters_and_caps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """chat.duckdb 命中：去重 + 截断到 limit + 过滤空串，不做长度上限。"""
    long_text = "好" * 200  # 本人偶尔的长消息也应保留（无上限）
    rows = [
        ("在啊",),
        ("在啊",),  # 重复
        ("   ",),  # 仅空白 → 过滤
        (None,),  # None → 过滤
        (long_text,),  # 超长 → 保留
        ("笑死",),
        ("好的好的",),  # 超出 limit 后丢弃
    ]
    monkeypatch.setattr(agent_mod, "_con", lambda persona: _FakeCon(rows))
    out = agent_mod._self_style_samples(
        "demo", self_name="阿明", owner_id="wxid_me", window=[], limit=3
    )
    assert out == ["在啊", long_text, "笑死"]


def test_self_style_samples_falls_back_to_window_on_db_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB 抛异常 → 兜底用窗口里 sender==owner_id 的我方消息。"""

    def boom(persona):
        raise RuntimeError("db down")

    monkeypatch.setattr(agent_mod, "_con", boom)
    window = [
        {"sender": "wxid_her", "content": "你在干嘛"},  # 对方 → 不取
        {"sender": "wxid_me", "content": "在写代码"},
        {"sender": "wxid_me", "content": "  "},  # 空白 → 过滤
        {"sender": "wxid_me", "content": "在写代码"},  # 重复 → 去重
        {"sender": "wxid_me", "content": "马上好"},
    ]
    out = agent_mod._self_style_samples(
        "demo", self_name="阿明", owner_id="wxid_me", window=window, limit=10
    )
    assert out == ["在写代码", "马上好"]


def test_self_style_samples_zero_limit_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_mod, "_con", lambda persona: _FakeCon([("在啊",)]))
    assert (
        agent_mod._self_style_samples(
            "demo", self_name="阿明", owner_id="wxid_me", window=[], limit=0
        )
        == []
    )


def test_suggest_replies_injects_self_samples_into_system(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有 few-shot 样本时，system prompt 含逐条 `- 样本`。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(agent_mod, "_self_style_samples", lambda *a, **k: ["在啊", "笑死"])
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert "- 在啊" in captured["system"] and "- 笑死" in captured["system"]


def test_suggest_replies_empty_samples_uses_fallback_text(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无样本时，system prompt 落到「暂无历史样本」兜底文案。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(agent_mod, "_self_style_samples", lambda *a, **k: [])
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert "暂无历史样本" in captured["system"]


def test_suggest_replies_returns_coach_advice(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型给了 coach 字段 → 原样回到结果（军师建议）。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(
        agent_mod,
        "call_llm_json",
        lambda m, **k: {
            "coach": "她在试探你在不在，顺势接住别冷场",
            "suggestions": [{"text": "在呢", "tone": "认真", "why": "接住"}],
        },
    )
    res = agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert res["coach"] == "她在试探你在不在，顺势接住别冷场"
    assert res["items"][0]["text"] == "在呢"


def test_suggest_replies_missing_coach_defaults_empty(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型没给 coach（老格式）→ 降级空串，不报错。"""
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(
        agent_mod,
        "call_llm_json",
        lambda m, **k: {"suggestions": [{"text": "在呢", "tone": "x", "why": "y"}]},
    )
    res = agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
    )
    assert res["coach"] == "" and res["items"][0]["text"] == "在呢"


def test_suggest_replies_injects_prior_thread(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(agent_mod, "_self_style_samples", lambda *a, **k: [])
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",
        prior_thread="目标：把约饭敲定到周六",
    )
    assert "把约饭敲定到周六" in captured["system"]


def test_suggest_replies_empty_prior_thread_uses_fallback(
    tmp_persona_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_persona_with_l5(tmp_persona_dir, monkeypatch)
    monkeypatch.setattr(agent_mod, "_self_style_samples", lambda *a, **k: [])
    captured = {}

    def fake_call_llm_json(messages, **kw):
        captured["system"] = messages[0]["content"]
        return {"suggestions": [{"text": "好", "tone": "x", "why": "y"}]}

    monkeypatch.setattr(agent_mod, "call_llm_json", fake_call_llm_json)
    agent_mod.suggest_replies(
        [{"sender": "wxid_her", "content": "在吗", "type": 0}],
        owner_id="wxid_me",
        persona="demo",  # 不传 prior_thread
    )
    assert agent_mod._NO_PREV_THREAD in captured["system"]  # 落到占位文案


# ============================================================
# _StreamingReplyExtractor：增量抽 coach + suggestions 元素
# ============================================================


def _run_extractor(chunks: list[str]) -> list[dict]:
    """按给定分片顺序喂入 extractor，收集所有抽出的事件。"""
    ext = agent_mod._StreamingReplyExtractor()
    out: list[dict] = []
    for c in chunks:
        out.extend(ext.feed(c))
    return out


_SAMPLE_JSON = (
    '{"coach": "她在试探，接住别冷场", "suggestions": ['
    '{"text": "在的，刚看到", "tone": "务实", "why": "先回应"}, '
    '{"text": "在忙啥呢", "tone": "关心", "why": "抛回去"}'
    "]}"
)


def test_stream_extractor_whole_chunk() -> None:
    """整段一次喂入：coach 一次 + 两条候选按序抽出。"""
    out = _run_extractor([_SAMPLE_JSON])
    assert out[0] == {"type": "coach", "text": "她在试探，接住别冷场"}
    items = [e["item"]["text"] for e in out if e["type"] == "reply_item"]
    assert items == ["在的，刚看到", "在忙啥呢"]


def test_stream_extractor_char_by_char_no_dupes() -> None:
    """逐字符喂入（最刁钻的跨边界）：结果与整段一致，且 coach 只出一次。"""
    out = _run_extractor(list(_SAMPLE_JSON))
    coaches = [e for e in out if e["type"] == "coach"]
    items = [e["item"]["text"] for e in out if e["type"] == "reply_item"]
    assert len(coaches) == 1 and coaches[0]["text"] == "她在试探，接住别冷场"
    assert items == ["在的，刚看到", "在忙啥呢"]


def test_stream_extractor_split_mid_object() -> None:
    """在对象中间、字符串中间硬切：闭合前不冒、闭合后恰好冒一次。"""
    mid = len(_SAMPLE_JSON) // 2
    out = _run_extractor([_SAMPLE_JSON[:mid], _SAMPLE_JSON[mid:]])
    items = [e["item"]["text"] for e in out if e["type"] == "reply_item"]
    assert items == ["在的，刚看到", "在忙啥呢"]


def test_stream_extractor_skips_empty_text_item() -> None:
    """空 text 的候选被跳过（与 _coerce_reply_item 一致）。"""
    raw = '{"suggestions": [{"text": "", "tone": "x"}, {"text": "有效", "tone": "y"}]}'
    out = _run_extractor(list(raw))
    items = [e["item"]["text"] for e in out if e["type"] == "reply_item"]
    assert items == ["有效"]
