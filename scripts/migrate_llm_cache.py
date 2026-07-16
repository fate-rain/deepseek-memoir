"""把旧版 `data/personas/<id>/llm_cache/*.json` 单文件缓存迁到 `llm_cache.duckdb` 单表。

为什么：
- 旧目录有几千个小 .json，跨平台同步 / git status 都慢
- 单表 schema 直接复用为 P1-2 的调用日志，省一次迁移
- 单表 schema 与 P1-2 调用日志复用

P1-5 后 llm_cache 已 per-persona，本脚本按 --persona 指定要清的那一份。
通常历史用户只在 default persona 下有旧目录；新装机器跑不到这。

用法：
    python scripts/migrate_llm_cache.py                       # dry-run（默认 persona）
    python scripts/migrate_llm_cache.py --persona mom --apply # 真迁移 + 删原目录
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from analyzer.paths import (
    default_persona,
    llm_cache_db_path,
    llm_cache_dir,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_cache (
    key            VARCHAR PRIMARY KEY,
    model          VARCHAR,
    prompt_version VARCHAR,
    content_hash   VARCHAR,
    response       BLOB,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""


def scan(cache_dir: Path) -> list[Path]:
    if not cache_dir.exists():
        return []
    return sorted(cache_dir.glob("*.json"))


def migrate(persona: str, apply: bool) -> int:
    cache_dir = llm_cache_dir(persona)
    cache_db = llm_cache_db_path(persona)

    files = scan(cache_dir)
    if not files:
        print(f"[migrate] {cache_dir} 不存在或为空，无需迁移")
        return 0

    print(f"[migrate] 发现 {len(files)} 个缓存文件 ({cache_dir})")

    con = duckdb.connect(str(cache_db))
    con.execute(SCHEMA)
    before = con.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    print(f"[migrate] llm_cache.duckdb 已有 {before} 条")

    inserted = 0
    skipped_empty = 0
    skipped_invalid = 0
    rows: list[tuple[str, bytes]] = []

    for p in files:
        key = p.stem
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            skipped_invalid += 1
            continue
        content = data.get("content") if isinstance(data, dict) else None
        if not content:
            skipped_empty += 1
            continue
        rows.append((key, content.encode("utf-8")))

    if not apply:
        print(
            f"[migrate] [DRY-RUN] 将插入 {len(rows)} 条"
            f"（跳过空 {skipped_empty} / 损坏 {skipped_invalid}）"
        )
        print("  加 --apply 真迁移 + 删原目录")
        con.close()
        return 0

    # 批量 INSERT OR REPLACE
    con.executemany(
        "INSERT OR REPLACE INTO llm_cache (key, response) VALUES (?, ?)",
        rows,
    )
    inserted = len(rows)
    after = con.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    print(
        f"[migrate] 已写入 {inserted} 条"
        f"（跳过空 {skipped_empty} / 损坏 {skipped_invalid}）"
        f"，duckdb 总数 {before} → {after}"
    )

    if after < before + inserted - skipped_empty - skipped_invalid:
        # 不应该发生：插入数 < 期望新增数，可能 PK 冲突导致更新
        print(f"[migrate] 注意：因 PK 冲突有 {(before + inserted) - after} 条是覆盖更新（属正常）")

    con.close()

    if inserted > 0:
        shutil.rmtree(cache_dir)
        print(f"[migrate] 已删除旧目录 {cache_dir} ✓")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把 data/personas/<id>/llm_cache/*.json 迁到 llm_cache.duckdb"
    )
    parser.add_argument(
        "--persona",
        default=default_persona(),
        help=f"persona id（默认 {default_persona()!r}）",
    )
    parser.add_argument("--apply", action="store_true", help="真迁移（默认 dry-run）")
    args = parser.parse_args()
    return migrate(args.persona, apply=args.apply)


if __name__ == "__main__":
    sys.exit(main())
