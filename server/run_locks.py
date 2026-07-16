"""共享的 persona 级 pipeline 运行锁。

admin 手动触发的 run 与 scheduler 定时增量同步都对同一 persona 抢这把锁，
保证同一 persona 一次只有一个 pipeline 在跑，杜绝并发脏写 chunks.json / l1.jsonl 等共享产物。

`asyncio.Lock` 绑定在首次 await 时所在的事件循环上；admin run 与 scheduler
都在 uvicorn 的主事件循环里，故共享安全。
"""

from __future__ import annotations

import asyncio

_run_locks: dict[str, asyncio.Lock] = {}


def get_run_lock(persona: str) -> asyncio.Lock:
    """取（懒建）某 persona 的运行锁。同 persona 恒返同一把锁。"""
    lock = _run_locks.get(persona)
    if lock is None:
        lock = asyncio.Lock()
        _run_locks[persona] = lock
    return lock
