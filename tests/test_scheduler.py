"""测试 server.scheduler 的单轮同步逻辑（错误隔离），不起真实循环。"""

from __future__ import annotations

import asyncio


def test_sync_all_sessions_calls_each_session_once(monkeypatch) -> None:
    import scripts.watch_weflow as watch
    from server import scheduler

    monkeypatch.setattr(
        scheduler,
        "sync_enabled_sessions",
        lambda: [("p1", "t1", "P1"), ("p2", "t2", "P2")],
    )
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(watch, "sync_once", lambda persona, talker: calls.append((persona, talker)))

    asyncio.run(scheduler._sync_all_sessions())
    assert calls == [("p1", "t1"), ("p2", "t2")]


def test_sync_all_sessions_isolates_failure(monkeypatch) -> None:
    """某个 persona 抛异常时，其余 persona 仍被同步（错误隔离）。"""
    import scripts.watch_weflow as watch
    from server import scheduler

    monkeypatch.setattr(
        scheduler,
        "sync_enabled_sessions",
        lambda: [("bad", "t1", "BAD"), ("good", "t2", "GOOD")],
    )
    calls: list[str] = []

    def fake_sync(persona: str, talker: str) -> None:
        calls.append(persona)
        if persona == "bad":
            raise RuntimeError("boom")

    monkeypatch.setattr(watch, "sync_once", fake_sync)

    asyncio.run(scheduler._sync_all_sessions())
    assert calls == ["bad", "good"]  # bad 抛异常后 good 仍被调
