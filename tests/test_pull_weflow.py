"""测试 scripts.pull_weflow 的纯组装逻辑（无网络、无 merge）。"""

from __future__ import annotations

import json


def test_build_incr_lines_and_filename() -> None:
    from scripts.pull_weflow import build_incr_lines, incr_filename

    meta = {"type": "private", "name": "薇"}
    members = [{"platformId": "wxid_a", "accountName": "薇"}]
    messages = [
        {
            "sender": "wxid_a",
            "timestamp": 1738713600,
            "type": 0,
            "content": "hi",
            "platformMessageId": "m1",
        },
    ]
    lines = build_incr_lines(meta, members, messages)
    parsed = [json.loads(x) for x in lines]
    assert parsed[0]["_type"] == "header"
    assert parsed[1]["_type"] == "member"
    assert parsed[-1]["platformMessageId"] == "m1"
    # 文件名取最后一条 message 的日期（中国时区）
    assert incr_filename(messages) == "incr_2025-02-05.jsonl"


def test_build_incr_lines_empty_messages_returns_empty() -> None:
    from scripts.pull_weflow import build_incr_lines

    assert build_incr_lines({"type": "private"}, [], []) == []
