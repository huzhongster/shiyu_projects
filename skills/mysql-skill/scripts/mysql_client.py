#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 通用客户端与连接工具。

所有脚本共享此模块以获取已配置好的 pymysql 连接。
优先从环境变量读取配置，未设置时回退到默认值；同时尝试复用项目已有的
core.config_manager（保持配置单一数据源）。

环境变量：
    PLC_DB_HOST      — 数据库主机 (默认 127.0.0.1)
    PLC_DB_PORT      — 数据库端口 (默认 3306)
    PLC_DB_USER      — 数据库用户 (默认 root)
    PLC_DB_PASSWORD  — 数据库密码 (默认 123456)
    PLC_DB_NAME      — 默认数据库名 (默认 testdb)

用法：
    python mysql_client.py    # 验证连接并打印配置
"""

import os
import sys

try:
    import pymysql
except ImportError:
    sys.stderr.write(
        "缺少依赖 pymysql，请先安装：pip install pymysql\n"
    )
    raise


# ---------------------------------------------------------------------------
# 配置：优先环境变量，回退到默认值
# ---------------------------------------------------------------------------
MYSQL_HOST = os.getenv("PLC_DB_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("PLC_DB_PORT", "3306"))
MYSQL_USER = os.getenv("PLC_DB_USER", "root")
MYSQL_PASSWORD = os.getenv("PLC_DB_PASSWORD", "123456")
MYSQL_DB = os.getenv("PLC_DB_NAME", "testdb")
MYSQL_CHARSET = "utf8mb4"
MYSQL_CONNECT_TIMEOUT = int(os.getenv("PLC_DB_CONNECT_TIMEOUT", "10"))
MYSQL_READ_TIMEOUT = int(os.getenv("PLC_DB_READ_TIMEOUT", "30"))


def _get_connection_via_config_manager():
    """尝试通过项目 core.config_manager 获取连接（保持配置单一数据源）。

    返回 (conn, cfg_dict) 或 (None, None)。
    """
    try:
        # 将项目根目录加入 sys.path（scripts/ -> mysql-skill/ -> skills/ -> deepagent_plc/）
        _skill_dir = os.path.dirname(os.path.abspath(__file__))
        _project_root = os.path.dirname(os.path.dirname(os.path.dirname(_skill_dir)))
        if _project_root not in sys.path:
            sys.path.insert(0, _project_root)

        from core.config_manager import get_connection, get_db_config  # type: ignore

        config = get_db_config()
        conn = get_connection()
        return conn, {
            "host": config.host,
            "port": config.port,
            "user": config.user,
            "database": config.database,
        }
    except Exception:
        return None, None


def get_connection(autocommit: bool = True):
    """创建并返回一个 pymysql 连接。

    优先通过 core.config_manager 获取，失败则用环境变量/默认值直连。
    调用方负责关闭连接。

    Args:
        autocommit: 是否开启自动提交（默认 True，避免忘记 commit 导致锁表）。

    Returns:
        pymysql.Connection 实例。
    """
    conn, _ = _get_connection_via_config_manager()
    if conn is not None:
        conn.autocommit(autocommit)
        return conn

    # Fallback: 用本模块的环境变量/默认值直连
    conn = pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DB,
        charset=MYSQL_CHARSET,
        connect_timeout=MYSQL_CONNECT_TIMEOUT,
        read_timeout=MYSQL_READ_TIMEOUT,
    )
    conn.autocommit(autocommit)
    return conn


def get_config_info() -> dict:
    """获取当前生效的配置信息（隐藏密码）。"""
    _, cfg = _get_connection_via_config_manager()
    if cfg is not None:
        host = cfg["host"]
        port = str(cfg["port"])
        user = cfg["user"]
        database = cfg["database"]
    else:
        host = MYSQL_HOST
        port = str(MYSQL_PORT)
        user = MYSQL_USER
        database = MYSQL_DB
    return {"host": host, "port": port, "user": user, "database": database}


def print_config() -> None:
    """打印当前生效的连接配置（隐藏密码）。"""
    info = get_config_info()
    print(f"Host    : {info['host']}")
    print(f"Port    : {info['port']}")
    print(f"User    : {info['user']}")
    print(f"Database: {info['database']}")
    print(f"Password: ***")


if __name__ == "__main__":
    print_config()
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            ver = cur.fetchone()[0]
        conn.close()
        print(f"✅ 连接成功 | MySQL version: {ver}")
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 连接失败: {exc}")
        sys.exit(1)
