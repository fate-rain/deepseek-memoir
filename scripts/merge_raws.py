"""把增量 jsonl 合并进当前 full_*.jsonl，并把旧 full + 增量归档。

用法：
    python scripts/merge_raws.py <persona> <incr.jsonl> [--apply]
    python scripts/merge_raws.py weiwei data/raws/weiwei/incr_2026-06-01_v1.jsonl --apply

流程：
1. 定位 `data/raws/<persona>/full_*.jsonl`（必须有且仅有 1 份）
2. 加载旧 full + 增量，按 `platformMessageId` 去重、`timestamp` 升序排序
3. **缺 platformMessageId 的 _type:message 行直接报错退出**（不静默兜底）
4. members 行以新 full 为准（新增量的头像/昵称通常更新）
5. 守卫：合并后总消息数 < 旧 × 95% 触发 warning（防 incr 夹带删除指令）
6. 写 `full_<新日期>.jsonl`（日期取增量最后一条 message 的 timestamp）
7. 旧 full + 增量统一搬 `data/raws/<persona>/archive/`（永久保留，不做"保留最近 N 份"）

默认 dry-run，加 `--apply` 才落盘 + 搬迁。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from analyzer.logging_setup import get_logger

logger = get_logger("merge")

REPO_ROOT = Path(__file__).resolve().parent.parent
RAWS_ROOT = REPO_ROOT / "data" / "raws"
CHINA_TZ = timezone(timedelta(hours=8))


def _read_lines(path: Path) -> list[str]:
    """读 jsonl 文件保留原始行（含原文格式），跳过空行。"""
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _parse(line: str) -> dict[str, Any] | None:
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def _last_message_date(lines: list[str]) -> str:
    last_ts: int | None = None
    for line in lines:
        obj = _parse(line)
        if not obj or obj.get("_type") != "message":
            continue
        ts = obj.get("timestamp")
        if isinstance(ts, (int, float)):
            last_ts = int(ts)
    if last_ts is None:
        raise ValueError("增量文件未找到任何 _type:message 行的 timestamp 字段")
    return datetime.fromtimestamp(last_ts, tz=CHINA_TZ).strftime("%Y-%m-%d")


def _check_msg_ids(lines: list[str], src_name: str) -> None:
    """缺 platformMessageId 的 _type:message 行直接报错，保去重确定性。"""
    missing: list[int] = []
    for i, line in enumerate(lines, 1):
        obj = _parse(line)
        if not obj or obj.get("_type") != "message":
            continue
        if not obj.get("platformMessageId"):
            missing.append(i)
    if missing:
        logger.error(
            "在 %s 检出 %d 条消息缺 platformMessageId，拒绝合并（首条行号：%s，共 %d 条）",
            src_name,
            len(missing),
            missing[:5],
            len(missing),
        )
        sys.exit(1)


def _locate_full(persona_dir: Path) -> Path:
    matches = sorted(persona_dir.glob("full_*.jsonl"))
    if not matches:
        logger.error("在 %s 找不到 full_*.jsonl", persona_dir)
        sys.exit(1)
    if len(matches) > 1:
        rels = "，".join(str(p.relative_to(REPO_ROOT)) for p in matches)
        logger.error("检出 %d 份 full_*.jsonl，请整理：%s", len(matches), rels)
        sys.exit(1)
    return matches[0]


def _rel(p: Path) -> str:
    """尽量按相对 REPO_ROOT 打印，不在仓库内则回退到绝对路径。"""
    try:
        return str(p.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def merge(persona: str, incr_path: Path, apply: bool) -> int:
    persona_dir = RAWS_ROOT / persona
    if not persona_dir.exists():
        logger.error("找不到 persona 目录 %s", persona_dir)
        return 1
    incr_path = incr_path.resolve()
    if not incr_path.exists():
        logger.error("找不到增量文件 %s", incr_path)
        return 1

    old_full = _locate_full(persona_dir)
    logger.info("merge 旧 full：%s", _rel(old_full))
    logger.info("merge 增量  ：%s", _rel(incr_path))

    old_lines = _read_lines(old_full)
    incr_lines = _read_lines(incr_path)
    _check_msg_ids(old_lines, old_full.name)
    _check_msg_ids(incr_lines, incr_path.name)

    # header / member 行：以新（增量）为准；member 按 platformId 去重
    header_old = [ln for ln in old_lines if (_parse(ln) or {}).get("_type") == "header"]
    header_new = [ln for ln in incr_lines if (_parse(ln) or {}).get("_type") == "header"]
    header_lines = header_new or header_old  # 新增量没 header 就用老的

    member_acc: dict[str, str] = {}  # platformId -> 原始行（增量覆盖老）
    for ln in old_lines + incr_lines:
        obj = _parse(ln) or {}
        if obj.get("_type") != "member":
            continue
        pid = obj.get("platformId") or obj.get("accountName") or ""
        member_acc[pid] = ln
    member_lines = list(member_acc.values())

    # message 行：按 platformMessageId 去重，按 timestamp 升序
    old_msgs = [ln for ln in old_lines if (_parse(ln) or {}).get("_type") == "message"]
    incr_msgs = [ln for ln in incr_lines if (_parse(ln) or {}).get("_type") == "message"]
    msg_acc: dict[str, str] = {}
    for ln in old_msgs + incr_msgs:  # 增量在后，相同 ID 时增量覆盖（其实内容应一致）
        obj = _parse(ln) or {}
        msg_acc[obj["platformMessageId"]] = ln
    merged_msgs = sorted(
        msg_acc.values(),
        key=lambda ln: int((_parse(ln) or {}).get("timestamp", 0)),
    )

    old_n = len(old_msgs)
    new_n = len(merged_msgs)
    logger.info(
        "merge 消息数：%d（旧 full）+ %d（增量） → %d（去重后）",
        old_n,
        len(incr_msgs),
        new_n,
    )
    if new_n < old_n * 0.95:
        pct = new_n / old_n * 100 if old_n else 0
        logger.warning(
            "合并后总数 %d < 旧 × 95%%（%.1f%%），疑似增量夹带删除指令，请人工核对后再 --apply",
            new_n,
            pct,
        )

    new_date = _last_message_date(incr_lines)
    new_full = persona_dir / f"full_{new_date}.jsonl"
    archive_dir = persona_dir / "archive"
    archived_old = archive_dir / old_full.name
    archived_incr = archive_dir / incr_path.name

    logger.info("merge 新 full：%s", _rel(new_full))
    logger.info("merge 归档    ：%s", _rel(archived_old))
    logger.info("merge 归档    ：%s", _rel(archived_incr))

    if new_full.exists() and new_full.resolve() != old_full.resolve():
        logger.error("目标 %s 已存在，请人工核对", new_full.name)
        return 1

    if not apply:
        logger.info("merge dry-run（加 --apply 真合并）")
        return 0

    out_lines = header_lines + member_lines + merged_msgs
    archive_dir.mkdir(parents=True, exist_ok=True)
    tmp = new_full.with_suffix(new_full.suffix + ".tmp")
    tmp.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    # 先归档旧 full（避免新旧同名时被覆盖），再切换
    if old_full.resolve() != new_full.resolve():
        shutil.move(str(old_full), str(archived_old))
    tmp.replace(new_full)
    shutil.move(str(incr_path), str(archived_incr))

    logger.info("merge 已生成 %s ✓", _rel(new_full))
    logger.info("merge 旧 full + 增量已归档到 %s/ ✓", _rel(archive_dir))
    return 0


def main() -> int:
    from analyzer.logging_setup import setup_logging

    setup_logging()
    parser = argparse.ArgumentParser(
        description="合并增量 jsonl 到 data/raws/<persona>/full_*.jsonl"
    )
    parser.add_argument("persona", help="persona id（如 weiwei）")
    parser.add_argument("incr", help="增量 jsonl 路径")
    parser.add_argument("--apply", action="store_true", help="真合并（默认 dry-run）")
    args = parser.parse_args()
    return merge(args.persona, Path(args.incr), args.apply)


if __name__ == "__main__":
    sys.exit(main())
