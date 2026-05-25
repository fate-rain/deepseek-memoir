"""清理 data/ 下的孤儿文件。

历史包袱：
- `*.bak_*` / `*.bak`：旧备份策略残留（如 `l1.jsonl.bak_before_validate` 5.1M）
- `chat_export_*.md`：早期 TUI 导出（已删 CLI）
- `.chat_history`：早期 readline 历史

默认 dry-run，加 `--apply` 才真删。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from analyzer.paths import DATA_DIR, list_existing_personas, persona_dir

# 在 data/ 根、data/personas/<id>/ 下都扫描这些孤儿模式
PATTERNS: list[tuple[str, bool]] = [
    ("*.bak", False),
    ("*.bak_*", False),
    ("*.tmp", False),
    ("chat_export_*.md", False),
    (".chat_history", False),
]


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _scan_dir(base: Path) -> list[tuple[Path, int]]:
    """在指定目录扫描 PATTERNS 匹配的孤儿。"""
    seen: dict[Path, int] = {}
    for pattern, _is_dir in PATTERNS:
        for p in base.glob(pattern):
            if p in seen:
                continue
            if p.is_dir():
                size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            else:
                size = p.stat().st_size
            seen[p] = size
    return list(seen.items())


def _scan_all() -> list[tuple[Path, int]]:
    """扫 data/ 根 + 所有 data/personas/<id>/。"""
    items: list[tuple[Path, int]] = []
    items.extend(_scan_dir(DATA_DIR))
    for persona in list_existing_personas():
        items.extend(_scan_dir(persona_dir(persona)))
    return sorted(items, key=lambda x: -x[1])


def _scan_llm_cache_if_migrated() -> list[tuple[Path, int]]:
    """若 llm_cache.duckdb 存在，把同 persona 下的 llm_cache/ 旧目录列为可清理。"""
    out: list[tuple[Path, int]] = []
    for persona in list_existing_personas():
        base = persona_dir(persona)
        cache_db = base / "llm_cache.duckdb"
        cache_dir = base / "llm_cache"
        if cache_db.exists() and cache_dir.exists() and cache_dir.is_dir():
            size = sum(f.stat().st_size for f in cache_dir.rglob("*") if f.is_file())
            out.append((cache_dir, size))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="清理 data/ 与 data/personas/<id>/ 下的孤儿文件")
    parser.add_argument("--apply", action="store_true", help="真删（默认 dry-run）")
    args = parser.parse_args()

    items = _scan_all()
    items.extend(_scan_llm_cache_if_migrated())

    if not items:
        print("[clean] data/ 下无孤儿文件 ✓")
        return 0

    total = sum(s for _, s in items)
    action = "将删除" if args.apply else "[DRY-RUN] 待删除"
    print(f"[clean] {action} {len(items)} 项，共 {_human_size(total)}：")
    for p, s in items:
        kind = "DIR " if p.is_dir() else "FILE"
        print(f"  {kind}  {_human_size(s):>10}  {p.relative_to(REPO_ROOT)}")

    if not args.apply:
        print("\n  加 --apply 真删")
        return 0

    for p, _ in items:
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
    print(f"\n[clean] 已清除 {len(items)} 项 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
