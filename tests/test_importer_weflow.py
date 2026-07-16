"""测试 analyzer.importer_weflow 的纯转换逻辑（无网络）。"""

from __future__ import annotations

import json

from analyzer.importer_weflow import chatlab_to_rows


def _sample():
    meta = {"name": "薇", "platform": "wechat", "type": "private", "ownerId": "wxid_me"}
    members = [
        {"platformId": "wxid_me", "accountName": "我", "avatar": "a.jpg"},
        {"platformId": "wxid_her", "accountName": "薇", "avatar": "b.jpg"},
    ]
    messages = [
        {
            "sender": "wxid_her",
            "accountName": "薇",
            "timestamp": 100,
            "type": 0,
            "content": "在吗",
            "platformMessageId": "m1",
        },
        {
            "sender": "wxid_me",
            "accountName": "我",
            "timestamp": 110,
            "type": 5,
            "content": "[表情]",
            "platformMessageId": "m2",
        },  # emoji → 丢
        {
            "sender": "wxid_her",
            "accountName": "薇",
            "timestamp": 120,
            "type": 80,
            "content": "撤回提示",
        },  # 系统消息且无 ID → 丢
        {
            "sender": "wxid_me",
            "accountName": "我",
            "timestamp": 130,
            "type": 25,
            "content": "回复",
            "platformMessageId": "m4",
            "replyToMessageId": "m1",
        },
    ]
    return meta, members, messages


def test_chatlab_to_rows_shapes_and_filters() -> None:
    rows = list(chatlab_to_rows(*_sample()))
    assert rows[0] == {
        "_type": "header",
        "meta": {"name": "薇", "platform": "wechat", "type": "private", "ownerId": "wxid_me"},
    }
    members = [r for r in rows if r["_type"] == "member"]
    assert [m["platformId"] for m in members] == ["wxid_me", "wxid_her"]
    msgs = [r for r in rows if r["_type"] == "message"]
    # 只剩 type 0 与 25，且都带 platformMessageId
    assert [m["platformMessageId"] for m in msgs] == ["m1", "m4"]
    assert all(m.get("platformMessageId") for m in msgs)
    # type 25 保留 replyToMessageId
    assert msgs[1]["replyToMessageId"] == "m1"
    # 字段映射齐全
    assert msgs[0] == {
        "_type": "message",
        "timestamp": 100,
        "sender": "wxid_her",
        "accountName": "薇",
        "content": "在吗",
        "type": 0,
        "platformMessageId": "m1",
        "replyToMessageId": None,
    }


def test_chatlab_to_rows_drops_message_without_id_even_if_kept_type() -> None:
    meta = {"type": "private"}
    msgs = [{"sender": "x", "timestamp": 1, "type": 0, "content": "无ID"}]
    rows = [r for r in chatlab_to_rows(meta, [], msgs) if r["_type"] == "message"]
    assert rows == []  # KEEP 类型但缺 platformMessageId → 仍丢弃（否则 merge 会拒绝整文件）


