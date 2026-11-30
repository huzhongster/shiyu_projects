# -*- coding: utf-8 -*-
"""运行配置。优先级：内置默认 ← ``config/db_config.json`` ← 环境变量。

连接数据库有两条路：ODBC（pyodbc + ODBC Driver 18）和 TDS（pymssql）。
本机常常只装了其中一个，所以这里既保留 ``MES_DB_CONNECTION`` 连接串，也把
各字段拆开暴露，执行器按可用驱动自行选择。

为什么这里也读配置文件：本模块过去只认环境变量，于是同一台机器上
``skills/_shared/dbkit.py`` 与 ``subagents`` 会连到**不同账号**，排查「有的页面
有数据、有的没有」时几乎不可能看出原因。现在两边共用同一套三层优先级。
"""
import json
import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = PACKAGE_ROOT.parent

# 唯一事实来源：由 HSMES_FengMei_SH_MP表结构信息.html 解析得到。
DICT_PATH = Path(os.getenv("FMGMES_DICT", PACKAGE_ROOT / "assets" / "data_dict.json"))

# 默认模型。可通过 MES_MODEL 切换，例如 deepseek:deepseek-chat。
MODEL = os.getenv("MES_MODEL", "openai:gpt-5.5")


#: 数据库环境标记位：``local`` / ``production``。与 ``core.config_manager`` 同一套规则：
#: 环境变量 ``MES_DB_PROFILE`` > 文件里的 ``profile`` 字段 > ``local``。
DEFAULT_PROFILE = "local"
PROFILE_ALIASES = {"prod": "production", "prd": "production", "product": "production"}


def _file_config() -> dict:
    """读 ``config/db_config.json``（以 ``_`` 开头的键是注释，不参与合并）。

    读完后立即按标记位把 ``profiles[profile]`` 合并进顶层字段，因此本模块后面
    那些 ``DB_SERVER`` / ``DB_PORT`` 常量拿到的是**当前环境**的值。
    """
    try:
        raw = json.loads((PROJECT_ROOT / "config" / "db_config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    data = {key: value for key, value in raw.items() if not str(key).startswith("_")}

    env = (os.getenv("MES_DB_PROFILE") or "").strip().lower()
    if env:
        profile, source = env, "env"
    else:
        from_file = str(data.get("profile") or "").strip().lower()
        profile, source = (from_file, "config") if from_file else (DEFAULT_PROFILE, "default")
    profile = PROFILE_ALIASES.get(profile, profile)

    profiles = data.get("profiles")
    block = None
    if isinstance(profiles, dict):
        candidate = profiles.get(profile)
        if isinstance(candidate, dict):
            block = {key: value for key, value in candidate.items() if not str(key).startswith("_")}
    if block:
        for key, value in block.items():
            if isinstance(value, str) and not value.strip():
                continue
            data[key] = value
    # 用 ``_`` 前缀挂内部字段，避免与真实配置同名、也不被下游当配置项读取。
    data["_profile"] = profile
    data["_profile_source"] = source
    data["_profile_known"] = block is not None
    return data


_FILE = _file_config()

#: 当前生效的数据库标记位（供 ``describe_db()`` 与启动日志展示）。
DB_PROFILE = str(_FILE.get("_profile") or DEFAULT_PROFILE)
DB_PROFILE_SOURCE = str(_FILE.get("_profile_source") or "default")
DB_PROFILE_KNOWN = bool(_FILE.get("_profile_known", True))


def _text(env: str, *keys: str, default: str) -> str:
    value = os.getenv(env)
    if value and value.strip():
        return value.strip()
    for key in keys:
        raw = _FILE.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return default


def _number(env: str, *keys: str, default: int) -> int:
    try:
        return int(_text(env, *keys, default=str(default)))
    except (TypeError, ValueError):
        return default


# SQL Server 连接串。建议在连接串中加 ApplicationIntent=ReadOnly。
DB_CONNECTION = _text("MES_DB_CONNECTION", "connection", default="")
DB_SCHEMA = _text("MES_DB_SCHEMA", "schema", default="dbo")
SQL_TIMEOUT_SECONDS = _number("MES_SQL_TIMEOUT", "timeout_s", "timeout", default=30)
MAX_ROWS = _number("MES_MAX_ROWS", "max_rows", default=200)

# --- 拆分式连接参数（pymssql / pyodbc 共用） -------------------------------
DB_SERVER = _text("MES_DB_SERVER", "server", default="127.0.0.1")
DB_PORT = _number("MES_DB_PORT", "port", default=1433)
DB_USER = _text("MES_DB_USER", "user", default="read_user")
DB_NAME = _text("MES_DB_NAME", "database", default="HSMES_FengMei_SH_MP")


def _read_password() -> str:
    """口令解析：环境变量 → 配置里的 ``password`` → 口令文件（账号口令必须成对）。"""
    env = os.getenv("MES_DB_PASSWORD")
    if env and env.strip():
        return env.strip()
    inline = str(_FILE.get("password") or "").strip()
    if inline:
        return inline
    candidates: list[Path] = []
    env_file = os.getenv("MES_DB_PASSWORD_FILE")
    if env_file:
        candidates.append(Path(env_file))
    if _FILE.get("password_file"):
        candidates.append(PROJECT_ROOT / str(_FILE["password_file"]))
    candidates.append(PROJECT_ROOT / ".secrets" / "db_password")
    candidates.append(PROJECT_ROOT / ".secrets" / "mes_ro_password")
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return ""


DB_PASSWORD = _read_password()


def has_db() -> bool:
    """是否能连库（有密码即视为已配置）。"""
    return bool(DB_PASSWORD) or bool(DB_CONNECTION)


def describe_db() -> dict:
    """安全的数据库配置摘要（永不返回口令/完整连接串）。"""
    return {
        "server": DB_SERVER,
        "port": DB_PORT,
        "database": DB_NAME,
        "user": DB_USER,
        "schema": DB_SCHEMA,
        "profile": DB_PROFILE,
        "profile_source": DB_PROFILE_SOURCE,
        "profile_known": DB_PROFILE_KNOWN,
        "has_password": bool(DB_PASSWORD),
        "has_connection_string": bool(DB_CONNECTION),
        "allow_sql": ALLOW_SQL_EXECUTION,
        "timeout_s": SQL_TIMEOUT_SECONDS,
        "max_rows": MAX_ROWS,
    }


# 是否允许执行 SQL。默认允许，但工具层只放行单条 SELECT。
ALLOW_SQL_EXECUTION = os.getenv("MES_ALLOW_SQL", "1").strip() not in {"0", "false", "False"}

# 业务时间字段候选。仍应先用逐表元数据确认，不能盲目套用。
TIME_COLUMN_CANDIDATES = (
    "CreateTime",
    "created_at",
    "InBoundTime",
    "OutBoundTime",
    "TestTime",
    "CollectTime",
    "EventTime",
    "PushTime",
    "FinishTime",
    "StartTime",
    "EndTime",
)
