# -*- coding: utf-8 -*-
"""元技能公共内核：**只读**取数 / 落 CSV / 字段元信息（纯标准库 + 可选驱动）。

## 为什么会有这个模块（对 ``skillkit`` 旧约定的显式例外）

``skillkit.py`` 的文档写死了「本机没有 pymssql/pyodbc，脚本绝不在运行时连库」。
那条约定是为了让 26 个业务技能在任何机器上都能跑。但「元技能」的职责就是
**取数 → 落 CSV → 按字段元信息生成分析代码**，不连库就没法完成。

因此本模块是**受控例外**，并且必须同时满足三条：

1. 统一入口：所有连库都走这里，元技能不各自 import 驱动；
2. 缺驱动 / 缺口令 / 连不上 → ``degraded()`` 输出可直接执行的 SQL 并**仍 exit 0**
   （「工具问题」不是「数据问题」，不能因为环境挂了就下一个数据结论）；
3. 全程只读：单条 ``SELECT``/``WITH``，``autocommit=False`` 且必然 ``rollback()``。

## 与 ``subagents/core/sql_guard.py`` 的关系

守卫规则与 CSV 规范（UTF-8 BOM、``tmp/`` 白名单、20000 行上限）以 ``sql_guard``
为准，这里做了一份**独立实现**，因为它不能被 ``skills/`` 反向依赖（技能脚本要能
在只装了标准库的机器上 import 本模块）。两边一致性由
``tests/test_meta_skills.py`` 的对照用例保证。

## 公共 API

配置 / 环境
    ``file_config()`` ``db_config()`` ``has_db()`` ``drivers()`` ``reason_unavailable()``

守卫
    ``guard(sql) -> GuardResult`` ``strip_comments_and_literals(sql)``

字典（字段元信息）
    ``known_tables()`` ``table_info(t)`` ``columns(t)`` ``column_names(t)``
    ``column_meta(t, c)`` ``enum_map(t, c)`` ``is_log_table(t)`` ``build_select(...)``

取数
    ``query(sql, max_rows, cap) -> QueryResult`` ``sample(t, n)`` ``probe()``

落盘
    ``new_export_dir(tag)`` ``exports_root()`` ``write_csv(...)`` ``read_meta(...)``

展示 / 降级
    ``markdown(rows, header)`` ``degraded(sql, reason)`` ``sql_fence(sql)``
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

_SHARED_DIR = Path(__file__).resolve().parent
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

PROJECT_ROOT = _SHARED_DIR.parent.parent
SKILLS_DIR = _SHARED_DIR.parent

#: 导出的 CSV 统一写到这里（``core/paths.py::DOWNLOAD_ROOTS`` 已包含 ``data/``）。
EXPORT_ROOT = PROJECT_ROOT / "data" / "exports"

#: 只读系统元数据视图，允许出现在 FROM/JOIN 里（与 sql_guard 保持一致）。
SYSTEM_VIEWS = {
    "columns", "types", "tables", "schemas", "indexes", "objects",
    "dm_db_partition_stats", "dm_db_index_physical_stats",
    "sql_modules", "sql_expression_dependencies", "sql_dependencies",
    "all_objects", "all_columns",
}

#: 禁止出现的写/管理关键字（与 sql_guard.FORBIDDEN 一致）。
FORBIDDEN = {
    "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "EXEC", "EXECUTE", "GRANT", "REVOKE", "DENY", "BACKUP",
    "RESTORE", "DBCC", "SHUTDOWN", "USE", "KILL", "WAITFOR", "BULK",
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "WRITETEXT", "UPDATETEXT",
    # SELECT ... INTO 会创建新表，是只读守卫必须拦住的写路径。
    "INTO",
}

#: 日志类表没有 ``IsDeleted`` 列，禁止硬加软删过滤。
_LOG_PREFIXES = ("LOG_", "mes_upload_log", "Module_Mes")

MAX_ROWS_DEFAULT = 200
MAX_ROWS_CAP = 20000


# ------------------------------------------------------------------ 配置

#: 连接配置文件。优先级：内置默认 ← 本文件 ← ``MES_DB_*`` 环境变量。
_CONFIG_FILE = PROJECT_ROOT / "config" / "db_config.json"
#: 按 mtime 缓存，改完立即生效（不重启进程）；键名对齐 ``core/config_manager``。
_CONFIG_CACHE: dict[str, Any] = {"mtime": -1.0, "data": {}}

#: 数据库环境标记位（local / production / …）。与 ``core.config_manager`` 同一套规则，
#: 但这里必须独立实现：技能脚本要能在只装标准库的机器上 import 本模块。
DEFAULT_PROFILE = "local"
PROFILE_ALIASES = {"prod": "production", "prd": "production", "product": "production"}


def _read_config_file() -> dict[str, Any]:
    """读 ``config/db_config.json``，滤掉 ``_`` 开头的注释键（不做 profile 合并）。"""
    try:
        raw = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items() if not str(key).startswith("_")}


def _apply_profile(data: dict[str, Any]) -> dict[str, Any]:
    """把 ``profiles[profile]`` 合并进 ``data``，并补上 ``profile`` / ``profile_source`` / ``profile_known``。

    生效标记位：``MES_DB_PROFILE`` > 文件里的 ``profile`` 字段 > ``DEFAULT_PROFILE``。
    未命中标记时**不改动**顶层字段（回退），只把 ``profile_known`` 置 False ——
    旧版没有 ``profiles`` 块的配置文件因此仍能工作。
    """
    merged = dict(data)
    env = (os.getenv("MES_DB_PROFILE") or "").strip().lower()
    if env:
        profile, source = env, "env"
    else:
        from_file = str(merged.get("profile") or "").strip().lower()
        profile, source = (from_file, "config") if from_file else (DEFAULT_PROFILE, "default")
    profile = PROFILE_ALIASES.get(profile, profile)

    profiles = merged.get("profiles")
    block = None
    if isinstance(profiles, dict):
        candidate = profiles.get(profile)
        if isinstance(candidate, dict):
            block = {key: value for key, value in candidate.items() if not str(key).startswith("_")}
    known = block is not None
    if block:
        for key, value in block.items():
            # 空串等价于「没写」，与 db_config() 里 text() 的口径一致。
            if isinstance(value, str) and not value.strip():
                continue
            merged[key] = value
    merged["profile"] = profile
    merged["profile_source"] = source
    merged["profile_known"] = known
    return merged


def file_config() -> dict[str, Any]:
    """读 ``config/db_config.json`` 并按标记位合并 ``profiles[profile]``。

    为什么必须有这一层：本模块早期只认环境变量，于是 ``config/db_config.json``
    改了对取数**毫无影响** —— 配置文件只是摆设，却让人以为配置已生效。现在三层
    优先级固定为「内置默认 < 配置文件 < 环境变量」，与 ``core/config_manager`` 一致。

    profile 合并在**缓存之外**做：文件按 mtime 缓存，但 ``MES_DB_PROFILE`` 每次
    调用都重新读，这样同一进程里换个标记就能切换目标（测试与运维都依赖这点）。
    """
    try:
        mtime = _CONFIG_FILE.stat().st_mtime
    except OSError:
        return _apply_profile({})
    if mtime != _CONFIG_CACHE["mtime"]:
        _CONFIG_CACHE.update(mtime=mtime, data=_read_config_file())
    return _apply_profile(dict(_CONFIG_CACHE["data"]))


def _read_password_file(cfg: dict[str, Any] | None = None) -> str:
    """从口令文件读（``MES_DB_PASSWORD_FILE`` > 配置里的 ``password_file`` > 约定的两个位置）。

    ``.secrets/db_password`` 是新名字，``.secrets/mes_ro_password`` 是历史遗留的
    兜底，两条都试，避免老部署在升级后突然「没有口令」。
    """
    candidates: list[str] = []
    env_file = os.getenv("MES_DB_PASSWORD_FILE")
    if env_file:
        candidates.append(env_file)
    if cfg and cfg.get("password_file"):
        candidates.append(str(PROJECT_ROOT / str(cfg["password_file"])))
    candidates.append(str(PROJECT_ROOT / ".secrets" / "db_password"))
    candidates.append(str(PROJECT_ROOT / ".secrets" / "mes_ro_password"))
    for candidate in candidates:
        try:
            text = Path(candidate).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return ""


def _read_password(cfg: dict[str, Any] | None = None) -> str:
    """口令解析顺序：环境变量 → 配置文件里的 ``password`` → 口令文件。

    配置文件必须排在口令文件**之前**：账号和口令要成对出现。若 inline 口令输给
    留下的 ``.secrets/mes_ro_password``（里面是另一个账号的口令），就会变成
    「用户名 ``read_user`` + ``mes_ro`` 的口令」，登录失败还极难看出来。
    """
    env = os.getenv("MES_DB_PASSWORD")
    if env and env.strip():
        return env.strip()
    inline = str((cfg or {}).get("password") or "").strip()
    if inline:
        return inline
    return _read_password_file(cfg)


def db_config() -> dict[str, Any]:
    """合并三层配置：内置默认 ← ``config/db_config.json`` ← ``MES_DB_*`` 环境变量。"""
    file_cfg = file_config()

    def text(env: str, *keys: str, default: str) -> str:
        value = os.getenv(env)
        if value and value.strip():
            return value.strip()
        for key in keys:
            raw = file_cfg.get(key)
            if raw is not None and str(raw).strip():
                return str(raw).strip()
        return default

    def number(env: str, *keys: str, default: int) -> int:
        raw = text(env, *keys, default=str(default))
        try:
            return int(raw)
        except (TypeError, ValueError):
            return default

    return {
        "server": text("MES_DB_SERVER", "server", default="127.0.0.1"),
        "port": number("MES_DB_PORT", "port", default=1433),
        "user": text("MES_DB_USER", "user", default="read_user"),
        "database": text("MES_DB_NAME", "database", default="HSMES_FengMei_SH_MP"),
        "schema": text("MES_DB_SCHEMA", "schema", default="dbo"),
        "connection": text("MES_DB_CONNECTION", "connection", default=""),
        "timeout": number("MES_SQL_TIMEOUT", "timeout_s", "timeout", default=30),
        "password": _read_password(file_cfg),
        # 标记位信息（供 /health、日志与排障展示；不参与连接串拼装）
        "profile": str(file_cfg.get("profile") or DEFAULT_PROFILE),
        "profile_source": str(file_cfg.get("profile_source") or "default"),
        "profile_known": bool(file_cfg.get("profile_known", True)),
    }


def has_db() -> bool:
    cfg = db_config()
    return bool(cfg["password"]) or bool(cfg["connection"])


def drivers() -> list[str]:
    """返回当前解释器里可用的驱动名（按优先级）。"""
    found: list[str] = []
    for name in ("pymssql", "pyodbc"):
        try:
            __import__(name)
        except ImportError:
            continue
        found.append(name)
    return found


def reason_unavailable() -> str:
    """为什么现在连不上库（供 ``degraded()`` 用，绝不包含口令）。"""
    if not has_db():
        return "未配置数据库口令（config/db_config.json 的 password，或 MES_DB_PASSWORD）"
    if not drivers():
        return "缺少驱动：pyodbc/pymssql 均未安装（pip install -r requirements.txt）"
    return ""


# ------------------------------------------------------------------ 守卫

@dataclass
class GuardResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    statements: int = 0

    def message(self) -> str:
        lines = list(self.errors)
        return "SQL 被拒绝：" + ("；".join(lines) if lines else "（无详情）")


def strip_comments_and_literals(sql: str) -> str:
    """单次扫描剥离注释与字符串字面量，保留标识符（含 [] / ""）。

    不能先用正则删 ``--``：字符串里的 ``'--'`` 会被误删，后面的写语句反而被
    当成注释吞掉。状态机同时处理单引号转义、括号标识符和嵌套块注释。
    """
    text = str(sql or "")
    out: list[str] = []
    i = 0
    size = len(text)
    while i < size:
        char = text[i]
        if char == "'":
            out.append("''")
            i += 1
            while i < size:
                if text[i] == "'":
                    if i + 1 < size and text[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if char == "-" and i + 1 < size and text[i + 1] == "-":
            i += 2
            while i < size and text[i] not in "\r\n":
                i += 1
            out.append(" ")
            continue
        if char == "/" and i + 1 < size and text[i + 1] == "*":
            i += 2
            depth = 1
            while i < size and depth:
                if text[i] == "/" and i + 1 < size and text[i + 1] == "*":
                    depth += 1
                    i += 2
                    continue
                if text[i] == "*" and i + 1 < size and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                    continue
                i += 1
            out.append(" ")
            continue
        if char in ("[", '"'):
            close = "]" if char == "[" else '"'
            out.append(char)
            i += 1
            while i < size:
                out.append(text[i])
                if text[i] == close:
                    if i + 1 < size and text[i + 1] == close:
                        out.append(text[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _normalize_table_ref(raw: str) -> tuple[str, str]:
    parts = [part.strip().strip("[]") for part in raw.split(".")]
    if len(parts) >= 2:
        return parts[-1], parts[-2].lower()
    return parts[0], ""


def guard(sql: str) -> GuardResult:
    """只读守卫：单条 SELECT/WITH、禁写关键字、表名必须在字典里。"""
    errors: list[str] = []
    warnings: list[str] = []
    cleaned = strip_comments_and_literals(sql or "").strip()
    if not cleaned:
        return GuardResult(False, ["SQL 为空。"], [], 0)

    body = cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned
    if ";" in body:
        errors.append("检测到多条语句；只允许单条 SELECT/CTE。")

    head = body.lstrip("(").strip()
    if not re.match(r"^(SELECT|WITH)\b", head, re.I):
        errors.append("只允许 SELECT 或 WITH 查询，禁止修改数据或结构。")

    for token in sorted(FORBIDDEN):
        if re.search(rf"\b{re.escape(token)}\b", body, re.I):
            errors.append(f"禁止关键字：{token}")
    if re.search(r"\bxp_[A-Za-z0-9_]+", body, re.I):
        errors.append("禁止扩展存储过程 xp_*。")
    if re.search(r"\bsp_[A-Za-z0-9_]+", body, re.I):
        warnings.append("出现 sp_* 名称；确认只是业务字段而非存储过程。")

    ctes = set(re.findall(r"(?:WITH|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", body, re.I))
    known = known_tables()
    for raw_ref in re.findall(
        r"\b(?:FROM|JOIN)\s+((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}"
        r"\[?[A-Za-z_][A-Za-z0-9_]*\]?)",
        body,
        re.I,
    ):
        raw, schema = _normalize_table_ref(raw_ref)
        if raw in ctes:
            continue
        if schema in {"sys", "information_schema"} and raw.lower() in SYSTEM_VIEWS:
            continue
        if raw not in known:
            errors.append(f"未知表：{raw_ref}")

    # 逗号连接的第二张表也必须来自字典。
    table_ref = r"((?:\[?[A-Za-z_][A-Za-z0-9_]*\]?\.){0,2}\[?[A-Za-z_][A-Za-z0-9_]*\]?)"
    for left, right in re.findall(
        rf"\bFROM\s+{table_ref}\s*,\s*{table_ref}", body, re.I
    ):
        for raw_ref in (left, right):
            raw, schema = _normalize_table_ref(raw_ref)
            if raw in ctes:
                continue
            if schema in {"sys", "information_schema"} and raw.lower() in SYSTEM_VIEWS:
                continue
            if raw not in known:
                errors.append(f"未知表：{raw_ref}")

    flat = re.sub(r"\s+", " ", body).upper()
    if "SELECT *" in flat:
        warnings.append("SELECT * 会放大 I/O 与契约漂移风险，建议显式列名。")
    aggregated = bool(re.search(r"\b(COUNT|SUM|AVG|MIN|MAX|STDEV)\s*\(", flat)) or "GROUP BY" in flat
    if not aggregated and not re.search(r"\b(TOP\s+\d+|OFFSET\s+\d+\s+ROWS)\b", body, re.I):
        warnings.append("未看到 TOP/OFFSET；执行器仍会截断到 max_rows。")
    return GuardResult(not errors, errors, warnings, 1)


# ------------------------------------------------------------------ 字典

def _meslib():
    """延迟导入 meslib（与 skillkit.meslib 同一份字典）。"""
    from skillkit import meslib  # 循环导入安全：skillkit 不 import dbkit

    return meslib()


_KNOWN_CACHE: set[str] | None = None


def known_tables() -> set[str]:
    """字典里的全部短表名（去 ``dbo.``），供守卫做表名校验。"""
    global _KNOWN_CACHE
    if _KNOWN_CACHE is None:
        try:
            _KNOWN_CACHE = {_meslib().short(t["table"]) for t in _meslib().tables()}
        except Exception:  # 字典缺失时不能让守卫直接崩，退化为「不校验表名」
            _KNOWN_CACHE = set()
    return _KNOWN_CACHE


def table_info(table: str) -> dict:
    """取字典中的表定义；表不存在时抛 ``SystemExit``（由调用方转成 exit 2）。"""
    return _meslib().get(table)


def columns(table: str, with_audit: bool = True) -> list[dict]:
    return _meslib().cols(table, with_audit=with_audit)


def column_names(table: str, with_audit: bool = True) -> list[str]:
    return [c["name"] for c in columns(table, with_audit=with_audit)]


def is_log_table(table: str) -> bool:
    """日志表没有 ``IsDeleted`` 列，别硬加软删过滤。"""
    name = str(table).replace("dbo.", "")
    return any(name.startswith(prefix) for prefix in _LOG_PREFIXES)


def column_meta(table: str, name: str) -> dict:
    """取单列的字典元信息；不存在时返回空 dict。"""
    for col in columns(table):
        if str(col["name"]).lower() == str(name).lower():
            return col
    return {}


def enum_map(table: str, name: str) -> dict[str, str]:
    """从列注释解析枚举：``'1:入站 2:出站' -> {'1': '入站', '2': '出站'}``。"""
    col = column_meta(table, name)
    if not col:
        return {}
    try:
        return _meslib().col_semantics(col)
    except Exception:
        return {}


def numeric_columns(table: str) -> list[str]:
    """按字典类型挑出数值列（int/decimal/float/numeric 等）。"""
    out = []
    for col in columns(table, with_audit=False):
        sql_type = str(col.get("type") or "").lower()
        if sql_type in {"int", "bigint", "smallint", "tinyint", "bit"}:
            continue  # 整型多为状态码/ID，统计意义有限
        if any(k in sql_type for k in ("decimal", "numeric", "float", "real", "money")):
            out.append(col["name"])
    return out


def time_columns(table: str) -> list[str]:
    """按列名挑出时间列（``*Time`` / ``*Date`` / ``*At``）。"""
    out = []
    for col in columns(table, with_audit=False):
        name = str(col["name"])
        if re.search(r"(Time|Date|At)$", name) and not name.lower().endswith("status"):
            out.append(name)
    return out


def soft_delete_filter(table: str, alias: str = "") -> str:
    """业务表返回 ``[alias.]IsDeleted = 0``；日志表返回空串。"""
    if is_log_table(table):
        return ""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}IsDeleted = 0"


def build_select(
    table: str,
    columns_: Sequence[str] | None = None,
    where: str = "",
    order_by: str = "",
    top: int = 100,
    soft_delete: bool = True,
) -> str:
    """字典校验后拼一条可直接执行的只读 SELECT（列名错误直接 exit 2）。"""
    info = table_info(table)
    tname = _meslib().short(info["table"])
    available = column_names(tname)
    if columns_:
        selected = [c["name"] if isinstance(c, dict) else str(c) for c in columns_]
    else:
        selected = [c["name"] for c in columns(tname, with_audit=False)]
    unknown = [c for c in selected if c not in available]
    if unknown:
        raise SystemExit(
            f"错误：{tname} 没有列 {', '.join(unknown)}；" f"实际列：{', '.join(available[:20])}"
        )
    top = max(1, min(int(top), 5000))
    lines = ["SELECT TOP %d %s" % (top, ", ".join(f"[{c}]" for c in selected))]
    lines.append(f"FROM [{tname}]")
    conditions = []
    if soft_delete:
        clause = soft_delete_filter(tname)
        if clause:
            conditions.append(clause)
    if where:
        conditions.append(where.strip())
    if conditions:
        lines.append("WHERE " + " AND ".join(conditions))
    if order_by:
        lines.append(f"ORDER BY {order_by.strip()}")
    return "\n".join(lines) + ";"


# ------------------------------------------------------------------ 取数

@dataclass
class QueryResult:
    ok: bool
    headers: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False
    latency_ms: int = 0
    driver: str = ""
    message: str = ""
    sql: str = ""

    @property
    def n(self) -> int:
        return len(self.rows)

    def as_dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.headers, row)) for row in self.rows]


class DbNotAvailable(RuntimeError):
    """环境不可用（缺驱动 / 缺口令 / 连不上）。调用方应降级而不是 exit 1。"""


@contextmanager
def connect() -> Iterator[tuple[Any, str]]:
    """建立只读连接，必然 ``rollback()`` + ``close()``。"""
    reason = reason_unavailable()
    if reason:
        raise DbNotAvailable(reason)

    cfg = db_config()
    driver = ""
    conn = None

    if cfg["connection"]:
        try:
            import pyodbc  # type: ignore

            if pyodbc.drivers():
                conn = pyodbc.connect(cfg["connection"], timeout=cfg["timeout"])
                driver = "pyodbc"
        except Exception:  # 装不上/连不上就退回 pymssql
            conn = None

    if conn is None:
        try:
            import pymssql  # type: ignore
        except ImportError as exc:
            raise DbNotAvailable(
                "缺少驱动：pyodbc/pymssql 均未安装（pip install -r requirements.txt）"
            ) from exc
        try:
            conn = pymssql.connect(
                server=cfg["server"],
                port=str(cfg["port"]),
                user=cfg["user"],
                password=cfg["password"],
                database=cfg["database"],
                timeout=cfg["timeout"],
                login_timeout=min(15, cfg["timeout"]),
                charset="UTF-8",
                appname="mes-meta-skill-readonly",
            )
            driver = "pymssql"
        except Exception as exc:
            raise DbNotAvailable(f"数据库连接失败：{type(exc).__name__}: {exc}") from exc

    try:
        yield conn, driver
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def query(sql: str, max_rows: int = MAX_ROWS_DEFAULT, cap: int = MAX_ROWS_CAP) -> QueryResult:
    """执行单条只读查询。守卫不过 / 环境不可用时抛异常或返回 ``ok=False``。"""
    check = guard(sql)
    if not check.ok:
        return QueryResult(False, message=check.message(), sql=sql)

    limit = max(1, min(int(max_rows or MAX_ROWS_DEFAULT), cap))
    started = time.time()
    with connect() as (conn, driver):
        try:
            if driver == "pyodbc":
                conn.autocommit = False
            cursor = conn.cursor()
            if driver == "pyodbc":
                cursor.timeout = db_config()["timeout"]
            cursor.execute(sql)
            if cursor.description is None:
                return QueryResult(False, message="查询未返回结果集。", sql=sql)
            headers = [d[0] for d in cursor.description]
            rows = cursor.fetchmany(limit + 1)
            truncated = len(rows) > limit
            rows = [tuple(r) for r in rows[:limit]]
            return QueryResult(
                True,
                headers=[str(h) for h in headers],
                rows=rows,
                truncated=truncated,
                latency_ms=int((time.time() - started) * 1000),
                driver=driver,
                sql=sql,
            )
        except Exception as exc:
            return QueryResult(
                False, message=f"数据库执行失败：{type(exc).__name__}: {exc}", sql=sql
            )


def sample(table: str, n: int = 20, columns_: Sequence[str] | None = None,
           order_by: str = "") -> QueryResult:
    sql = build_select(table, columns_, order_by=order_by, top=n)
    return query(sql, max_rows=n)


def probe() -> dict[str, Any]:
    """连通性探测：驱动 / 版本 / 目标库 / 延迟（结果里绝不含口令）。"""
    cfg = db_config()
    info: dict[str, Any] = {
        "server": cfg["server"],
        "port": cfg["port"],
        "user": cfg["user"],
        "database": cfg["database"],
        "drivers": drivers(),
        "has_password": bool(cfg["password"]),
        "connection_string": bool(cfg["connection"]),
    }
    reason = reason_unavailable()
    if reason:
        info.update(ok=False, reason=reason)
        return info
    started = time.time()
    try:
        result = query(
            "SELECT TOP 1 @@VERSION AS 版本, DB_NAME() AS 数据库, SUSER_SNAME() AS 登录",
            max_rows=1,
        )
    except DbNotAvailable as exc:
        info.update(ok=False, reason=str(exc))
        return info
    except Exception as exc:  # 兜底：探测永远返回结构化结果，不抛 Traceback
        info.update(ok=False, reason=f"{type(exc).__name__}: {exc}")
        return info
    info["latency_ms"] = int((time.time() - started) * 1000)
    info["ok"] = bool(result.ok)
    if result.ok and result.rows:
        row = result.rows[0]
        info["version"] = str(row[0]).splitlines()[0][:120] if row[0] else ""
        info["database_actual"] = row[1] if len(row) > 1 else ""
        info["login"] = row[2] if len(row) > 2 else ""
        info["driver"] = result.driver
    else:
        info["reason"] = result.message
    return info


# ------------------------------------------------------------------ 落盘

def exports_root() -> Path:
    return EXPORT_ROOT


def new_export_dir(tag: str = "") -> Path:
    """``data/exports/<YYYYmmdd-HHMMSS>[-tag]/``，自动建目录。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", tag or "").strip(".-")
    name = f"{stamp}-{safe}" if safe else stamp
    path = EXPORT_ROOT / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_name(name: str, default: str = "export") -> str:
    """把任意字符串清洗成安全的文件名（保留中文，且不残留 ``..``）。"""
    cleaned = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", name or "")
    cleaned = re.sub(r"\.{2,}", "-", cleaned)  # `a/../../b` → `a----b` 里的 `..` 也压掉
    return cleaned.strip(".-") or default


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: 公开别名：技能脚本校验文件完整性用（不要用下划线私有名）。
sha256_file = _sha256


