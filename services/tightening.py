# -*- coding: utf-8 -*-
"""services.tightening —— 拧紧质量分析（扭矩 / 角度 / 旋入角）的数据装配层。

## 这一层解决什么问题

``skills/_shared/toolsnet_db.py`` 只提供"能跑 SQL 的只读连接"，
``skills/_shared/jac_tightening_spc.py`` 只提供"算术"。
中间这一层负责三件**容易写错**的事：

1. **时间窗锚点**。ToolsNet 的结果表 ``ACDC.Result`` 里 ``MAX(ResultDateTime)``
   是 **2026-12-10**，而 ``datetime.now()`` 是另一回事（本机时钟 / 回放数据）。
   任何"最近 24 小时"都**必须**从数据最大时间往前推，否则默认视图恒为空。
   见 :func:`resolve_range`。
2. **状态口径**。``ACDC.ResultStatusTypeID`` 在种子数据里是**全 54 种等概率随机**
   的，一个默认按 ``OK`` 过滤的实现会让演示页面 96% 的行凭空消失。
   因此 ``status`` 默认 ``all``，且 ``LanguageConstant`` → ``ok/nok/other``
   的映射表放在 ``conf/tightening_limits.json``（**绝不**硬编码 ID：
   ``ID=0`` 与 ``ID=20`` 都叫 ``OK``，``ID=1`` 是"OK 但返修"）。
3. **规格限优先级**。``ACDC.ProgramParameter`` 只覆盖约 21% 的 Program，
   而且种子数据里的限值是随机数（出现过 ``USL=1590Nm`` 这种超过枪量程的值）。
   所以 Program 限值要过一遍**合理性校验**（:func:`_plausible_limits`）：
   超量程 / 上下限倒挂 / 宽度离谱的一律拒收，回落到配置限并**在响应里说明**，
   而不是把一条荒谬的规格线画到图上。

## 连不上就降级，不 500

``toolsnet_db`` 抛的 ``ToolsNetUnavailable`` 一律转成
``store_unavailable``（HTTP 503 + 错误码），前端展示"拧紧数据源不可用"，
而不是让整页白屏。这是本项目所有外部数据源统一的错误契约
（见 ``core/api_errors.py``）。

## 缓存

| 函数 | TTL | 理由 |
|---|---|---|
| :func:`data_window` | 300s | 全表 ``MIN/MAX``，只随 ETL 变 |
| :func:`filters` | 300s | 枪清单/量程，主数据级变化 |
| :func:`series` | 30s | 实时曲线，要"够新" |
| :func:`cpk` / :func:`spc` | 120s | 算力在能力指数上，2 分钟内稳定 |
| :func:`stats` | 120s | 上面那条 ``LAG`` 聚合实测 ~240ms |
| :func:`detail` | 30s | 明细分页，翻页命中率高 |

全部支持 ``refresh=True``（路由层由 ``?refresh=1`` 透传）。
"""
from __future__ import annotations

import functools
import logging
import math
from datetime import datetime, timedelta
from typing import Any, Iterable, Sequence

from core.api_errors import bad_param, bad_time_range, not_found, store_unavailable
from core.cache import ttl_cache
from routes.api_v1.envelope import fmt_time, parse_time
from services import tightening_gateway as gw
from services import tightening_snapshot as snap
from services import tightening_ids as tids

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_tightening_spc as spc
    from skills._shared import toolsnet_db as tn
except ImportError:  # pragma: no cover - 取决于导入方式
    import jac_tightening_spc as spc  # type: ignore[no-redef]
    import toolsnet_db as tn  # type: ignore[no-redef]

__all__ = [
    "METRICS",
    "DEFAULT_WINDOW_HOURS",
    "MAX_POINTS",
    "DETAIL_MAX",
    "STATUS_CHOICES",
    "BUCKET_CHOICES",
    "data_window",
    "filters",
    "resolve_range",
    "series",
    "cpk",
    "spc_chart",
    "stats",
    "detail",
    "rootcause",
    "limits_of",
]

logger = logging.getLogger("jac_s800.services.tightening")

METRICS: tuple[str, ...] = spc.METRICS
DEFAULT_WINDOW_HOURS = 24
MAX_POINTS = 5000
DETAIL_MAX = 200
STATUS_CHOICES = ("all", "ok", "nok")
BUCKET_CHOICES = ("raw", "1m", "5m", "15m", "1h")

#: 单次查询最多取回多少条原始记录（之后再抽稀）。
#:
#: 24 小时窗口 × 一把枪通常几十~几百条；给到 2 万是为了挡住
#: "选了一整年 × 一把高频枪"把内存与响应体积打满的极端请求。
#: 实际取值从 ``conf/tightening_limits.json`` 的 ``series.maxRawRows`` 读，
#: 本常量只是配置缺失时的兜底。
MAX_RAW_ROWS = 20000

#: Program 规格限"宽度离谱"的判定倍数（相对 ``conf`` 里的默认限宽）。
#:
#: 取 10 而不是更宽松的值：本库 ``ProgramParameter`` 是随机种子，出现过
#: ``角度 7.96 ~ 592``（配置是 ``20 ~ 70``）这种差一个数量级的组合。
#: 真实数据集的 Program 限值一般与工艺配置在同一个量级，10 倍足以容错。
_WIDTH_TOLERANCE = 10.0

_OTHER = "other"


# ============================================================
# 内部工具
# ============================================================
def _cfg() -> dict[str, Any]:
    return spc.load_limits()


