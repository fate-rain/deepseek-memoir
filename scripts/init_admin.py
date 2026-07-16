"""Bootstrap data/auth.sqlite + 铸造管理员令牌 / 轮换。

明文令牌仅在此处打印一次，请立即复制保存。管理员令牌不绑 persona——
它是部署所有者的总钥匙，登录后可在管理台为任意 persona 创建分享链接。

用法：

    # 首次铸造（无任何有效管理员令牌时）：打印 /?k=<token> 登录链接
    python scripts/init_admin.py

    # 已有有效令牌时再跑会拒绝；需要重置（旧令牌泄露/丢失）用 --reset
    python scripts/init_admin.py --reset

    # 自定义登录链接 base URL（生产域名）
    python scripts/init_admin.py --base-url https://weflow.your-domain.com

不做的事：
- 不管理分享链接（走管理台「分享」tab）
- 不改 schema（auth_store.get_con() 自动建表 idempotent）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer import auth_store
from analyzer.paths import auth_db_path

DEFAULT_BASE_URL = "http://127.0.0.1:8787"


def _print_link(token: str, *, base_url: str) -> None:
    sep = "=" * 64
    print()
    print(sep)
    print("管理员登录链接（仅此一次显示，请立即复制保存）：")
    print(f"  {base_url.rstrip('/')}/?k={token}")
    print(sep)
    print()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="登录链接的 base URL（默认 %(default)s；生产域名按部署改）",
    )
    ap.add_argument(
        "--reset",
        action="store_true",
        help="吊销所有现有管理员令牌并铸造新令牌（用于令牌泄露/丢失）",
    )
    ap.add_argument(
        "--label",
        default="主令牌",
        help="令牌标签（默认 %(default)s）",
    )
    args = ap.parse_args(argv)

    n_active = auth_store.count_active_admin_tokens()
    if n_active > 0 and not args.reset:
        print(
            f"已存在 {n_active} 个有效管理员令牌。\n"
            f"  - 创建分享链接请进管理台「分享」tab\n"
            f"  - 令牌泄露/丢失需重置用 --reset（会吊销所有旧令牌）",
            file=sys.stderr,
        )
        return 1

    if args.reset and n_active > 0:
        n_revoked = auth_store.revoke_all_admin_tokens()
        print(f"已吊销 {n_revoked} 个旧管理员令牌。")

    token = auth_store.create_admin_token(label=args.label)
    print(f"已铸造管理员令牌 label={args.label!r}")
    print(f"sqlite: {auth_db_path()}")
    _print_link(token, base_url=args.base_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
