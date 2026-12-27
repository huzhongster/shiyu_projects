# -*- coding: utf-8 -*-
"""services.ts —— 时序数据底座（TDengine 只读浏览）。

## 为什么单独一个模块

``services.series`` 只服务涂装参数曲线（读 MySQL ``mes_paint_param_result``），
``services.spc`` 只服务 SPC 口径（控制限 / Cpk）。数据底座要回答的问题不同：

    库里到底有哪些时序数据？每个测点有多少读数、跨度多长、能不能拿来算能力？

## 数据在哪

本项目**唯一的时序数据库是 TDengine**（库 ``paint_ts``，5 张超级表）。
本模块只碰 ``st_equip_metric`` —— 100 张子表，每表每时刻 8 个测点列。
真正的取数全部在 ``services.ts_tdengine``（SQL 只在那一处），
这里只负责注册表、通用流程与口径。

======================================= ====================================
维度                                     TDengine ``paint_ts``
======================================= ====================================
一行代表                                 一台设备一个时刻的 8 个测点
``rowCount``                            = 行数（**≠** 读数）
系列数                                   537（100 子表 × 平均 5.37 测点）
缺测                                     该列为 ``NULL``
======================================= ====================================

读数是**列**不是行：同一行里 ``temp_c`` / ``speed_rpm`` / … 各算一个读数，
所以 ``/ts/sources`` 的 ``rowCount`` 与 ``readings`` 是两个数，
不能拿它们和涂装参数记录的"一条记录一个读数"直接比。

## 为什么统计不做逐行扫描

TDengine 对 ``COUNT`` / ``MIN`` / ``MAX`` / ``AVG`` / ``STDDEV`` 能直接下推到
数据块，按子表聚合是毫秒级；拉回 14.4 万行在 Python 里算要几百毫秒并且
把内存曲线拉到 O(行数)。所以「网格统计恒为全量」靠一次 ``GROUP BY tbname``
的聚合 SQL 完成，再挂 300 s TTL 缓存。

## 口径（页面脚注直接引用 ``notes``）

* **网格统计恒为全量** —— 网格回答"库里有什么"，
  时间窗过滤是曲线页（``/ts/samples``）的事。
* ``stddev`` 用**样本**标准差（n-1），与 ``skills._shared.jac_stats.describe()``
  的 ``sigma_overall`` 一致；能力指数要用组内 sigma 请走 ``/spc/*``。
* ``intervalMs`` 是 **首末跨度 /（读数-1）**，即"平均采样间隔"，
  **不是中位数** —— 采集间隔本就不齐。
* 时间输出：``*Ts`` 字段是**毫秒时间戳**（前端 ECharts 要），
  ``*At`` 字段是本地 ``YYYY-MM-DD HH:mm:ss``（人读）。
* ``guard`` 判定**只在服务端算**，前端不重算 —— 否则前后端两套口径。
"""
from __future__ import annotations

import functools
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from core.api_errors import ApiError, bad_param, store_unavailable
from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    fmt_time,
    nn,
    parse_time,
    resolve_window,
    round_or_none,
)

log = logging.getLogger(__name__)

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_stats, jac_ts
except ImportError:  # pragma: no cover
    import jac_stats  # type: ignore[no-redef]
    import jac_ts  # type: ignore[no-redef]

__all__ = [
    "DATABASE",
    "SOURCES",
    "GUARD_LABELS",
    "MIN_SAMPLES",
    "LAG_TOLERANCE_MS",
    "SOURCE_STATS_TTL",
    "guard_of",
    "point_rows",
    "points",
    "require_source",
    "samples",
    "source_keys",
    "sources",
    "window_stats",
]

#: 时序库名（展示用）。真实连接参数见 ``core.config_manager.get_tdengine_config()``。
DATABASE = jac_ts.td_config().get("database") or "paint_ts"


#: 数据底座缓存时长（秒）。全源聚合 ≈ 0.5 s，但滑块拖动会连打，
#: 300 s 与 ``services.datahub._td_counts`` 的 15 min 折中。
SOURCE_STATS_TTL = 300

#: 少于这么多样本不给算能力（Cpk 在 n<30 时置信区间宽到没有意义）
MIN_SAMPLES = 30

#: 读数滞后容忍：某系列末次读数比**同源最新读数**早超过 7 天，判 ``lagging``。
#: 注意基准是"同源最新读数"而不是 ``now()`` —— 数据集是历史切片
#: （2026-08-13 ~ 2026-11-12），拿 ``now()`` 比会把 56 个点全判成滞后。
LAG_TOLERANCE_MS = 7 * 86400 * 1000

#: ``/ts/samples`` 单次返回读数上限
MAX_POINTS = 20000
DEFAULT_MAX_POINTS = 2000


# ============================================================
# 数据源注册表
# ============================================================
@dataclass(frozen=True)
class Source:
    """一个时序数据源的描述（TDengine 超级表）。

    Attributes:
        key: 逻辑名（``/ts/*`` 的 ``source`` 参数首选值）。
        measurement: TDengine 超级表名。
        label: 中文名（页面标题）。
        keys: 唯一确定一条曲线的分组键（子表名 + 测点列）。
        kind: ``equipment``（设备 × 测点）。设备测点是宽表里的**列**，
            所以每条曲线就是“一张子表的一列”。
        unit: 缺省单位（参数级单位见 ``ts_tdengine.TD_METRIC_COLUMNS``）。
        group_by: 网格分节维度说明。
        td_metrics: 参与统计的**测点列白名单**（列名来自这里，
            **绝不**用请求参数拼 SQL —— 这层白名单同时是注入防线）。
    """

    key: str
    measurement: str
    label: str
    keys: tuple[str, ...]
    kind: str
    unit: str
    group_by: str
    td_metrics: tuple[str, ...] = ()


