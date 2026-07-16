"""把存量 persona 的旧 id 改名为新规范的确定性哈希 id（p_<sha1(self\\x1fpeer)[:12]>）。

背景：双方存储改造后，新登记的 persona id 由 (self_wxid, peer_wxid) 哈希生成，但存量
persona 沿用了旧的可读 id（weiwei/xsl/…）。本脚本把存量目录 + 全部引用一并改名到新规范。

persona id 的跨存储引用点（全部同步改名，否则产生孤儿）：
  1. data/personas.sqlite → personas.id（主键）
  2. data/personas/<id>/ 目录名
  3. data/raws/<id>/ 目录名
  4. data/auth.sqlite → users.persona_id
  5. data/auth.sqlite → shares.persona_id

约定：
- 跳过 demo（空库兜底常量 _FALLBACK_ID，且无真实 wxid）。
- 跳过 self_wxid 与 peer_wxid 都为空的 persona（哈希无意义、易撞）。
- 若算出的新 id == 旧 id（已是新规范），跳过。
- 新 id 与其他现存 id 冲突时中止（安全）。
- 默认 dry-run，加 --apply 才执行。执行前请先停后端服务并备份 sqlite。

用法：
    uv run python scripts/rename_persona_to_hash.py           # dry-run
    uv run python scripts/rename_persona_to_hash.py --apply   # 执行
"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer import personas_store
from analyzer.config import settings
from analyzer.paths import persona_dir, raws_dir

_FALLBACK_ID = "demo"


def _pair_id(self_wxid: str | None, peer_wxid: str | None) -> str:
    key = f"{self_wxid or ''}\x1f{peer_wxid or ''}"
    return "p_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _plan() -> list[tuple[str, str]]:
    """返回 [(old_id, new_id), ...]，仅含需要且可以改名的 persona。"""
    con = sqlite3.connect(str(settings.data_dir / "personas.sqlite"))
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id, self_wxid, peer_wxid FROM personas ORDER BY id").fetchall()
    con.close()

    existing = {r["id"] for r in rows}
    plan: list[tuple[str, str]] = []
    for r in rows:
        old = r["id"]
        if old == _FALLBACK_ID:
            continue
        if not r["self_wxid"] and not r["peer_wxid"]:
            print(f"[skip] {old}：self_wxid 与 peer_wxid 均空，哈希无意义")
            continue
        new = _pair_id(r["self_wxid"], r["peer_wxid"])
        if new == old:
            print(f"[ok] {old}：已是新规范")
            continue
        if new in existing:
            print(f"[error] {old} → {new}：新 id 与现存 id 冲突，中止")
            raise SystemExit(2)
        plan.append((old, new))
    return plan


def _rename_dirs(old: str, new: str) -> None:
    for fn in (persona_dir, raws_dir):
        src = fn(old)
        if src.exists():
            dst = fn(new)
            if dst.exists():
                raise SystemExit(f"[error] 目标目录已存在：{dst}")
            src.rename(dst)


def _rename_in_sqlite(old: str, new: str) -> None:
    # registry 主键
    reg = sqlite3.connect(str(settings.data_dir / "personas.sqlite"))
    reg.execute("UPDATE personas SET id = ? WHERE id = ?", (new, old))
    reg.commit()
    reg.close()
    # auth 的 users / shares
    auth_path = settings.data_dir / "auth.sqlite"
    if auth_path.exists():
        auth = sqlite3.connect(str(auth_path))
        auth.execute("UPDATE users SET persona_id = ? WHERE persona_id = ?", (new, old))
        auth.execute("UPDATE shares SET persona_id = ? WHERE persona_id = ?", (new, old))
        auth.commit()
        auth.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="persona 旧 id → 哈希 id 改名")
    parser.add_argument("--apply", action="store_true", help="执行（默认 dry-run）")
    args = parser.parse_args()

    plan = _plan()
    if not plan:
        print("\n无待改名 persona。")
        return 0

    for old, new in plan:
        print(f"[{'apply' if args.apply else 'plan'}] {old} → {new}")
        if args.apply:
            # 先改存储引用，再挪目录：任一步抛错都能靠备份回滚。
            _rename_in_sqlite(old, new)
            _rename_dirs(old, new)

    if args.apply:
        personas_store.reset_con_for_tests()  # 使 registry 进程缓存失效
        print(f"\n完成，已改名 {len(plan)} 个 persona。")
    else:
        print(f"\n共 {len(plan)} 个待改名。确认已停服务 + 备份后加 --apply 执行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