def test_resolve_since_fallback_chain(tmp_persona_dir, monkeypatch) -> None:
    import analyzer.paths as paths
    from analyzer.importer_weflow import resolve_since, write_watermark
    from analyzer.paths import raws_dir, weflow_sync_path

    # raws_dir/weflow_sync_path 读 paths 模块级 DATA_DIR（import 时捕获），需显式隔离到 tmp。
    monkeypatch.setattr(paths, "DATA_DIR", tmp_persona_dir.parent.parent)

    # 1) 无状态文件 + 无 full → 0
    assert resolve_since("demo", overlap=0) == 0

    # 2) 有 full（max ts=500），无状态文件 → 500 - overlap
    full = raws_dir("demo") / "full_2026-01-01.jsonl"
    full.write_text(
        json.dumps(
            {
                "_type": "message",
                "type": 0,
                "content": "x",
                "timestamp": 500,
                "sender": "A",
                "platformMessageId": "m1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert resolve_since("demo", overlap=10) == 490

    # 3) 有状态文件（watermark=900）→ 优先用它
    write_watermark("demo", talker="wxid_x", watermark=900)
    assert resolve_since("demo", overlap=10) == 890
    assert weflow_sync_path("demo").exists()


def test_pull_session_paginates(monkeypatch) -> None:
    from analyzer import importer_weflow as imp

    pages = [
        {
            "meta": {"type": "private", "name": "薇"},
            "members": [{"platformId": "wxid_a", "accountName": "薇"}],
            "messages": [
                {
                    "sender": "wxid_a",
                    "timestamp": 1,
                    "type": 0,
                    "content": "1",
                    "platformMessageId": "m1",
                }
            ],
            "sync": {"hasMore": True, "nextOffset": 5000, "watermark": 1},
        },
        {
            "meta": {"type": "private", "name": "薇"},
            "members": [],
            "messages": [
                {
                    "sender": "wxid_a",
                    "timestamp": 2,
                    "type": 0,
                    "content": "2",
                    "platformMessageId": "m2",
                }
            ],
            "sync": {"hasMore": False, "watermark": 2},
        },
    ]

    class FakeResp:
        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._d

    class FakeClient:
        def __init__(self, *a, **k):
            self.calls = []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params=None, headers=None, timeout=None):
            self.calls.append(params)
            return FakeResp(pages[len(self.calls) - 1])

    monkeypatch.setattr(imp.httpx, "Client", FakeClient)

    _meta, members, msgs, watermark = imp.pull_session("http://x:5031", "tok", "wxid_a", since=0)
    assert [m["platformMessageId"] for m in msgs] == ["m1", "m2"]
    assert members[0]["platformId"] == "wxid_a"
    assert watermark == 2


def test_pull_session_transcribe_voice_flag(monkeypatch) -> None:
    """transcribe_voice=True → params 带 transcribeVoice=true、取消单请求超时；默认则不带、timeout=60。"""
    from analyzer import importer_weflow as imp

    page = {
        "meta": {"type": "private"},
        "members": [],
        "messages": [],
        "sync": {"hasMore": False, "watermark": 0},
    }
    captured: dict = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return page

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params=None, headers=None, timeout=None):
            captured["params"] = params
            captured["timeout"] = timeout
            return FakeResp()

    monkeypatch.setattr(imp.httpx, "Client", FakeClient)

    imp.pull_session("http://x:5031", "tok", "wxid_a", since=0)
    assert "transcribeVoice" not in captured["params"]
    assert captured["timeout"] == 60.0

    imp.pull_session("http://x:5031", "tok", "wxid_a", since=0, transcribe_voice=True)
    assert captured["params"]["transcribeVoice"] == "true"
    assert captured["timeout"] is None


def test_pull_recent_window_returns_most_recent_within_window(monkeypatch) -> None:
    """快路径要「窗口内最新的 limit 条」：翻到末尾、过滤、按时间取尾部。"""
    from analyzer import importer_weflow as imp

    page = {
        "meta": {"type": "private", "name": "薇", "ownerId": "wxid_me"},
        "members": [{"platformId": "wxid_her", "accountName": "薇"}],
        "messages": [
            {
                "sender": "wxid_her",
                "timestamp": 100,
                "type": 0,
                "content": "最旧",
                "platformMessageId": "m1",
            },
            {
                "sender": "wxid_me",
                "timestamp": 110,
                "type": 5,
                "content": "[表情]",
                "platformMessageId": "m2",
            },  # 丢
            {
                "sender": "wxid_her",
                "timestamp": 120,
                "type": 0,
                "content": "中间",
                "platformMessageId": "m3",
            },
            {
                "sender": "wxid_me",
                "timestamp": 130,
                "type": 25,
                "content": "次新",
                "platformMessageId": "m4",
            },
            {
                "sender": "wxid_her",
                "timestamp": 140,
                "type": 0,
                "content": "最新",
                "platformMessageId": "m5",
            },
        ],
        "sync": {"hasMore": False, "watermark": 140},
    }
    captured = {}

    class FakeResp:
        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._d

    class FakeClient:
        def __init__(self, *a, **k):
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params=None, headers=None, timeout=None):
            self.calls += 1
            captured["params"] = params
            return FakeResp(page)

    monkeypatch.setattr(imp.httpx, "Client", FakeClient)
    monkeypatch.setattr(imp.time, "time", lambda: 10_000)

    owner, rows = imp.pull_recent_window(
        "http://x:5031", "tok", "wxid_her", window_seconds=3600, limit=2
    )
    assert owner == "wxid_me"
    # type 5 被过滤；limit=2 → 取最近 2 条（次新 + 最新），升序
    assert [r["content"] for r in rows] == ["次新", "最新"]
    assert all(r["type"] in (0, 25) for r in rows)
    # 时间窗：since = now(10000) - 3600 透传给分页拉取
    assert captured["params"]["since"] == 6400


def test_parse_sse_event_in_importer() -> None:
    from analyzer.importer_weflow import parse_sse_event

    block = 'event: message.new\ndata: {"event":"message.new","sessionId":"wxid_a","rawid":"9"}'
    ev = parse_sse_event(block)
    assert ev["sessionId"] == "wxid_a" and ev["rawid"] == "9"
    assert parse_sse_event(": ping") is None
