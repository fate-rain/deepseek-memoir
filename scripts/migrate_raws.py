"""一次性迁移：根目录散落的「私聊_<对方>*.jsonl」→ `data/raws/<persona>/`。

> P0-6 历史脚本：当时把根目录直接 export 的 WeFlow jsonl 一次性归位到
> `data/raws/<persona>/` 目录结构。新用户首次使用时通常不需要这个脚本，
> 直接按 README 把导出的 jsonl 命名为 `full_<日期>.jsonl` 放到
> `data/raws/<persona>/` 即可。

落位规则示例（按你的实际文件名替换 SOURCES）：
- `私聊_<对方>.jsonl`        → `data/raws/<persona>/full_<日期>.jsonl`
- `私聊_<对方>_0511_v1.jsonl` → `data/raws/<persona>/archive/incr_2026-05-11_v1.jsonl`
- `私聊_<对方>_test.jsonl`    → `data/raws/<persona>/test_<日期>.jsonl`

日期来源：每份 jsonl **最后一条** `_type:"message"` 行的 `timestamp` 字段，
按 China time（Asia/Shanghai）格式化为 `YYYY-MM-DD`。解析失败直接报错，
**不 fallback 到 mtime**（避免 scp/cp 刷新 mtime 导致日期失真）。

用法：
    python scripts/migrate_raws.py --persona demo                # dry-run
    python scripts/migrate_raws.py --persona demo --apply        # 真搬
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHINA_TZ = timezone(timedelta(hours=8))

# 源文件 → 目标命名规则（target 用 {date} 占位）。
# 按你实际从 WeFlow 导出的文件名调整 SOURCES，本列表是示例占位。
SOURCES: list[tuple[str, str, str]] = [
    # (源文件名, 目标相对 raws_dir 的路径, 角色说明)
    ("私聊_<对方>.jsonl", "full_{date}.jsonl", "full"),
    ("私聊_<对方>_0511_v1.jsonl", "archive/incr_2026-05-11_v1.jsonl", "incr (已并入 full)"),
    ("私聊_<对方>_test.jsonl", "test_{date}.jsonl", "test"),
]


def last_message_date(path: Path) -> str:
    """读 jsonl 最后一条 `_type:"message"` 行的 timestamp，返回 YYYY-MM-DD（China time）。"""
    last_ts: int | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("_type") != "message":
            continue
        ts = obj.get("timestamp")
        if isinstance(ts, (int, float)):
            last_ts = int(ts)
    if last_ts is None:
        raise ValueError(f"未在 {path.name} 找到任何 _type:message 行的 timestamp 字段")
    return datetime.fromtimestamp(last_ts, tz=CHINA_TZ).strftime("%Y-%m-%d")


def main() -> int:
    parser = argparse.ArgumentParser(description="迁移根目录 jsonl → data/raws/<persona>/")
    parser.add_argument(
        "--persona",
        required=True,
        help="目标 persona id（决定 data/raws/<persona>/ 路径）",
    )
    parser.add_argument("--apply", action="store_true", help="真搬（默认 dry-run）")
    args = parser.parse_args()

    raws_dir = REPO_ROOT / "data" / "raws" / args.persona

    plan: list[tuple[Path, Path, str]] = []  # (源, 目标, 角色)
    missing: list[str] = []
    for src_name, target_tpl, role in SOURCES:
        src = REPO_ROOT / src_name
        if not src.exists():
            missing.append(src_name)
            continue
        if "{date}" in target_tpl:
            date_str = last_message_date(src)
            target_rel = target_tpl.format(date=date_str)
        else:
            target_rel = target_tpl
        dst = raws_dir / target_rel
        plan.append((src, dst, role))

    if missing:
        print(f"[migrate] 跳过（根目录未找到）：{', '.join(missing)}")

    if not plan:
        print("[migrate] 根目录已无需迁移的 jsonl ✓")
        return 0

    action = "将搬迁" if args.apply else "[DRY-RUN] 待搬迁"
    print(f"[migrate] {action} {len(plan)} 项：")
    for src, dst, role in plan:
        print(f"  · {role:<22} {src.name}")
        print(f"      → {dst.relative_to(REPO_ROOT)}")
        if dst.exists():
            print("      ⚠️  目标已存在，--apply 会覆盖")

    if not args.apply:
        print("\n  加 --apply 真搬")
        return 0

    for src, dst, _role in plan:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    print(f"\n[migrate] 已搬迁 {len(plan)} 项 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
