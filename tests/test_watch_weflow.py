"""测试 scripts.watch_weflow 的 SSE 解析与触发判定（纯函数）。"""

from __future__ import annotations

from scripts.watch_weflow import parse_sse_event, should_trigger


def test_parse_sse_event_extracts_json() -> None:
    block = 'event: message.new\ndata: {"event":"message.new","sessionId":"wxid_a","rawid":"99","content":"hi"}'
    ev = parse_sse_event(block)
    assert ev["event"] == "message.new"
    assert ev["sessionId"] == "wxid_a"
    assert ev["rawid"] == "99"


def test_parse_sse_event_ignores_non_message() -> None:
    assert parse_sse_event(": heartbeat") is None
    assert parse_sse_event("event: message.revoke\ndata: {}") == {}  # 空 data 容错


def test_should_trigger_threshold_and_target_filter() -> None:
    # 非目标会话不计数
    assert (
        should_trigger(
            pending=0,
            ev={"event": "message.new", "sessionId": "other", "rawid": "1"},
            talker="wxid_a",
            threshold=2,
        )[0]
        == 0
    )
    # 目标会话累计达阈值 → 触发
    n, fire = should_trigger(
        pending=1,
        ev={"event": "message.new", "sessionId": "wxid_a", "rawid": "2"},
        talker="wxid_a",
        threshold=2,
    )
    assert n == 2 and fire is True