def _guard(fn):
    """把 ``ToolsNetUnavailable`` 统一翻成 ``store_unavailable``。

    只包**入口函数**：内部函数之间互调时不重复转换，避免堆栈里堆一串同样的错。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any):
        try:
            return fn(*args, **kwargs)
        except tn.ToolsNetUnavailable as exc:
            raise store_unavailable(
                "拧紧数据源（ToolsNet）不可用",
                hint="确认 SQL Server 容器运行中、ODBC Driver 18 已安装，"
                     "并检查 config/db_config.json 的 toolsnet 段",
                detail={"reason": str(exc)},
            ) from exc
        except gw.ToolsNetGatewayError as exc:
            raise store_unavailable(
                "拧紧数据源（ToolsNet）当前不可用或读取受限",
                hint="系统正在限流/熔断或只允许读取本地快照；稍后重试或查看快照数据时间",
                detail={"reason": str(exc), "type": type(exc).__name__},
            ) from exc

    return wrapper


def _dt(value: Any) -> datetime | None:
    return parse_time(value)


def _source_meta(serial: str) -> dict[str, Any]:
    src = "snapshot" if snap.snapshot_mode() != "live" and snap.has_serial(serial) else "live"
    try:
        win = data_window()
        as_of = win.get("max")
    except Exception:  # noqa: BLE001
        as_of = None
    return {"dataSource": src, "dataAsOf": as_of}


def _hours(value: Any, default: int = DEFAULT_WINDOW_HOURS) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, 24 * 366))


def _normalize_status(status: Any) -> str:
    text = str(status or "all").strip().lower()
    if text not in STATUS_CHOICES:
        raise bad_param(
            f"未知状态过滤 {status!r}",
            hint="可选 " + " / ".join(STATUS_CHOICES),
        )
    return text


def _normalize_bucket(bucket: Any, cfg: dict[str, Any]) -> str:
    text = str(bucket or "").strip().lower()
    if not text:
        return str((cfg.get("series") or {}).get("defaultBucket") or "raw")
    allowed = set((cfg.get("series") or {}).get("buckets") or {}) or set(BUCKET_CHOICES)
    if text not in allowed:
        raise bad_param(
            f"未知抽稀粒度 {bucket!r}",
            hint="可选 " + " / ".join(sorted(allowed)),
        )
    return text


def _metric_key(metric: Any) -> str:
    key = str(metric or "").strip().lower()
    if key in ("", "all", "*"):
        return "all"
    if key not in METRICS:
        raise bad_param(
            f"未知拧紧指标 {metric!r}",
            hint="可选 " + " / ".join(METRICS) + "（或 all 表示三项全取）",
        )
    return key


def _column_of(metric: str, cfg: dict[str, Any]) -> str:
    """取指标对应的物理列名，并做**白名单校验**。

    列名来自 ``conf/tightening_limits.json``（受版本控制），不是用户输入；
    但配置文件也可能被手工改错，所以仍然校验形如 ``rt.FinalTorque`` 且
    ``rt`` 之后的标识符只含字母数字 —— 它是拼进 SQL 的，不能出任何岔子。
    """
    import re

    meta = cfg["metrics"].get(metric) or {}
    column = str(meta.get("column") or "").strip()
    if not re.fullmatch(r"rt\.[A-Za-z0-9_]+", column):
        raise bad_param(
            f"指标 {metric} 的列名配置非法：{column!r}",
            hint="检查 conf/tightening_limits.json → metrics.<指标>.column",
        )
    return column


def _status_lists(cfg: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    status = cfg.get("status") or {}
    ok = tuple(str(x) for x in (status.get("ok_constants") or ()) if str(x).strip())
    nok = tuple(str(x) for x in (status.get("nok_constants") or ()) if str(x).strip())
    return ok, nok


def _in_clause(values: Sequence[str]) -> tuple[str, list[Any]]:
    """``("(?,?,?)", ["a","b","c"])``；空集合返回 ``("(NULL)", [])``。"""
    if not values:
        return "(NULL)", []
    return "(" + ",".join("?" for _ in values) + ")", list(values)


def _scope_serials(cfg: dict[str, Any] | None = None) -> list[str]:
    """``scope_defaults.serials`` 白名单（空列表 = 不限制）。

    现场只关心少数几把关键枪时，把它填进配置即可 —— 下拉框和按枪汇总都会
    收敛到这个集合，免得 500+ 个序列号把下拉框撑爆、把横向比较摊平。

    Note:
        白名单写进配置而不是前端常量：SQL 的 ``IN`` 条件必须在服务端拼，
        前端过滤既拦不住 ``/stats`` 的 TOP N 聚合，也挡不住人手动改 URL。
    """
    conf = cfg if cfg is not None else _cfg()
    raw = (conf.get("scope_defaults") or {}).get("serials") or []
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


# ============================================================
# 数据窗口 / 筛选项
# ============================================================
# 数据窗口 / 筛选项
# ============================================================
#: 对外暴露的数据窗口里，早于该年份的时间戳一律视为脏数据。
#:
#: ``ACDC.Result`` 里存在极少数把 ``ResultDateTime`` 写成 1957 年的脏行，
#: 直接 ``MIN()`` 会让前端「数据可用区间」显示成 ``1957-09-30``，日历面板
#: 也会据此放行到那个年代。脏行只影响**展示与可选下界**，取数恒以
#: ``MAX(ResultDateTime)`` 为锚，所以这里剔除它们是安全的。
MIN_SANE_YEAR = 2000


def _sane_min(value: Any) -> Any:
    """把 ``MIN(ResultDateTime)`` 里的脏行替换成"合理年份以内"的最早时间。

    脏行命中时补一条带下界的 ``MIN`` 查询（结果被 300s 缓存，代价可忽略）。
    补查也拿不到（表为空 / 全脏）时原样返回，交给上层决定怎么兜底。
    """
    parsed = parse_time(value)
    if parsed is None or parsed.year >= MIN_SANE_YEAR:
        return value
    logger.warning(
        "拧紧数据窗口命中脏时间戳，已剔除 | raw_min=%s | 下界=%s-01-01",
        value, MIN_SANE_YEAR,
    )
    fixed = gw.query_one(
        "SELECT MIN(ResultDateTime) AS mn FROM ACDC.Result WHERE ResultDateTime >= ?",
        (datetime(MIN_SANE_YEAR, 1, 1),),
        caller="tightening", template="sane_min",
    ) or {}
    return fixed.get("mn") if parse_time(fixed.get("mn")) is not None else value


@_guard
@ttl_cache(300, name="services.tightening.data_window")
def data_window(refresh: bool = False) -> dict[str, Any]:
    """数据时间范围（**所有默认时间窗的锚点**）。

    Returns:
        ``{min, max, count, defaultHours, anchor}``；``anchor`` 恒为
        ``"max(ResultDateTime)"``，前端据此把"最近 24 小时"解释成
        "从 2026-12-10 15:16:39 往前 24 小时"。
    """
    if snap.snapshot_mode() != "live":
        local = snap.local_window()
        if local:
            return local
    row = gw.query_one(
        "SELECT MIN(ResultDateTime) AS mn, MAX(ResultDateTime) AS mx, "
        "COUNT(*) AS n FROM ACDC.Result",
        caller="tightening", template="data_window",
    ) or {}
    mn = _sane_min(row.get("mn"))
    cfg = _cfg()
    hours = int((cfg.get("series") or {}).get("defaultHours") or DEFAULT_WINDOW_HOURS)
    return {
        "min": fmt_time(mn),
        "max": fmt_time(row.get("mx")),
        "count": int(row.get("n") or 0),
        "defaultHours": hours,
        "anchor": "max(ResultDateTime)",
        "source": "ACDC.Result",
    }


@_guard
@ttl_cache(300, name="services.tightening.filters")
def filters(refresh: bool = False, q: str | None = None) -> dict[str, Any]:
    """下拉框用的筛选项：枪清单 / 指标 / 粒度 / 状态 / 时间锚点。

    ``tools`` 按窗口内结果数降序取前 ``scope_defaults.topTools`` 把枪
    （默认 30），因为本库有 524 个序列号，全塞给下拉框既慢又没法选。

    Note:
        配了 ``scope_defaults.serials`` 白名单时，只返回白名单里的枪
        （不再受 ``topTools`` 截断），因为白名单通常只有个位数。
    """
    cfg = _cfg()
    scope = cfg.get("scope_defaults") or {}
    top_n = max(1, min(int(scope.get("topTools") or 30), 200))
    scope_serials = _scope_serials(cfg)
    tools: list[dict[str, Any]] = []
    if snap.snapshot_mode() != "live":
        local = snap.snapshot_tools()
        if scope_serials:
            wanted = set(scope_serials)
            local = [t for t in local if t.get("serial") in wanted]
        if local:
            for item in local:
                tools.append({
                    "serial": item["serial"],
                    "name": item.get("toolName") or item.get("toolIdentifier") or item["serial"],
                    "ip": item.get("ip") or "",
                    "unitName": item.get("unitName") or "",
                    "toolIdentifier": item.get("toolIdentifier") or "",
                    "primaryLabel": item.get("primaryLabel") or item["serial"],
                    "secondaryLabel": item.get("secondaryLabel") or f"SN {item['serial']}",
                    "latestJobNo": item.get("latestJobNo") or "",
                    "maxTorque": item.get("maxTorque"),
                    "n": int(item.get("n") or 0),
                    "lastTs": item.get("lastTs"),
                    "source": "snapshot",
                })
    if not tools:
        serial_marks, serial_vals = _in_clause(scope_serials)
        tool_where = (
            "WHERE tl.SerialNumber IS NOT NULL AND LTRIM(RTRIM(tl.SerialNumber)) <> '' "
        )
        params: list[Any] = []
        if scope_serials:
            sql = (
                "SELECT tl.SerialNumber AS serial, MAX(tl.Identifier) AS name, "
                "MAX(tl.MaxTorque) AS maxTorque, COUNT(*) AS n, "
                "MAX(r.ResultDateTime) AS lastTs "
                "FROM ACDC.Result r "
                "JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID "
                "JOIN ACDC.Tool tl ON tl.ID = rtt.ToolID "
                f"{tool_where} AND tl.SerialNumber IN {serial_marks} "
                "GROUP BY tl.SerialNumber ORDER BY COUNT(*) DESC"
            )
            params.extend(serial_vals)
        else:
            sql = (
                "SELECT TOP (?) tl.SerialNumber AS serial, MAX(tl.Identifier) AS name, "
                "MAX(tl.MaxTorque) AS maxTorque, COUNT(*) AS n, "
                "MAX(r.ResultDateTime) AS lastTs "
                "FROM ACDC.Result r "
                "JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID "
                "JOIN ACDC.Tool tl ON tl.ID = rtt.ToolID "
                f"{tool_where}"
                "GROUP BY tl.SerialNumber ORDER BY COUNT(*) DESC"
            )
            params.append(top_n)
        rows = gw.query_all(
            sql, tuple(params), caller="tightening", template="filters.tools"
        )
        ident_cache: dict[str, dict[str, Any]] = {}
        for r in rows:
            serial = str(r["serial"])
            ident = ident_cache.get(serial)
            if ident is None:
                ident = snap.identity_for(serial) or {}
                ident_cache[serial] = ident
            ip = str(ident.get("ip") or "")
            unit = str(ident.get("unitName") or "")
            ident_id = str(ident.get("toolIdentifier") or "")
            primary = (
                f"{ip} · {unit}" if ip and unit
                else ip or ident_id or str(r.get("name") or serial)
            )
            tools.append({
                "serial": serial,
                "name": str(r.get("name") or serial),
                "ip": ip,
                "unitName": unit,
                "toolIdentifier": ident_id,
                "primaryLabel": primary,
                "secondaryLabel": f"SN {serial}",
                "latestJobNo": ident.get("latestJobNo") or "",
                "maxTorque": None if r.get("maxTorque") is None else round(float(r["maxTorque"]), 3),
                "n": int(r.get("n") or 0),
                "lastTs": fmt_time(r.get("lastTs")),
                "source": "live",
            })

    keyword = str(q or "").strip().lower()
    if keyword:
        tools = [
            t for t in tools
            if keyword in " ".join([
                t.get("serial", ""), t.get("name", ""), t.get("ip", ""),
                t.get("unitName", ""), t.get("toolIdentifier", ""),
                t.get("latestJobNo", ""), t.get("primaryLabel", ""),
            ]).lower()
        ]
    win = data_window()
    default_serial = str((tools[0]["serial"] if tools else "") or "")
    return {
        "dataWindow": win,
        "tools": tools,
        "toolCount": len(tools),
        "metrics": [
            {
                "key": key,
                "label": str((cfg["metrics"].get(key) or {}).get("label") or key),
                "unit": str((cfg["metrics"].get(key) or {}).get("unit") or ""),
                "decimals": int((cfg["metrics"].get(key) or {}).get("decimals") or 3),
                "paramTypeIds": list((cfg["metrics"].get(key) or {}).get("paramTypeIds") or ()),
            }
            for key in METRICS
        ],
        "buckets": [
            {"key": key, "seconds": spc.bucket_seconds(key, cfg)}
            for key in ((cfg.get("series") or {}).get("buckets") or {})
        ],
        "statusChoices": list(STATUS_CHOICES),
        "limits": {
            # 前端拿它显示"单次上限 N 条"，让用户在点筛选之前就知道边界。
            "maxRawRows": _max_raw_rows(cfg),
            "maxPoints": int((cfg.get("series") or {}).get("maxPoints") or MAX_POINTS),
            "detailMax": int((cfg.get("series") or {}).get("detailMax") or DETAIL_MAX),
        },
        "defaults": {
            "serial": default_serial,
            "metric": "all",
            "hours": int((cfg.get("series") or {}).get("defaultHours") or DEFAULT_WINDOW_HOURS),
            "bucket": str((cfg.get("series") or {}).get("defaultBucket") or "raw"),
            "status": str(scope.get("statusFilter") or "all"),
            "end": win.get("max"),
        },
        "limitsSourcePriority": ["serial", "program", "config", "statistical"],
    }


# ============================================================
# 时间窗
# ============================================================
def resolve_range(
    start: Any = None,
    end: Any = None,
    hours: Any = None,
) -> dict[str, Any]:
    """把 ``(start, end, hours)`` 解析成具体窗口，锚点取**数据最大时间**。

    规则（优先级从上到下）：

    1. ``start`` 与 ``end`` 都给 → 用它们（``end`` 只给日期时补到 23:59:59）；
    2. 只给 ``end`` → ``start = end - hours``；
    3. 只给 ``start`` → ``end = start + hours``，且不超过数据最大时间；
    4. 都不给 → ``end = MAX(ResultDateTime)``，``start = end - hours``。

    两端都会**夹**进 ``[数据最小时间, 数据最大时间]``：超出范围的窗口查出来
    必然是空的，夹一下让"最近 24 小时"在数据只有 3 天时也返回东西。

    Raises:
        bad_time_range: ``start >= end``。
    """
    cfg = _cfg()
    default_hours = int((cfg.get("series") or {}).get("defaultHours") or DEFAULT_WINDOW_HOURS)
    span = _hours(hours, default_hours)
    win = data_window()
    dmin = _dt(win.get("min"))
    dmax = _dt(win.get("max"))
    if dmax is None:
        raise store_unavailable(
            "ToolsNet 结果表为空，无法确定时间窗口",
            hint="确认 ACDC.Result 已完成 ETL 导入",
        )

    start_dt = parse_time(start)
    end_dt = parse_time(end, end_of_day=True)
    source = "explicit"

    if start_dt and end_dt:
        pass
    elif end_dt:
        start_dt = end_dt - timedelta(hours=span)
        source = "end"
    elif start_dt:
        end_dt = min(start_dt + timedelta(hours=span), dmax)
        source = "start"
    else:
        end_dt = dmax
        start_dt = end_dt - timedelta(hours=span)
        source = "anchor"

    # 显式 start+end 尊重调用方窗口（历史查询/测试可能早于本地快照覆盖范围），
    # 不夹到快照时间窗；只有默认/单边窗口才按数据范围收敛。
    if source != "explicit":
        if dmin is not None and start_dt < dmin:
            start_dt = dmin
        if start_dt > dmax:
            start_dt = dmax - timedelta(hours=span)
        if end_dt > dmax:
            end_dt = dmax
        if dmin is not None and end_dt < dmin:
            end_dt = dmin
    if start_dt >= end_dt:
        raise bad_time_range(
            "起始时间必须早于结束时间",
            detail={"start": fmt_time(start_dt), "end": fmt_time(end_dt)},
        )

    return {
        "start": fmt_time(start_dt),
        "end": fmt_time(end_dt),
        "hours": round((end_dt - start_dt).total_seconds() / 3600.0, 3),
        "source": source,
        "anchor": "max(ResultDateTime)",
    }


# ============================================================
# 原始行
# ============================================================
_BASE_FROM = (
    "FROM ACDC.Result r "
    "JOIN ACDC.ResultTightening rt ON rt.ResultID = r.ID "
    "JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID "
    "JOIN ACDC.Tool tl ON tl.ID = rtt.ToolID "
    "LEFT JOIN ACDC.ResultStatusType st ON st.ID = r.ResultStatusTypeID "
)


def _max_raw_rows(cfg: dict[str, Any] | None = None) -> int:
    """单次查询允许取回的原始行上限（``series.maxRawRows``，配置坏了就兜底 2 万）。"""
    conf = cfg if cfg is not None else _cfg()
    try:
        value = int((conf.get("series") or {}).get("maxRawRows") or MAX_RAW_ROWS)
    except (TypeError, ValueError):
        return MAX_RAW_ROWS
    return max(1, value)


def _fetch_rows(
    serial: str,
    start: str,
    end: str,
    cfg: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """取窗口内一把枪的原始结果（三项指标一起取，一次查询够三张图用）。

    返回 ``(rows, meta)``。``meta`` 描述**是否被上限截断**：

    * ``limit`` / ``returned`` / ``truncated`` —— 上限、实际返回条数、是否超限；
    * ``oldestTs`` / ``newestTs`` —— 实际覆盖的时间范围（截断后起点会明显晚于
      用户请求的 ``start``，前端靠它告诉用户"你看到的是哪一段"）;
    * ``droppedHours`` —— 估算被丢掉的那部分时间跨度（小时）。

    为什么多取一行：``TOP (limit + 1)`` 能在**不增加往返**的前提下判断是否超限。
    超限时只保留**最近 ``limit`` 条**（与 ``ORDER BY DESC`` 的语义一致），
    老数据被丢弃而不是让整个请求失败。
    """
    limit = _max_raw_rows(cfg)
    sql = (
        "SELECT ts, torque, angle, rundown, statusConst FROM ("
        "  SELECT TOP (?) r.ResultDateTime AS ts, rt.FinalTorque AS torque, "
        "         rt.FinalAngle AS angle, rt.RundownAngle AS rundown, "
        "         ISNULL(st.LanguageConstant, '') AS statusConst, "
        "         r.ID AS rid "
        f"  {_BASE_FROM}"
        "  WHERE tl.SerialNumber = ? AND r.ResultDateTime >= ? "
        "    AND r.ResultDateTime <= ? "
        "  ORDER BY r.ResultDateTime DESC"
        ") recent ORDER BY ts ASC"
    )
    # 默认优先本地快照；快照缺失且允许回退时才走受控源库查询。
    source = "live"
    if snap.snapshot_mode() != "live" and snap.has_serial(serial):
        fetched = snap.result_rows(serial, start, end, limit + 1)
        source = "snapshot"
    else:
        if snap.snapshot_mode() == "snapshot" or not snap._live_fallback():
            raise store_unavailable(
                "拧紧实时数据源已关闭且本地快照无该枪数据",
                hint="等待同步任务完成，或联系管理员检查 ToolsNet 快照同步状态",
                detail={"serial": serial, "snapshotMode": snap.snapshot_mode()},
            )
        # TOP + ORDER BY DESC 取"最近 N 条"，外层再 ASC 保证前端按时间升序画图。
        fetched = list(gw.query_all(
            sql, (limit + 1, serial, start, end),
            caller="tightening", template="results.window", serial=serial,
            start=start, end=end,
        ) or [])
    truncated = len(fetched) > limit
    rows = fetched[-limit:] if truncated else fetched
    meta = {
        "limit": limit,
        "fetched": len(fetched),
        "returned": len(rows),
        "truncated": truncated,
        "oldestTs": rows[0].get("ts") if rows else None,
        "newestTs": rows[-1].get("ts") if rows else None,
        "source": source,
    }
    return rows, meta


def _truncation_block(
    win: dict[str, Any],
    meta: dict[str, Any] | None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把 ``_fetch_rows`` 的 ``meta`` 翻成给前端用的 ``truncation`` 块。

    即使没有截断也返回该块（``truncated=false``），前端就不必猜字段是否存在。
    """
    conf = cfg if cfg is not None else _cfg()
    limit = max(1, int((meta or {}).get("limit") or _max_raw_rows(conf)))
    returned = int((meta or {}).get("returned") or 0)
    truncated = bool((meta or {}).get("truncated"))
    effective_start = (meta or {}).get("oldestTs")
    effective_end = (meta or {}).get("newestTs")
    requested_hours = win.get("hours")
    dropped_hours = None
    if truncated and effective_start is not None and win.get("start"):
        req_start = _dt(win.get("start"))
        eff_start = _dt(effective_start)
        if req_start is not None and eff_start is not None:
            dropped_hours = round((eff_start - req_start).total_seconds() / 3600.0, 3)
    rows_hint = f"（该区间约 {returned}+ 条）" if truncated else ""
    return {
        "kind": "too_many_points",
        "truncated": truncated,
        "limit": limit,
        "returned": returned,
        "requestedHours": requested_hours,
        "droppedHours": dropped_hours,
        "effectiveStart": fmt_time(effective_start),
        "effectiveEnd": fmt_time(effective_end),
        "message": (
            f"该筛选区间的数据点超过单次取数上限 {limit} 条{rows_hint}，"
            f"当前只加载了最近 {returned} 条（{fmt_time(effective_start)} ~ "
            f"{fmt_time(effective_end)}）"
            if truncated
            else ""
        ),
        "hint": (
            "请缩小时间范围，或把聚合粒度改为 5m / 15m / 1h 后重试；"
            "截断后控制限与 Cpk 只代表最近这段样本，仅供参考"
            if truncated
            else ""
        ),
    }


