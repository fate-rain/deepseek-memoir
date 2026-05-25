"""Bootstrap data/auth.sqlite + 创建首个 host 用户 / 紧急 reset（P3-1）。

明文 token 仅在此处打印一次，请立即复制保存。

用法：

    # 首次跑（无任何 host 用户时）：建初始 host + 印 share link
    python scripts/init_admin.py --persona demo --display-name "示例 Host" --member p1

    # 已存在 host 时再跑会拒绝；紧急救援用 --reset-host
    python scripts/init_admin.py --reset-host 1

    # 自定义分享链接的 base URL（生产域名）
    python scripts/init_admin.py --persona demo --display-name "示例 Host" \\
        --base-url https://weflow.your-domain.com

不做的事：
- 不增删普通用户（强制走 admin 「授权」tab）
- 不改 schema（auth_store.get_con() 自动建表 idempotent）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analyzer import auth_store
from analyzer.paths import auth_db_path, require_persona

DEFAULT_BASE_URL = "http://127.0.0.1:8787"


def _print_link(token: str, *, base_url: str) -> None:
    sep = "=" * 64
    print()
    print(sep)
    print("分享链接（仅此一次显示，请立即复制保存）：")
    print(f"  {base_url.rstrip('/')}/?k={token}")
    print(sep)
    print()


def cmd_init(args: argparse.Namespace) -> int:
    n_hosts = auth_store.count_hosts()
    if n_hosts > 0:
        print(
            f"已存在 {n_hosts} 个 host 用户。\n"
            f"  - 新增普通用户请进 admin 「授权」tab\n"
            f"  - 紧急 reset 旧 host 用 --reset-host <user_id>",
            file=sys.stderr,
        )
        return 1

    require_persona(args.persona)
    user_id, token = auth_store.create_user(
        persona_id=args.persona,
        role="host",
        display_name=args.display_name,
        member_id=args.member,
        token_label=args.token_label,
    )
    print(
        f"已创建 host 用户 id={user_id} "
        f"display_name={args.display_name!r} persona={args.persona}"
        + (f" member={args.member}" if args.member else "")
    )
    print(f"sqlite: {auth_db_path()}")
    _print_link(token, base_url=args.base_url)
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    user = auth_store.get_user(args.reset_host)
    if user is None:
        print(f"用户 id={args.reset_host} 不存在", file=sys.stderr)
        return 1
    if user.role != "host":
        print(
            f"用户 id={args.reset_host} role={user.role!r}，--reset-host 仅适用于 host",
            file=sys.stderr,
        )
        return 1
    n_revoked = auth_store.revoke_user_tokens(args.reset_host)
    token = auth_store.add_token(args.reset_host, label="reset")
    print(
        f"已吊销 host 用户 id={args.reset_host} display_name={user.display_name!r} 的 "
        f"{n_revoked} 条旧 token，新发 1 条 label='reset'。"
    )
    _print_link(token, base_url=args.base_url)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="分享链接的 base URL（默认 %(default)s；生产域名按 P3-3 frp 改）",
    )
    ap.add_argument(
        "--reset-host",
        type=int,
        metavar="USER_ID",
        help="紧急救援：吊销该 host 所有 token 并发新 token（用于自锁定 / 链接泄露）",
    )
    ap.add_argument("--persona", help="bootstrap 模式：persona id（在 config/personas.yaml 里）")
    ap.add_argument("--display-name", help="bootstrap 模式：host 显示名")
    ap.add_argument(
        "--member",
        help="bootstrap 模式：host 在该 persona 里的 member_id（可选；若 host 也是当事人则填 p1/p2）",
    )
    ap.add_argument(
        "--token-label",
        default="主链接",
        help="bootstrap 模式：token 标签（默认 %(default)s）",
    )
    args = ap.parse_args(argv)

    if args.reset_host is not None:
        if args.persona or args.display_name:
            ap.error("--reset-host 与 --persona/--display-name 互斥")
        return cmd_reset(args)

    if not (args.persona and args.display_name):
        ap.error("bootstrap 模式必须同时指定 --persona 和 --display-name")
    return cmd_init(args)


if __name__ == "__main__":
    raise SystemExit(main())
