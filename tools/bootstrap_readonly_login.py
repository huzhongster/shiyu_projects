# -*- coding: utf-8 -*-
"""在本机 SQL Server 容器里建出与生产同名的只读登录（``read_user``）。

## 为什么需要这个工具

SQL Server 的**登录是建在实例上的，不是启动参数**。生产库给的是
``read_user`` / 某口令（见 ``config/db_config.json``），但本地镜像里只有
安装时的 ``sa`` 和历史遗留的 ``mes_ro``。想「按生产配置连本机」，只能在现有
实例里建一个同名同口令的登录 —— 换镜像、换 ``MSSQL_*`` 环境变量都没用。

## 三条硬约束

1. **绝不重建容器**：``mssql-linux`` 里是 140 万行业务数据，重建等于重灌。
2. **口令不落命令行**：``read_user`` 的口令从 ``config/db_config.json`` 读，
   ``sa`` 的口令只用容器内已有的 ``$MSSQL_SA_PASSWORD``；脚本走 stdin，
   两条口令都不会出现在 ``ps``、日志或临时文件里。
3. **幂等**：登录 / 用户已存在就只对齐口令与权限，重复执行无副作用。

## 权限设计

与 ``db_schema/sql/10_create_readonly_login.sql`` 完全一致：``db_datareader``
+ 显式 ``DENY`` 写与 DDL。**不要**再 DENY ``CONTROL`` / ``TAKE OWNERSHIP`` ——
``CONTROL`` 是库级总权限，一旦 DENY 会连带否决 ``CONNECT``，表现为
「能连 master，一连业务库就 18456」，看起来像数据库没启动。

## 用法

::

    python -m tools.bootstrap_readonly_login --check     # 只打印将执行的动作
    python -m tools.bootstrap_readonly_login             # 建登录并自检
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

__all__ = ["CONTAINER", "build_script", "apply_login", "verify_login"]

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "db_config.json"
CONTAINER = "mssql-linux"

#: 只允许操作这个库，防止把脚本指到 master / 生产实例上。
ALLOWED_DATABASES = frozenset({"HSMES_FengMei_SH_MP"})

#: sqlcmd 的绝对路径（镜像里只有 18，没有不带版本号的那份）。
SQLCMD = "/opt/mssql-tools18/bin/sqlcmd"

#: 只读账号被拒的权限，与 10_create_readonly_login.sql 对齐。
DENIED_PERMISSIONS = ("INSERT", "UPDATE", "DELETE", "ALTER", "EXECUTE")
DENIED_DDL = ("CREATE TABLE", "CREATE VIEW", "CREATE PROCEDURE", "CREATE FUNCTION")


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """读 ``config/db_config.json``；缺口令时直接失败（不猜、不回退）。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"配置文件不存在：{path}")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"配置文件不是合法 JSON：{path}：{exc}")
    user = str(raw.get("user") or "").strip()
    password = str(raw.get("password") or "").strip()
    database = str(raw.get("database") or "").strip()
    if not user or not password:
        raise SystemExit(f"{path} 缺少 user / password，无法建登录")
    if database not in ALLOWED_DATABASES:
        raise SystemExit(f"拒绝操作数据库 {database!r}；只允许 {sorted(ALLOWED_DATABASES)}")
    return raw


def _literal(text: str) -> str:
    """T-SQL 字符串字面量（单引号翻倍）。"""
    return "N'" + str(text).replace("'", "''") + "'"


def _ident(text: str) -> str:
    """T-SQL 标识符（方括号），并挡住会破坏括号的字符。"""
    if "]" in text or "\x00" in text:
        raise SystemExit(f"标识符含非法字符：{text!r}")
    return "[" + text + "]"


def build_script(user: str, password: str, database: str) -> str:
    """生成幂等的「建登录 + 建用户 + 授只读 + 拒写」脚本。"""
    login = _ident(user)
    pwd = _literal(password)
    db = _ident(database)
    denied = ", ".join(DENIED_PERMISSIONS)
    denied_ddl = ", ".join(DENIED_DDL)
    return f"""SET NOCOUNT ON;

IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = {_literal(user)})
    CREATE LOGIN {login} WITH PASSWORD = {pwd},
        CHECK_POLICY = OFF, CHECK_EXPIRATION = OFF, DEFAULT_DATABASE = {db};
ELSE
    ALTER LOGIN {login} WITH PASSWORD = {pwd},
        CHECK_POLICY = OFF, CHECK_EXPIRATION = OFF;
GO

USE {db};
GO

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = {_literal(user)})
    CREATE USER {login} FOR LOGIN {login};
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.database_role_members rm
    JOIN sys.database_principals r ON r.principal_id = rm.role_principal_id
    JOIN sys.database_principals m ON m.principal_id = rm.member_principal_id
    WHERE r.name = N'db_datareader' AND m.name = {_literal(user)})
    ALTER ROLE [db_datareader] ADD MEMBER {login};
GO

-- DENY 可以重复执行，是幂等的；只拒具体权限，绝不 DENY CONTROL（见模块头）。
DENY {denied} TO {login};
GO
DENY {denied_ddl} TO {login};
GO

SELECT [step] = N'created',
       [login] = name,
       [db] = {_literal(database)},
       [is_disabled] = is_disabled
FROM sys.server_principals WHERE name = {_literal(user)};
GO
"""


