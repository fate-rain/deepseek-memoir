"""测试 server.reply_suggest 的网关/档位解析与单次生成组装（无真网/无真 SSE）。"""

from __future__ import annotations

import json


def _sse_data_events(resp) -> list[dict]:
    """从 SSE 流响应里收集所有 `data: <json>` 事件（供 opener/analyze 端点断言）。"""
    out: list[dict] = []
    for line in resp.iter_lines():
        s = line.decode() if isinstance(line, (bytes, bytearray)) else line
        if s and s.startswith("data:"):
            out.append(json.loads(s[len("data:") :].strip()))
    return out


def test_build_suggestion_events(monkeypatch) -> None:
    from server import reply_suggest as rs

    captured = {}

    def fake_pull(base, token, talker, *, window_seconds, limit):
        captured["window_seconds"] = window_seconds
        return ("wxid_me", [{"sender": "wxid_her", "content": "在吗", "type": 0}])

    def fake_suggest(window, **kw):
        captured["depth"] = kw.get("depth")
        captured["max_items"] = kw.get("max_items")
        return {
            "coach": "她在试探，接住别冷场",
            "items": [{"text": "在的", "tone": "务实", "why": "回应"}],
        }

    monkeypatch.setattr(rs, "pull_recent_window", fake_pull)
    monkeypatch.setattr(rs, "suggest_replies", fake_suggest)

    events = rs.build_suggestion_events(
        "weiwei", "wxid_her", depth="facts", window_hours=3, max_items=6
    )
    assert events[0]["type"] == "incoming"
    assert events[0]["text"] == "在吗"
    assert events[1]["type"] == "suggestions"
    assert events[1]["items"][0]["text"] == "在的"
    assert events[1]["coach"] == "她在试探，接住别冷场"  # 军师建议随事件下发
    assert events[1]["kind"] == "reply"  # 对方收尾 → 普通候选回复
    assert captured["depth"] == "facts"  # depth 被透传给生成层
    assert captured["max_items"] == 6  # n 被透传给生成层
    assert captured["window_seconds"] == 3 * 3600  # 小时 → 秒透传给 pull


def test_build_suggestion_events_tools_dispatches_to_tools(monkeypatch) -> None:
    from server import reply_suggest as rs

    monkeypatch.setattr(
        rs,
        "pull_recent_window",
        lambda *a, **k: ("wxid_me", [{"sender": "wxid_her", "content": "嗯", "type": 0}]),
    )
    monkeypatch.setattr(
        rs,
        "suggest_replies",
        lambda *a, **k: {"coach": "", "items": [{"text": "L5档", "tone": "", "why": ""}]},
    )
    monkeypatch.setattr(
        rs,
        "suggest_replies_with_tools",
        lambda *a, **k: {"coach": "", "items": [{"text": "工具档", "tone": "", "why": ""}]},
    )
    events = rs.build_suggestion_events("weiwei", "wxid_her", depth="tools")
    assert events[1]["items"][0]["text"] == "工具档"


def test_build_suggestion_events_empty_when_no_suggestions(monkeypatch) -> None:
    from server import reply_suggest as rs

    monkeypatch.setattr(rs, "pull_recent_window", lambda *a, **k: ("wxid_me", []))
    monkeypatch.setattr(rs, "suggest_replies", lambda *a, **k: {"coach": "", "items": []})
    assert rs.build_suggestion_events("weiwei", "wxid_her", depth="l5") == []


def test_build_suggestion_events_self_tail_emits_followup(monkeypatch) -> None:
    """L2：最新一条来自我方 → 不再沉默，转「军师点评 + 接话候选」（走 openers，不走 replies）。"""
    from server import reply_suggest as rs

    monkeypatch.setattr(
        rs,
        "pull_recent_window",
        lambda *a, **k: (
            "wxid_me",
            [
                {"sender": "wxid_her", "content": "在吗", "type": 0},
                {"sender": "wxid_me", "content": "在的，刚回你", "type": 0},  # 最新是我方
            ],
        ),
    )

    def _should_not_run(*a, **k):
        raise AssertionError("我方收尾时应走 openers，而非 replies")

    monkeypatch.setattr(rs, "suggest_replies", _should_not_run)
    monkeypatch.setattr(
        rs,
        "suggest_proactive_openers",
        lambda *a, **k: {
            "coach": "你这条有点冷，可补一句缓和",
            "items": [{"text": "在干嘛呢", "tone": "", "why": ""}],
        },
    )
    events = rs.build_suggestion_events("weiwei", "wxid_her", depth="l5", turn_id=3)
    # 我方收尾无对方新 incoming，只发 suggestions
    assert all(e["type"] != "incoming" for e in events)
    sugg = next(e for e in events if e["type"] == "suggestions")
    assert sugg["kind"] == "followup"
    assert sugg["coach"] == "你这条有点冷，可补一句缓和"
    assert sugg["items"][0]["text"] == "在干嘛呢"
    assert sugg["turn_id"] == 3


def test_build_suggestion_events_self_tail_empty_returns_blank(monkeypatch) -> None:
    """我方收尾但 openers 无候选 → 仍返回 []（不发空壳事件）。"""
    from server import reply_suggest as rs

    monkeypatch.setattr(
        rs,
        "pull_recent_window",
        lambda *a, **k: ("wxid_me", [{"sender": "wxid_me", "content": "在的", "type": 0}]),
    )
    monkeypatch.setattr(rs, "suggest_proactive_openers", lambda *a, **k: {"coach": "", "items": []})
    assert rs.build_suggestion_events("weiwei", "wxid_her", depth="l5") == []