SOURCES: dict[str, Source] = {
    # entity = 子表名（不是 device_code —— 73 个编码里有 16 个跨实例复用，
    # 用它分组会把不同工段的设备并成一条曲线，见 ts_dictionary 的 F2），
    # param = 测点列名（temp_c / vib_mm_s / …）。
    "equip": Source(
        key="equip",
        measurement="st_equip_metric",
        label="设备测点",
        keys=("tbname", "metric_code"),
        kind="equipment",
        unit="",
        group_by="area_name",
        td_metrics=(
            "temp_c",
            "bearing_index",
            "bearing_temp_c",
            "speed_rpm",
            "vib_mm_s",
            "unbalance_um",
            "current_a",
            "voltage_v",
        ),
    ),
}

#: ``param_code`` → 单位在 ``ts_tdengine.TD_METRIC_COLUMNS``（测点列白名单自带单位），
#: 这里不再维护一份映射表 —— 两份必然漂移，而宽表的列名本身就是唯一真源。

#: ``guard`` 结论的中文标签。
#: ``skip=True`` = **这条曲线本身不可用**（无读数 / 恒定值 / 全 NOK / 样本不足），
#: 网格上打灰底；``capable=False`` = 数据能用但**不能算能力指数**（没规格限）。
#: 两者必须分开：设备参数「无规格限」但曲线完全值得看，
#: 若把它也归进 ``skip``，「仅可统计」开关会把整个设备页签刷成空白。
GUARD_LABELS: dict[str, str] = {
    "ok": "可统计",
    "empty": "无读数",
    "constant": "恒定值",
    "all_nok": "全部不合格",
    "sparse": "样本不足",
    "no_limits": "无规格限",
    "lagging": "读数滞后",
}

#: 判为「曲线本身不可用」的 code
_SKIP_CODES = frozenset({"empty", "constant", "all_nok", "sparse"})

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ============================================================
# 小工具
# ============================================================
def source_keys() -> list[str]:
    """全部数据源逻辑名（有序）。"""
    return list(SOURCES)


def require_source(key: Any) -> Source:
    """按逻辑名或超级表名解析数据源，未知则抛 ``BAD_PARAM``。"""
    if isinstance(key, Source):
        return key
    text = (nn(key) or "").strip()
    if not text:
        return SOURCES["equip"]
    if text in SOURCES:
        return SOURCES[text]
    for src in SOURCES.values():
        if src.measurement == text:
            return src
    raise bad_param(
        f"未知数据源 {text}",
        hint="可选值：" + " / ".join(f"{k}（{SOURCES[k].measurement}）" for k in SOURCES),
    )


def _td():
    """惰性导入 TDengine 适配层。

    Note:
        延迟导入是为了让 ``/health`` 与其它不碰时序库的端点（以及单元测试）
        在 TDengine 驱动/网络不可用时仍能导入本模块。
    """
    from services import ts_tdengine  # noqa: PLC0415 —— 有意延迟

    return ts_tdengine


def _to_ms(value: Any) -> int | None:
    """``datetime`` / ``"YYYY-MM-DD HH:mm:ss"`` → epoch 毫秒（**整数运算**）。

    Note:
        不用 ``int(ts.timestamp() * 1000)``：``timestamp()`` 是浮点秒，
        乘以 1000 后 `int()` 向下取整会掉 1 ms（`1785513601.001 * 1000`
        → `1785513601000.9997` → `...000`）。

        字符串分支是为了 ``services.series``：它把 MySQL 的 ``DATETIME`` 格式化成
        **本地**时间字符串（SPC 曲线直接给人看），这里要转回毫秒给 ECharts。

        naive 时间按**本地时区**解释 —— 本项目 ``envelope.fmt_time`` / ``parse_time``
        全程用 naive 本地时间，按 UTC 解释会把时间戳整体错 8 小时
        （实测 ``_to_ms(fmt_time(ms))`` 得到 ``ms + 8h``）。
    """
    if value is None:
        return None
    if isinstance(value, str):
        parsed = parse_time(value)
        return _to_ms(parsed) if parsed is not None else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        f = float(value)
        return int(f * 1000) if f < 1e11 else int(f)
    if not isinstance(value, datetime):
        return None
    dt = value if value.tzinfo else value.astimezone()
    delta = dt.astimezone(timezone.utc) - _EPOCH
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def _text(value: Any, name: str) -> str:
    """清洗 query 参数里的标识串。

    Note:
        SQL 全部走参数化与白名单（``jac_ts.td_subtable`` / ``metric_column``
        只认字典里存在的名字），所以注入防线在 ``ts_tdengine`` 那侧。
        这里只清掉换行 —— 换行进了 SQL 日志就真的断行，出问题时
        分不清是脏数据还是注入尝试。
    """
    text = (nn(value) or "").strip()
    if "\n" in text or "\r" in text:
        raise bad_param(f"{name} 含非法字符", hint="标识串不能包含换行")
    return text


