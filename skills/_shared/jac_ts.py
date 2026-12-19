# -*- coding: utf-8 -*-
"""jac_ts —— 时序查询助手（TDengine 库 ``paint_ts``，端口 6041 的 REST ``/rest/sql``）。

本项目**只有一套时序库**：TDengine。MySQL 存涂装参数结果等事实，TDengine 存设备/环境/
告警时序，两者没有重叠数据，不做投影比对。

本模块把几个**踩过的坑**固化成代码，避免每个技能各踩一次：

1. **宽表：测点是列名，不是 tag。** ``st_equip_metric`` 没有 ``param_code`` 这类
   tag，测点名就是列名（``temp_c`` / ``vib_mm_s`` …）。把调用方传来的字符串直接
   拼进 SQL 就是注入口，一律走 :func:`metric_column` 白名单。
2. **实体必须用 ``tbname``。** ``device_code`` 存在跨工段复用，而物理实例是 100 个；
   ``GROUP BY device_code`` 会把不同工段的设备合到一条曲线里。
3. **子表名必须先过 :func:`td_subtable`**（``d_*`` / ``p_*`` + 小写字母数字下划线）。
4. **时间统一成毫秒整数**再拼 ``ts BETWEEN a AND b``：REST 返回的 TIMESTAMP 是
   ``"2026-01-01T00:00:00.000+08:00"`` 字符串，:func:`td_parse_ts` 负责归一。
   不要把毫秒数格式化成字符串传给 TDengine（会与服务器时区解释打架）。

数据模型与建表语句见 ``poc_demo_data/docs/tdengine_design.md``。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

try:
    from . import jac_datasource
except ImportError:  # 技能脚本平铺导入
    import jac_datasource  # type: ignore[no-redef]

logger = logging.getLogger("jac_s800.skills.ts")


def _preview(sql: str, limit: int = 500) -> str:
    text = " ".join(str(sql or "").split())
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit})"

__all__ = [
    "TDengineError", "TD_TABLES", "TD_TABLEDB", "TD_DEFAULT_URL", "TD_DEFAULT_DB",
    "TD_METRIC_COLUMNS", "td_config", "td_query", "td_ping", "td_table",
    "metric_column", "td_ts_clause", "td_interval_clause", "td_parse_ts",
    "td_subtable", "td_day", "td_local",
]

# ============================================================
# TDengine（库 ``paint_ts``）—— 本项目**唯一**的时序库
# ============================================================
# 为什么走 REST 而不是 taosconnect：现场 / CI 不一定装官方客户端，
# 6041 端口的 ``/rest/sql`` 是 HTTP 纯文本，httpx 就能跑。
# 契约见 tdengine_design.md §5（建表）与 §9（查询样例）。

TD_DEFAULT_URL = "http://127.0.0.1:6041"
TD_DEFAULT_DB = "paint_ts"

#: 逻辑名 → 超级表名（**不含库名**，库名见 :data:`TD_TABLEDB`）
TD_TABLES: dict[str, str] = {
    "equip": "st_equip_metric",
    "env": "st_env_metric",
    "alarm": "st_alarm_event",
    "hourly": "st_equip_hourly",
    "daily": "st_equip_daily",
}

#: 逻辑名 → 所在库。设备/环境/告警同在 ``paint_ts``；小时/日聚合各占一个库
#: （DURATION/KEEP 不同：明细保留 365 天，小时 730 天，日 3650 天）。
TD_TABLEDB: dict[str, str] = {
    "equip": "paint_ts",
    "env": "paint_ts",
    "alarm": "paint_ts",
    "hourly": "paint_ts_hourly",
    "daily": "paint_ts_daily",
}

#: 宽表测点列 → (单位, 中文名)。与 ``tdengine_design.md`` §5.1 的列顺序无关，
#: 这里只做**白名单**：任何不在表里的字符串都不得拼进 SQL。
TD_METRIC_COLUMNS: dict[str, tuple[str, str]] = {
    "temp_c": ("℃", "温度"),
    "bearing_index": ("", "轴承指标"),
    "bearing_temp_c": ("℃", "轴承温度"),
    "speed_rpm": ("rpm", "转速"),
    "vib_mm_s": ("mm/s", "振动速度"),
    "unbalance_um": ("μm", "不平衡量"),
    "current_a": ("A", "电流"),
    "voltage_v": ("V", "电压"),
}

#: 子表名允许的字符集（§7.1 命名规范：小写字母/数字/下划线）
_SUBTABLE_RE = "abcdefghijklmnopqrstuvwxyz0CHANGE_ME789_"


class TDengineError(RuntimeError):
    """TDengine 返回 ``code != 0`` 或 HTTP 非 200。"""


def td_config() -> dict[str, Any]:
    """读取 TDengine 连接参数。

    解析统一交给 :mod:`jac_datasource`，优先级
    ``JAC_TDENGINE_*`` 环境变量 > ``config/env/{JAC_ENV}/db_config.json``
    > ``config/db_config.json`` > 内置默认值。

    为什么不再自己读 JSON：``jac_env.get`` 只看得见环境变量／``.env``，
    ``config_manager._merge`` **不**回写 ``os.environ``，而技能脚本可能不经过
    server 启动流程。把这份回退逻辑收在一处，才不会出现「TDengine 读 JSON、
    Neo4j 只读 env」这种一半环境感知的状态。

    Raises:
        jac_datasource.ConfigError: ``JAC_ENV=prod`` 却解析到回环地址。
    """
    res = jac_datasource.assert_target("tdengine")
    try:
        timeout = float(res.values.get("timeout_ms") or 30000) / 1000.0
    except (TypeError, ValueError):
        timeout = 30.0
    return {
        "url": str(res.values.get("url") or TD_DEFAULT_URL).rstrip("/"),
        "user": str(res.values.get("user") or "root"),
        "password": str(res.values.get("password") or ""),
        "token": str(res.values.get("token") or ""),
        "database": str(res.values.get("database") or TD_DEFAULT_DB),
        "timeout": timeout,
    }


def td_table(key: str, *, db: str | None = None) -> str:
    """逻辑名/物理名 → ``库.超级表``（已校验字符集）。

    Note:
        ``db`` 缺省时按 :data:`TD_TABLEDB` 取该超级表**自己**所在的库，
        而不是一律用 ``paint_ts``：``st_equip_hourly`` / ``st_equip_daily``
        放在 ``paint_ts_hourly`` / ``paint_ts_daily`` 里。
    """
    logical = key if key in TD_TABLES else next(
        (k for k, v in TD_TABLES.items() if v == key), None)
    name = TD_TABLES.get(logical, key)
    if not name or any(ch not in _SUBTABLE_RE + "." for ch in name):
        raise TDengineError(f"非法表名 {name!r}")
    database = db or TD_TABLEDB.get(logical or "") or td_config()["database"]
    if not database or any(ch not in _SUBTABLE_RE for ch in database):
        raise TDengineError(f"非法库名 {database!r}")
    return f"{database}.{name}"


def metric_column(param: Any) -> str | None:
    """``param`` → 宽表列名；不在白名单返回 ``None``。

    ⚠ 绝不要把调用方传来的字符串直接拼进 SQL：调用方习惯传业务参数码
    （如 ``P-TMP``），而 TDengine 的列名是 ``temp_c``。这层映射同时也是
    **注入防线**。
    """
    text = str(param or "").strip()
    return text if text in TD_METRIC_COLUMNS else None


def td_subtable(name: Any) -> str:
    """校验子表名（``d_xxx`` / ``p_xxx``）—— 拼 SQL 前必过。"""
    text = str(name or "").strip()
    if not text or any(ch not in _SUBTABLE_RE for ch in text):
        raise TDengineError(f"非法子表名 {name!r}")
    return text


def td_query(sql: str, *, db: str | None = None) -> list[dict[str, Any]]:
    """在 TDengine 上执行一条 SQL，返回 dict 列表（列名 → 值）。

    Args:
        sql: 单条 SQL（不带分号结尾也行）。
        db: 覆盖默认库名。

    Returns:
        ``[{"ts": ..., "n": ...}, ...]``；无结果返回 ``[]``。

    Raises:
        TDengineError: HTTP 非 200、``code != 0`` 或依赖缺失。

    Note:
        ``/rest/sql`` 的响应是
        ``{"code":0,"column_meta":[["col","TYPE",bytes],...],"data":[[...]],"rows":n}``，
        数值列直接是 JSON number，``TIMESTAMP`` 列默认是
        ``"2026-01-01T00:00:00.000+08:00"`` 字符串 —— 一律用
        :func:`td_parse_ts` 归一成毫秒。
    """
    try:
        import httpx
    except ImportError as exc:  # pragma: no cover —— requirements 已固定 httpx
        raise TDengineError("缺少 httpx，无法访问 TDengine REST 接口") from exc

    cfg = td_config()
    headers = {"Content-Type": "text/plain; charset=utf-8"}
    if cfg["token"]:
        headers["Authorization"] = f"Taosd {cfg['token']}"
    auth = None if cfg["token"] else (cfg["user"], cfg["password"])

    started = time.perf_counter()
    logger.debug("TDengine query start")
    try:
        with httpx.Client(timeout=cfg["timeout"]) as http:
            resp = http.post(cfg["url"] + "/rest/sql", content=sql.encode("utf-8"),
                             headers=headers, auth=auth)
    except Exception as exc:  # noqa: BLE001 —— 连接失败统一成同一种异常
        logger.error("TDengine connection failed | type=%s", type(exc).__name__)
        raise TDengineError(f"连接 TDengine 失败（{cfg['url']}）：{exc}") from exc

    if resp.status_code != 200:
        logger.error("TDengine HTTP error | status=%s", resp.status_code)
        raise TDengineError(f"HTTP {resp.status_code}：{resp.text[:200]}")
    try:
        body = resp.json()
    except ValueError as exc:
        logger.warning("TDengine response invalid JSON | status=%s", resp.status_code)
        raise TDengineError(f"响应不是 JSON：{resp.text[:200]}") from exc
    if int(body.get("code") or 0) != 0:
        logger.error(
            "TDengine 返回错误码 | url=%s code=%s desc=%s sql=%s",
            cfg["url"], body.get("code"), body.get("desc"), _preview(sql),
        )
        raise TDengineError(f"TDengine code={body.get('code')}：{body.get('desc')}")

    meta = body.get("column_meta") or []
    cols = [str(m[0]) for m in meta]
    data = body.get("data") or []
    logger.debug("TDengine query complete | rows=%d", len(data))
    if not cols or not data:
        return []
    return [dict(zip(cols, row)) for row in data]


def td_ping() -> dict[str, Any]:
    """连通性探测：``SELECT SERVER_VERSION()``。失败不抛，返回 ``{ok:False}``。"""
    try:
        rows = td_query("SELECT SERVER_VERSION() AS v")
        return {"ok": True, "version": (rows[0].get("v") if rows else None), **td_config()}
    except Exception as exc:  # noqa: BLE001
        cfg = td_config()
        logger.exception(
            "TDengine ping 失败 | url=%s database=%s", cfg["url"], cfg["database"],
        )
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                "url": cfg["url"], "database": cfg["database"]}


def td_parse_ts(value: Any) -> int | None:
    """TDengine 的时间列 → 毫秒。

    兼容三种返回形态（版本/``timezone`` 配置不同）：
    ``"2026-01-01T00:00:00.000+08:00"``、``"2026-01-01 00:00:00.000"``、
    以及整数（按 ``PRECISION 'ms'`` 当毫秒，>1e14 视为微秒/纳秒自动降级）。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        num = float(value)
        for scale in (1, 1e3, 1e6):  # ms → us → ns
            if abs(num) / scale < 1e14:
                return int(round(num / scale))
        return int(round(num / 1e6))
    text = str(value).strip().replace(" ", "T")
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:  # 无时区按 UTC，与 ``to_rfc3339`` 口径一致
        dt = dt.replace(tzinfo=timezone.utc)
    return int(round(dt.timestamp() * 1000))


