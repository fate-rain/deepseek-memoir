"""订正历史 persona：从各自语料回填私聊双方字段（self_* / peer_name / peer_avatar）。

背景：registry 早期只存了对方 wxid（display_name + peer_wxid），双方存储改造后新增了
self_wxid/self_name/self_avatar/peer_name/peer_avatar 五列，存量 persona 这些字段为 NULL。
本脚本读每个 persona 的 data/raws/<id>/full_*.jsonl，用 members.parse_private_chat 解析双方，
按 members.derive_pair_fields 的统一口径回填 registry，并把 display_name 改写为「对方 & 本人」。

约定：
- 只处理已登记 persona 中「能找到 full_*.jsonl 且能解析成私聊」的；解析失败 / 无语料的跳过。
- peer_wxid 保留 registry 现有值（实时同步的既有配置，不被语料覆盖）；其余字段以语料为准。
- 默认 dry-run 只打印差异，加 --apply 才落库。幂等：可重复跑。

用法：
    uv run python scripts/backfill_persona_pair.py           # dry-run，只看将要改什么
    uv run python scripts/backfill_persona_pair.py --apply   # 落库
    uv run python scripts/backfill_persona_pair.py --persona xsl --apply  # 只订正单个
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer import personas_store
from analyzer.members import derive_pair_fields, parse_private_chat
from analyzer.paths import raws_dir

_FALLBACK_ID = "demo"


def _find_full(persona_id: str) -> Path | None:
    files = sorted(raws_dir(persona_id).glob("full_*.jsonl"))
    return files[0] if files else None


def _backfill_one(persona_id: str, cfg: dict) -> dict[str, str | None] | None:
    """算出该 persona 回填后的字段；无法处理返回 None。"""
    full = _find_full(persona_id)
    if full is None:
        print(f"[skip] {persona_id}：无 full_*.jsonl")
        return None
    try:
        meta = parse_private_chat(full.read_text(encoding="utf-8").splitlines())
    except ValueError as e:
        print(f"[skip] {persona_id}：语料无法解析为私聊（{e}）")
        return None

    fields = derive_pair_fields(meta)
    # peer_wxid 保留 registry 现有值（实时同步既有配置），仅在原本为空时用语料补。
    fields["peer_wxid"] = cfg.get("peer_wxid") or fields["peer_wxid"]
    return fields


def main() -> int:
    parser = argparse.ArgumentParser(description="从语料回填 persona 双方字段")
    parser.add_argument("--persona", help="只订正指定 persona id（默认全部）")
    parser.add_argument("--apply", action="store_true", help="落库（默认 dry-run）")
    args = parser.parse_args()

    all_personas = personas_store.list_all()
    if args.persona:
        if not personas_store.exists(args.persona):
            print(f"[error] persona {args.persona!r} 未登记")
            return 1
        targets = {args.persona: all_personas[args.persona]}
    else:
        targets = {pid: cfg for pid, cfg in all_personas.items() if pid != _FALLBACK_ID}

    changed = 0
    for pid, cfg in targets.items():
        fields = _backfill_one(pid, cfg)
        if fields is None:
            continue

        diffs = {
            k: (cfg.get(k), fields[k])
            for k in (
                "display_name",
                "self_wxid",
                "self_name",
                "self_avatar",
                "peer_wxid",
                "peer_name",
                "peer_avatar",
            )
            if cfg.get(k) != fields[k]
        }
        if not diffs:
            print(f"[ok] {pid}：已是最新，无需改动")
            continue

        changed += 1
        print(f"[{'apply' if args.apply else 'plan'}] {pid}：")
        for k, (old, new) in diffs.items():
            print(f"    {k}: {old!r} → {new!r}")

        if args.apply:
            personas_store.upsert(
                pid,
                fields["display_name"] or cfg.get("display_name") or pid,
                self_wxid=fields["self_wxid"],
                self_name=fields["self_name"],
                self_avatar=fields["self_avatar"],
                peer_wxid=fields["peer_wxid"],
                peer_name=fields["peer_name"],
                peer_avatar=fields["peer_avatar"],
            )

    if not args.apply and changed:
        print(f"\n共 {changed} 条待订正。确认无误后加 --apply 落库。")
    elif args.apply:
        print(f"\n完成，已订正 {changed} 条。")
    else:
        print("\n无待订正内容。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