def test_build_suggestion_events_forwards_thread_and_stamps_turn_id(monkeypatch) -> None:
    from server import reply_suggest as rs

    captured = {}
    monkeypatch.setattr(
        rs,
        "pull_recent_window",
        lambda *a, **k: ("wxid_me", [{"sender": "wxid_her", "content": "在吗", "type": 0}]),
    )

    def fake_suggest(window, **kw):
        captured["prior_thread"] = kw.get("prior_thread")
        return {"coach": "新主线", "items": [{"text": "在的", "tone": "", "why": ""}]}

    monkeypatch.setattr(rs, "suggest_replies", fake_suggest)
    events = rs.build_suggestion_events(
        "weiwei", "wxid_her", depth="l5", prior_thread="老主线", turn_id=7
    )
    assert captured["prior_thread"] == "老主线"
    assert events[0]["turn_id"] == 7  # incoming 带 turn_id
    assert events[1]["turn_id"] == 7  # suggestions 带 turn_id
    assert events[1]["coach"] == "新主线"


def test_route_message_bumps_matching_talker_and_dedups():
    from server.reply_suggest import _route_message, _SessionState

    states = {
        "wxid_a": _SessionState(persona="xsl", talker="wxid_a"),
        "wxid_b": _SessionState(persona="bob", talker="wxid_b"),
    }
    seen: set[str] = set()
    # 命中 → 返回一条可实时显示的 message 事件（带 content）
    msg = _route_message(
        states,
        {"event": "message.new", "sessionId": "wxid_a", "rawid": "1", "content": "在吗"},
        seen,
        now=100.0,
    )
    assert msg == {
        "type": "message",
        "talker": "wxid_a",
        "text": "在吗",
        "timestamp": None,
        "rawid": "1",
    }
    assert states["wxid_a"].pending == 1 and states["wxid_a"].last_event_at == 100.0
    assert states["wxid_b"].pending == 0
    # 重复 rawid → 不再累加且返回 None
    assert (
        _route_message(
            states,
            {"event": "message.new", "sessionId": "wxid_a", "rawid": "1"},
            seen,
            now=101.0,
        )
        is None
    )
    assert states["wxid_a"].pending == 1
    # 未知 talker / 非 message.new 一律 None，不计数
    assert (
        _route_message(
            states,
            {"event": "message.new", "sessionId": "wxid_zzz", "rawid": "9"},
            seen,
            now=102.0,
        )
        is None
    )
    assert (
        _route_message(
            states,
            {"event": "other", "sessionId": "wxid_b", "rawid": "8"},
            seen,
            now=103.0,
        )
        is None
    )
    assert states["wxid_b"].pending == 0


def test_due_talkers_respects_per_talker_idle():
    from server.reply_suggest import _due_talkers, _SessionState

    states = {
        "wxid_a": _SessionState(persona="xsl", talker="wxid_a", pending=2, last_event_at=100.0),
        "wxid_b": _SessionState(persona="bob", talker="wxid_b", pending=0, last_event_at=100.0),
        "wxid_c": _SessionState(persona="cat", talker="wxid_c", pending=1, last_event_at=109.5),
    }
    assert _due_talkers(states, now=105.0, idle=3.0) == ["wxid_a"]


def test_stream_multiplexes_two_talkers(monkeypatch):
    import server.reply_suggest as rs

    fake_lines = (
        [
            "event: message.new",
            'data: {"event":"message.new","sessionId":"wxid_a","rawid":"1","content":"在吗"}',
            "",
        ]
        + [""] * 5
        + [
            "event: message.new",
            'data: {"event":"message.new","sessionId":"wxid_b","rawid":"2","content":"晚上吃啥"}',
            "",
        ]
        + [""] * 5
    )

    class _FakeResp:
        def raise_for_status(self): ...
        def iter_lines(self):
            yield from fake_lines

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            return _FakeResp()

    monkeypatch.setattr(rs.httpx, "Client", _FakeClient)
    monkeypatch.setattr(rs.settings, "reply_idle_seconds", 0)
    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    # 无持久化 + 不真写盘
    monkeypatch.setattr(
        rs,
        "load_session",
        lambda persona, talker, window_hours: ("main", 0, {"main": rs._new_branch()}, ""),
    )
    monkeypatch.setattr(rs, "save_session", lambda *a, **k: None)
    monkeypatch.setattr(rs.reply_history, "record_msg", lambda *a, **k: None)
    monkeypatch.setattr(rs.reply_history, "record_turn", lambda *a, **k: None)

    calls = []

    def _fake_stream(
        persona, talker, *, depth, window_hours, max_items, prior_thread, route_directive, turn_id
    ):
        calls.append((persona, talker, prior_thread, turn_id))
        yield from ()  # 生成器：不透出过程事件，直接给最终结果
        return {
            "items": [{"text": "在", "tone": "", "why": ""}],
            "coach": f"主线-{talker}",
            "kind": "reply",
        }

    monkeypatch.setattr(rs, "stream_suggestion_events", _fake_stream)

    out = list(
        rs.stream_reply_suggestions([("xsl", "wxid_a", "徐顺丽"), ("bob", "wxid_b", "鲍勃")])
    )

    ready = out[0]
    assert ready["type"] == "ready"
    assert ready["sessions"] == [
        {
            "talker": "wxid_a",
            "persona": "xsl",
            "display_name": "徐顺丽",
            "head": "main",
            "goal": "",
            "branches": [{"id": "main", "title": "", "direction": "", "risk": "", "thread": ""}],
        },
        {
            "talker": "wxid_b",
            "persona": "bob",
            "display_name": "鲍勃",
            "head": "main",
            "goal": "",
            "branches": [{"id": "main", "title": "", "direction": "", "risk": "", "thread": ""}],
        },
    ]
    # 对方消息一到就实时下发 message 事件（带 content），逐 talker 各一条
    msgs = [e for e in out if e["type"] == "message"]
    assert {e["talker"] for e in msgs} == {"wxid_a", "wxid_b"}
    assert {e["text"] for e in msgs} == {"在吗", "晚上吃啥"}
    # 生成前先发 thinking 占位
    thinking = [e for e in out if e["type"] == "thinking"]
    assert {e["talker"] for e in thinking} == {"wxid_a", "wxid_b"}
    assert all(e["turn_id"] == 1 for e in thinking)
    # 候选按 turn_id 填回，各自从 1 起
    sugg = [e for e in out if e["type"] == "suggestions"]
    assert {e["talker"] for e in sugg} == {"wxid_a", "wxid_b"}
    assert all(e["turn_id"] == 1 for e in sugg)
    # 不再有旧的 incoming 事件（消息已经实时显示过）
    assert not [e for e in out if e["type"] == "incoming"]