def _unit_of(src: Source, param: Any) -> str:
    """参数级单位优先，退回 ``Source`` 级单位。"""
    code = (nn(param) or "").strip()
    return _td().unit_of(code) or src.unit or ""


ZERO_WINDOW: tuple[None, None] = (None, None)
"""全量窗口：``(start_ms, stop_ms)`` 都为 ``None`` 表示不加时间条件。

网格统计恒为全量，所以 ``_td()`` 的每个查询函数都接受这个二元组。
"""

WindowMs = tuple[int | None, int | None]
"""时间窗：``(start_ms, stop_ms)``，毫秒时间戳，闭开区间 ``[start, stop)``。

统一用毫秒整数而不是 RFC3339 字符串：TDengine 的 ``ts`` 是本地时间的
``TIMESTAMP``，用 ``CURRENT_TIMESTAMP`` / 毫秒字面量都能直接比较，
不需要再做时区换算（少掉一整套“时间串转来转去”的隐式假设）。
"""


# ============================================================
# 纯函数：窗口统计 / guard
# ============================================================
def window_stats(values: Sequence[Any]) -> dict[str, Any]:
    """一组读数的描述统计（**样本**标准差口径，与 ``jac_stats.describe`` 一致）。

    Returns:
        ``{n, min, max, mean, sd, p50, cv, range}``；空样本全 ``None``。

    Note:
        直接用 ``jac_stats.describe``：``median`` 即 P50（线性插值），
        ``sigma_overall`` 即样本标准差，``cv`` 是**百分比**（``σ/|μ|*100``）。
        曲线页 KPI 用它，与降采样路径的 SQL ``STDDEV()`` 口径一致
        —— 两条路径给出的 ``sd`` 可以互相比对。
    """
    desc = jac_stats.describe([float(v) for v in values if v is not None])
    mn, mx = desc.get("min"), desc.get("max")
    return {
        "n": desc.get("n") or 0,
        "min": mn,
        "max": mx,
        "mean": desc.get("mean"),
        "sd": desc.get("sigma_overall"),
        "p50": desc.get("median"),
        "cv": desc.get("cv"),
        "range": (
            round(mx - mn, 4)
            if (mn is not None and mx is not None)
            else desc.get("range")
        ),
    }


def guard_of(
    stats: dict[str, Any] | None,
    spec: dict[str, Any] | None = None,
    *,
    ref_last_ms: int | None = None,
    min_samples: int = MIN_SAMPLES,
    lag_ms: int = LAG_TOLERANCE_MS,
) -> dict[str, Any]:
    """可统计性判定（**纯函数**，前端不再重算）。

    判定顺序有意如此：**数据本身的问题优先于"缺规格限"**，
    否则设备参数永远只会显示 "无规格限"，把"恒定值/样本不足"这些
    真问题盖掉。

    Returns:
        ``{skip, capable, code, label, reason}``

    Note:
        ``skip`` 与 ``capable`` 是**两件事**：

        * ``skip=True`` —— 曲线本身不可用（无读数 / 恒定值 / 全 NOK / 样本不足）；
        * ``capable=False`` —— 数据可用，但没规格限，不能算 Cpk/Ppk。

        恒定值和全 NOK 的曲线照样要画出来给人看 —— 这正是数据底座的价值，
        所以 ``skip`` 只用来在网格上标「这条曲线现在不值得点开」，
        不是删掉它。
    """
    s = stats or {}
    n = int(s.get("n") or 0)
    lsl = (spec or {}).get("lsl")
    usl = (spec or {}).get("usl")
    has_limits = lsl is not None and usl is not None and bool((spec or {}).get("limitsValid", True))

    def make(code: str, reason: str, *, capable: bool | None = None) -> dict[str, Any]:
        return {
            "skip": code in _SKIP_CODES,
            "capable": (has_limits and code in ("ok", "lagging")) if capable is None else capable,
            "code": code,
            "label": GUARD_LABELS.get(code, code),
            "reason": reason,
        }

    if n <= 0:
        return make("empty", "库里没有读数")

    mn, mx = s.get("min"), s.get("max")
    if mn is not None and mx is not None and float(mn) == float(mx):
        return make("constant", f"全部读数恒为 {mn}，曲线呈水平直线属数据特性")

    nok = int(s.get("nok") or 0)
    n_status = int(s.get("nStatus") or 0)
    if n_status and nok >= n_status:
        return make("all_nok", f"{n_status} 条读数全部判定为不合格")

    if n < int(min_samples):
        return make("sparse", f"样本量 {n} < {min_samples}，能力指数不可靠")

    if not has_limits:
        return make(
            "no_limits",
            "该参数没有规格上下限，不能进入能力计算（曲线与描述统计均可用）",
        )

    last_ms = s.get("lastTsMs")
    if ref_last_ms and last_ms and (int(ref_last_ms) - int(last_ms)) > int(lag_ms):
        days = round((int(ref_last_ms) - int(last_ms)) / 86400000.0, 1)
        return make("lagging", f"末次读数比同源最新读数早 {days} 天，可能已停采")

    return make("ok", f"{n} 条读数，规格限齐备")


