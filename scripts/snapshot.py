"""data/ 关键产物快照工具。

把"贵且只此一份"的产物（L1-L5 + members）打包到
`snapshots/<timestamp>.tar.zst`，丢机器 / 误删时秒级恢复。

不打包：
- `llm_cache.duckdb` / `l1_vec.duckdb` / `chat.duckdb`：可从 jsonl + cache 重建
- `chunks.json`：可从 jsonl 重建
- 原始 jsonl：含原话隐私，避免备份后上云

用法：
    python scripts/snapshot.py              # 创建快照
    python scripts/snapshot.py --list       # 列出
    python scripts/snapshot.py --restore <name>   # 恢复（先自动备份当前状态）
    python scripts/snapshot.py --keep-last 14     # 删除旧快照，仅保留最近 N 份
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
from datetime import datetime
from pathlib import Path

import zstandard as zstd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from analyzer.paths import DATA_DIR, default_persona, persona_dir

SNAPSHOT_DIR = REPO_ROOT / "snapshots"

# 相对 data/personas/<persona>/ 的路径
INCLUDED = [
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
    "members.json",
]


def _ts() -> str:
    return datetime.now().strftime("%Y-%m-%d-%H%M")


def _collect_files(persona: str) -> list[tuple[Path, str]]:
    """返回 (绝对路径, tar 内 arcname) 列表。arcname 以 personas/<id>/ 开头。"""
    result: list[tuple[Path, str]] = []
    base = persona_dir(persona)
    for rel in INCLUDED:
        p = base / rel
        if not p.exists():
            continue
        arc = f"personas/{persona}/{rel}"
        if p.is_dir():
            for sub in sorted(p.rglob("*")):
                if sub.is_file():
                    result.append((sub, f"personas/{persona}/{sub.relative_to(base)}"))
        else:
            result.append((p, arc))
    return result


def create_snapshot(persona: str, out_path: Path | None = None) -> Path:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = out_path or SNAPSHOT_DIR / f"{persona}-{_ts()}.tar.zst"

    files = _collect_files(persona)
    if not files:
        raise RuntimeError(
            f"persona={persona} 下未找到任何待打包产物（检查 {persona_dir(persona)}）"
        )

    cctx = zstd.ZstdCompressor(level=10)
    raw_total = 0
    with open(out_path, "wb") as out_f:
        with cctx.stream_writer(out_f) as writer:
            with tarfile.open(fileobj=writer, mode="w|") as tar:
                for src, arcname in files:
                    tar.add(src, arcname=arcname)
                    raw_total += src.stat().st_size

    size = out_path.stat().st_size
    ratio = size / raw_total if raw_total else 0
    print(
        f"[snapshot] 已创建 {out_path.name}（{len(files)} 个文件，"
        f"原始 {raw_total / 1024:.1f}KB → 压缩后 {size / 1024:.1f}KB，"
        f"压缩比 {ratio:.0%}）"
    )
    return out_path


def list_snapshots(persona: str | None = None) -> list[Path]:
    """列出快照。指定 persona 时只列对应前缀；不指定时列全部。"""
    if not SNAPSHOT_DIR.exists():
        print(f"[snapshot] 快照目录 {SNAPSHOT_DIR} 不存在")
        return []
    pattern = f"{persona}-*.tar.zst" if persona else "*.tar.zst"
    snaps = sorted(SNAPSHOT_DIR.glob(pattern))
    if not snaps:
        scope = f"persona={persona}" if persona else "全部 persona"
        print(f"[snapshot] 暂无快照（{scope}）")
        return []
    scope = f"persona={persona}" if persona else "全部 persona"
    print(f"[snapshot] 共 {len(snaps)} 个快照（{scope}）：")
    for p in snaps:
        size = p.stat().st_size
        mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        print(f"  {p.name}  ({size / 1024:.1f}KB, {mtime})")
    return snaps


def restore_snapshot(name: str, persona: str | None) -> None:
    target = SNAPSHOT_DIR / name
    if not target.exists():
        target = SNAPSHOT_DIR / (name if name.endswith(".tar.zst") else f"{name}.tar.zst")
    if not target.exists():
        raise FileNotFoundError(f"未找到快照：{name}（去 {SNAPSHOT_DIR} 看）")

    # 先备份当前状态（如果可推断 persona），避免恢复后悔不及
    if persona is None:
        # 从文件名前缀推断：<persona>-YYYY-MM-DD-HHMM.tar.zst
        stem = target.stem.replace(".tar", "")
        persona = stem.split("-", 1)[0] if "-" in stem else default_persona()
        print(f"[snapshot] 未显式指定 --persona，按文件名推断 persona={persona}")

    safety = SNAPSHOT_DIR / f"{persona}-{_ts()}_before_restore.tar.zst"
    try:
        create_snapshot(persona, safety)
        print(f"[snapshot] 已先备份当前状态到 {safety.name}（恢复后悔时可手动 --restore）")
    except RuntimeError:
        print(f"[snapshot] persona={persona} 当前 data/ 为空，跳过安全备份")

    dctx = zstd.ZstdDecompressor()
    with open(target, "rb") as in_f:
        with dctx.stream_reader(in_f) as reader:
            buf = io.BytesIO(reader.read())
        with tarfile.open(fileobj=buf, mode="r|") as tar:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tar.extractall(DATA_DIR)
    print(f"[snapshot] 已从 {target.name} 恢复到 {DATA_DIR}")


def keep_last(n: int, persona: str) -> None:
    """**按 persona 隔离**保留：仅清同 persona 前缀的 snapshot。"""
    snaps = sorted(SNAPSHOT_DIR.glob(f"{persona}-*.tar.zst"))
    if len(snaps) <= n:
        print(f"[snapshot] persona={persona} 共 {len(snaps)} 份，不超过保留数 {n}，无需清理")
        return
    to_remove = snaps[:-n]
    for p in to_remove:
        p.unlink()
        print(f"[snapshot] 已删除 {p.name}")
    print(f"[snapshot] persona={persona}：保留最近 {n} 份，清除 {len(to_remove)} 份")


def main() -> int:
    parser = argparse.ArgumentParser(description="data/ 关键产物快照工具（per-persona）")
    parser.add_argument(
        "--persona",
        default=default_persona(),
        help=f"persona id（默认 {default_persona()!r}）",
    )
    parser.add_argument("--list", action="store_true", help="列出所有快照")
    parser.add_argument("--restore", metavar="NAME", help="从指定快照恢复")
    parser.add_argument("--keep-last", type=int, metavar="N", help="保留最近 N 份，删除更旧的")
    args = parser.parse_args()

    if args.list:
        # --list 总列全部 persona 的快照，便于 --restore 时挑选
        list_snapshots(None)
    elif args.restore:
        restore_snapshot(args.restore, args.persona)
    elif args.keep_last is not None:
        keep_last(args.keep_last, args.persona)
    else:
        create_snapshot(args.persona)
    return 0


if __name__ == "__main__":
    sys.exit(main())