def test_stream_emits_empty_suggestions_to_resolve_thinking(monkeypatch):
    """无候选（我已抢先回 / 模型空）也要补发空 suggestions，把 thinking 占位解掉。"""
    import server.reply_suggest as rs

    fake_lines = [
        "event: message.new",
        'data: {"event":"message.new","sessionId":"wxid_a","rawid":"1","content":"在吗"}',
        "",
    ] + [""] * 5

    class _FakeResp:
        def raise_for_status(self): ...
        def iter_lines(self):
            yield from fake_lines

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            return _FakeResp()

    monkeypatch.setattr(rs.httpx, "Client", _FakeClient)
    monkeypatch.setattr(rs.settings, "reply_idle_seconds", 0)
    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    monkeypatch.setattr(
        rs,
        "load_session",
        lambda persona, talker, window_hours: ("main", 0, {"main": rs._new_branch()}, ""),
    )
    monkeypatch.setattr(rs, "save_session", lambda *a, **k: None)
    monkeypatch.setattr(rs.reply_history, "record_msg", lambda *a, **k: None)
    monkeypatch.setattr(rs.reply_history, "record_turn", lambda *a, **k: None)

    def _empty_stream(*a, **k):  # 无候选
        yield from ()
        return {"items": [], "coach": "", "kind": "reply"}

    monkeypatch.setattr(rs, "stream_suggestion_events", _empty_stream)

    out = list(rs.stream_reply_suggestions([("xsl", "wxid_a", "徐顺丽")]))
    thinking = [e for e in out if e["type"] == "thinking"]
    sugg = [e for e in out if e["type"] == "suggestions"]
    assert len(thinking) == 1 and thinking[0]["turn_id"] == 1
    assert len(sugg) == 1 and sugg[0]["items"] == [] and sugg[0]["turn_id"] == 1
    assert sugg[0]["talker"] == "wxid_a"


def test_stream_restores_head_branch_and_persists(monkeypatch):
    import server.reply_suggest as rs

    monkeypatch.setattr(
        rs,
        "load_session",
        lambda persona, talker, window_hours: (
            "r1",
            4,
            {
                "main": rs._new_branch(thread="主线M"),
                "r1": rs._new_branch(
                    title="推进", direction="深入", risk="别黏", thread="恢复的主线"
                ),
            },
            "",
        ),
    )
    saved = []
    monkeypatch.setattr(
        rs,
        "save_session",
        lambda persona, talker, *, head, turn_seq, branches, goal="": saved.append(
            (talker, head, turn_seq, branches["r1"]["thread"], branches["main"]["thread"])
        ),
    )
    monkeypatch.setattr(rs.reply_history, "record_msg", lambda *a, **k: None)
    monkeypatch.setattr(rs.reply_history, "record_turn", lambda *a, **k: None)

    fake_lines = [
        "event: message.new",
        'data: {"event":"message.new","sessionId":"wxid_a","rawid":"1","content":"在吗"}',
        "",
    ] + [""] * 5

    class _FakeResp:
        def raise_for_status(self): ...
        def iter_lines(self):
            yield from fake_lines

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            return _FakeResp()

    monkeypatch.setattr(rs.httpx, "Client", _FakeClient)
    monkeypatch.setattr(rs.settings, "reply_idle_seconds", 0)
    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")

    captured = {}

    def _fake_stream(
        persona, talker, *, depth, window_hours, max_items, prior_thread, route_directive, turn_id
    ):
        captured["prior_thread"] = prior_thread
        captured["rd"] = route_directive
        captured["turn_id"] = turn_id
        yield from ()
        return {"items": [{"text": "在"}], "coach": "r1 新主线", "kind": "reply"}

    monkeypatch.setattr(rs, "stream_suggestion_events", _fake_stream)

    out = list(rs.stream_reply_suggestions([("xsl", "wxid_a", "徐顺丽")]))

    ready = out[0]["sessions"][0]
    assert ready["head"] == "r1"
    assert {b["id"]: b["thread"] for b in ready["branches"]} == {
        "main": "主线M",
        "r1": "恢复的主线",
    }
    # HEAD=r1 → 用 r1 的 thread 作 prior_thread、r1 身份拼 directive、turn_seq 4→5
    assert captured["prior_thread"] == "恢复的主线"
    assert "深入" in captured["rd"]
    assert captured["turn_id"] == 5
    # 只推进 HEAD：r1 thread 更新为新主线，main 纹丝不动
    assert saved == [("wxid_a", "r1", 5, "r1 新主线", "主线M")]