# ============================================================
# 数据源规模
# ============================================================
def _source_totals(src: Source) -> dict[str, Any]:
    """单源规模：系列数 / 读数 / 时间跨度 / 采样间隔。失败不抛，返回不可用。"""
    out: dict[str, Any] = {
        "source": src.key,
        "measurement": src.measurement,
        "label": src.label,
        "kind": src.kind,
        "keys": list(src.keys),
        "groupBy": src.group_by,
        "database": DATABASE,
        "available": False,
        "reason": None,
        "pointCount": 0,
        "rowCount": 0,
        "firstTsMs": None,
        "lastTsMs": None,
        "firstAt": None,
        "lastAt": None,
        "spanDays": None,
        "intervalMs": None,
    }
    try:
        # 降级必须罩住**整个后端**：TDengine 没起 / 库名写错 / 网络不通时
        # _td() 自己就会抛，不能让它绕过下面的 except 冒成 500。
        out.update(_td().source_totals(src))
    except Exception as exc:  # noqa: BLE001 —— 时序库不可用不该让整页 500
        out["reason"] = f"{type(exc).__name__}: {str(exc)[:180]}"
        log.warning("services.ts: 数据源 %s 不可用 —— %s", src.key, out["reason"])
    return out


@ttl_cache(SOURCE_STATS_TTL, name="services.ts.source_totals")
def _all_source_totals() -> list[dict[str, Any]]:
    return [_source_totals(src) for src in SOURCES.values()]


def sources() -> dict[str, Any]:
    """``GET /ts/sources`` 的 payload：数据源清单 + 合计。

    Note:
        时序库整体连不上时**仍然返回 200**（``available=false`` + ``reason``）：
        源清单是唯一能降级的端点，前端据此显示"时序库未连接 + 重试"
        而不是白屏。``/ts/points`` 与 ``/ts/samples`` 则会 503。
    """
    items = [dict(x) for x in _all_source_totals()]
    ok_items = [x for x in items if x["available"]]
    first_ms = [x["firstTsMs"] for x in ok_items if x["firstTsMs"]]
    last_ms = [x["lastTsMs"] for x in ok_items if x["lastTsMs"]]
    notes = [
        "读数合计 = 各子表测点列 COUNT() 之和（现查 TDengine，不是字典快照）。",
        "TDengine 是宽表：一行含 8 个测点，所以 rowCount（行数）与 readings（读数）"
        "是两个数，比值约等于参与统计的测点数列数。",
        "平均采样间隔 = 每条曲线首末跨度 /（读数 - 1）后取中位数；"
        "采集本身是秒级、上报是分钟级，间隔并不严格等距。",
    ]
    return {
        "available": bool(ok_items),
        "database": DATABASE,
        "sources": items,
        "totals": {
            "sourceCount": len(items),
            "available": len(ok_items),
            "pointCount": sum(x["pointCount"] for x in ok_items),
            "rowCount": sum(x["rowCount"] for x in ok_items),
            "firstTsMs": min(first_ms) if first_ms else None,
            "lastTsMs": max(last_ms) if last_ms else None,
            "spanDays": (
                round((max(last_ms) - min(first_ms)) / 86400000.0, 1)
                if first_ms and last_ms
                else None
            ),
        },
        "notes": notes,
    }


# ============================================================
# 点位清单（网格）
# ============================================================
def _aggregates(src: Source) -> dict[str, dict[str, Any]]:
    """全量每系列统计：``{series_key: {n, min, max, mean, sd, firstTsMs, ...}}``。

    Note:
        取数逻辑全在 ``ts_tdengine.aggregates``：一条 ``GROUP BY tbname`` 的
        聚合 SQL 就能拿到每张子表的 ``COUNT/MIN/MAX/AVG/STDDEV`` 与
        ``FIRST(ts)/LAST(ts)`` —— 列式存储对聚合是列扫描，不做逐行回传。
    """
    return _td().aggregates(src)


def _tag_directory(src: Source) -> dict[str, dict[str, str]]:
    """子表 × 测点列的目录：``子表|测点列 → {param_name, area_name, …}``。

    Note:
        TDengine **不存主数据**，子表 ↔ 设备/工段/测点的对应关系只在
        ``dict/equipment_dictionary.json``（MySQL ``mes_ts_point`` 的快照）。
        ``ts_tdengine.tag_directory`` 直接读快照、不查库 —— 因此这个函数
        在时序库挂掉时依然可用，网格的骨架不会跟着消失。
    """
    return _td().tag_directory(src)


def _equipment_rows(src: Source, stats: dict[str, dict[str, Any]], ref_last_ms: int | None) -> list[dict[str, Any]]:
    """设备测点：``子表|测点列`` 一条曲线。

    Note:
        分节维度是**工段**（``area_name``）：一条产线上有几十台设备，
        按设备分会碎成上百节，网格就失去"按区域看"的意义。
    """
    directory = _tag_directory(src)
    rows: list[dict[str, Any]] = []
    for key in sorted(stats):
        ent, _, prm = key.partition("|")
        info = directory.get(key) or {}
        s = stats[key]
        guard = guard_of(s, None, ref_last_ms=ref_last_ms)
        group = info.get("line") or "未分组"
        # device_name 在字典里普遍为空，设备编码（PE201PP101）才是人看得懂的键；
        # 两者都没有才退回子表名。
        human = info.get("device_name") or info.get("device_code") or ent
        sub_label = " · ".join(x for x in (human, info.get("station")) if x)
        rows.append(
            {
                "key": key,
                "entity": ent,
                "param": prm,
                "label": info.get("param_name") or _td().label_of(prm) or prm,
                "code": prm,
                "subLabel": sub_label,
                "group": group,
                "device": human,
                "deviceCode": info.get("device_code") or ent,
                "station": info.get("station") or "",
                "unit": _unit_of(src, prm),
                "tags": [
                    {"label": f"设备 {info.get('device_code') or ent}", "tone": "grey"},
                    {"label": f"工段 {group}", "tone": "grey"},
                ],
                "spec": None,
                "stats": s,
                "guard": guard,
            }
        )
    return rows


