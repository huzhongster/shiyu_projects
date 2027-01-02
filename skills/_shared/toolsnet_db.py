# -*- coding: utf-8 -*-
"""toolsnet_db —— ToolsNet（Atlas Copco 拧紧机）SQL Server **只读**访问层。

为什么单独一个通道
------------------
``core/db_driver.py`` 只支持 ``mysql``（pymysql）与 ``gaussdb``（psycopg2），
占位符是 ``%s``、方言枚举是 ``DIALECTS = ("mysql", "gaussdb")``。
ToolsNet 是第三方（Atlas Copco）的 SQL Server 库，占位符是 ``?``、
驱动是 pyodbc + ODBC Driver 18，和上面两个通道**没有任何可复用之处**。
硬塞进 ``db_driver`` 会让一个纯 MES/GaussDB 的抽象层长出一个第三分支，
所有 ``resolve_dialect()`` 调用点都要重新审一遍 —— 收益为负。

因此本模块是一条**完全独立**的窄通道：只管连、只管查、只读。

三条硬约束
----------
1. **永不写库。** :func:`_assert_readonly` 复用 ``jac_db`` 的同一套关键字守卫。
   ToolsNet 是拧紧机的**原始质量记录**（``ACDC.Result`` / ``ACDC.ResultTightening``），
   一条误写的 UPDATE 就能改掉整车扭矩追溯链。
2. **没有 ``LIMIT`` 语法。** T-SQL 用 ``TOP`` / ``OFFSET ... FETCH``，而
   ``TOP`` 与 ``OFFSET`` **不能共存**。所以 ``limit`` 参数一律用
   ``cursor.fetchmany()`` 在客户端截断 —— 不改写调用方的 SQL，
   也就不会出现「拼出来的 SQL 语法错」这类只有到生产才炸的问题。
3. **占位符是 ``?``（qmark）**，不是 ``%s``。参数必须走 qmark 绑定，
   否则日期字面量会以字符串拼接方式进入 SQL。

连接策略
--------
与 ``jac_db`` 不同，这里**复用连接**：拧紧质量分析一屏要打 3~5 个接口
（实时曲线 / 控制图 / 能力指数 / 明细表 / 统计判定），
每屏 5 次 TCP + TLS 握手 + 登录，实测比查询本身还慢。
复用粒度是线程级（``threading.local``）：FastAPI 的同步端点跑在线程池里，
跨线程共享 pyodbc 连接不是线程安全的。

连接空闲 ``_IDLE_TTL`` 秒后主动关闭；每次取用前用 ``SELECT 1`` 探活，
探活失败就丢弃重连（SQL Server 侧 ``connection timeout`` 默认 30s 很容易踩到）。
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Sequence

try:  # 包内相对导入 / 技能脚本平铺导入
    from . import jac_datasource
    from .jac_db import READONLY_KEYWORDS, _preview
    from .jac_db import _assert_readonly as _assert_readonly_base
except ImportError:  # pragma: no cover - 取决于导入方式
    import jac_datasource  # type: ignore[no-redef]
    from jac_db import READONLY_KEYWORDS, _preview  # type: ignore[no-redef]
    from jac_db import _assert_readonly as _assert_readonly_base  # type: ignore[no-redef]

__all__ = [
    "SECTION",
    "DEFAULT_LIMIT",
    "ToolsNetError",
    "ToolsNetUnavailable",
    "available",
    "config",
    "connect",
    "close",
    "close_all",
    "query",
    "query_one",
    "scalar",
    "columns_of",
    "table_exists",
    "list_tables",
    "READONLY_KEYWORDS",
]

#: ``config/db_config.json`` 里的段落名（与 ``jac_datasource.SECTIONS`` 一致）
SECTION = "toolsnet"

#: 单次查询的默认行数上限（客户端截断，见模块 docstring「三条硬约束」第 2 条）
DEFAULT_LIMIT = 500

#: 连接空闲多久后主动关闭（秒）。拧紧分析是"看一屏、想一会儿"的节奏，
#: 30s 足够覆盖同一屏的连续请求，又不至于把空闲连接攥到 SQL Server 侧超时。
_IDLE_TTL = 30.0

logger = logging.getLogger("jac_s800.skills.toolsnet")


# ============================================================
# 异常
# ============================================================
class ToolsNetError(RuntimeError):
    """ToolsNet 通道的通用错误（查询失败 / 配置不可用）。"""


class ToolsNetUnavailable(ToolsNetError):
    """通道不可用：缺 pyodbc、缺 ODBC 驱动、连不上、或配置为空。

    路由层必须把本异常映射成 ``store_unavailable``（503 / 50301），
    **不能**让它变成 500 —— 「拧紧库没连上」是运维事实，不是代码 BUG，
    前端要据此显示"数据源未接入"而不是"系统错误"。
    """


# ============================================================
# 配置
# ============================================================
#: ODBC 连接串模板（与 ``tools/mssql_seed.py::_CONN_STR`` 同源）。
#: ``TrustServerCertificate=yes`` + ``Encrypt=no`` 是内网自签证书环境下的必需项；
#: 生产若启用强制加密，把 ``JAC_TOOLSNET_ENCRYPT=yes`` 即可，不必改代码。
_CONN_STR = (
    "DRIVER={{{driver}}};"
    "SERVER={server};"
    "DATABASE={database};"
    "UID={user};PWD={password};"
    "Encrypt={encrypt};TrustServerCertificate=yes;"
    "MARS_Connection=yes;"
    "LoginTimeout={timeout};"
)


def _assert_readonly(sql: str) -> None:
    """只读守卫（复用 ``jac_db`` 的关键字表，但报错文案指向本通道）。

    Raises:
        PermissionError: 不是 SELECT/WITH 开头，或命中写操作关键字。
    """
    try:
        _assert_readonly_base(sql)
    except PermissionError as exc:
        stripped = str(sql).strip()
        hint = str(exc).replace("jac_db", "toolsnet_db")
        raise PermissionError(
            f"{hint}（ToolsNet 是拧紧机原始质量记录，只允许只读查询）"
            f" | sql={_preview(stripped, 120)}"
        ) from None


def config() -> dict[str, Any]:
    """解析 ToolsNet 连接参数。

    来源优先级（由 :mod:`jac_datasource` 统一实现）::

        JAC_TOOLSNET_* 环境变量
        > config/env/{JAC_ENV}/db_config.json[toolsnet]
        > config/db_config.json[toolsnet]
        > 内置默认值

    **故意不回退到 ``JAC_DB_*``**：回退会让「ToolsNet 没配好」静默连上 MES 主库，
    报出一堆 ``对象名 'ACDC.Result' 无效`` 这种与配置无关的怪错。

    Raises:
        ToolsNetUnavailable: 用户名为空 / 口令为空 / 生产环境目标是回环地址。
    """
    try:
        res = jac_datasource.assert_target(SECTION)
    except jac_datasource.ConfigError as exc:
        logger.warning("ToolsNet 不可用 | reason=配置校验失败 | err=%s", exc)
        raise ToolsNetUnavailable(str(exc)) from exc

    values = res.values
    user = str(values.get("user") or "").strip()
    password = str(values.get("password") or "")
    host = str(values.get("host") or "").strip()
    database = str(values.get("database") or "").strip()

    if not host or not user:
        logger.warning(
            "ToolsNet 不可用 | reason=配置缺失 host/user | env=%s source=%s "
            "host=%r user=%r",
            res.env, res.source, host, user,
        )
        raise ToolsNetUnavailable(
            "ToolsNet 连接参数不完整：host/user 为空。"
            "请设置 JAC_TOOLSNET_HOST / JAC_TOOLSNET_USER"
            f"（或在 config/env/{res.env}/db_config.json 的 toolsnet 段填值）。"
        )
    if not password:
        logger.warning(
            "ToolsNet 不可用 | reason=口令为空 | env=%s source=%s dsn=%s",
            res.env, res.source, f"mssql://{user}@{host}:{values.get('port') or 1433}",
        )
        raise ToolsNetUnavailable(
            "ToolsNet 口令为空：请设置 JAC_TOOLSNET_PASSWORD。"
            "口令不进仓库，只走环境变量 / .env.{env}。"
        )

    try:
        port = int(values.get("port") or 1433)
    except (TypeError, ValueError):
        port = 1433

    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "database": database or "AtlasCopco_ToolsNet_Database",
        "schema": str(values.get("schema") or "ACDC"),
        "driver": str(values.get("driver") or "ODBC Driver 18 for SQL Server"),
        "encrypt": str(values.get("encrypt") or "no"),
        "timeout": 15,
        "env": res.env,
        "source": res.source,
    }


def _dsn(cfg: dict[str, Any]) -> str:
    """人读的脱敏标识（**不含口令**），用于日志排查。"""
    return f"mssql://{cfg['user']}@{cfg['host']}:{cfg['port']}/{cfg['database']}"


def _conn_str(cfg: dict[str, Any]) -> str:
    return _CONN_STR.format(
        driver=cfg["driver"],
        server=f"{cfg['host']},{cfg['port']}",
        database=cfg["database"],
        user=cfg["user"],
        password=cfg["password"],
        encrypt=cfg["encrypt"],
        timeout=cfg["timeout"],
    )


# ============================================================
# 驱动 / 连接
# ============================================================
def _import_pyodbc():
    """延迟导入 pyodbc（测试环境与生产镜像都可能没装）。"""
    try:
        import pyodbc  # type: ignore[import-untyped]

        return pyodbc
    except ImportError as exc:  # pragma: no cover - 取决于部署
        # 驱动缺失是最常见的「拧紧页一直 503」原因之一，必须在源头留痕，
        # 否则只剩路由层一句「数据源不可用」无从排查。
        logger.warning(
            "ToolsNet 不可用 | reason=缺少 pyodbc 或 unixODBC | err=%s", exc
        )
        raise ToolsNetUnavailable(
            "缺少 pyodbc（或系统未安装 unixODBC）。"
            "拧紧质量分析需要 `pip install pyodbc` + "
            "`ODBC Driver 18 for SQL Server`。"
        ) from exc


class _Conn:
    """线程级连接持有者（``threading.local`` 的槽内容）。"""

    __slots__ = ("conn", "used_at")

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.used_at = time.monotonic()


_local = threading.local()


def connect(*, fresh: bool = False):
    """取得（必要时新建）当前线程的 ToolsNet 连接。

    Args:
        fresh: ``True`` 时丢弃缓存连接强制重连（探活失败后内部使用）。

    Raises:
        ToolsNetUnavailable: 驱动缺失 / 配置不完整 / 连接失败。
    """
    pyodbc = _import_pyodbc()
    cached: _Conn | None = getattr(_local, "slot", None)

    if cached is not None and not fresh:
        idle = time.monotonic() - cached.used_at
        if idle > _IDLE_TTL:
            _close_slot()
        else:
            try:
                with cached.conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchall()
                cached.used_at = time.monotonic()
                return cached.conn
            except Exception:  # noqa: BLE001 - 探活失败一律重连
                logger.info("ToolsNet 连接探活失败，重连 | idle_s=%.1f", idle)
                _close_slot()

    cfg = config()
    started = time.perf_counter()
    try:
        conn = pyodbc.connect(_conn_str(cfg), autocommit=True, timeout=cfg["timeout"])
    except Exception as exc:  # noqa: BLE001 - 驱动异常类型不稳定
        logger.warning(
            "ToolsNet 连接失败 | dsn=%s elapsed_ms=%.1f err=%s",
            _dsn(cfg), (time.perf_counter() - started) * 1000, exc,
        )
        raise ToolsNetUnavailable(
            f"无法连接 ToolsNet（{_dsn(cfg)}）：{exc}"
        ) from exc

    logger.debug(
        "ToolsNet 连接成功 | dsn=%s elapsed_ms=%.1f",
        _dsn(cfg), (time.perf_counter() - started) * 1000,
    )
    _local.slot = _Conn(conn)
    return conn


def _close_slot() -> None:
    slot: _Conn | None = getattr(_local, "slot", None)
    _local.slot = None
    if slot is None:
        return
    try:
        slot.conn.close()
    except Exception:  # noqa: BLE001 - 关闭失败无需上报
        pass


def close() -> None:
    """关闭当前线程的连接（服务关停 / 测试收尾用）。"""
    _close_slot()


def close_all() -> None:
    """``close()`` 的别名，语义上表示"本线程所有连接"。

    跨线程连接无法安全统一关闭（其它线程可能正在用），
    进程退出时由 OS 回收；因此这里只处理当前线程。
    """
    close()


def _rows(cur: Any, limit: int | None) -> list[dict[str, Any]]:
    """把游标结果转成 ``list[dict]``（列名取 ``cursor.description``）。"""
    columns = [str(col[0]) for col in (cur.description or ())]
    if limit and limit > 0:
        raw = cur.fetchmany(int(limit))
    else:
        raw = cur.fetchall()
    return [dict(zip(columns, row)) for row in raw]


def _fetch(sql: str, params: Sequence[Any] | None, limit: int | None) -> list[dict[str, Any]]:
    _assert_readonly(sql)
    started = time.perf_counter()
    try:
        conn = connect()
        with conn.cursor() as cur:
            # pyodbc 的 qmark 绑定：无参数时不传第二个实参，
            # 否则 ``execute(sql, ())`` 会让含 ``%`` / ``?`` 字面量的 SQL 抛错。
            if params:
                cur.execute(sql, list(params))
            else:
                cur.execute(sql)
            rows = _rows(cur, limit)
    except ToolsNetUnavailable:
        raise
    except PermissionError:
        logger.warning("ToolsNet 只读守卫拒绝 | sql=%s", _preview(sql))
        raise
    except Exception as exc:  # noqa: BLE001
        _close_slot()  # 语句级异常可能让连接进入不可用状态，下次重连
        logger.exception(
            "ToolsNet 查询失败 | sql=%s params=%d elapsed_ms=%.1f",
            _preview(sql), len(params or []), (time.perf_counter() - started) * 1000,
        )
        raise ToolsNetError(f"ToolsNet 查询失败：{exc}") from exc

    logger.debug(
        "ToolsNet 查询完成 | sql=%s rows=%d elapsed_ms=%.1f",
        _preview(sql), len(rows), (time.perf_counter() - started) * 1000,
    )
    return rows


# ============================================================
# 对外查询 API
# ============================================================
def query(
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """执行只读查询并返回行列表。

    Args:
        sql: 必须是 ``SELECT`` / ``WITH`` 开头的语句（``_assert_readonly`` 校验）。
        params: ``?`` 占位符参数，**永远参数化，别拼字符串**。
        limit: 客户端截断上限；``None`` 时用 :data:`DEFAULT_LIMIT`。
            T-SQL 没有 ``LIMIT``，所以这里**不改写 SQL**，用 ``fetchmany`` 截断。

    Raises:
        PermissionError: 出现写操作关键字。
        ToolsNetUnavailable: 通道不可用。
        ToolsNetError: 语句执行失败。
    """
    return _fetch(sql, params, DEFAULT_LIMIT if limit is None else limit)


def query_all(sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    """不限行数的只读查询（聚合值 / 主数据用，调用方需自己确信结果集很小）。"""
    return _fetch(sql, params, None)


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    """返回第一行，无结果返回 ``None``。"""
    rows = _fetch(sql, params, 1)
    return rows[0] if rows else None


def scalar(sql: str, params: Sequence[Any] | None = None, default: Any = None) -> Any:
    """返回第一行第一列的值（无结果返回 ``default``）。"""
    row = query_one(sql, params)
    if not row:
        return default
    value = next(iter(row.values()), None)
    return default if value is None else value


# ============================================================
# 内省
# ============================================================
def _safe_ident(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", name or ""):
        raise ValueError(f"非法标识符: {name!r}")
    return name


def columns_of(table: str, *, schema: str | None = None) -> list[dict[str, Any]]:
    """取表结构（列名 / 类型 / 可空 / 序号），用于自检与给模型解释字段。"""
    cfg = config()
    seg = _safe_ident(schema or cfg["schema"])
    return query_all(
        "SELECT c.COLUMN_NAME AS name, c.DATA_TYPE AS type, "
        "       c.IS_NULLABLE AS nullable, c.ORDINAL_POSITION AS pos, "
        "       c.CHARACTER_MAXIMUM_LENGTH AS len "
        "FROM INFORMATION_SCHEMA.COLUMNS c "
        "WHERE c.TABLE_SCHEMA = ? AND c.TABLE_NAME = ? "
        "ORDER BY c.ORDINAL_POSITION",
        (seg, _safe_ident(table)),
    )


def table_exists(table: str, *, schema: str | None = None) -> bool:
    """判断 ``schema.table`` 是否存在。"""
    cfg = config()
    seg = _safe_ident(schema or cfg["schema"])
    try:
        value = scalar(
            "SELECT COUNT(*) AS n FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?",
            (seg, _safe_ident(table)),
        )
    except (ToolsNetError, ValueError):
        return False
    return bool(value)


def list_tables(*, schema: str | None = None) -> list[str]:
    """某个 schema 下的表名（升序）。"""
    cfg = config()
    seg = _safe_ident(schema or cfg["schema"])
    rows = query_all(
        "SELECT TABLE_NAME AS t FROM INFORMATION_SCHEMA.TABLES "
        "WHERE TABLE_SCHEMA = ? ORDER BY TABLE_NAME",
        (seg,),
    )
    return [str(r.get("t") or "") for r in rows]


def available() -> dict[str, Any]:
    """通道自检：``{ok, dsn, reason?}``（供 ``/health`` 与启动诊断使用，不抛异常）。"""
    try:
        cfg = config()
    except ToolsNetUnavailable as exc:
        return {"ok": False, "dsn": "", "reason": str(exc)}
    try:
        scalar("SELECT 1 AS ok")
    except (ToolsNetError, ToolsNetUnavailable) as exc:
        return {"ok": False, "dsn": _dsn(cfg), "reason": str(exc)}
    return {"ok": True, "dsn": _dsn(cfg), "database": cfg["database"], "schema": cfg["schema"]}
