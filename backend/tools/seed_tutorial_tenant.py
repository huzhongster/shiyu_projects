"""教学租户一键重建（教程截图专用，**独立数据库** ``tutorial.db``）。

为什么不写进 ``dev.db``
-----------------------
``dev.db`` 是团队共用的演示库（租户 F001）。教程需要一套可以随时重放、
随时推倒重来的数据：每次截图前跑一遍本脚本即可回到同一个起点。
同时，``tools/seed_inv_demo.py`` / ``seed_purchase_demo.py`` /
``seed_sales_demo.py`` / ``seed_report_demo.py`` 这四个历史脚本把
``TENANT_ID`` / ``WH_RAW`` / ``UNIT_PIECE`` 之类的自增 id 写死成了 1/1/2…。
在**全新库**里 F002 恰好就是 1 号租户，仓库与单位也拿到低 id，
因此这四个脚本一行都不用改，F001 的数据也完全不受影响。

用法::

    python -m tools.seed_tutorial_tenant            # 重建（默认先删库重来）
    python -m tools.seed_tutorial_tenant --keep     # 保留现有数据，只补齐
    python -m tools.seed_tutorial_tenant --in-place # 不删库文件，库里删表重建（后端不停机）
    python -m tools.seed_tutorial_tenant --db /tmp/x.db --no-fields

约定
----
* 租户编码 ``F002`` / 名称「教学工厂」，管理员 ``admin / Admin@123``
* 演示单据编号统一带 ``DEMO-`` / ``SEED-INV`` 前缀，便于清理
* 脚本本身可反复执行，默认自清理
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = BACKEND_ROOT / "tutorial.db"

TENANT_CODE = "F002"
TENANT_NAME = "教学工厂"
TENANT_INDUSTRY = "金属加工"
ADMIN_ACCOUNT = "admin"
ADMIN_PASSWORD = "Admin@123"

#: 顺序有依赖：报工脚本会清理 ``DEMO-%`` 工单，必须放在最后执行。
DEMO_TOOLS: tuple[str, ...] = (
    "seed_inv_demo",
    "seed_purchase_demo",
    "seed_sales_demo",
    "seed_report_demo",
)

#: 教程第 20 章要展示的「已有自定义字段」，让读者先看到成品再自己加一个。
CUSTOM_FIELDS: tuple[dict, ...] = (
    {
        "entity": "work_order", "fieldKey": "customer_po", "label": "客户单号",
        "fieldType": "TEXT", "sortNo": 10,
    },
    {
        "entity": "work_order", "fieldKey": "coating", "label": "表面处理",
        "fieldType": "SELECT", "options": ["无", "镀锌", "喷塑", "阳极氧化"],
        "defaultValue": "无", "sortNo": 20,
    },
    {
        "entity": "customer", "fieldKey": "credit_level", "label": "信用等级",
        "fieldType": "SELECT", "options": ["A", "B", "C"], "defaultValue": "B",
        "sortNo": 10,
    },
)

#: 汇总时打印行数的表（表不存在就跳过）
SUMMARY_TABLES: tuple[tuple[str, str], ...] = (
    ("tenant", "租户"),
    ("sys_user", "用户"),
    ("employee", "员工"),
    ("product", "产品"),
    ("work_order", "生产工单"),
    ("work_order_task", "工序任务"),
    ("work_report", "报工记录"),
    ("stock_order", "库存单据"),
    ("purchase_order", "采购订单"),
    ("sales_order", "销售订单"),
    ("custom_field", "自定义字段"),
)


def db_url(db_path: Path) -> str:
    return f"sqlite+aiosqlite:///{db_path}"


def _env(db_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["APP_DATABASE_URL"] = db_url(db_path)
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def run_step(args: list[str], db_path: Path, *, label: str) -> None:
    print(f"[tutorial] {label} …", flush=True)
    proc = subprocess.run(  # noqa: S603 - 固定命令，参数由本脚本拼装
        [sys.executable, *args],
        cwd=str(BACKEND_ROOT),
        env=_env(db_path),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"[tutorial] 失败：{label}（退出码 {proc.returncode}）")
    for line in (proc.stdout or "").splitlines():
        if line.strip():
            print(f"    {line}", flush=True)


def remove_db(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()
            print(f"[tutorial] 已删除 {candidate.name}", flush=True)


def seed_custom_fields() -> None:
    """补齐自定义字段定义（走服务层，保证与界面新增完全一致）。"""
    # 必须在 import app.* 之前设置，settings 在模块导入时读取一次。
    from app.core.context import RequestContext, reset_ctx, set_ctx
    from app.infra.db import dispose_engine, session_scope
    from app.services.config_service import ConfigService

    async def _main() -> None:
        token = set_ctx(RequestContext(tenant_id=1, user_id=1, is_admin=True, device="CLI"))
        try:
            async with session_scope() as session:
                svc = ConfigService(session)
                for payload in CUSTOM_FIELDS:
                    try:
                        row = await svc.create_custom_field(dict(payload))
                    except Exception as exc:  # 已存在就跳过，重跑不报错
                        print(f"    跳过 {payload['fieldKey']}：{exc}", flush=True)
                        continue
                    print(f"    自定义字段 {row.get('label')}（{row.get('fieldKey')}）",
                          flush=True)
                await session.commit()
        finally:
            await dispose_engine()
            reset_ctx(token)

    asyncio.run(_main())


def table_counts(db_path: Path) -> list[tuple[str, str, int]]:
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        names = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        result: list[tuple[str, str, int]] = []
        for table, label in SUMMARY_TABLES:
            if table not in names:
                continue
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            result.append((table, label, int(count)))
        return result
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.seed_tutorial_tenant",
        description="重建教程专用数据库 tutorial.db（租户 F002 教学工厂）",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help=f"数据库路径，默认 {DEFAULT_DB.name}")
    parser.add_argument("--keep", action="store_true", help="不删库，只在现有数据上补齐")
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="不删库文件，改为在库里删表重建（后端 8031 不用停，截图流水线 --reseed 用这个）",
    )
    parser.add_argument("--no-fields", action="store_true", help="跳过自定义字段预置")
    parser.add_argument("--no-demo", action="store_true", help="只建基础主数据，不灌业务演示数据")
    args = parser.parse_args(argv)

    db_path = Path(args.db).expanduser().resolve()
    # 子进程靠环境变量定位数据库，父进程里的懒加载 import 也读同一份配置。
    os.environ["APP_DATABASE_URL"] = db_url(db_path)

    print(f"[tutorial] 目标数据库：{db_path}", flush=True)
    if not args.keep and not args.in_place:
        remove_db(db_path)

    if args.in_place:
        # 删库文件会让运行中的后端继续写已 unlink 的 inode（数据凭空消失），
        # 所以改成 DROP TABLE → CREATE TABLE，后端连接无感。
        run_step(
            ["-m", "app.cli", "reset", "--yes", "--tenant-code", TENANT_CODE,
             "--tenant-name", TENANT_NAME],
            db_path,
            label=f"删表重建（{TENANT_CODE} {TENANT_NAME}）",
        )
    else:
        run_step(["-m", "app.cli", "init-db"], db_path, label="建表（128 张）")
        run_step(
            ["-m", "app.cli", "seed", "--demo", "--tenant-code", TENANT_CODE,
             "--tenant-name", TENANT_NAME],
            db_path,
            label=f"基础主数据（{TENANT_CODE} {TENANT_NAME}）",
        )

    if not args.no_demo:
        for tool in DEMO_TOOLS:
            run_step(["-m", f"tools.{tool}"], db_path, label=f"业务演示数据 {tool}")

    if not args.no_fields:
        print("[tutorial] 预置自定义字段 …", flush=True)
        seed_custom_fields()

    print("\n[tutorial] 行数汇总", flush=True)
    for _table, label, count in table_counts(db_path):
        print(f"    {label:<10}{count:>6}", flush=True)

    print(
        f"\n[tutorial] 就绪。登录：租户 {TENANT_CODE} / 账号 {ADMIN_ACCOUNT} / 密码 {ADMIN_PASSWORD}",
        flush=True,
    )
    print(f"[tutorial] 启动后端：APP_DATABASE_URL={db_url(db_path)} "
          "python -m uvicorn app.main:app --host 0.0.0.0 --port 8031", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