def test_stream_records_history(monkeypatch):
    """对方消息 → record_msg；出候选 → record_turn 且 suggestions.history_id 带回。"""
    import server.reply_suggest as rs

    msgs, turns = [], []
    monkeypatch.setattr(
        rs.reply_history,
        "record_msg",
        lambda persona, talker, *, rawid, text, created_at: msgs.append(
            (persona, talker, rawid, text)
        ),
    )
    monkeypatch.setattr(
        rs.reply_history,
        "record_turn",
        lambda persona, talker, *, mode, items, coach, created_at: (
            turns.append((talker, mode, items, coach)) or 77
        ),
    )

    monkeypatch.setattr(
        rs,
        "load_session",
        lambda persona, talker, window_hours: ("main", 0, {"main": rs._new_branch()}, ""),
    )
    monkeypatch.setattr(rs, "save_session", lambda *a, **k: None)

    def _fake_stream(*a, **k):
        yield from ()
        return {"items": [{"text": "在"}], "coach": "新主线", "kind": "reply"}

    monkeypatch.setattr(rs, "stream_suggestion_events", _fake_stream)

    fake_lines = [
        "event: message.new",
        'data: {"event":"message.new","sessionId":"wxid_a","rawid":"1","content":"在吗"}',
        "",
    ] + [""] * 5

    class _R:
        def raise_for_status(self): ...
        def iter_lines(self):
            yield from fake_lines

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _C:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            return _R()

    monkeypatch.setattr(rs.httpx, "Client", _C)
    monkeypatch.setattr(rs.settings, "reply_idle_seconds", 0)
    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")

    out = list(rs.stream_reply_suggestions([("xsl", "wxid_a", "徐顺丽")]))

    assert msgs == [("xsl", "wxid_a", "1", "在吗")]
    assert turns and turns[0][0] == "wxid_a" and turns[0][1] == "reply"
    assert turns[0][3] == "新主线"
    sugg = next(e for e in out if e.get("type") == "suggestions")
    assert sugg["history_id"] == 77


