"""演示账号口令修复 / 解锁。

为什么需要它
------------
``app/services/onboarding_service.py::ensure_user`` 只在**新建**用户时写
``password_hash``；账号已存在时它只补角色绑定，不动口令。于是开发库里常见的现象是：

* 文档 / 登录页提示写的是「其余角色口令 ``Aa123456``」（见 ``app/cli.py`` 的
  ``cmd_seed``）；
* 但库里的 ``worker`` 是更早的脚本用 ``Admin@123`` 建的，之后再跑
  ``python -m app.cli seed`` 也**不会**被修正；
* 用 ``Aa123456`` 登录 → ``40104 账号或密码错误``，连续 5 次再锁 15 分钟
  （``settings.login_fail_limit`` / ``login_lock_minutes``）。

这个工具把「口令」和「失败计数 / 锁定期」一次性对齐，避免只能删库重来。

用法::

    python -m tools.reset_password --dry-run          # 只看现状，不写库
    python -m tools.reset_password --demo             # 五个演示角色统一改回 Aa123456
    python -m tools.reset_password --account worker --password 'Xyz@123'
    python -m tools.reset_password --account worker --unlock   # 只解锁，不改口令
    python -m tools.reset_password --account worker --password 'Xyz@123' --tenant-code F001

改口令时会同时：

* ``failed_count = 0``、``locked_until = None``（立刻可登录）；
* ``pwd_updated_at`` 刷新；
* 吊销该用户全部已签发会话（旧 token 立即失效，符合「改密即踢下线」的约定）。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.infra.db import dispose_engine, session_scope  # noqa: E402
from app.models.org import User, UserSession  # noqa: E402
from app.models.tenant import Tenant  # noqa: E402

#: 与 ``app/cli.py::cmd_seed`` 保持一致：admin 单独一个口令，其余角色共用
DEMO_PASSWORD = "Aa123456"
DEMO_ACCOUNTS = ("planner", "worker", "keeper", "qc", "finance")


def _mask(password: str) -> str:
    if len(password) <= 3:
        return "*" * len(password)
    return password[0] + "*" * (len(password) - 2) + password[-1]


async def _run(
    *,
    tenant_code: str,
    accounts: list[str],
    password: str | None,
    unlock_only: bool,
    dry_run: bool,
) -> int:
    failures: list[str] = []
    async with session_scope() as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.code == tenant_code))
        ).scalars().first()
        if tenant is None:
            print(f"[x] 租户 {tenant_code} 不存在")
            return 1

        users = list(
            (
                await session.execute(
                    select(User).where(
                        User.tenant_id == tenant.id,
                        User.account.in_(accounts),
                    )
                )
            ).scalars().all()
        )
        found = {u.account for u in users}
        missing = [a for a in accounts if a not in found]

        print(f"租户 {tenant_code}（id={tenant.id}）· 命中 {len(users)}/{len(accounts)} 个账号")
        print(f"{'账号':<10}{'状态':<8}{'失败':<6}{'锁定至':<22}{'处理':<28}")
        print("-" * 78)

        now = dt.datetime.now()
        for user in sorted(users, key=lambda u: u.account):
            locked = user.locked_until
            locked_txt = locked.strftime("%Y-%m-%d %H:%M:%S") if locked else "-"
            action = "解锁并重置口令" if password else "仅解锁"
            print(
                f"{user.account:<10}{(user.status or ''):<8}"
                f"{int(user.failed_count or 0):<6}{locked_txt:<22}{action:<28}"
            )

            user.failed_count = 0
            user.locked_until = None
            if password:
                user.password_hash = hash_password(password)
                user.pwd_updated_at = now
            # 改密/解锁都顺手吊销旧会话：避免「已经改了口令，旧 token 还能用」
            sessions = list(
                (
                    await session.execute(
                        select(UserSession).where(
                            UserSession.tenant_id == tenant.id,
                            UserSession.user_id == user.id,
                            UserSession.revoked_at.is_(None),
                        )
                    )
                ).scalars().all()
            )
            for row in sessions:
                row.revoked_at = now

        if missing:
            failures = missing
            print(f"\n[!] 以下账号不存在，未处理：{', '.join(missing)}")

        if dry_run:
            print("\n[dry-run] 未写入数据库（去掉 --dry-run 才会生效）")
            await session.rollback()
        else:
            await session.commit()
            if password:
                print(f"\n[ok] 口令已重置为 {_mask(password)}，失败计数清零，旧会话已吊销")
            else:
                print("\n[ok] 已解锁，失败计数清零")

    return 1 if failures else 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="tools.reset_password", description="重置演示账号口令 / 解除登录锁定"
    )
    parser.add_argument("--tenant-code", default="F001", help="租户编码，默认 F001")
    parser.add_argument(
        "--account", action="append", default=[], help="要处理的账号，可重复"
    )
    parser.add_argument(
        "--password", default=None, help="新口令；省略则只解锁、不改口令"
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help=f"批量处理演示角色 {'/'.join(DEMO_ACCOUNTS)}，口令 {DEMO_PASSWORD}",
    )
    parser.add_argument(
        "--unlock", action="store_true", help="只清零失败计数与锁定期（不改口令）"
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写库")
    args = parser.parse_args(argv)

    accounts = list(args.account)
    password = args.password
    if args.demo:
        accounts = list(dict.fromkeys(accounts + list(DEMO_ACCOUNTS)))
        password = password or DEMO_PASSWORD
    if args.unlock:
        password = None
    if not accounts:
        parser.error("至少要指定 --account 或 --demo")

    code = asyncio.run(
        _run(
            tenant_code=args.tenant_code,
            accounts=accounts,
            password=password,
            unlock_only=args.unlock,
            dry_run=args.dry_run,
        )
    )
    asyncio.run(dispose_engine())
    raise SystemExit(code)


if __name__ == "__main__":
    main()
