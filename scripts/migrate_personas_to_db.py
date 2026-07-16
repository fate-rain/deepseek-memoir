"""一次性迁移：把 config/personas.yaml 灌进 data/personas.sqlite。

背景：persona registry 从静态 yaml 迁到可写 sqlite（见 analyzer/personas_store.py）。
本脚本读现有 yaml，逐条 upsert 进 registry，并把 yaml 的 default 标为 is_default。

幂等：registry 已有条目（count > 0）时默认跳过，避免重复灌 / 覆盖 admin 的改动；
加 --force 可无视已有条目强灌（仍是 upsert，不删多余条目）。

用法：
    uv run python scripts/migrate_personas_to_db.py          # 迁移（registry 空才执行）
    uv run python scripts/migrate_personas_to_db.py --force  # 无视已有条目强灌
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer import personas_store

_YAML_PATH = ROOT / "config" / "personas.yaml"


def main() -> int:
    parser = argparse.ArgumentParser(description="config/personas.yaml → data/personas.sqlite")
    parser.add_argument(
        "--force", action="store_true", help="registry 已有条目时也强灌（默认跳过）"
    )
    args = parser.parse_args()

    if not _YAML_PATH.exists():
        print(f"[migrate] 找不到 {_YAML_PATH}，无需迁移")
        return 0

    existing = personas_store.count()
    if existing > 0 and not args.force:
        print(f"[migrate] registry 已有 {existing} 条 persona，跳过（--force 强灌）")
        return 0

    data = yaml.safe_load(_YAML_PATH.read_text(encoding="utf-8")) or {}
    personas = data.get("personas") or {}
    if not isinstance(personas, dict) or not personas:
        print(f"[migrate] {_YAML_PATH} 缺 personas 段或为空，无可迁移内容")
        return 1
    default = data.get("default") or next(iter(personas.keys()))

    for pid, cfg in personas.items():
        cfg = cfg or {}
        display_name = str(cfg.get("display_name") or pid)
        talker = cfg.get("weflow_talker")
        personas_store.upsert(pid, display_name, peer_wxid=talker)
        print(f"[migrate] upsert {pid}（{display_name}）talker={talker or '-'}")

    if default in personas:
        personas_store.set_default(default)
        print(f"[migrate] 设 default = {default}")
    else:
        print(f"[migrate] 警告：default={default!r} 不在 personas 里，未设默认")

    print(f"[migrate] 完成，共 {len(personas)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