def _sqlcmd(container: str, script: str) -> subprocess.CompletedProcess[str]:
    """把脚本经 stdin 送进容器内的 sqlcmd 执行（口令不进 argv）。"""
    command = [
        "docker", "exec", "-i", container, "sh", "-lc",
        'if [ -z "$MSSQL_SA_PASSWORD" ]; then echo MISSING_SA_PASSWORD >&2; exit 2; fi; '
        'export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"; '
        f"exec {SQLCMD} -S localhost -U sa -C -b -r1",
    ]
    return subprocess.run(command, input=script, capture_output=True, text=True, check=False)


def apply_login(container: str, user: str, password: str, database: str) -> str:
    """执行建登录脚本，返回 sqlcmd 的 stdout。失败抛 ``SystemExit``。"""
    result = _sqlcmd(container, build_script(user, password, database))
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise SystemExit(f"建登录失败（exit {result.returncode}）：{detail}")
    return result.stdout.strip()


def verify_login(server: str, port: int, user: str, password: str, database: str) -> dict[str, Any]:
    """用新账号真连一次，返回登录名 / 库名 / 权限 / 行数 —— 不含口令。"""
    try:
        import pymssql  # type: ignore
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise SystemExit("缺少 pymssql，无法自检（pip install -r requirements.txt）") from exc

    conn = pymssql.connect(
        server=server, port=str(port), user=user, password=password,
        database=database, timeout=30, login_timeout=15, charset="UTF-8",
        appname="bootstrap-readonly-login",
    )
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT SUSER_SNAME(), DB_NAME(), USER_NAME()")
        login_name, db_name, user_name = cursor.fetchone()
        cursor.execute(
            "SELECT "
            "HAS_PERMS_BY_NAME(DB_NAME() + N'.dbo.Pack_BatteryScrew', 'OBJECT', 'SELECT'), "
            "HAS_PERMS_BY_NAME(DB_NAME() + N'.dbo.Pack_BatteryScrew', 'OBJECT', 'INSERT'), "
            "HAS_PERMS_BY_NAME(DB_NAME() + N'.dbo.Pack_BatteryScrew', 'OBJECT', 'UPDATE'), "
            "HAS_PERMS_BY_NAME(DB_NAME() + N'.dbo.Pack_BatteryScrew', 'OBJECT', 'DELETE')"
        )
        can_select, can_insert, can_update, can_delete = cursor.fetchone()
        cursor.execute(
            "SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped = 0"
        )
        table_count = int(cursor.fetchone()[0])
        return {
            "login": str(login_name),
            "database": str(db_name),
            "user": str(user_name),
            "can_select": int(can_select or 0),
            "can_insert": int(can_insert or 0),
            "can_update": int(can_update or 0),
            "can_delete": int(can_delete or 0),
            "tables": table_count,
        }
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--container", default=CONTAINER)
    parser.add_argument("--check", action="store_true", help="只打印将执行的动作，不连库、不建登录")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    user = str(cfg["user"]).strip()
    password = str(cfg["password"]).strip()
    database = str(cfg["database"]).strip()
    server = str(cfg.get("server") or "127.0.0.1")
    port = int(cfg.get("port") or 1433)

    print(f"[config] {args.config}")
    print(f"[config] user={user} database={database} target={server}:{port}")
    if args.check:
        print("[check] 将执行下面的脚本（口令已隐去）：")
        print(build_script(user, "<hidden>", database))
        return 0

    print(f"[sql] 在容器 {args.container} 上执行建登录脚本 …")
    apply_login(args.container, user, password, database)
    print("[sql] done")

    info = verify_login(server, port, user, password, database)
    print(f"[verify] 登录={info['login']} 用户={info['user']} 库={info['database']} 表数={info['tables']}")
    print(
        "[verify] 权限 SELECT={can_select} INSERT={can_insert} "
        "UPDATE={can_update} DELETE={can_delete}".format(**info)
    )
    problems: list[str] = []
    if info["login"].lower() != user.lower():
        problems.append(f"登录名不是 {user}（实际 {info['login']}）")
    if not info["can_select"]:
        problems.append("没有 SELECT 权限")
    if any(info[key] for key in ("can_insert", "can_update", "can_delete")):
        problems.append("写权限没有被拒绝，只读不成立")
    if problems:
        print("[verify] FAIL：" + "；".join(problems))
        return 1
    print("[verify] PASS：只读登录可用")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