def test_endpoint_history_maps_talker_and_paginates(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    captured = {}

    def _fake_query(persona, talker, *, before, limit):
        captured["args"] = (persona, talker, before, limit)
        return {
            "entries": [{"id": 1, "kind": "msg", "created_at": 1.0, "text": "在吗"}],
            "next_cursor": None,
        }

    monkeypatch.setattr(app_mod.reply_history_module, "query", _fake_query)
    with TestClient(app_mod.app) as client:
        r = client.get("/api/reply-suggest/history?talker=wxid_a&before=9&limit=20")
        assert r.status_code == 200
        assert r.json()["entries"][0]["text"] == "在吗"
        assert captured["args"] == ("xsl", "wxid_a", 9, 20)
        assert client.get("/api/reply-suggest/history?talker=zzz").status_code == 400


def test_endpoint_copy_marks_and_maps_persona(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    captured = {}
    monkeypatch.setattr(
        app_mod.reply_history_module,
        "mark_copied",
        lambda persona, *, history_id, item_index: captured.update(
            persona=persona, hid=history_id, item=item_index
        ),
    )
    with TestClient(app_mod.app) as client:
        r = client.post(
            "/api/reply-suggest/copy", json={"talker": "wxid_a", "history_id": 5, "item": 1}
        )
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert captured == {"persona": "xsl", "hid": 5, "item": 1}
        assert (
            client.post(
                "/api/reply-suggest/copy", json={"talker": "zzz", "history_id": 1, "item": 0}
            ).status_code
            == 400
        )


def test_endpoint_history_requires_admin(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: True)
    monkeypatch.setattr(app_mod.auth_module, "is_admin", lambda request: False)
    monkeypatch.setattr(app_mod.auth_module, "current_share", lambda request: object())
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    with TestClient(app_mod.app) as client:
        assert client.get("/api/reply-suggest/history?talker=wxid_a").status_code == 403


def test_endpoint_gathers_all_sessions(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(
        app_mod,
        "reply_enabled_sessions",
        lambda: [("xsl", "wxid_a", "徐顺丽"), ("bob", "wxid_b", "鲍勃")],
    )

    captured = {}

    def _fake_stream(sessions, *, depth, window_hours, max_items):
        captured["sessions"] = sessions
        yield {"type": "ready", "sessions": []}

    monkeypatch.setattr(app_mod.reply_suggest_module, "stream_reply_suggestions", _fake_stream)

    with TestClient(app_mod.app) as client:
        with client.stream("GET", "/api/reply-suggest/stream") as r:
            next(r.iter_lines())
    assert captured["sessions"] == [("xsl", "wxid_a", "徐顺丽"), ("bob", "wxid_b", "鲍勃")]


def test_endpoint_errors_when_no_sessions(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [])
    with TestClient(app_mod.app) as client:
        body = client.get("/api/reply-suggest/stream").text
    assert "weflow_talker" in body


def test_build_opener_pulls_window_and_calls_generator(monkeypatch):
    import server.reply_suggest as rs

    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    monkeypatch.setattr(
        rs,
        "pull_recent_window",
        lambda *a, **k: ("owner", [{"sender": "owner", "content": "晚安"}]),
    )
    captured = {}

    def _fake_gen(window, *, owner_id, persona, max_items, prior_thread="", route_directive=""):
        captured["window"] = window
        captured["persona"] = persona
        return {"coach": "适合找她", "items": [{"text": "在忙不", "tone": "试探", "why": ""}]}

    monkeypatch.setattr(rs, "suggest_proactive_openers", _fake_gen)

    out = rs.build_opener("xsl", "wxid_a", max_items=3)
    assert out == {"coach": "适合找她", "items": [{"text": "在忙不", "tone": "试探", "why": ""}]}
    assert captured["persona"] == "xsl"


def test_endpoint_opener_maps_talker_to_persona(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])

    def _fake_stream(persona, talker, *, max_items, prior_thread="", route_directive=""):
        yield {"type": "suggestions", "talker": talker, "items": [], "coach": "c", "kind": "opener"}

    monkeypatch.setattr(app_mod.reply_suggest_module, "stream_opener_events", _fake_stream)
    with TestClient(app_mod.app) as client:
        with client.stream("GET", "/api/reply-suggest/opener?talker=wxid_a") as r:
            assert r.status_code == 200
            events = _sse_data_events(r)
        sugg = next(e for e in events if e["type"] == "suggestions")
        assert sugg == {
            "type": "suggestions",
            "talker": "wxid_a",
            "items": [],
            "coach": "c",
            "kind": "opener",
        }
        assert client.get("/api/reply-suggest/opener?talker=zzz").status_code == 400


def test_endpoint_opener_forwards_prior_thread(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    captured = {}

    def _fake_stream(persona, talker, *, max_items, prior_thread="", route_directive=""):
        captured["prior_thread"] = prior_thread
        yield {"type": "suggestions", "talker": talker, "items": [], "coach": "c", "kind": "opener"}

    monkeypatch.setattr(app_mod.reply_suggest_module, "stream_opener_events", _fake_stream)
    with TestClient(app_mod.app) as client:
        with client.stream(
            "GET", "/api/reply-suggest/opener?talker=wxid_a&prior_thread=上次聊到回血"
        ) as r:
            assert r.status_code == 200
            _sse_data_events(r)
    assert captured["prior_thread"] == "上次聊到回血"


def test_endpoint_opener_follows_head_branch_directive(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod
    import server.reply_suggest as rs

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    # 当前 HEAD = r1（带身份）→ 端点应据此拼 directive 传给 build_opener
    monkeypatch.setattr(
        rs,
        "load_session",
        lambda persona, talker, window_hours: (
            "r1",
            2,
            {
                "main": rs._new_branch(),
                "r1": rs._new_branch(title="推进", direction="深入关心", risk="别黏"),
            },
            "",
        ),
    )
    captured = {}

    def _fake_stream(persona, talker, *, max_items, prior_thread="", route_directive=""):
        captured["rd"] = route_directive
        yield {"type": "suggestions", "talker": talker, "items": [], "coach": "c", "kind": "opener"}

    monkeypatch.setattr(app_mod.reply_suggest_module, "stream_opener_events", _fake_stream)
    with TestClient(app_mod.app) as client:
        with client.stream("GET", "/api/reply-suggest/opener?talker=wxid_a") as r:
            assert r.status_code == 200
            _sse_data_events(r)
    assert "深入关心" in captured["rd"]


def test_endpoint_opener_requires_admin(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: True)
    monkeypatch.setattr(app_mod.auth_module, "is_admin", lambda request: False)
    # 持有效分享但非管理员（过全局 guard），路由级仍应 403：回复助手仅部署者本人可用
    monkeypatch.setattr(app_mod.auth_module, "current_share", lambda request: object())
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    with TestClient(app_mod.app) as client:
        assert client.get("/api/reply-suggest/opener?talker=wxid_a").status_code == 403


def test_endpoint_opener_disabled_returns_403(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", False)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    with TestClient(app_mod.app) as client:
        assert client.get("/api/reply-suggest/opener?talker=wxid_a").status_code == 403


def test_resolve_window_hours_fallback_and_clamp(monkeypatch) -> None:
    from analyzer.config import reload_settings
    from server import reply_suggest as rs

    monkeypatch.delenv("WEFLOW_REPLY_WINDOW_HOURS", raising=False)
    reload_settings()  # 默认 24.0
    assert rs.resolve_window_hours(3) == 3.0  # query 优先
    assert rs.resolve_window_hours(None) == 24.0  # 回退 env 默认
    assert rs.resolve_window_hours(0) == 24.0  # 非正数回退
    assert rs.resolve_window_hours(999) == 168.0  # 上限 clamp
    reload_settings()


def test_resolve_depth_whitelist_and_fallback(monkeypatch) -> None:
    from analyzer.config import reload_settings
    from server import reply_suggest as rs

    monkeypatch.delenv("WEFLOW_REPLY_DEPTH", raising=False)
    reload_settings()  # 默认 l5
    assert rs.resolve_depth("facts") == "facts"
    assert rs.resolve_depth("tools") == "tools"
    assert rs.resolve_depth("乱填") == "l5"  # 非白名单回退
    assert rs.resolve_depth(None) == "l5"
    reload_settings()


def test_resolve_max_items_fallback_and_clamp(monkeypatch) -> None:
    from analyzer.config import reload_settings
    from server import reply_suggest as rs

    monkeypatch.delenv("WEFLOW_REPLY_MAX_ITEMS", raising=False)
    reload_settings()  # 默认 5
    assert rs.resolve_max_items(6) == 6  # query 优先
    assert rs.resolve_max_items(None) == 5  # 回退 env 默认
    assert rs.resolve_max_items(0) == 5  # 非正数回退
    assert rs.resolve_max_items(99) == 8  # 上限 clamp
    reload_settings()


def test_build_suggestion_events_passes_route_directive(monkeypatch):
    import server.reply_suggest as rs

    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    monkeypatch.setattr(
        rs, "pull_recent_window", lambda *a, **k: ("owner", [{"sender": "her", "content": "在吗"}])
    )
    captured = {}

    def _fake(window, *, owner_id, persona, max_items, depth, prior_thread="", route_directive=""):
        captured["rd"] = route_directive
        return {"coach": "c", "items": [{"text": "好"}]}

    monkeypatch.setattr(rs, "suggest_replies", _fake)
    rs.build_suggestion_events(
        "xsl", "wxid_a", depth="l5", route_directive="【推进】：深入关心（注意：别黏）"
    )
    assert "深入关心" in captured["rd"]


def test_build_opener_passes_route_directive(monkeypatch):
    import server.reply_suggest as rs

    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    monkeypatch.setattr(rs, "pull_recent_window", lambda *a, **k: ("owner", []))
    captured = {}

    def _fake_gen(window, *, owner_id, persona, max_items, prior_thread="", route_directive=""):
        captured["rd"] = route_directive
        return {"coach": "c", "items": []}

    monkeypatch.setattr(rs, "suggest_proactive_openers", _fake_gen)
    rs.build_opener("xsl", "wxid_a", route_directive="【调侃】：接梗（注意：别油）")
    assert "接梗" in captured["rd"]


def test_build_analysis_pulls_window_and_calls_analyzer(monkeypatch):
    import server.reply_suggest as rs

    monkeypatch.setattr(rs.settings, "weflow_api_base", "http://x")
    monkeypatch.setattr(rs.settings, "weflow_api_token", "t")
    monkeypatch.setattr(
        rs, "pull_recent_window", lambda *a, **k: ("owner", [{"sender": "her", "content": "在吗"}])
    )
    captured = {}

    def _fake_analyze(window, *, owner_id, persona, max_routes, goal=""):
        captured["persona"] = persona
        captured["max_routes"] = max_routes
        captured["goal"] = goal
        return {
            "analysis": {"read": "她在忙", "signals": [], "pitfalls": []},
            "routes": [{"id": "r1", "title": "关心", "direction": "轻问"}],
        }

    monkeypatch.setattr(rs, "analyze_scene", _fake_analyze)
    out = rs.build_analysis("xsl", "wxid_a", max_routes=3, goal="深入发展")
    assert out["analysis"]["read"] == "她在忙"
    assert out["routes"][0]["title"] == "关心"
    assert captured["persona"] == "xsl" and captured["max_routes"] == 3
    assert captured["goal"] == "深入发展"


def test_endpoint_analyze_maps_talker_to_persona(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])

    def _fake_stream(persona, talker, *, max_routes, goal=""):
        yield {
            "type": "analysis",
            "talker": talker,
            "analysis": {"read": "r", "signals": [], "pitfalls": []},
            "routes": [],
        }

    monkeypatch.setattr(app_mod.reply_suggest_module, "stream_analysis_events", _fake_stream)
    with TestClient(app_mod.app) as client:
        with client.stream("GET", "/api/reply-suggest/analyze?talker=wxid_a") as r:
            assert r.status_code == 200
            events = _sse_data_events(r)
        analysis_ev = next(e for e in events if e["type"] == "analysis")
        assert analysis_ev["talker"] == "wxid_a" and analysis_ev["analysis"]["read"] == "r"
        assert client.get("/api/reply-suggest/analyze?talker=zzz").status_code == 400


def test_endpoint_analyze_requires_admin(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.settings, "weflow_api_token", "t")
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: True)
    monkeypatch.setattr(app_mod.auth_module, "is_admin", lambda request: False)
    monkeypatch.setattr(app_mod.auth_module, "current_share", lambda request: object())
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    with TestClient(app_mod.app) as client:
        assert client.get("/api/reply-suggest/analyze?talker=wxid_a").status_code == 403


def test_endpoint_route_checkout_and_clear(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import analyzer.paths as paths
    import server.app as app_mod
    import server.reply_suggest as rs

    monkeypatch.setattr(paths, "persona_dir", lambda pid, **k: tmp_path / pid)
    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    with TestClient(app_mod.app) as client:
        r = client.post(
            "/api/reply-suggest/route",
            json={
                "talker": "wxid_a",
                "route": {"id": "r1", "title": "关心", "direction": "轻问", "risk": "别催"},
            },
        )
        assert r.status_code == 200 and r.json() == {
            "talker": "wxid_a",
            "active": True,
            "head": "r1",
        }
        h, _t, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
        assert h == "r1" and branches["r1"]["title"] == "关心"
        r2 = client.post("/api/reply-suggest/route", json={"talker": "wxid_a"})
        assert r2.json() == {"talker": "wxid_a", "active": False, "head": "main"}
        assert client.post("/api/reply-suggest/route", json={"talker": "zzz"}).status_code == 400


def test_endpoint_route_disabled_returns_403(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", False)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    with TestClient(app_mod.app) as client:
        assert client.post("/api/reply-suggest/route", json={"talker": "wxid_a"}).status_code == 403


# ============================================================
# v2：分支会话态（reply_session.json：head + branches + 全局 turn_seq）
# ============================================================


def _setup_tmp(monkeypatch, tmp_path):
    import analyzer.paths as paths

    monkeypatch.setattr(paths, "persona_dir", lambda pid, **k: tmp_path / pid)


def test_format_route_directive_empty_and_full():
    import server.reply_suggest as rs

    assert rs.format_route_directive(None) == ""
    assert rs.format_route_directive({"title": "", "direction": "", "risk": ""}) == ""
    d = rs.format_route_directive({"title": "推进", "direction": "深入关心", "risk": "别黏"})
    assert "推进" in d and "深入关心" in d and "别黏" in d


def test_select_branch_empty_id_collapses_to_main(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    head = rs.select_branch(
        "xsl", "wxid_a", {"id": "", "title": "推进", "direction": "深入"}, window_hours=24.0
    )
    assert (
        head == "main"
    )  # 空 id 坍缩到 main（正常流由 _parse_scene_result 保证 id 必有，此处仅兜底）


def test_select_branch_creates_and_checks_out(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    # 选一条 route → 新建同 id 分支并 checkout
    head = rs.select_branch(
        "xsl",
        "wxid_a",
        {"id": "r1", "title": "推进", "direction": "深入关心", "risk": "别黏"},
        window_hours=24.0,
    )
    assert head == "r1"
    h, _t, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert h == "r1" and branches["r1"]["title"] == "推进"
    # 再选 None → checkout 回 main（分支不删）
    assert rs.select_branch("xsl", "wxid_a", None, window_hours=24.0) == "main"
    h2, _t2, b2, _g2 = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert h2 == "main" and "r1" in b2  # r1 仍在，只是不再是 HEAD


def test_select_branch_checkout_existing_keeps_thread(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.save_session(
        "xsl",
        "wxid_a",
        head="main",
        turn_seq=3,
        branches={
            "main": rs._new_branch(thread="m"),
            "r1": rs._new_branch(title="推进", direction="深入", risk="别黏", thread="r1 老主线"),
        },
    )
    # 再选 r1（已存在）→ 只切 HEAD，不覆盖已累积的 thread
    rs.select_branch(
        "xsl",
        "wxid_a",
        {"id": "r1", "title": "推进", "direction": "深入", "risk": "别黏"},
        window_hours=24.0,
    )
    _h, _t, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert branches["r1"]["thread"] == "r1 老主线"


def test_session_v2_roundtrip(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    branches = {
        "main": rs._new_branch(thread="主线M"),
        "r1": rs._new_branch(title="推进", direction="深入关心", risk="别黏", thread="主线1"),
    }
    rs.save_session("xsl", "wxid_a", head="r1", turn_seq=5, branches=branches)
    head, turn_seq, got, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert head == "r1" and turn_seq == 5
    assert got["r1"]["thread"] == "主线1" and got["r1"]["title"] == "推进"
    assert got["main"]["thread"] == "主线M"


def test_session_v2_missing_returns_fresh_main(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    head, turn_seq, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert head == "main" and turn_seq == 0
    assert list(branches) == ["main"] and branches["main"]["thread"] == ""


def test_session_v2_corrupt_returns_fresh(tmp_path, monkeypatch):
    import analyzer.paths as paths
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    p = paths.reply_session_path("xsl")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{坏掉的 json", encoding="utf-8")
    assert rs.load_session("xsl", "wxid_a", window_hours=24.0) == (
        "main",
        0,
        {"main": rs._new_branch()},
        "",
    )


def test_session_v2_talker_mismatch_discarded(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.save_session(
        "xsl",
        "wxid_OLD",
        head="r1",
        turn_seq=9,
        branches={"main": rs._new_branch(), "r1": rs._new_branch(title="旧")},
    )
    # 对方换号 → 整份作废，回到 fresh main
    assert rs.load_session("xsl", "wxid_NEW", window_hours=24.0) == (
        "main",
        0,
        {"main": rs._new_branch()},
        "",
    )


def test_session_v2_stale_drops_threads_keeps_branches_and_turn_seq(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 2,
            "talker": "wxid_a",
            "head": "r1",
            "turn_seq": 12,
            "branches": [
                {"id": "main", "title": "", "direction": "", "risk": "", "thread": "陈旧M"},
                {
                    "id": "r1",
                    "title": "推进",
                    "direction": "深入",
                    "risk": "别黏",
                    "thread": "陈旧1",
                },
            ],
            "updated_at": time.time() - 10 * 3600,  # 10h 前
        },
    )
    head, turn_seq, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=3.0)
    # 超窗：thread 全清，但分支身份 + head + turn_seq 保留
    assert head == "r1" and turn_seq == 12
    assert branches["r1"]["title"] == "推进" and branches["r1"]["thread"] == ""
    assert branches["main"]["thread"] == ""


def test_session_v1_migrated_to_main_branch(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 1,
            "talker": "wxid_a",
            "thread": "旧单主线",
            "turn_seq": 7,
            "updated_at": time.time(),  # 新鲜，不触发陈旧守卫
        },
    )
    head, turn_seq, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert head == "main" and turn_seq == 7
    assert list(branches) == ["main"] and branches["main"]["thread"] == "旧单主线"


def test_session_v1_stale_migrates_empty_thread(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 1,
            "talker": "wxid_a",
            "thread": "陈旧单主线",
            "turn_seq": 7,
            "updated_at": time.time() - 10 * 3600,  # 10h 前
        },
    )
    head, turn_seq, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=3.0)
    # 超窗 v1 迁移：main thread 清空，turn_seq 保留
    assert head == "main" and turn_seq == 7
    assert list(branches) == ["main"] and branches["main"]["thread"] == ""


def test_session_v2_skips_malformed_branch_entries(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 2,
            "talker": "wxid_a",
            "head": "r1",
            "turn_seq": 1,
            "branches": [
                "我是脏的字符串",
                {"id": "", "thread": "x"},
                {
                    "id": "r1",
                    "title": "推进",
                    "direction": "深入",
                    "risk": "别黏",
                    "thread": "正常",
                },
            ],
            "updated_at": time.time(),
        },
    )
    head, _turn, branches, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    # 非 dict / 空 id 脏项被跳过，只剩 main + r1
    assert head == "r1"
    assert set(branches) == {"main", "r1"} and branches["r1"]["thread"] == "正常"


def test_session_v2_unknown_head_falls_back_to_main(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 2,
            "talker": "wxid_a",
            "head": "ghost",
            "turn_seq": 3,
            "branches": [{"id": "main", "title": "", "direction": "", "risk": "", "thread": "m"}],
            "updated_at": time.time(),
        },
    )
    head, _turn, _b, _g = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert head == "main"  # head 指向不存在的分支 → 回落 main


# ============================================================
# 长期目标（北极星）：goal 落盘 / 读回 / set_goal / 与分支正交 / 越窗仍留存
# ============================================================


def test_session_goal_roundtrip(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.save_session(
        "xsl",
        "wxid_a",
        head="main",
        turn_seq=1,
        branches={"main": rs._new_branch()},
        goal="和她发展更深的关系",
    )
    _h, _t, _b, goal = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert goal == "和她发展更深的关系"


def test_session_missing_goal_defaults_empty(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.save_session("xsl", "wxid_a", head="main", turn_seq=0, branches={"main": rs._new_branch()})
    *_, goal = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert goal == ""


def test_set_goal_sets_then_clears_keeping_branches(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.save_session(
        "xsl",
        "wxid_a",
        head="r1",
        turn_seq=3,
        branches={
            "main": rs._new_branch(),
            "r1": rs._new_branch(title="推进", direction="深入", risk="别黏", thread="t1"),
        },
    )
    assert rs.set_goal("xsl", "wxid_a", "  深入发展  ", window_hours=24.0) == "深入发展"
    head, seq, branches, goal = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    # 目标落盘且被 strip；分支态原样不动
    assert goal == "深入发展" and head == "r1" and seq == 3
    assert branches["r1"]["title"] == "推进" and branches["r1"]["thread"] == "t1"
    # 空串 → 清除
    assert rs.set_goal("xsl", "wxid_a", "", window_hours=24.0) == ""
    *_, goal2 = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert goal2 == ""


def test_select_branch_preserves_goal(tmp_path, monkeypatch):
    import server.reply_suggest as rs

    _setup_tmp(monkeypatch, tmp_path)
    rs.set_goal("xsl", "wxid_a", "和她发展更深的关系", window_hours=24.0)
    rs.select_branch(
        "xsl", "wxid_a", {"id": "r1", "title": "推进", "direction": "深入"}, window_hours=24.0
    )
    *_, goal = rs.load_session("xsl", "wxid_a", window_hours=24.0)
    assert goal == "和她发展更深的关系"  # 切分支不丢目标


def test_session_goal_survives_stale(tmp_path, monkeypatch):
    import time

    import analyzer.paths as paths
    import server.reply_suggest as rs
    from analyzer.storage import atomic_write_json

    _setup_tmp(monkeypatch, tmp_path)
    atomic_write_json(
        paths.reply_session_path("xsl"),
        {
            "version": 2,
            "talker": "wxid_a",
            "head": "main",
            "turn_seq": 2,
            "branches": [
                {"id": "main", "title": "", "direction": "", "risk": "", "thread": "陈旧"}
            ],
            "goal": "长期意图",
            "updated_at": time.time() - 10 * 3600,  # 10h 前，触发陈旧
        },
    )
    _h, _t, branches, goal = rs.load_session("xsl", "wxid_a", window_hours=3.0)
    # 越窗只清 thread，长期目标是用户意图、不随陈旧清空
    assert branches["main"]["thread"] == "" and goal == "长期意图"


def test_compose_directive_layers_goal_and_tactic():
    import server.reply_suggest as rs

    assert rs.compose_directive("", None) == ""
    only_goal = rs.compose_directive("发展更深关系", None)
    assert "长期目标" in only_goal and "发展更深关系" in only_goal and "本轮战术" not in only_goal
    full = rs.compose_directive(
        "发展更深关系", {"title": "推进", "direction": "深入", "risk": "别黏"}
    )
    assert "发展更深关系" in full and "本轮战术" in full and "深入" in full


def test_endpoint_goal_sets_and_clears(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import analyzer.paths as paths
    import server.app as app_mod
    import server.reply_suggest as rs

    monkeypatch.setattr(paths, "persona_dir", lambda pid, **k: tmp_path / pid)
    monkeypatch.setattr(app_mod.settings, "reply_suggest", True)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    monkeypatch.setattr(app_mod, "reply_enabled_sessions", lambda: [("xsl", "wxid_a", "徐顺丽")])
    with TestClient(app_mod.app) as client:
        r = client.post(
            "/api/reply-suggest/goal", json={"talker": "wxid_a", "goal": "发展更深关系"}
        )
        assert r.status_code == 200 and r.json() == {"talker": "wxid_a", "goal": "发展更深关系"}
        *_, goal = rs.load_session("xsl", "wxid_a", window_hours=24.0)
        assert goal == "发展更深关系"
        # 未知 talker → 400
        assert (
            client.post("/api/reply-suggest/goal", json={"talker": "zzz", "goal": "x"}).status_code
            == 400
        )


def test_endpoint_goal_disabled_returns_403(monkeypatch):
    from fastapi.testclient import TestClient

    import server.app as app_mod

    monkeypatch.setattr(app_mod.settings, "reply_suggest", False)
    monkeypatch.setattr(app_mod.auth_module, "auth_enabled", lambda: False)
    with TestClient(app_mod.app) as client:
        assert (
            client.post(
                "/api/reply-suggest/goal", json={"talker": "wxid_a", "goal": "x"}
            ).status_code
            == 403
        )
