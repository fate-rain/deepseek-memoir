"""P1-5 一次性迁移：把 data/ 根的所有 per-persona 产物搬到 data/personas/<persona>/。

包括：
- L1-L5 全套产物（chunks/l1/l2/l3/l4/l5{,_core,_dynamic} + l{2,3,4}_cache）
- members.json / chat.duckdb / l1_vec.duckdb
- facts.duckdb / llm_calls.sqlite / llm_cache.duckdb / llm_cache/ 目录

不动：
- data/raws/（P0-6 已就位）

保护：
- 默认 dry-run，打印要搬的清单
- --apply 才真搬
- 目标已存在同名文件 / 目录直接报错退出（避免覆盖）

注意：本脚本不改 schema。facts.duckdb / llm_calls.sqlite 旧版本带 persona 列也无所谓，
新代码读写不再用该字段；查询全表就行。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer.paths import (
    DATA_DIR,
    default_persona,
    persona_dir,
    require_persona,
)

# data/ 根下需要搬走的文件（17 个）
FILES = [
    "chunks.json",
    "l1.jsonl",
    "l2.json",
    "l3.json",
    "l4.json",
    "l5.md",
    "l5_core.md",
    "l5_dynamic.md",
    "l2_cache.json",
    "l3_cache.json",
    "l4_cache.json",
    "chat.duckdb",
    "l1_vec.duckdb",
    "members.json",
    "facts.duckdb",
    "llm_cache.duckdb",
    "llm_calls.sqlite",
]

# 需要整体搬走的目录
DIRS = [
    "llm_cache",
]


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description="把 data/ 根的产物搬到 data/personas/<persona>/")
    parser.add_argument(
        "--persona",
        default=default_persona(),
        help=f"目标 persona id（默认 {default_persona()!r}）",
    )
    parser.add_argument("--apply", action="store_true", help="真搬（默认 dry-run）")
    args = parser.parse_args()

    require_persona(args.persona)
    target = persona_dir(args.persona, create=True)
    print(f"[migrate] 目标：{target}\n")

    plan: list[tuple[Path, Path, int, bool]] = []  # (src, dst, size, is_dir)
    conflicts: list[tuple[Path, Path]] = []

    for name in FILES:
        src = DATA_DIR / name
        if not src.exists():
            continue
        dst = target / name
        if dst.exists():
            conflicts.append((src, dst))
            continue
        plan.append((src, dst, src.stat().st_size, False))

    for name in DIRS:
        src = DATA_DIR / name
        if not src.exists() or not src.is_dir():
            continue
        dst = target / name
        if dst.exists():
            conflicts.append((src, dst))
            continue
        plan.append((src, dst, _dir_size(src), True))

    if conflicts:
        print("[migrate] 冲突：目标已有同名文件/目录，请人工处理后重跑：")
        for src, dst in conflicts:
            print(f"  {src}  →  {dst} (已存在)")
        return 2

    if not plan:
        print("[migrate] data/ 根下无可迁移产物 ✓")
        return 0

    total = sum(s for _, _, s, _ in plan)
    action = "将移动" if args.apply else "[DRY-RUN] 待移动"
    print(f"[migrate] {action} {len(plan)} 项，共 {_human(total)}：")
    for src, dst, size, is_dir in plan:
        kind = "DIR " if is_dir else "FILE"
        print(f"  {kind}  {_human(size):>10}  {src}  →  {dst}")

    if not args.apply:
        print("\n  加 --apply 真搬。data/raws/ 不会动，迁移完重启 server 即可。")
        return 0

    target.mkdir(parents=True, exist_ok=True)
    for src, dst, _, _ in plan:
        shutil.move(str(src), str(dst))
    print(f"\n[migrate] 完成：{len(plan)} 项已搬到 {target}")
    print("[migrate] 下一步：python server/run.py 重启服务验证")
    return 0


if __name__ == "__main__":
    sys.exit(main())