def _apply_truncation(
    data: dict[str, Any],
    win: dict[str, Any],
    meta: dict[str, Any] | None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把截断信息挂到响应体上，并让 ``range`` 带上**实际覆盖**的起止。

    ``range.start`` 保持用户请求值（"我选的区间"），
    ``range.effectiveStart/effectiveEnd`` 是真正参与计算的那一段
    （截断后起点会明显更晚）—— 前端黄条靠这两个字段说明实情。
    """
    trunc = _truncation_block(win, meta, cfg)
    data["truncation"] = trunc
    data["range"] = dict(
        win,
        effectiveStart=trunc["effectiveStart"],
        effectiveEnd=trunc["effectiveEnd"],
    )
    return trunc


def _tool_meta(serial: str) -> dict[str, Any]:
    ident = snap.identity_for(serial)
    if ident:
        return {
            "serial": serial,
            "name": ident.get("toolIdentifier") or ident.get("primaryLabel") or serial,
            "maxTorque": ident.get("maxTorque"),
            "ip": ident.get("ip") or "",
            "unitName": ident.get("unitName") or "",
            "primaryLabel": ident.get("primaryLabel") or serial,
            "secondaryLabel": ident.get("secondaryLabel") or f"SN {serial}",
        }
    if snap.snapshot_mode() == "snapshot" or not snap._live_fallback():
        return {"serial": serial, "name": serial, "maxTorque": None,
                "ip": "", "unitName": "", "primaryLabel": serial,
                "secondaryLabel": f"SN {serial}"}
    row = gw.query_one(
        "SELECT tl.SerialNumber AS serial, MAX(tl.Identifier) AS name, "
        "       MAX(tl.MaxTorque) AS maxTorque FROM ACDC.Tool tl "
        "WHERE tl.SerialNumber = ? GROUP BY tl.SerialNumber",
        (serial,),
        caller="tightening", template="tool_meta", serial=serial,
    ) or {}
    return {
        "serial": serial,
        "name": str(row.get("name") or serial),
        "maxTorque": None if row.get("maxTorque") is None else float(row["maxTorque"]),
    }


def _classify(rows: Iterable[dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """给每行打 ``statusClass``（``ok`` / ``nok`` / ``other``）并统计三个计数。"""
    out: list[dict[str, Any]] = []
    for row in rows:
        cls = spc.status_class(row.get("statusConst"), cfg)
        item = dict(row)
        item["statusClass"] = cls
        item["ts"] = fmt_time(row.get("ts"))
        out.append(item)
    return out


def _counts(rows: Sequence[dict[str, Any]]) -> dict[str, int]:
    """窗口内的**状态构成**（``ok`` / ``nok`` / ``other`` 各多少条）。

    Note:
        在 ``series`` / ``cpk`` 里，``counts`` 是在**状态过滤之前**算的，
        所以它始终描述"这个时间窗里都发生了什么"（129 条里有 23 OK、32 NOK、
        74 其他），而真正参与绘图/能力计算的样本量在
        ``metrics[key].n`` / ``summary[key].n``。两者刻意不同：
        用户选了 ``status=ok`` 之后仍然需要看到"窗口内原本有 32 条 NOK"，
        否则过滤后页面会显示 0% 不合格率，把问题藏起来。
    """
    n_ok = sum(1 for r in rows if r["statusClass"] == "ok")
    n_nok = sum(1 for r in rows if r["statusClass"] == "nok")
    return {"nOk": n_ok, "nNok": n_nok, "nOther": len(rows) - n_ok - n_nok, "nTotal": len(rows)}


# ============================================================
# 规格限
# ============================================================
@ttl_cache(600, name="services.tightening.program_limits")
def _program_limits(serial: str, metric: str, start: str, end: str) -> dict[str, Any]:
    """窗口内该枪用到的 Program 的规格限（按结果条数加权平均）。

    为什么"加权平均"而不是"取某一个 Program"：同一把枪在一个班次里会跑多个
    程序（不同螺栓/不同工位），曲线图上只能画**一条**规格带。取覆盖条数最多的
    那一个会让少数程序的结果看起来全部超差；加权平均则是"整体工艺窗口"。

    Returns:
        ``{lsl, usl, target, coverage, programs, n, plausible, rejectReason, note}``
    """
    cfg = _cfg()
    meta = cfg["metrics"].get(metric) or {}
    type_ids = [int(x) for x in (meta.get("paramTypeIds") or ()) if str(x).strip()]
    if not type_ids:
        return {"lsl": None, "usl": None, "target": None, "coverage": 0.0,
                "programs": 0, "n": 0, "plausible": False,
                "rejectReason": "指标未配置 paramTypeIds", "note": ""}

    if snap.snapshot_mode() != "live" and snap.has_serial(serial):
        local = snap.program_limits(serial, type_ids, start, end)
        if local is not None:
            row = local
        else:
            row = {}
    else:
        marks, values = _in_clause([str(x) for x in type_ids])
        sql = (
            "SELECT COUNT(*) AS n, "
            "       SUM(CASE WHEN pp.ProgramID IS NULL THEN 0 ELSE 1 END) AS nWithLimit, "
            "       AVG(pp.LimitLow) AS lsl, AVG(pp.LimitHigh) AS usl, "
            "       AVG(pp.ParameterValue) AS target, "
            "       COUNT(DISTINCT r.ProgramID) AS programs "
            f"{_BASE_FROM} "
            "LEFT JOIN ACDC.ProgramParameter pp ON pp.ProgramID = r.ProgramID "
            f"     AND pp.ProgramParameterTypeID IN {marks} "
            "WHERE tl.SerialNumber = ? AND r.ResultDateTime >= ? "
            "  AND r.ResultDateTime <= ?"
        )
        row = gw.query_one(
            sql, (*values, serial, start, end),
            caller="tightening", template="program_limits", serial=serial,
            start=start, end=end,
        ) or {}
    n = int(row.get("n") or 0)
    covered = int(row.get("nWithLimit") or 0)
    lsl = None if row.get("lsl") is None else float(row["lsl"])
    usl = None if row.get("usl") is None else float(row["usl"])
    target = None if row.get("target") is None else float(row["target"])
    coverage = round(covered / n, 4) if n else 0.0

    plausible, reason = _plausible_limits(metric, lsl, usl, serial, cfg)
    if not plausible:
        lsl = usl = target = None
    note = ""
    if covered == 0:
        note = "窗口内 Program 未配置该指标限值"
    elif not plausible:
        note = f"Program 限值被合理性校验拒绝（{reason}），已回落到下一级"
    return {
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "coverage": coverage,
        "programs": int(row.get("programs") or 0),
        "n": n,
        "plausible": plausible,
        "rejectReason": "" if plausible else reason,
        "note": note,
    }


@ttl_cache(600, name="services.tightening.tool_capacity")
def _tool_capacity(serial: str) -> float | None:
    """枪的额定扭矩 ``ACDC.Tool.MaxTorque``（超量程校验用）。"""
    local = snap.tool_capacity(serial)
    if local is not None:
        return float(local)
    if snap.snapshot_mode() == "snapshot" or not snap._live_fallback():
        return None
    row = gw.query_one(
        "SELECT TOP 1 tl.MaxTorque AS cap FROM ACDC.Tool tl WHERE tl.SerialNumber = ?",
        (serial,),
        caller="tightening", template="tool_capacity", serial=serial,
    ) or {}
    cap = row.get("cap")
    return None if cap is None else float(cap)


def _plausible_limits(
    metric: str,
    lsl: float | None,
    usl: float | None,
    serial: str,
    cfg: dict[str, Any],
) -> tuple[bool, str]:
    """Program 规格限的合理性校验。

    本库的 ``ACDC.ProgramParameter`` 是**随机种子**，``Average(USL)`` 到过
    ``1590Nm``（超过任何一把枪的量程）。不加校验就会出现"整车扭矩上限 1590Nm"
    这种图，比不画更误导。四条规则：

    1. 上下限倒挂 / 相等 → 拒；
    2. 下限为负 → 拒（扭矩、角度不可能为负）；
    3. 上限超过枪额定扭矩（``Tool.MaxTorque``）→ 拒（物理不可能）；
    4. 带宽超过配置限宽的 10 倍 → 拒（不是同一个物理量的限值）。

    Returns:
        ``(True, "")`` 或 ``(False, 中文原因)``。
    """
    if lsl is None and usl is None:
        return False, "无限值"
    for value in (lsl, usl):
        if value is not None and (math.isnan(value) or math.isinf(value)):
            return False, "限值非有限数"
    if lsl is not None and usl is not None and lsl >= usl:
        return False, f"上下限倒挂（LSL={lsl:g} >= USL={usl:g}）"
    if lsl is not None and lsl < 0:
        return False, f"下限为负（LSL={lsl:g}）"

    meta = cfg["metrics"].get(metric) or {}
    base = meta.get("limits") or {}
    base_w = None
    if base.get("lsl") is not None and base.get("usl") is not None:
        base_w = float(base["usl"]) - float(base["lsl"])

    if usl is not None and metric == "torque":
        cap = _tool_capacity(serial)
        if cap is not None and cap > 0 and usl > cap * 1.001:
            return False, f"上限 {usl:g} 超过枪额定量程 {cap:g}"

    if base_w and base_w > 0 and lsl is not None and usl is not None:
        if (usl - lsl) > base_w * _WIDTH_TOLERANCE:
            return False, (
                f"带宽 {usl - lsl:g} 超过配置限宽 {base_w:g} 的 "
                f"{_WIDTH_TOLERANCE:.0f} 倍"
            )
    return True, ""


def limits_of(
    serial: str,
    metric: str,
    start: str,
    end: str,
    *,
    mean: float | None = None,
    sd_within: float | None = None,
) -> dict[str, Any]:
    """四级回落解析一把枪 + 一个指标的规格限（对外的便捷函数）。"""
    cfg = _cfg()
    prog = _program_limits(serial, metric, start, end)
    return spc.resolve_limits(
        metric, program_limits=prog, cfg=cfg, serial=serial,
        mean=mean, sd_within=sd_within,
    ) | {"program": prog}


# ============================================================
# 单指标装配
# ============================================================
def _metric_block(
    metric: str,
    rows: Sequence[dict[str, Any]],
    *,
    serial: str,
    start: str,
    end: str,
    bucket: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """一个指标的全部输出：点、限、统计量、能力指数、超差计数。"""
    meta = cfg["metrics"].get(metric) or {}
    column = _column_of(metric, cfg)
    # 行字典的键用的是指标名（`_fetch_rows` 里 torque/angle/rundown），
    # 不是物理列名；`column` 只用于校验配置合法性与文档展示。
    field = metric
    zero_missing = bool(meta.get("zeroIsMissing"))

    raws: list[dict[str, Any]] = []
    for row in rows:
        value = row.get(field)
        if value is None:
            continue
        try:
            fv = float(value)
        except (TypeError, ValueError):
            continue
        if math.isnan(fv) or math.isinf(fv):
            continue
        if zero_missing and fv == 0:
            # 角度 0 是"未记录"而不是"转不动"：本库有 3,660 行为 0，
            # 当真实值参与统计会把均值拉低一个数量级。
            continue
        raws.append({
            "ts": row.get("ts"), "value": fv, "status": row["statusClass"],
            "jobNo": row.get("jobNo") or "", "ip": row.get("ip") or "",
            "unitName": row.get("unitName") or "",
        })

    values = [r["value"] for r in raws]
    summary = spc.summarize(values)
    limits = limits_of(
        serial, metric, start, end,
        mean=summary["mean"], sd_within=summary["sdWithin"],
    )
    cap = spc.capability_from_summary(
        summary, lsl=limits.get("lsl"), usl=limits.get("usl"),
        target=limits.get("target"), cfg=cfg, source=limits.get("source"),
    )

    seconds = spc.bucket_seconds(bucket, cfg)
    max_points = int((cfg.get("series") or {}).get("maxPoints") or MAX_POINTS)
    points = spc.decimate(
        [{"ts": r["ts"], "value": r["value"],
          "nOk": 1 if r["status"] == "ok" else 0,
          "nNok": 1 if r["status"] == "nok" else 0} for r in raws],
        seconds, max_points=max_points,
    ) if seconds > 0 else [
        {"ts": r["ts"], "value": round(r["value"], 6), "status": r["status"],
         "jobNo": r.get("jobNo") or "", "ip": r.get("ip") or "",
         "unitName": r.get("unitName") or ""}
        for r in raws
    ]

    beyond = spc.count_beyond(values, limits.get("lsl"), limits.get("usl"))
    hard_cap = _tool_capacity(serial) if metric == "torque" else None
    over_cap = (
        sum(1 for v in values if hard_cap and v > hard_cap) if hard_cap else 0
    )

    return {
        "key": metric,
        "label": str(meta.get("label") or metric),
        "unit": str(meta.get("unit") or ""),
        "decimals": int(meta.get("decimals") or 3),
        "column": column,
        "zeroIsMissing": zero_missing,
        "n": len(values),
        "nRaw": len(raws),
        "bucket": bucket,
        "bucketSeconds": seconds,
        "points": points,
        "limits": {k: v for k, v in limits.items() if k != "program"},
        "programLimits": limits.get("program"),
        "stats": {
            "mean": None if summary["mean"] is None else round(summary["mean"], 4),
            "sd": None if summary["sd"] is None else round(summary["sd"], 4),
            "sdWithin": None if summary["sdWithin"] is None else round(summary["sdWithin"], 4),
            "mrBar": None if summary["mrBar"] is None else round(summary["mrBar"], 4),
            "min": None if summary["min"] is None else round(summary["min"], 4),
            "max": None if summary["max"] is None else round(summary["max"], 4),
        },
        "outOfSpec": beyond,
        "hardCap": None if hard_cap is None else {
            "value": round(hard_cap, 4), "nBeyond": over_cap,
        },
        "capability": cap,
    }


def _assemble(
    serial: str,
    metric: str,
    rows: Sequence[dict[str, Any]],
    *,
    start: str,
    end: str,
    bucket: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """一次查询的结果 → 一~三个指标的完整数据包。"""
    keys = list(METRICS) if metric == "all" else [metric]
    blocks = {
        key: _metric_block(key, rows, serial=serial, start=start, end=end,
                           bucket=bucket, cfg=cfg)
        for key in keys
    }
    return {
        "serial": serial,
        "tool": _tool_meta(serial),
        "metrics": blocks,
        "metricKeys": keys,
        "bucket": bucket,
        "bucketSeconds": spc.bucket_seconds(bucket, cfg),
    }


# ============================================================
# 对外：series / cpk / spc
# ============================================================
@_guard
@ttl_cache(30, name="services.tightening.series")
def series(
    serial: str | None = None,
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    bucket: Any = None,
    status: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """实时曲线数据（默认近 24 小时、三项指标、原始点）。

    Args:
        serial: 枪序列号（``ACDC.Tool.SerialNumber``）。缺省取筛选项里的第一把。
        metric: ``torque`` / ``angle`` / ``rundown`` / ``all``（默认 ``all``，
            三项一次取回，前端三张图共用一次请求）。
        start / end / hours: 见 :func:`resolve_range`。
        bucket: ``raw`` / ``1m`` / ``5m`` / ``15m`` / ``1h``。
        status: ``all``（默认）/ ``ok`` / ``nok``。

    Returns:
        ``{serial, tool, range, bucket, bucketSeconds, counts, totals,
        limitsSummary, metrics{...}, notes}``
    """
    cfg = _cfg()
    win = resolve_range(start, end, hours)
    key = _metric_key(metric)
    bucket_key = _normalize_bucket(bucket, cfg)
    status_key = _normalize_status(status)

    resolved = _resolve_serial(serial)
    rows, meta = _fetch_rows(resolved, win["start"], win["end"], cfg)
    rows = _classify(rows, cfg)
    counts = _counts(rows)

    if status_key != "all":
        wanted = "ok" if status_key == "ok" else "nok"
        rows = [r for r in rows if r["statusClass"] == wanted]

    data = _assemble(
        resolved, key, rows,
        start=win["start"], end=win["end"], bucket=bucket_key, cfg=cfg,
    )
    _apply_truncation(data, win, meta, cfg)
    data["status"] = status_key
    data["counts"] = counts
    data["nokRate"] = spc.nok_rate(counts["nOk"], counts["nNok"])
    data["notes"] = _notes(data, status_key)
    data.update(_source_meta(resolved))
    return data


@_guard
@ttl_cache(120, name="services.tightening.cpk")
def cpk(
    serial: str | None = None,
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    status: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """:func:`series` 的能力评估视图（同一份数据，粒度强制 ``raw``）。

    与 :func:`series` 的差别只有两点：粒度固定 ``raw``（抽稀后的点不能算 MR），
    并把结论（``grade`` / ``adequate`` / ``reason``）提到顶层，方便前端直接标色。

    Note:
        默认 ``status="all"``。**不要**改成 ``ok``：本库的状态是随机分配的，
        按 OK 过滤会让 96% 的样本消失（黄金回归用例
        ``C6460834 / 2025-12-01..2026-02-01`` 的 129 条会掉到 12 条）。
    """
    cfg = _cfg()
    win = resolve_range(start, end, hours)
    key = _metric_key(metric)
    status_key = _normalize_status(status)

    resolved = _resolve_serial(serial)
    rows, meta = _fetch_rows(resolved, win["start"], win["end"], cfg)
    rows = _classify(rows, cfg)
    counts = _counts(rows)
    if status_key != "all":
        wanted = "ok" if status_key == "ok" else "nok"
        rows = [r for r in rows if r["statusClass"] == wanted]

    data = _assemble(
        resolved, key, rows,
        start=win["start"], end=win["end"], bucket="raw", cfg=cfg,
    )
    trunc = _apply_truncation(data, win, meta, cfg)
    # 截断后的样本只是窗口尾部，能力结论不能当全窗结论用 —— 标一下让前端淡化它。
    data["provisional"] = bool(trunc["truncated"])
    data["provisionalReason"] = (
        "样本已按最近 {} 条截断，Cpk 只代表该段样本".format(trunc["limit"])
        if trunc["truncated"] else ""
    )
    data["status"] = status_key
    data["counts"] = counts
    data["nokRate"] = spc.nok_rate(counts["nOk"], counts["nNok"])
    data["gradeThresholds"] = (cfg.get("cpk") or {}).get("gradeThresholds") or []
    data["adequate"] = float((cfg.get("cpk") or {}).get("adequate") or 1.33)
    data["minSamples"] = int((cfg.get("cpk") or {}).get("minSamples") or 25)
    data["summary"] = {
        m: {
            "index": (b["capability"] or {}).get("index"),
            "grade": (b["capability"] or {}).get("grade"),
            "gradeLabel": (b["capability"] or {}).get("gradeLabel"),
            "adequate": (b["capability"] or {}).get("adequate"),
            "cpk": (b["capability"] or {}).get("cpk"),
            "ppk": (b["capability"] or {}).get("ppk"),
            "n": b["n"],
            "limitsSource": (b["limits"] or {}).get("source"),
            "reason": (b["capability"] or {}).get("reason"),
            # 截断时该指标的能力结论只代表尾部样本，前端据此淡化等级色。
            "provisional": bool(trunc["truncated"]),
        }
        for m, b in data["metrics"].items()
    }
    data["notes"] = _notes(data, status_key)
    data.update(_source_meta(resolved))
    return data


@_guard
@ttl_cache(120, name="services.tightening.spc_chart")
def spc_chart(
    serial: str | None = None,
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    status: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """I-MR 控制图 + Nelson 判异（单指标主视图，默认 ``torque``）。

    返回的 ``charts[metric]`` 里同时有**两层线**：

    * ``ucl`` / ``cl`` / ``lcl`` —— 3σ **统计控制限**（I 图）;
    * ``spec``：``lsl`` / ``usl`` / ``target`` —— 规格限（来自四级回落）。

    前端把前者画虚线、后者画实线（``src/utils/spcChart.js::spcMarkLines`` 已有
    同样的约定），一眼能区分"过程在漂移"和"已经超出图纸"。

    Note:
        ``min_points`` 默认 8（``jac_supplier_spc.evaluate`` 的下限）：
        点数不足时只画线不判异 —— 8 个点以下的 R1 判异必然误报。
    """
    cfg = _cfg()
    win = resolve_range(start, end, hours)
    key = _metric_key(metric)
    status_key = _normalize_status(status)

    resolved = _resolve_serial(serial)
    rows, meta = _fetch_rows(resolved, win["start"], win["end"], cfg)
    rows = _classify(rows, cfg)
    counts = _counts(rows)
    if status_key != "all":
        wanted = "ok" if status_key == "ok" else "nok"
        rows = [r for r in rows if r["statusClass"] == wanted]

    data = _assemble(
        resolved, key, rows,
        start=win["start"], end=win["end"], bucket="raw", cfg=cfg,
    )
    charts: dict[str, Any] = {}
    for m, block in data["metrics"].items():
        # 只有 value 非空的点才进控制图；同一批点同时作为 ts 来源，
        # 否则 index 会跟原序列错位（ts 全部前移）。
        valid = [p for p in block["points"] if p.get("value") is not None]
        chart = spc.control_chart(
            [p["value"] for p in valid], points=valid, min_points=8, with_rules=True
        )
        chart["spec"] = block["limits"]
        chart["hardCap"] = block["hardCap"]
        # 判异点补齐 Job/时间上下文，供 TS-05 关联根因与飞书推送使用。
        for v in chart.get("violations") or []:
            rule_raw = str(v.get("rule") or v.get("ruleCode") or "")
            if rule_raw.startswith("SUP-SPC-"):
                rule_key = rule_raw[len("SUP-SPC-"):]
            elif rule_raw.startswith("SUP-"):
                rule_key = rule_raw[len("SUP-"):]
            else:
                rule_key = rule_raw
            dedupe = tids.dedupe_key_for(resolved, m, rule_key,
                                         v.get("startTs") or win.get("start"))
            v["dedupeKey"] = dedupe
            v["anomalyId"] = tids.anomaly_id_for(dedupe)
            idxs = [int(i) for i in (v.get("indices") or []) if isinstance(i, (int, float, str))]
            jobs = []
            for i in idxs:
                if 0 <= i < len(valid):
                    job = valid[i].get("jobNo")
                    if job:
                        jobs.append(str(job))
            if jobs:
                v["jobNos"] = list(dict.fromkeys(jobs))
            if idxs:
                firsts = [valid[i] for i in idxs if 0 <= i < len(valid)]
                if firsts:
                    v["startTs"] = fmt_time(firsts[0].get("ts"))
                    v["endTs"] = fmt_time(firsts[-1].get("ts"))
                    vals = [float(x.get("value")) for x in firsts if x.get("value") is not None]
                    if vals:
                        cl = chart.get("cl")
                        high = (sum(vals) / len(vals) >= float(cl)) if cl is not None else (max(vals) >= abs(min(vals)))
                        peak = max(vals) if high else min(vals)
                        v["peakValue"] = round(peak, 6)
                        if chart.get("ucl") is not None and chart.get("lcl") is not None:
                            v["threshold"] = chart.get("ucl") if high else chart.get("lcl")
        chart["violations"] = chart.get("violations") or []
        charts[m] = chart
    data["charts"] = charts
    trunc = _apply_truncation(data, win, meta, cfg)
    for chart in charts.values():
        # 截断后控制限只由尾部样本算出，前端应提示"仅供参考"。
        chart["provisional"] = bool(trunc["truncated"])
    data["status"] = status_key
    data["counts"] = counts
    data["nokRate"] = spc.nok_rate(counts["nOk"], counts["nNok"])
    data["ruleAlarmLevel"] = {}
    data["toolIdentity"] = _tool_meta(resolved)
    data["notes"] = _notes(data, status_key)
    data.update(_source_meta(resolved))
    return data


def _resolve_serial(serial: Any) -> str:
    """校验收敛是"必须给序列号"还是"用默认值"。"""
    text = str(serial or "").strip()
    if text:
        if not _serial_exists(text):
            raise not_found(
                f"未找到序列号为 {text} 的拧紧枪",
                hint="调用 /api/v1/tightening/filters 取可用序列号",
            )
        return text
    items = (filters() or {}).get("tools") or []
    if not items:
        raise not_found(
            "ToolsNet 中没有可用拧紧枪",
            hint="确认 ACDC.Tool / ACDC.ResultToTool 已完成导入",
        )
    return str(items[0]["serial"])


@ttl_cache(600, name="services.tightening.serial_exists")
def _serial_exists(serial: str) -> bool:
    if snap.has_serial(serial) or snap.identity_for(serial):
        return True
    if snap.snapshot_mode() == "snapshot" or not snap._live_fallback():
        return False
    row = gw.query_one(
        "SELECT TOP 1 1 AS hit FROM ACDC.Tool tl WHERE tl.SerialNumber = ?", (serial,),
        caller="tightening", template="serial_exists", serial=serial,
    )
    return bool(row)


def _notes(data: dict[str, Any], status_key: str) -> list[str]:
    """给人看的口径说明（前端折叠展示在图表下方）。"""
    notes: list[str] = []
    trunc = data.get("truncation") or {}
    if trunc.get("truncated"):
        # 这条必须排在第一条：它比任何口径说明都更影响结论的可信度。
        notes.append(
            f"所选区间超过单次取数上限 {trunc.get('limit')} 条，样本已按最近 "
            f"{trunc.get('returned')} 条截断（实际覆盖 {trunc.get('effectiveStart')} ~ "
            f"{trunc.get('effectiveEnd')}）：控制限与 Cpk 只代表这一段，不代表所选区间全量"
        )
    if status_key == "all":
        notes.append(
            "状态过滤为 all：本库 ResultStatusTypeID 为全状态随机分布，"
            "按 OK 过滤会丢掉约 96% 的样本"
        )
    srcs = {
        m: (b.get("limits") or {}).get("source") for m, b in data["metrics"].items()
    }
    if any(s == "statistical" for s in srcs.values()):
        notes.append(
            "部分指标无 Program/配置规格限，已按 mean ± 3σ 展示（该口径下 Cpk 恒为 1，"
            "不计入能力判定）"
        )
    if any((b.get("programLimits") or {}).get("rejectReason") for b in data["metrics"].values()):
        notes.append("部分 Program 限值未通过合理性校验，已回落到配置限")
    for m, block in data["metrics"].items():
        if block["nRaw"] == 0:
            notes.append(f"指标 {block['label']} 在窗口内无有效数据")
        elif block["n"] == 0:
            notes.append(f"指标 {block['label']} 的 {block['nRaw']} 行全是 0/空值，已按缺失处理")
        cap = block.get("hardCap") or {}
        if cap.get("nBeyond"):
            notes.append(
                f"指标 {block['label']} 有 {cap['nBeyond']} 条超过枪额定值 "
                f"{cap['value']:g}（物理不可能，需核查采集）"
            )
    return notes


# ============================================================
# 对外：按枪汇总
# ============================================================
@_guard
@ttl_cache(120, name="services.tightening.stats")
def stats(
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    status: Any = None,
    top: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """全车间按枪汇总 + 逐枪能力指数（一条 ``LAG`` 聚合算完）。

    为什么不复用 :func:`series` 逐枪调用：524 把枪 × 每把 3 次查询 ≈ 1500 次
    往返，而这里用**一条** ``PARTITION BY serial`` 的窗口函数就能同时拿到
    每把枪的 ``n / mean / STDEV / MIN / MAX / AVG(|Δ|)`` —— 实测 ~240ms。

    Note:
        汇总表里的规格限取**指标级配置**（``conf/tightening_limits.json``），
        不是逐枪的 Program 限。理由：一次要算 30 把枪的 30 套 Program 限值
        就是 30 次额外聚合，而这一屏的用途是"哪把枪能力最差"的横向比较，
        同一条基准线反而更好比。逐枪精确限值请看 ``/tightening/cpk``。
    """
    cfg = _cfg()
    win = resolve_range(start, end, hours)
    key = "torque" if _metric_key(metric) == "all" else _metric_key(metric)
    status_key = _normalize_status(status)
    scope = cfg.get("scope_defaults") or {}
    scope_serials = _scope_serials(cfg)
    top_n = max(1, min(int(top or scope.get("topTools") or 30), 200))

    rows: list[dict[str, Any]] = []
    if snap.snapshot_mode() != "live" and snap.has_snapshot():
        serials = list(scope_serials) or [t["serial"] for t in snap.snapshot_tools()]
        for serial in serials:
            vals = snap.stats_values(serial, win["start"], win["end"], key)
            values: list[float] = []
            n_ok = n_nok = 0
            for r in vals:
                try:
                    values.append(float(r.get("value")))
                except (TypeError, ValueError):
                    continue
                cls = spc.status_class(r.get("statusConst"), cfg)
                if cls == "ok":
                    n_ok += 1
                elif cls == "nok":
                    n_nok += 1
            summary = spc.summarize(values)
            rows.append({
                "serial": serial,
                "n": summary.get("n") or 0,
                "mu": summary.get("mean"),
                "sd": summary.get("sd"),
                "vmin": summary.get("min"),
                "vmax": summary.get("max"),
                "mrBar": summary.get("mrBar"),
                "nOk": n_ok,
                "nNok": n_nok,
            })
        rows.sort(key=lambda x: int(x.get("n") or 0), reverse=True)
        rows = rows[:top_n]
    else:
        column = _column_of(key, cfg)
        field = column.split(".", 1)[1]
        ok, nok = _status_lists(cfg)
        ok_marks, ok_vals = _in_clause(ok)
        nok_marks, nok_vals = _in_clause(nok)
        serial_marks, serial_vals = _in_clause(scope_serials)
        serial_filter = f"    AND tl.SerialNumber IN {serial_marks} " if scope_serials else ""
        if scope_serials:
            top_n = max(top_n, len(scope_serials))
        sql = (
            "WITH base AS ("
            "  SELECT tl.SerialNumber AS serial, r.ResultDateTime AS ts, "
            f"       rt.{field} AS value, ISNULL(st.LanguageConstant, '') AS sc "
            f"  {_BASE_FROM}"
            "  WHERE r.ResultDateTime >= ? AND r.ResultDateTime <= ? "
            f"    AND rt.{field} IS NOT NULL AND tl.SerialNumber IS NOT NULL "
            "    AND LTRIM(RTRIM(tl.SerialNumber)) <> ''"
            f"{serial_filter}"
            ") "
            "SELECT TOP (?) serial, COUNT(*) AS n, AVG(value) AS mu, STDEV(value) AS sd, "
            "       MIN(value) AS vmin, MAX(value) AS vmax, AVG(ABS(value - prev)) AS mrBar, "
            f"       SUM(CASE WHEN sc IN {ok_marks} THEN 1 ELSE 0 END) AS nOk, "
            f"       SUM(CASE WHEN sc IN {nok_marks} THEN 1 ELSE 0 END) AS nNok "
            "FROM (SELECT serial, value, sc, "
            "        LAG(value) OVER (PARTITION BY serial ORDER BY ts) AS prev FROM base) q "
            "GROUP BY serial ORDER BY COUNT(*) DESC"
        )
        rows = gw.query_all(
            sql, (win["start"], win["end"], *serial_vals, top_n, *ok_vals, *nok_vals),
            caller="tightening", template="stats", start=win["start"], end=win["end"],
        )

    metric_meta = cfg["metrics"].get(key) or {}
    base_limits = metric_meta.get("limits") or {}
    lsl = None if base_limits.get("lsl") is None else float(base_limits["lsl"])
    usl = None if base_limits.get("usl") is None else float(base_limits["usl"])
    target = None if base_limits.get("target") is None else float(base_limits["target"])

    names = {t["serial"]: t for t in (filters() or {}).get("tools") or []}
    items: list[dict[str, Any]] = []
    for row in rows:
        serial = str(row["serial"])
        n = int(row.get("n") or 0)
        mu = None if row.get("mu") is None else float(row["mu"])
        sd = None if row.get("sd") is None else float(row["sd"])
        mr_bar = None if row.get("mrBar") is None else float(row["mrBar"])
        sd_within = (mr_bar / 1.128) if (mr_bar and mr_bar > 0) else sd
        summary = {
            "n": n, "mean": mu, "sd": sd, "sdWithin": sd_within, "mrBar": mr_bar,
            "min": None if row.get("vmin") is None else float(row["vmin"]),
            "max": None if row.get("vmax") is None else float(row["vmax"]),
        }
        cap = spc.capability_from_summary(
            summary, lsl=lsl, usl=usl, target=target, cfg=cfg, source="config"
        )
        n_ok = int(row.get("nOk") or 0)
        n_nok = int(row.get("nNok") or 0)
        meta = names.get(serial) or {}
        items.append({
            "serial": serial,
            "name": meta.get("name") or serial,
            "maxTorque": meta.get("maxTorque"),
            "n": n,
            "nOk": n_ok,
            "nNok": n_nok,
            "nokRate": spc.nok_rate(n_ok, n_nok),
            "stats": summary,
            "capability": cap,
        })

    if status_key != "all":
        field_name = "nOk" if status_key == "ok" else "nNok"
        items = [it for it in items if it[field_name] > 0]

    total_n = sum(it["n"] for it in items)
    total_ok = sum(it["nOk"] for it in items)
    total_nok = sum(it["nNok"] for it in items)
    ranked = sorted(
        [it for it in items if (it["capability"] or {}).get("index") is not None],
        key=lambda it: it["capability"]["index"],
    )
    return {
        "metric": key,
        "metricMeta": {
            "label": str(metric_meta.get("label") or key),
            "unit": str(metric_meta.get("unit") or ""),
            "decimals": int(metric_meta.get("decimals") or 3),
        },
        "range": win,
        "dataSource": "snapshot" if snap.snapshot_mode() != "live" and snap.has_snapshot() else "live",
        "dataAsOf": win.get("end"),
        "status": status_key,
        "limits": {"lsl": lsl, "usl": usl, "target": target, "source": "config"},
        "tools": items,
        "toolCount": len(items),
        "totals": {
            "n": total_n,
            "nOk": total_ok,
            "nNok": total_nok,
            "nokRate": spc.nok_rate(total_ok, total_nok),
        },
        "worst": ranked[0] if ranked else None,
        "best": ranked[-1] if ranked else None,
        "topN": top_n,
        "notes": [
            "汇总表规格限取指标级配置（conf/tightening_limits.json），"
            "逐枪 Program 精确限值请看 /tightening/cpk",
        ],
    }


# ============================================================
# 对外：明细
# ============================================================
@_guard
@ttl_cache(30, name="services.tightening.detail")
def detail(
    serial: str | None = None,
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    status: Any = None,
    page: Any = 1,
    page_size: Any = 20,
    refresh: bool = False,
) -> dict[str, Any]:
    """原始结果明细分页（按时间倒序，最新的在最上面）。

    每行带 ``inSpec``（相对该指标规格限的判定），前端把超差行标红即可，
    不必再理解四级回落逻辑。
    """
    cfg = _cfg()
    win = resolve_range(start, end, hours)
    key = "torque" if _metric_key(metric) == "all" else _metric_key(metric)
    status_key = _normalize_status(status)
    resolved = _resolve_serial(serial)

    try:
        page_no = max(1, int(page))
        size = max(1, min(int(page_size), DETAIL_MAX))
    except (TypeError, ValueError):
        page_no, size = 1, 20
    offset = (page_no - 1) * size

    ok, nok = _status_lists(cfg)
    ident = snap.identity_for(resolved) or {}
    if snap.snapshot_mode() != "live" and snap.has_serial(resolved):
        rows, total = snap.detail_page(
            resolved, win["start"], win["end"], status_key, ok, nok, page_no, size
        )
        for r in rows:
            r["toolName"] = ident.get("toolIdentifier") or r.get("toolName") or resolved
    else:
        if snap.snapshot_mode() == "snapshot" or not snap._live_fallback():
            raise store_unavailable(
                "拧紧实时数据源已关闭且本地快照无该枪数据",
                hint="等待同步任务完成，或联系管理员检查 ToolsNet 快照同步状态",
                detail={"serial": resolved, "snapshotMode": snap.snapshot_mode()},
            )
        where = [
            "tl.SerialNumber = ?",
            "r.ResultDateTime >= ?",
            "r.ResultDateTime <= ?",
        ]
        params: list[Any] = [resolved, win["start"], win["end"]]
        if status_key == "ok" and ok:
            marks, vals = _in_clause(ok)
            where.append(f"st.LanguageConstant IN {marks}")
            params.extend(vals)
        elif status_key == "nok" and nok:
            marks, vals = _in_clause(nok)
            where.append(f"st.LanguageConstant IN {marks}")
            params.extend(vals)
        where_sql = " AND ".join(where)

        total_row = gw.query_one(
            "SELECT COUNT(*) AS n "
            f"{_BASE_FROM} "
            "WHERE " + where_sql,
            tuple(params),
            caller="tightening", template="detail.count", serial=resolved,
            start=win["start"], end=win["end"],
        ) or {}
        total = int(total_row.get("n") or 0)

        rows = gw.query_all(
            "SELECT r.ID AS id, r.ResultDateTime AS ts, tl.SerialNumber AS serial, "
            "       tl.Identifier AS toolName, p.Name AS programName, p.Number AS programNumber, "
            "       p.ProgramIdentifier AS programIdentifier, "
            "       u.Name AS unitName, u.IPAddress AS ip, pos.Name AS positionName, "
            "       r.JobResultID AS directJobId, jr.JobResultIdentifier AS jobNo, "
            "       jr.SequenceNumber AS jobSequence, jr.JobStartTime AS jobStart, "
            "       r.BoltNumber AS boltNumber, r.BoltName AS boltName, "
            "       rt.FinalTorque AS torque, rt.FinalAngle AS angle, "
            "       rt.RundownAngle AS rundown, "
            "       ISNULL(st.LanguageConstant, '') AS statusConst "
            f"{_BASE_FROM} "
            "LEFT JOIN ACDC.ResultToJobResult r2j ON r2j.ResultID = r.ID "
            "LEFT JOIN ACDC.JobResult jr ON jr.ID = COALESCE(r.JobResultID, r2j.JobResultID) "
            "LEFT JOIN ACDC.Program p ON p.ID = COALESCE(jr.ProgramID, r.ProgramID) "
            "LEFT JOIN ACDC.Unit u ON u.ID = r.UnitID "
            "LEFT JOIN ACDC.Position pos ON pos.ID = r.PositionID "
            "WHERE " + where_sql + " "
            "ORDER BY r.ResultDateTime DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
            tuple(params) + (offset, size),
            caller="tightening", template="detail.rows", serial=resolved,
            start=win["start"], end=win["end"],
        )
        for r in rows:
            if not r.get("jobNo") and r.get("jobSequence") is not None:
                r["jobNo"] = str(r["jobSequence"])

    # 判定用**窗口级**配置限（明细页逐行判定，不必为每行查 Program 限）
    meta = cfg["metrics"].get(key) or {}
    base_limits = meta.get("limits") or {}
    lsl = None if base_limits.get("lsl") is None else float(base_limits["lsl"])
    usl = None if base_limits.get("usl") is None else float(base_limits["usl"])

    items: list[dict[str, Any]] = []
    for row in rows:
        value = row.get(key)
        fv = None
        if value is not None:
            try:
                fv = float(value)
            except (TypeError, ValueError):
                fv = None
        in_spec = None
        if fv is not None and (lsl is not None or usl is not None):
            in_spec = (lsl is None or fv >= lsl) and (usl is None or fv <= usl)
        items.append({
            "id": int(row["id"]),
            "ts": fmt_time(row.get("ts")),
            "serial": str(row.get("serial") or ""),
            "toolName": str(row.get("toolName") or ""),
            "toolIdentifier": ident.get("toolIdentifier") or "",
            "ip": ident.get("ip") or row.get("ip") or "",
            "primaryLabel": ident.get("primaryLabel") or resolved,
            "jobNo": str(row.get("jobNo") or "") or None,
            "jobSequence": row.get("jobSequence"),
            "programId": row.get("programId"),
            "programIdentifier": row.get("programIdentifier") or ident.get("programIdentifier") or None,
            "programName": row.get("programName"),
            "programNumber": row.get("programNumber"),
            "unitName": row.get("unitName"),
            "positionName": row.get("positionName"),
            "boltNumber": row.get("boltNumber"),
            "boltName": row.get("boltName"),
            "torque": None if row.get("torque") is None else round(float(row["torque"]), 4),
            "angle": None if row.get("angle") is None else round(float(row["angle"]), 4),
            "rundown": None if row.get("rundown") is None else round(float(row["rundown"]), 4),
            "value": None if fv is None else round(fv, 4),
            "metric": key,
            "inSpec": in_spec,
            "statusConstant": str(row.get("statusConst") or ""),
            "statusClass": spc.status_class(row.get("statusConst"), cfg),
        })

    pages = int(math.ceil(total / size)) if size else 0
    return {
        "serial": resolved,
        "toolIdentity": ident,
        **_source_meta(resolved),
        "metric": key,
        "metricMeta": {
            "label": str(meta.get("label") or key),
            "unit": str(meta.get("unit") or ""),
            "decimals": int(meta.get("decimals") or 3),
        },
        "range": win,
        "status": status_key,
        "limits": {"lsl": lsl, "usl": usl, "source": "config"},
        "statusBasis": {
            "field": "ACDC.ResultStatusType.LanguageConstant",
            "okConstants": list(ok),
            "nokConstants": list(nok),
            "source": "conf/tightening_limits.json",
        },
        "items": items,
        "page": page_no,
        "pageSize": size,
        "total": total,
        "pages": pages,
    }


# ============================================================
# 对外：根因分析（占位）
# ============================================================
def rootcause(
    serial: str | None = None,
    metric: str | None = None,
    start: Any = None,
    end: Any = None,
    hours: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """根因分析占位（Phase D）。

    已确定的**缺口**：ToolsNet 库只有 ``Tool`` / ``Program`` / ``Unit`` /
    ``Position`` 四层，**没有供应商与批次信息**；``ACDC.Result`` 里也没有 VIN
    （只有 ``JobResultID``）。所以"扭矩异常 → 追溯到上游供应商的紧固件批次"
    这条链目前断在 ``JobResult`` 之外，必须等供应商关系表接入。

    这里返回结构化的"已排除 / 待接入"，而不是抛 501 —— 路由层用
    ``nyi()`` 表达"未实现"，服务层保留形状，前端空状态就能直接渲染。
    """
    cfg = _cfg()
    key = "torque" if _metric_key(metric) == "all" else _metric_key(metric)
    win = resolve_range(start, end, hours)
    return {
        "metric": key,
        "range": win,
        "available": False,
        "phase": "D",
        "reason": "供应商下层穿透待 ToolsNet 供应商关系表接入",
        "blockedBy": [
            "ACDC.Result 无 VIN 字段（仅有 JobResultID，需 JOIN ACDC.JobResult 取批次）",
            "缺少 紧固件批次 → 供应商 的映射表",
            "缺少 枪/程序 → 工件 的工艺路线表",
        ],
        "ready": [
            "时间窗与枪维度已具备（/tightening/series、/cpk）",
            "判异事件已具备（/tightening/spc 的 Nelson R1–R8）",
        ],
        "thresholds": {
            "cpkAdequate": float((cfg.get("cpk") or {}).get("adequate") or 1.33),
            "minSamples": int((cfg.get("cpk") or {}).get("minSamples") or 25),
        },
    }