@ttl_cache(SOURCE_STATS_TTL, name="services.ts.point_rows")
def _cached_point_rows(source_key: str, live: bool) -> list[dict[str, Any]]:
    src = require_source(source_key)
    if not live:
        # 快路径：只出主数据，统计位上「无读数」（前端会显示 "—"）。
        # 走同一个行装配函数，避免 live / 非 live 两种返回形状不一致 ——
        # 那种差异只会在前端空指针时才被发现。
        return _equipment_rows(src, {k: {"n": 0} for k in _tag_directory(src)}, None)

    try:
        stats = _aggregates(src)
    except Exception as exc:  # noqa: BLE001 —— 时序库不可用 → 503，而不是空网格
        log.warning("services.ts.point_rows(%s) 失败 —— %s", src.key, exc)
        raise store_unavailable(
            f"时序库读取失败（{src.measurement}）",
            hint="检查 JAC_TDENGINE_URL 与库 paint_ts 是否可连，或稍后重试",
            detail={"source": src.key, "error": f"{type(exc).__name__}: {str(exc)[:180]}"},
        ) from exc

    ref_last_ms = max((s.get("lastTsMs") or 0) for s in stats.values()) or None
    return _equipment_rows(src, stats, ref_last_ms)


def point_rows(source: Any = None, *, live: bool = True) -> list[dict[str, Any]]:
    """某数据源的全部点位行（未按 group/keyword 过滤）。"""
    src = require_source(source)
    return [dict(r) for r in _cached_point_rows(src.key, bool(live))]


