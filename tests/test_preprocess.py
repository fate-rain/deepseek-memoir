"""测试 analyzer.preprocess：消息清洗 / 切片 / 指纹。"""

from __future__ import annotations

import json
from pathlib import Path

from analyzer.preprocess import (
    KEEP_TYPES,
    chunk_fingerprint,
    clean_text,
    extract_quoted,
    load_messages,
    session_to_text,
    split_sessions,
)

# ============================================================
# clean_text / extract_quoted
# ============================================================


def test_clean_text_strips_quote_tail() -> None:
    assert clean_text("早上好[引用 昨晚说的]") == "早上好"
    assert clean_text("  hi  ") == "hi"
    assert clean_text("") == ""
    assert clean_text(None) == ""


def test_extract_quoted_picks_content() -> None:
    assert extract_quoted("是的[引用 你昨天提到的方案]") == "你昨天提到的方案"
    assert extract_quoted("没有引用") is None
    assert extract_quoted(None) is None


# ============================================================
# split_sessions
# ============================================================


def _msg(ts: int, who: str, text: str) -> dict:
    return {
        "ts": ts,
        "dt": "2026-01-01 12:00",
        "who": who,
        "text": text,
        "is_quote": False,
        "quoted": None,
        "msg_id": None,
        "reply_to": None,
    }


def test_split_sessions_by_time_gap() -> None:
    """超过 gap_minutes 的间隙切新会话。"""
    msgs = [
        _msg(1000, "A", "hi"),
        _msg(1100, "B", "hey"),
        # 间隙 > 30min（默认）
        _msg(1000 + 31 * 60 + 100, "A", "next session"),
    ]
    sessions = split_sessions(msgs)
    assert len(sessions) == 2
    assert sessions[0][-1]["text"] == "hey"
    assert sessions[1][0]["text"] == "next session"


def test_split_sessions_by_max_msgs() -> None:
    """消息数达到 max_msgs 即切。"""
    msgs = [_msg(i, "A", "x") for i in range(10)]
    sessions = split_sessions(msgs, max_msgs=3)
    # 第一段满 3 条 → 切；第二段满 3 条 → 切；第三段满 3 条 → 切；剩 1 条
    assert len(sessions) == 4
    assert sum(len(s) for s in sessions) == 10


def test_split_sessions_by_max_chars() -> None:
    """字符数达到 max_chars 即切。"""
    msgs = [_msg(i, "A", "x" * 100) for i in range(10)]
    sessions = split_sessions(msgs, max_chars=250)
    assert len(sessions) >= 3  # 100*N 累计超 250 多次


def test_split_sessions_empty() -> None:
    assert split_sessions([]) == []


# ============================================================
# session_to_text
# ============================================================


def test_session_to_text_renders_quote() -> None:
    session = [
        {**_msg(100, "A", "今天天气好"), "is_quote": False, "quoted": None},
        {
            **_msg(200, "B", "是啊"),
            "is_quote": True,
            "quoted": "昨天说的那个想法",
        },
    ]
    text = session_to_text(session)
    assert "今天天气好" in text
    assert "是啊" in text
    assert "引用对方：昨天说的那个想法" in text


# ============================================================
# load_messages
# ============================================================


def test_load_messages_dedup_and_filter(tmp_path: Path) -> None:
    """跨文件按 platformMessageId 去重 + 过滤图片/系统消息。"""
    f1 = tmp_path / "a.jsonl"
    f2 = tmp_path / "b.jsonl"
    rows1 = [
        {
            "_type": "message",
            "type": 0,
            "content": "hello",
            "timestamp": 100,
            "sender": "A",
            "accountName": "Alice",
            "platformMessageId": "m1",
        },
        {
            "_type": "message",
            "type": 1,
            "content": "图片",
            "timestamp": 110,
            "sender": "A",
            "platformMessageId": "m2",
        },  # 图片，应过滤
        {
            "_type": "message",
            "type": 0,
            "content": "world",
            "timestamp": 200,
            "sender": "B",
            "accountName": "Bob",
            "platformMessageId": "m3",
        },
    ]
    rows2 = [
        # 重复 m1 应被去重
        {
            "_type": "message",
            "type": 0,
            "content": "hello",
            "timestamp": 100,
            "sender": "A",
            "accountName": "Alice",
            "platformMessageId": "m1",
        },
        {
            "_type": "message",
            "type": 0,
            "content": "third",
            "timestamp": 300,
            "sender": "C",
            "platformMessageId": "m4",
        },
    ]
    f1.write_text("\n".join(json.dumps(r) for r in rows1), encoding="utf-8")
    f2.write_text("\n".join(json.dumps(r) for r in rows2), encoding="utf-8")

    msgs = load_messages(f1, f2)
    assert [m["text"] for m in msgs] == ["hello", "world", "third"]
    # 时间升序
    assert msgs[0]["ts"] < msgs[1]["ts"] < msgs[2]["ts"]
    # accountName 优先于 sender
    assert msgs[0]["who"] == "Alice"


def test_load_messages_empty_when_no_paths() -> None:
    assert load_messages() == []


def test_load_messages_type_allowlist(tmp_path) -> None:
    """只保留 type 0(text) / 25(reply)；图片/语音/视频/表情/链接/系统/撤回全丢。"""
    rows = [
        {
            "_type": "message",
            "type": 0,
            "content": "正文",
            "timestamp": 1,
            "sender": "A",
            "platformMessageId": "a",
        },
        {
            "_type": "message",
            "type": 25,
            "content": "回复你",
            "timestamp": 2,
            "sender": "B",
            "platformMessageId": "b",
        },
        {
            "_type": "message",
            "type": 2,
            "content": "[语音]",
            "timestamp": 3,
            "sender": "A",
            "platformMessageId": "c",
        },
        {
            "_type": "message",
            "type": 5,
            "content": "[表情]",
            "timestamp": 4,
            "sender": "B",
            "platformMessageId": "d",
        },
        {
            "_type": "message",
            "type": 7,
            "content": "[链接]",
            "timestamp": 5,
            "sender": "A",
            "platformMessageId": "e",
        },
        {
            "_type": "message",
            "type": 81,
            "content": "撤回",
            "timestamp": 6,
            "sender": "B",
            "platformMessageId": "f",
        },
    ]
    f = tmp_path / "x.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    msgs = load_messages(f)
    assert [m["text"] for m in msgs] == ["正文", "回复你"]


def test_keep_types_is_text_and_reply() -> None:
    assert KEEP_TYPES == {0, 25}


# ============================================================
# chunk_fingerprint
# ============================================================


def test_chunk_fingerprint_stable() -> None:
    chunk = {"start_ts": 1000, "end_ts": 2000, "n_msg": 50}
    fp1 = chunk_fingerprint(chunk)
    fp2 = chunk_fingerprint({**chunk, "id": "different"})
    # id 变化不影响指纹
    assert fp1 == fp2 == "1000-2000-50"