def td_ts_clause(start_ms: int | None = None, stop_ms: int | None = None,
                 *, column: str = "ts") -> str:
    """毫秒区间 → ``WHERE`` 片段（左闭右闭）。

    TDengine 的 ``ts`` 是本地墙钟时间戳，直接传毫秒整数即可，
    **不要**格式化成字符串（会和服务器时区解释打架）。右端要含当天最后一毫秒时
    自己减 1 ms，别写成次日 00:00。
    """
    parts = []
    if start_ms is not None:
        parts.append(f"{column} >= {int(start_ms)}")
    if stop_ms is not None:
        parts.append(f"{column} <= {int(stop_ms)}")
    return " AND ".join(parts)


def td_interval_clause(seconds: int, *, sliding: int | None = None) -> str:
    """降采样窗口片段：``INTERVAL(60s)`` / ``INTERVAL(60s) SLIDING(60s)``。

    Note:
        TDengine 的 ``INTERVAL`` **必须**配 ``_wstart`` 选出来，否则窗口
        起点会丢；且不允许与 ``PARTITION BY tbname`` 之外的普通列混选。
    """
    step = max(1, int(seconds))
    return f"INTERVAL({step}s)" + (f" SLIDING({max(1, int(sliding))}s)" if sliding else "")


def td_day(day: str | datetime) -> int:
    """``2026-01-01`` → 当天 00:00 的毫秒（本地时区，与生成器同口径）。"""
    dt = day if isinstance(day, datetime) else datetime.fromisoformat(str(day))
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(round(dt.timestamp() * 1000))


def td_local(value: Any) -> datetime | None:
    """TDengine 返回的时间列 → **本地时区** ``datetime``。

    为什么不能直接切片：REST 把时间渲染成 **UTC**
    （``2026-01-01 00:00`` 本地 → ``2025-12-31T16:00:00.000Z``），
    直接取前 10 个字符会把日期显示成前一天，日粒度聚合就错位一天。
    """
    ms = td_parse_ts(value)
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000).astimezone()
