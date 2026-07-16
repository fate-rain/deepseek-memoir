"""定时增量蒸馏（内置后台任务）。

server 启动时，若 WEFLOW_SYNC_INTERVAL_MINUTES>0 且配了 WEFLOW_API_TOKEN，
起一个后台 asyncio 循环：每隔 interval 分钟，对定时蒸馏白名单内（sync_enabled=1）的
persona 串行跑一次 sync_once（拉取→merge→run_pipeline→落 watermark，语音自动转写）。

设计要点：
- 重活（run_pipeline）丢线程池，不阻塞事件循环 / chat SSE。
- persona 级 + 轮级双层 try/except：单个失败不影响其余，单轮异常不终止循环。
- 单循环串行 → 天然无重叠。
- 先睡后跑：容器 restart:unless-stopped，避免每次重启就立刻蒸馏一轮。
"""

from __future__ import annotations

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from analyzer.config import settings
from analyzer.paths import sync_enabled_sessions

_log = logging.getLogger("uvicorn")

_task: asyncio.Task | None = None


async def _sync_all_sessions() -> None:
    """跑一轮：遍历定时蒸馏白名单内的 persona，逐个丢线程池同步（错误隔离）。

    只跑 sync_enabled=1 的会话（白名单），与 admin 手动触发的 sync run 互斥，
    杜绝对同一 persona 的并发脏写；白名单外的 persona 由管理员按需手动触发。
    """
    from scripts.watch_weflow import sync_once

    from .run_locks import get_run_lock

    for persona, talker, _name in sync_enabled_sessions():
        lock = get_run_lock(persona)
        if lock.locked():
            _log.info("[sched] persona=%s 已有 run 在跑，本轮跳过", persona)
            continue
        try:
            async with lock:
                _log.info("[sched] 开始同步 persona=%s", persona)
                await run_in_threadpool(sync_once, persona, talker)
                _log.info("[sched] 完成同步 persona=%s", persona)
        except Exception:
            _log.exception("[sched] persona=%s 同步失败，跳过", persona)


async def _scheduled_loop(interval_minutes: int) -> None:
    """先睡后跑的定时循环；单轮异常绝不终止循环，CancelledError 干净退出。"""
    _log.info("[sched] 定时增量蒸馏已启用，间隔 %d 分钟", interval_minutes)
    while True:
        try:
            await asyncio.sleep(interval_minutes * 60)
            await _sync_all_sessions()
        except asyncio.CancelledError:
            _log.info("[sched] 定时任务收到取消信号，退出")
            raise
        except Exception:
            _log.exception("[sched] 本轮定时同步异常，继续下一轮")


def start_scheduler() -> None:
    """按配置起后台定时任务；未开启或缺 token 时仅打日志、不起任务。"""
    global _task
    interval = settings.weflow_sync_interval_minutes
    if interval <= 0:
        _log.info("[sched] 定时增量蒸馏未开启（WEFLOW_SYNC_INTERVAL_MINUTES=0）")
        return
    if not settings.weflow_api_token:
        _log.warning("[sched] WEFLOW_API_TOKEN 为空，定时增量蒸馏不启动")
        return
    _task = asyncio.create_task(_scheduled_loop(interval))


def stop_scheduler() -> None:
    """关闭时取消后台任务。"""
    global _task
    if _task is not None:
        _task.cancel()
        _task = None