def column_profile(headers: Sequence[str], rows: Sequence[Sequence[Any]],
                   meta: dict[str, dict] | None = None) -> list[dict[str, Any]]:
    """逐列画像：非空率 / distinct / 是否常量 / 数值范围。

    常量列与全空列是「数据源根本没采集」的强信号，必须显式标出来，
    不能让调用方把这些列当成真实的 0。
    """
    meta = meta or {}
    total = len(rows)
    out: list[dict[str, Any]] = []
    for index, name in enumerate(headers):
        values = [row[index] if index < len(row) else None for row in rows]
        non_null = [v for v in values if v is not None and str(v).strip() != ""]
        distinct = {str(v) for v in non_null}
        numbers: list[float] = []
        for value in non_null:
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                numbers.append(float(value))
                continue
            try:
                numbers.append(float(str(value).replace(",", "")))
            except (TypeError, ValueError):
                continue
        info: dict[str, Any] = {
            "column": str(name),
            "non_null": len(non_null),
            "null_ratio": round(1 - len(non_null) / total, 4) if total else 1.0,
            "distinct": len(distinct),
            "constant": bool(non_null) and len(distinct) == 1,
            "all_null": not non_null,
            "top_values": sorted(distinct)[:5],
        }
        if numbers:
            info.update(
                min=round(min(numbers), 6),
                max=round(max(numbers), 6),
                mean=round(sum(numbers) / len(numbers), 6),
            )
        if str(name) in meta:
            info["dict"] = meta[str(name)]
        out.append(info)
    return out


