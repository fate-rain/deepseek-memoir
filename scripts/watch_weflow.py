"""WeFlow SSE 实时增量蒸馏触发器（方向 A / A2）。

用法：python scripts/watch_weflow.py weiwei
职责：订阅 push/messages，目标会话攒够阈值或静默超时后，
      触发一次「pull --apply → run_pipeline」（权威数据仍走 Pull，SSE 只拍肩）。
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx

from analyzer.config import settings

# parse_sse_event 已下沉到 analyzer.importer_weflow 供 server 复用；此处 re-import 兼容旧调用。
from analyzer.importer_weflow import parse_sse_event
from analyzer.logging_setup import get_logger
from analyzer.paths import require_persona, weflow_talker

logger = get_logger("watch")

DEFAULT_THRESHOLD = 60
DEFAULT_IDLE_SECONDS = 90


def should_trigger(pending: int, ev: dict, talker: str, threshold: int) -> tuple[int, bool]:
    """目标会话 message.new 累加 pending；达 threshold 返回 (n, True)。"""
    if ev.get("event") != "message.new" or ev.get("sessionId") != talker:
        return pending, False
    pending += 1
    return pending, pending >= threshold


def sync_once(persona: str, talker: str) -> None:
    """拉取 + 合并 + 蒸馏（复用既有模块，进程内调用）。"""
    from analyzer.importer_weflow import (
        pull_session,
        resolve_since,
        write_watermark,
    )
    from analyzer.paths import raws_dir
    from analyzer.pipeline import resolve_persona_inputs, run_pipeline
    from analyzer.storage import atomic_write_text
    from scripts.merge_raws import merge
    from scripts.pull_weflow import build_incr_lines, incr_filename

    since = resolve_since(persona)
    meta, members, messages, watermark = pull_session(
        settings.weflow_api_base, settings.weflow_api_token, talker, since, transcribe_voice=True
    )
    lines = build_incr_lines(meta, members, messages)
    if lines:
        incr = raws_dir(persona) / incr_filename(messages)
        atomic_write_text(incr, "\n".join(lines) + "\n")
        if merge(persona, incr, apply=True) == 0:
            # run_pipeline 不会自己定位 full，需先 resolve_persona_inputs
            run_pipeline(persona, resolve_persona_inputs(persona))
    write_watermark(persona, talker=talker, watermark=watermark)


def main() -> int:
    from analyzer.logging_setup import setup_logging

    setup_logging()
    ap = argparse.ArgumentParser(description="WeFlow SSE 实时增量蒸馏触发器")
    ap.add_argument("persona")
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--idle", type=int, default=DEFAULT_IDLE_SECONDS)
    args = ap.parse_args()

    require_persona(args.persona)
    token = settings.weflow_api_token
    talker = weflow_talker(args.persona)
    if not token or not talker:
        logger.error("需要非空 WEFLOW_API_TOKEN 且 persona 配了 weflow_talker。")
        return 1

    url = f"{settings.weflow_api_base.rstrip('/')}/api/v1/push/messages"
    pending = 0
    last_event_at = time.time()
    seen_rawids: set[str] = set()
    logger.info("watch 订阅 %s persona=%s talker=%s", url, args.persona, talker)
    with httpx.Client(timeout=None) as client:
        with client.stream("GET", url, params={"access_token": token}) as resp:
            resp.raise_for_status()
            buf: list[str] = []
            for line in resp.iter_lines():
                now = time.time()
                # 静默超时 + 有积压 → 触发
                if pending > 0 and now - last_event_at >= args.idle:
                    logger.info("watch 静默 %ds，触发同步（积压 %d）", args.idle, pending)
                    sync_once(args.persona, talker)
                    pending = 0
                if line == "":  # 事件块边界
                    ev = parse_sse_event("\n".join(buf))
                    buf = []
                    if ev:
                        rawid = ev.get("rawid")
                        if rawid and rawid in seen_rawids:
                            continue
                        if rawid:
                            seen_rawids.add(rawid)
                        last_event_at = now
                        pending, fire = should_trigger(pending, ev, talker, args.threshold)
                        if fire:
                            logger.info("watch 达阈值 %d，触发同步", args.threshold)
                            sync_once(args.persona, talker)
                            pending = 0
                    continue
                buf.append(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
