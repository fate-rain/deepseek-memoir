"""WeFlow ChatLab Pull 增量导入器（方向 A）。

用法：
    python scripts/pull_weflow.py weiwei --since auto --apply
流程：拉取 → 转 jsonl 行 → 写 data/raws/<persona>/incr_<date>.jsonl
      → --apply 时复用 scripts/merge_raws.py 合并 → 成功后落 watermark。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from analyzer.config import settings
from analyzer.importer_weflow import (
    chatlab_to_rows,
    pull_session,
    resolve_since,
    write_watermark,
)
from analyzer.logging_setup import get_logger
from analyzer.paths import raws_dir, require_persona, weflow_talker
from analyzer.storage import atomic_write_text

logger = get_logger("pull")

CHINA_TZ = timezone(timedelta(hours=8))


def build_incr_lines(meta: dict, members: list[dict], messages: list[dict]) -> list[str]:
    """转成 jsonl 文本行；无可保留消息时返回空列表（调用方据此跳过写盘）。"""
    rows = list(chatlab_to_rows(meta, members, messages))
    msg_rows = [r for r in rows if r["_type"] == "message"]
    if not msg_rows:
        return []
    return [json.dumps(r, ensure_ascii=False) for r in rows]


def incr_filename(messages: list[dict]) -> str:
    last_ts = max((int(m["timestamp"]) for m in messages if m.get("timestamp")), default=0)
    date = datetime.fromtimestamp(last_ts, tz=CHINA_TZ).strftime("%Y-%m-%d")
    return f"incr_{date}.jsonl"


def main() -> int:
    from analyzer.logging_setup import setup_logging

    setup_logging()
    ap = argparse.ArgumentParser(description="WeFlow ChatLab Pull 增量导入")
    ap.add_argument("persona")
    ap.add_argument("--since", default="auto", help="'auto'（默认，按 watermark）或秒级时间戳")
    ap.add_argument("--apply", action="store_true", help="拉取后真合并进 full（默认仅写 incr）")
    args = ap.parse_args()

    require_persona(args.persona)
    token = settings.weflow_api_token
    if not token:
        logger.error("WEFLOW_API_TOKEN 为空。绑 0.0.0.0 时 Token 是唯一鉴权，拒绝裸奔。")
        return 1
    talker = weflow_talker(args.persona)
    if not talker:
        logger.error("persona %r 未配置 weflow_talker，无法实时同步。", args.persona)
        return 1

    since = resolve_since(args.persona) if args.since == "auto" else int(args.since)
    logger.info("pull persona=%s talker=%s since=%s", args.persona, talker, since)
    meta, members, messages, watermark = pull_session(
        settings.weflow_api_base, token, talker, since, transcribe_voice=True
    )
    logger.info("pull 拉到 %d 条原始消息，watermark=%s", len(messages), watermark)

    lines = build_incr_lines(meta, members, messages)
    if not lines:
        logger.info("pull 无新的可保留消息，仅推进 watermark。")
        write_watermark(args.persona, talker=talker, watermark=watermark)
        return 0

    incr_path = raws_dir(args.persona) / incr_filename(messages)
    atomic_write_text(incr_path, "\n".join(lines) + "\n")
    logger.info("pull 已写 %s", incr_path)

    if not args.apply:
        logger.info("pull 未加 --apply：仅生成 incr，未合并。")
        logger.info(
            "pull 手动合并：python scripts/merge_raws.py %s %s --apply", args.persona, incr_path
        )
        return 0

    from scripts.merge_raws import merge

    rc = merge(args.persona, incr_path, apply=True)
    if rc != 0:
        logger.error("pull merge 失败，watermark 不推进（下次会重拉这段，靠去重消化）。")
        return rc
    write_watermark(args.persona, talker=talker, watermark=watermark)
    logger.info("pull 合并完成，watermark 已推进到 %s。", watermark)
    return 0


if __name__ == "__main__":
    sys.exit(main())