def write_csv(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    target: Path,
    *,
    sql: str = "",
    table: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """写 ``<target>.csv``（UTF-8 BOM）+ ``<target>.meta.json``，返回元信息。"""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    csv_path = target if target.suffix.lower() == ".csv" else target.with_suffix(".csv")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(headers))
        for row in rows:
            writer.writerow(["" if value is None else value for value in row])

    meta: dict[str, Any] = {
        "csv": str(csv_path),
        "rows": len(rows),
        "columns": [str(h) for h in headers],
        "bytes": csv_path.stat().st_size,
        "sha256": _sha256(csv_path),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sql": sql.strip(),
        "table": table,
    }
    if extra:
        meta.update(extra)
    meta_path = csv_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    meta["meta"] = str(meta_path)
    return meta


def read_meta(path: str | Path) -> dict[str, Any]:
    """读取伴随的 ``.meta.json``（给 ``csv-export verify`` 用）。"""
    target = Path(path)
    if target.suffix.lower() == ".csv":
        candidate = target.with_suffix(".meta.json")
    else:
        candidate = target
    try:
        return json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


# ------------------------------------------------------------------ 展示

def markdown(rows: Iterable[Any], header: Sequence[str] | None = None) -> str:
    """Markdown 表格（复用 meslib.md_table，保持全项目一致）。"""
    try:
        from skillkit import md as _md

        return _md(rows, header)
    except Exception:  # skillkit 不在路径上时的极简实现
        rows = [list(r) for r in rows]
        header = list(header or [])
        out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        for row in rows:
            out.append("| " + " | ".join(str(v).replace("|", "\\|") for v in row) + " |")
        return "\n".join(out)


def sql_fence(sql: str) -> str:
    return "```sql\n" + sql.strip() + "\n```"


def degraded(sql: str, reason: str = "", *, title: str = "数据库不可用") -> str:
    """环境不可用时的统一输出：说明 + 为什么 + 可直接执行的 SQL。

    调用方拿到这段文本后**仍然 exit 0** —— 环境问题是工具问题，不是数据结论。
    """
    why = reason or reason_unavailable() or "未知原因"
    lines = [
        f"## {title}（工具问题，不是数据问题）",
        "",
        f"- 原因：{why}",
        "- 处置：`pip install -r requirements.txt`，"
        "或确认 `curl '/health?deep=1'` 里 `db.probe.ok=true` 后重跑。",
        "- 注意：**在驱动/连接恢复前，不得据此下任何数据结论。**",
        "",
        "已通过只读校验、可直接执行的 SQL：",
        "",
        sql_fence(sql),
    ]
    return "\n".join(lines)


def suggest_next(*steps: str) -> str:
    """统一「下一步」清单，避免各技能自造措辞。"""
    if not steps:
        return ""
    return "\n".join(["", "## 下一步", ""] + [f"- {s}" for s in steps])