def _device_sections(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把一节里的曲线按**子表（一台设备）**再分一层。

    Note:
        网格是三级结构：工段 → 设备 → 测点。只有工段看不出“哪台设备没数据”，
        只按设备分又会碎成上百节（一条产线几十台设备），所以两层都留：
        ``group.devices[].points[]``。
    """
    order: list[str] = []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in items:
        dk = str(r.get("entity") or r.get("device") or "未知设备")
        if dk not in buckets:
            buckets[dk] = []
            order.append(dk)
        buckets[dk].append(r)

    out: list[dict[str, Any]] = []
    for dk in order:
        its = buckets[dk]
        head = its[0]
        out.append(
            {
                "key": dk,
                "name": str(head.get("device") or dk),
                "entity": dk,
                "deviceCode": str(head.get("deviceCode") or dk),
                "station": str(head.get("station") or ""),
                "pointCount": len(its),
                "analyzable": sum(1 for x in its if not (x.get("guard") or {}).get("skip")),
                "capable": sum(1 for x in its if (x.get("guard") or {}).get("capable")),
                "rowCount": sum(int((x.get("stats") or {}).get("n") or 0) for x in its),
                "points": its,
            }
        )
    return out


def points(
    source: Any = None,
    *,
    group: Any = None,
    keyword: Any = None,
    live: bool = True,
) -> dict[str, Any]:
    """``GET /ts/points`` 的 payload：按分节维度分组的点位清单。

    Args:
        source: 逻辑名或 measurement 名。
        group: 分节过滤（精确匹配，大小写不敏感）。
        keyword: 关键词（匹配 key / code / label / subLabel / group，大小写不敏感）。
        live: ``False`` 时只回主数据、不带统计（首屏快路径）。

    Note:
        统计**恒为全量**，不接受时间窗参数 —— 网格回答"库里有什么"，
        时间窗是曲线页的事。这样 ``live`` 结果可以整体缓存 300 s。
    """
    src = require_source(source)
    rows = point_rows(src, live=live)

    g = (nn(group) or "").strip().lower()
    if g:
        rows = [r for r in rows if str(r.get("group") or "").lower() == g]

    kw = (nn(keyword) or "").strip().lower()
    if kw:
        def hit(r: dict[str, Any]) -> bool:
            hay = " ".join(
                str(r.get(k) or "") for k in ("key", "code", "label", "subLabel", "group", "unit")
            ).lower()
            return kw in hay

        rows = [r for r in rows if hit(r)]

    # 分节：保持首次出现顺序（设备按区域/产线），不排序 —— 顺序本身是信息
    order: list[str] = []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        gname = str(r.get("group") or "未分组")
        if gname not in buckets:
            buckets[gname] = []
            order.append(gname)
        buckets[gname].append(r)

    groups = []
    for gname in order:
        items = buckets[gname]
        devices = _device_sections(items)
        groups.append(
            {
                "group": gname,
                "label": gname,
                "pointCount": len(items),
                "analyzable": sum(1 for x in items if not (x.get("guard") or {}).get("skip")),
                "capable": sum(1 for x in items if (x.get("guard") or {}).get("capable")),
                "rowCount": sum(int((x.get("stats") or {}).get("n") or 0) for x in items),
                "deviceCount": len(devices),
                "devices": devices,
                "points": items,
            }
        )

    all_rows = [r for gname in order for r in buckets[gname]]
    totals = {
        "pointCount": len(all_rows),
        "analyzable": sum(1 for x in all_rows if not (x.get("guard") or {}).get("skip")),
        "capable": sum(1 for x in all_rows if (x.get("guard") or {}).get("capable")),
        "rowCount": sum(int((x.get("stats") or {}).get("n") or 0) for x in all_rows),
        "groupCount": len(groups),
    }

    notes = [
        "网格里的读数与统计是**全量**（不是当前时间窗）；时间窗过滤在曲线页。",
        "guard 判定由后端给出，前端不重算。「可统计」只要求数据可用；"
        "「可算能力」还需要规格上下限，所以设备参数为 0，但曲线照样能打开。",
        "分节维度是工段（area_name）；entity 是子表名而不是 device_code "
        "（73 个编码里有 16 个跳实例复用），param 是测点列名（temp_c / vib_mm_s …）。",
        "网格三级：工段 → 设备（子表）→ 测点；deviceCount 是本节子表数。",
        "宽表缺测 = 该列 NULL，不是数据缺失；停机的设备会整段无读数。",
    ]

    return {
        "source": src.key,
        "measurement": src.measurement,
        "label": src.label,
        "kind": src.kind,
        "live": bool(live),
        "groups": groups,
        "totals": totals,
        "notes": notes,
    }


# ============================================================
# 原始读数（曲线页）
# ============================================================
def _series_span(src: Source, entity: str, param: str) -> tuple[int | None, int | None]:
    """单条曲线在库里的首末时间（毫秒）。"""
    return _td().series_span(src, entity, param)


def _count_series(src: Source, window: WindowMs, entity: str, param: str) -> int:
    return _td().count_series(src, window, entity, param)


def _scalar_agg(src: Source, fn: str, window: WindowMs, entity: str, param: str) -> float | None:
    return _td().scalar_agg(src, fn, window, entity, param)


def _nok_count(src: Source, window: WindowMs, entity: str, param: str) -> int:
    """窗口内不合格条数。

    Note:
        TDengine 只存设备测点，OK/NOK 属于涂装参数结果（MySQL），所以恒为 0。
        保留这个函数是为了让 ``samples()`` 返回形状统一（前端读 ``stats.nok``）。
    """
    return _td().nok_count(src, window, entity, param)


def _raw_samples(
    src: Source, window: WindowMs, entity: str, param: str, *, with_status: bool
) -> tuple[list[dict], int]:
    """窗口内全部原始读数；返回 ``(读数, 状态回退条数)``。"""
    return _td().raw_samples(src, window, entity, param, with_status=with_status)


def _decimated_samples(
    src: Source, window: WindowMs, entity: str, param: str, *, every_seconds: int
) -> list[dict]:
    """降采样读数：``INTERVAL(every)`` 取均值，时间戳落在窗口起点。"""
    return _td().decimated_samples(src, window, entity, param, every_seconds=every_seconds)


def _store_failure_503(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """把“时序库读失败”统一转成 503，而不是让原始异常冒成 500。

    为什么用装饰器而不是在每个调用点 try：``samples()`` 里共有 9 处查询
    （``_series_span`` / ``_count_series`` / ``_raw_samples`` /
    ``_decimated_samples`` / 5×``_scalar_agg`` / ``_nok_count``），
    逐处包 once 必漏 —— 实测就是 ``_count_series`` 包了、``_series_span`` 忘了，
    所以 TDengine 一挂 ``/ts/samples`` 返 500 而 ``/ts/points`` 返 503。

    口径：``ApiError``（40001 参数错、40004 空窗口……）原样上抛；
    其余异常一律视为存储层故障。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("services.ts.%s 时序库读取失败 —— %s", fn.__name__, exc)
            raise store_unavailable(
                "时序库读取失败",
                hint="检查 JAC_TDENGINE_URL 与 TDengine 服务，或稍后重试",
                detail={"op": fn.__name__, "args": [str(a)[:64] for a in args]},
            ) from exc

    return wrapper


@_store_failure_503
def samples(
    source: Any = None,
    entity: Any = None,
    param: Any = None,
    *,
    start: Any = None,
    end: Any = None,
    days: int = 0,
    profile: str = "raw",
    max_points: int = DEFAULT_MAX_POINTS,
    with_status: bool = True,
) -> dict[str, Any]:
    """``GET /ts/samples`` 的 payload：单条曲线的原始读数 + 窗口统计。

    Args:
        source: 数据源逻辑名 / measurement 名（当前只有 ``equip``）。
        entity: **子表名**，即 ``/ts/points`` 里的 ``entity``
            （如 ``d_ed01_pe201pp101``）。
        param: 测点列名（如 ``bearing_index`` / ``temp_c``）。
        profile: ``raw`` 原样返回；``decimated`` 按 ``max_points`` 均值降采样。
        max_points: ``raw`` 模式的上限（超出直接 400，**不静默截断**）；
            ``decimated`` 模式的目标点数。
        with_status: 保留参数（设备测点没有逐点状态，恒为 ``None``）。

    Returns:
        ``{source, measurement, entity, param, label, unit, window, dataWindow,
        profile, bucketMs, count, totalCount, truncated, stats, spec, samples, notes}``

    Note:
        **``stats`` 永远用窗口全量算**，与 ``profile`` 无关：

        * ``raw`` 模式 —— 全部读数已在内存，用 ``window_stats``（含 ``p50``）；
        * ``decimated`` 模式 —— 用 TDengine 的
          ``COUNT/MIN/MAX/AVG/STDDEV`` 聚合（全窗口、列式扫描），
          只有 ``p50`` 为 ``None``（降采样后算中位数会算错，宁可不给）。

        这条约定对应长城项目 `PointTrend.vue` 里"抽稀只影响绘制、KPI 用全量"
        的要求；差别在于 jac 把统计放在服务端，前端不再自己扫数组。
    """
    src = require_source(source)
    ent = _text(entity, "entity")
    prm = _text(param, "param")
    if not ent or not prm:
        raise bad_param(
            "entity 与 param 都不能为空",
            hint=(
                "请同时传子表名与测点列名，"
                "如 entity=d_ed01_pe201pp101&param=bearing_index"
                "（两者都从 GET /api/v1/ts/points 抄）"
            ),
        )
    info = _tag_directory(src).get(f"{ent}|{prm}") or {}
    label = info.get("param_name") or _td().label_of(prm) or prm
    unit = _unit_of(src, prm)
    # 设备测点没有规格上下限：能力指数一律不给，而不是拿默认 ±3σ 硬套。
    spec = None

    prof = (nn(profile) or "raw").strip().lower()
    if prof not in ("raw", "decimated"):
        raise bad_param(f"profile={profile} 不支持", hint="可选 raw / decimated")
    cap = max(1, min(int(max_points or DEFAULT_MAX_POINTS), MAX_POINTS))

    first_ms, last_ms = _series_span(src, ent, prm)

    # 时间窗锚点：**数据末端**，不是 ``now()``。
    # 本数据集 2026-11-12 收尾，而页面是 2026-11-16 打开的 ——
    # 用 ``now()`` 锚定会让默认视图永远空白，看起来像"库里没数据"。
    span_days = max(1, int(days or 1))
    auto_window = not (start or end)
    if auto_window:
        stop_ms = last_ms
        start_ms = (stop_ms - span_days * 86400000) if stop_ms is not None else None
    else:
        window = resolve_window(start, end, days, default_days=1)
        start_ms, stop_ms = _to_ms(window.start), _to_ms(window.stop)
        if stop_ms is None:
            stop_ms = last_ms
        if start_ms is None and stop_ms is not None:
            start_ms = stop_ms - span_days * 86400000
    if start_ms is not None and stop_ms is not None and start_ms >= stop_ms:
        raise bad_param(
            "时间窗为空",
            hint="start 必须早于 end（左闭右开，末端会自动 +1 s）",
            detail={"start": fmt_time(start_ms), "end": fmt_time(stop_ms)},
        )

    if start_ms is None or stop_ms is None:
        # 库里一条读数都没有：返回空包络，不报错（"没数据"是有效答案）
        return _empty_samples(src, ent, prm, label, unit, spec, prof, first_ms, last_ms)

    # 左闭右开 + 末端 1 s：恰好落在 stop 时刻的读数不该被漏掉
    window_ms: WindowMs = (start_ms, stop_ms + 1000)

    try:
        total = _count_series(src, window_ms, ent, prm)
    except Exception as exc:  # noqa: BLE001
        log.warning("services.ts.samples(%s/%s) 失败 —— %s", ent, prm, exc)
        raise store_unavailable(
            "时序库读取失败",
            hint="检查 JAC_TDENGINE_URL 与 TDengine 服务，或稍后重试",
            detail={"source": src.key, "entity": ent, "param": prm},
        ) from exc

    fallback = 0
    bucket_ms = 0
    if prof == "raw":
        if total > cap:
            raise bad_param(
                f"当前窗口内有 {total} 条读数，超过单次上限 {cap}",
                hint="请缩小时间窗或改用 profile=decimated（服务端降采样，统计仍用全量）",
                detail={"totalCount": total, "maxPoints": cap},
            )
        rows, _fallback = _raw_samples(src, window_ms, ent, prm, with_status=with_status)
        values = [r["value"] for r in rows]
        stats = window_stats(values)
        stats.update(
            {
                "nok": sum(1 for r in rows if r.get("status") == "NOK"),
                "nStatus": sum(1 for r in rows if r.get("status") in ("OK", "NOK")),
                "unknown": sum(1 for r in rows if r.get("status") is None or r.get("status") == "UNKNOWN"),
                "alarm": None,
                "intervalMs": (
                    int(round((rows[-1]["tsMs"] - rows[0]["tsMs"]) / (len(rows) - 1)))
                    if len(rows) > 1
                    else None
                ),
                "firstTsMs": rows[0]["tsMs"] if rows else None,
                "lastTsMs": rows[-1]["tsMs"] if rows else None,
            }
        )
        stats["firstAt"] = fmt_time(stats["firstTsMs"]) if stats["firstTsMs"] else None
        stats["lastAt"] = fmt_time(stats["lastTsMs"]) if stats["lastTsMs"] else None
        samples_out = rows
    else:
        span_ms = max(1, stop_ms - start_ms)
        bucket_ms = max(1000, int(math.ceil(span_ms / cap / 1000.0) * 1000))
        samples_out = _decimated_samples(src, window_ms, ent, prm, every_seconds=bucket_ms // 1000)
        cnt = _scalar_agg(src, "count", window_ms, ent, prm)
        mn = _scalar_agg(src, "min", window_ms, ent, prm)
        mx = _scalar_agg(src, "max", window_ms, ent, prm)
        mean = _scalar_agg(src, "mean", window_ms, ent, prm)
        sd = _scalar_agg(src, "stddev", window_ms, ent, prm)
        stats = {
            "n": int(cnt or total),
            "min": round_or_none(mn, 4),
            "max": round_or_none(mx, 4),
            "mean": round_or_none(mean, 4),
            "sd": round_or_none(sd, 4),
            "p50": None,
            "cv": round(sd / abs(mean) * 100, 2) if (sd and mean) else None,
            "range": round_or_none((mx - mn) if (mx is not None and mn is not None) else None, 4),
            # 设备测点没有 OK/NOK 判定；涂装参数结果在 MySQL（/spc/* 那条链路）。
            "nok": None,
            "nStatus": None,
            "unknown": None,
            "alarm": None,
            "intervalMs": None,
            "firstTsMs": samples_out[0]["tsMs"] if samples_out else None,
            "lastTsMs": samples_out[-1]["tsMs"] if samples_out else None,
            "firstAt": fmt_time(samples_out[0]["tsMs"]) if samples_out else None,
            "lastAt": fmt_time(samples_out[-1]["tsMs"]) if samples_out else None,
        }

    guard = guard_of(stats, spec, ref_last_ms=last_ms)
    notes = _samples_notes(prof, cap, bucket_ms, total, len(samples_out))
    if auto_window and last_ms:
        notes.insert(
            0,
            f"未指定时间窗：默认取数据末端（{fmt_time(last_ms)}）往前 {span_days} 天，"
            "不是从今天往前推 —— 库内最新读数早于今天时，按今天算会永远空白。",
        )

    return {
        "source": src.key,
        "measurement": src.measurement,
        "entity": ent,
        "param": prm or None,
        "label": label,
        "unit": unit,
        "profile": prof,
        "bucketMs": bucket_ms,
        "count": len(samples_out),
        "totalCount": total,
        "truncated": len(samples_out) < total,
        "stats": stats,
        "spec": spec,
        "guard": guard,
        "window": {
            "startMs": start_ms,
            "stopMs": stop_ms,
            "start": fmt_time(start_ms),
            "stop": fmt_time(stop_ms),
            "spanHours": round((stop_ms - start_ms) / 3600000.0, 2),
        },
        "dataWindow": {
            "firstTsMs": first_ms,
            "lastTsMs": last_ms,
            "firstAt": fmt_time(first_ms) if first_ms else None,
            "lastAt": fmt_time(last_ms) if last_ms else None,
        },
        "samples": samples_out,
        "notes": notes,
    }


def _empty_samples(
    src: Source, ent: str, prm: str, label: str, unit: str,
    spec: dict | None, prof: str, first_ms: int | None, last_ms: int | None
) -> dict[str, Any]:
    return {
        "source": src.key,
        "measurement": src.measurement,
        "entity": ent,
        "param": prm or None,
        "label": label,
        "unit": unit,
        "profile": prof,
        "bucketMs": 0,
        "count": 0,
        "totalCount": 0,
        "truncated": False,
        "stats": {
            "n": 0, "min": None, "max": None, "mean": None, "sd": None, "p50": None,
            "cv": None, "range": None, "nok": None, "nStatus": None, "unknown": None,
            "alarm": None, "intervalMs": None, "firstTsMs": None, "lastTsMs": None,
            "firstAt": None, "lastAt": None,
        },
        "spec": spec,
        "guard": guard_of(None, spec),
        "window": {"startMs": None, "stopMs": None, "start": None, "stop": None, "spanHours": 0},
        "dataWindow": {
            "firstTsMs": first_ms,
            "lastTsMs": last_ms,
            "firstAt": fmt_time(first_ms) if first_ms else None,
            "lastAt": fmt_time(last_ms) if last_ms else None,
        },
        "samples": [],
        "notes": ["该曲线在时序库里没有任何读数。"],
    }


def _samples_notes(
    prof: str, cap: int, bucket_ms: int, total: int, returned: int
) -> list[str]:
    notes: list[str] = []
    if prof == "raw":
        notes.append(f"原样返回窗口内全部 {total} 条读数，未做任何插值或补数。")
    else:
        notes.append(
            f"窗口内 {total} 条读数，服务端按每 {bucket_ms // 1000} s 取均值降采样为 "
            f"{returned} 点绘制；**统计（除中位数）仍用全量算**。"
        )
        notes.append("降采样后不保留逐点合格判定，中位数（P50）因取均值后失真而不提供。")
    notes.append("时间窗左闭右开：结束时刻会自动 +1 s，保证恰好落在 end 的读数不被漏掉。")
    if total > cap and prof == "decimated":
        notes.append(f"max_points={cap}，超出部分被降采样合并，不是数据缺失。")
    return notes
