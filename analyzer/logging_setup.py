"""项目日志基础设施单点收口。

痛点（迁移前）：analyzer/ + scripts/ + run_pipeline.py 全是裸 `print("[标签] ...")`，
无级别、无统一格式；server 端却走 uvicorn 的 logging（`INFO:` 前缀）。同一次定时同步
里两套交错输出，既乱又不可控（不能按级别过滤/静默）。

收口策略：

1. 所有模块统一 `from analyzer.logging_setup import get_logger` 拿 logger，
   名字挂在 `weflow.` 命名空间下（`weflow.merge` / `weflow.distill` ...）。
   这样 `logging.getLogger("weflow").setLevel(...)` 一句即可整体调级别。
2. 离线入口（run_pipeline.py / scripts/*）启动时调 `setup_logging()` 一次：
   给 `weflow` 父 logger 装一个 StreamHandler + uvicorn 风格 formatter（`INFO: 消息`），
   `propagate=False` 防止往 root 冒泡重复。
3. server 场景（scheduler 定时同步 / admin 后台触发 pipeline）：进程由 uvicorn 起，
   不应新建 handler（会和 uvicorn 打架重复输出）。改调 `setup_logging(use_uvicorn_handler=True)`：
   把 `weflow` logger 的 handler 借用 uvicorn 已装好的 handler，`INFO:` 前缀与
   `[sched]`（getLogger("uvicorn")）视觉一致。

格式取舍：formatter 不打 `%(name)s`。阶段细分（L1/L5-core/merge 等）作为词保留在消息
文本里（logger 名到模块级为止），既够辨识又不与 name 重复；name 只用于按模块 setLevel。

级别约定（三档）：正常进度/状态→INFO；异常但不致命（忽略多余 member、缓存 miss 等）→
WARNING；错误→ERROR。级别经 `WEFLOW_LOG_LEVEL` 环境变量控制，默认 INFO。
"""

from __future__ import annotations

import logging
import os
import sys

ROOT_LOGGER_NAME = "weflow"

# uvicorn 的 DefaultFormatter 输出形如 "INFO:     message"：levelname 着色 + 冒号 + 对齐空格。
# 离线自建 handler 直接复用它（%(levelprefix)s 由 DefaultFormatter 提供），让离线跑 pipeline
# 与 server 场景视觉完全一致（tty 下自动着色，重定向到文件时自动去色）。
_LOG_FORMAT = "%(levelprefix)s %(message)s"
# uvicorn 不可用时的兜底格式（不认识 levelprefix，退回朴素 levelname）。
_FALLBACK_FORMAT = "%(levelname)s: %(message)s"

_configured = False


def get_logger(name: str) -> logging.Logger:
    """返回挂在 `weflow.` 命名空间下的 logger。

    Args:
        name: 模块短名，如 "merge" / "distill" / "preprocess"。
            已带 "weflow." 前缀时原样使用（幂等）。
    """
    if name == ROOT_LOGGER_NAME or name.startswith(ROOT_LOGGER_NAME + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_LOGGER_NAME}.{name}")


def _resolve_level(level: int | str | None) -> int:
    """把入参 / 环境变量解析成 logging 级别整数，非法值回退 INFO。"""
    if level is None:
        level = os.getenv("WEFLOW_LOG_LEVEL", "INFO")
    if isinstance(level, int):
        return level
    resolved = logging.getLevelName(str(level).upper())
    return resolved if isinstance(resolved, int) else logging.INFO


def setup_logging(
    *,
    level: int | str | None = None,
    use_uvicorn_handler: bool = False,
    force: bool = False,
) -> logging.Logger:
    """配置 `weflow` 父 logger；幂等（重复调用不叠加 handler）。

    Args:
        level: 日志级别（int 或 "INFO"/"DEBUG" 等）；None 时读 WEFLOW_LOG_LEVEL，默认 INFO。
        use_uvicorn_handler: True 时借用 uvicorn 已装的 handler（server 场景），
            不新建 StreamHandler，避免与 uvicorn 重复输出。
        force: True 时清掉已有 handler 重新配置（测试/切换场景用）。

    Returns:
        配置好的 `weflow` logger。
    """
    global _configured
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.setLevel(_resolve_level(level))
    # 自己挂 handler 输出，不再往 root 冒泡（防重复）
    logger.propagate = False

    if _configured and not force:
        return logger

    if force:
        for h in list(logger.handlers):
            logger.removeHandler(h)

    if use_uvicorn_handler:
        # 借用 uvicorn 已装好的 handler：INFO: 前缀与 [sched] 一致，且不重复输出。
        # uvicorn 尚未初始化（handlers 为空）时兜底自建，保证日志不丢。
        uvicorn_handlers = logging.getLogger("uvicorn").handlers
        if uvicorn_handlers:
            logger.handlers = list(uvicorn_handlers)
        elif not logger.handlers:
            logger.addHandler(_build_stream_handler())
    elif not logger.handlers:
        logger.addHandler(_build_stream_handler())

    _configured = True
    return logger


def _build_stream_handler() -> logging.StreamHandler:
    """离线自建 StreamHandler（stderr + uvicorn DefaultFormatter，含着色与对齐）。"""
    handler = logging.StreamHandler(sys.stderr)
    try:
        from uvicorn.logging import DefaultFormatter

        handler.setFormatter(DefaultFormatter(_LOG_FORMAT))
    except Exception:
        # uvicorn 理论上是本项目依赖；万一缺失也不能让日志初始化崩溃。
        handler.setFormatter(logging.Formatter(_FALLBACK_FORMAT))
    return handler


def log_progress(logger: logging.Logger, prefix: str, done: int, total: int) -> None:
    """按 10% 节流打进度：每跨过一个 10% 台阶或最后一条时打一行 INFO。

    替代 tqdm 进度条——离线/在线统一走 logging，输出约 10 行而非实时刷新。
    """
    if total <= 0:
        return
    step = max(1, total // 10)
    if done % step == 0 or done == total:
        logger.info("%s %d/%d", prefix, done, total)
