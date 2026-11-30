# -*- coding: utf-8 -*-
"""产线业务模型 —— 配置的**唯一**读取入口与校验层。

## 这一层为什么单独存在

``tools/sqlserver_mirror.py`` 的 mock 是「一行一个随机值」：抓号池、随机挑工位、
随机挑时间。它能让 92 张表都非空，但表达不了**一条产线怎么运转** —— 电池包的
工步必须按工位顺序串起来、时间必须单调、返修必须有前后两次执行、测试不良必须
和包级判定一致。

所以这里把「产线怎么运转」从代码里搬到 ``conf/mock_line_config.json``：

* :mod:`tools.line_model`（本模块）—— 只做**解析与校验**，不产生随机数、不碰数据库；
* :mod:`tools.line_planner` —— 用配置把 62 天排产跑成「每个包的一生」（纯内存）；
* :mod:`tools.line_rows` —— 把「包的一生」摊平成 92 张表的行；
* :mod:`tools.line_mock` —— CLI：重置 → 生成 SQL → 灌库 → 校验。

## 校验原则：宁可启动就报错，也不要灌一半才发现

配置里任何一个码（工位号、工序号、设备号、缺陷码）都会原样写进数据库并被前端
当作业务键使用。拼错的工位号不会报错，只会让「产线实时」页面少一个工位 ——
这种错要等到演示时才被发现。因此 :func:`load_config` 会把所有引用关系走一遍，
**任何一处不闭环都直接抛** :class:`ConfigError`，并指明是哪一行。
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

__all__ = [
    "ROOT",
    "CONF_DIR",
    "CONFIG_PATH",
    "DEFECT_PATH",
    "DOWNTIME_PATH",
    "ConfigError",
    "Shift",
    "Product",
    "Route",
    "Equipment",
    "SubStep",
    "Process",
    "Station",
    "DefectCode",
    "DowntimeCause",
    "Calendar",
    "Takt",
    "Reliability",
    "Quality",
    "Supplier",
    "Material",
    "Operator",
    "Agv",
    "LineConfig",
    "load_config",
    "day_kind",
    "work_windows",
    "work_minutes_of",
    "shift_of",
    "day_anchor",
    "day_serial",
    "range_days",
    "CODE_RE",
    "TABLE_PREFIXES",
    "DAY_ANCHOR_HOUR",
    "DAY_MINUTES",
    "ID_EPOCH",
]

ROOT = Path(__file__).resolve().parents[1]
CONF_DIR = ROOT / "conf"
CONFIG_PATH = CONF_DIR / "mock_line_config.json"
DEFECT_PATH = CONF_DIR / "mock_defect_codes.json"
DOWNTIME_PATH = CONF_DIR / "mock_downtime_causes.json"

#: 与 ``services/live_service._CODE_RE`` 保持一致的业务键字符集。
#: 含中文的码会被实时接口当成非法工位号直接拒掉，所以在这里就拦住。
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

#: 表名白名单前缀。生成器只会写这些前缀的表，防止配置写错把行灌进 ``sys.*``。
TABLE_PREFIXES: tuple[str, ...] = (
    "Pack_",
    "Module_",
    "LOG_",
    "Factory_",
    "Basic_",
    "Print_",
    "SYS_",
    "mes_",
)

#: 生产日的零点锚（08:00 上班）。配置里的分钟偏移都相对它。
DAY_ANCHOR_HOUR = 8

#: 一天的分钟数。
DAY_MINUTES = 24 * 60

#: 工单/包号里的日期从哪一天开始算「第几天」—— 与 ``--as-of`` 无关的绝对基准，
#: 让 ``Id = 日序号 * 10^7 + 当日序号`` 在任何一次重灌里都落到同一量级。
ID_EPOCH = dt.date(2026, 1, 1)


class ConfigError(ValueError):
    """配置不合法。消息必须带上 ``conf/xxx.json`` 里的具体键路径。"""


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Shift:
    code: str
    name: str
    start_minute: int
    end_minute: int
    operator_prefix: str = ""

    def contains(self, minute: int) -> bool:
        return self.start_minute <= minute < self.end_minute


@dataclass(frozen=True)
class Product:
    code: str
    name: str
    pack_type: str
    customer_part_no: str
    share: float
    modules: int
    cells_per_module: int
    cell_series: int
    cell_parallel: int
    nominal_kwh: float
    weight_kg: float
    route_code: str
    recipe_code: str
    program_no: str
    module_type: int

    @property
    def cells_per_pack(self) -> int:
        return self.modules * self.cells_per_module


@dataclass(frozen=True)
class Route:
    code: str
    name: str
    type: str
    version: str
    production_code: str
    production_name: str
    product_type: str


@dataclass(frozen=True)
class Equipment:
    code: str
    name: str
    model: int
    auto: int
    mes_control: int
    station: str


@dataclass(frozen=True)
class SubStep:
    """工步：一条 ``StepLevel=1`` 的工序生命周期。

    ``count × seconds`` 必须**不超过**父工序的 ``seconds``，否则父工序装不下子工步。
    """

    count: int
    seconds: float
    name: str


@dataclass(frozen=True)
class Process:
    code: str
    name: str
    name_en: str
    process_type: int
    seconds: float
    equipment: str
    ng_rate: float
    ng_codes: tuple[str, ...]
    tables: tuple[tuple[str, Any], ...]
    sub: SubStep | None
    sample_every: int
    station: str
    sort: int

    def table_counts(self, product: Product) -> dict[str, int]:
        """把 ``@modules`` 之类占位符按产品展开成具体行数。"""
        out: dict[str, int] = {}
        for table, expr in self.tables:
            if isinstance(expr, int):
                out[table] = expr
            elif expr == "@modules":
                out[table] = product.modules
            elif expr == "@cells":
                out[table] = product.cells_per_pack
            else:  # pragma: no cover - 配置校验已拦截
                raise ConfigError(f"工序 {self.code} 的表 {table} 行数表达式 {expr!r} 不认识")
        return out


@dataclass(frozen=True)
class Station:
    code: str
    name: str
    name_en: str
    line_side: str
    equipment: tuple[Equipment, ...]
    processes: tuple[Process, ...]

    @property
    def seconds(self) -> float:
        """一个包在本工位的占用时长（不含返修）。"""
        return sum(p.seconds for p in self.processes)


@dataclass(frozen=True)
class DefectCode:
    code: str
    name: str
    name_en: str
    group: str
    severity: str
    processes: tuple[str, ...]
    disposition: str


@dataclass(frozen=True)
class DowntimeCause:
    code: str
    name: str
    name_en: str
    group: str
    level: str
    mttr_minutes: tuple[float, float]
    weight: float
    stations: tuple[str, ...]
    owner: str


@dataclass(frozen=True)
class Calendar:
    rest_weekday: int
    rest_work_minutes: tuple[tuple[int, int], ...]
    stocktake_day_of_month: int
    stocktake_work_minutes: tuple[tuple[int, int], ...]
    holidays: tuple[dt.date, ...]
    holiday_work_minutes: tuple[tuple[int, int], ...]
    changeover_every_days: int
    changeover_minutes: float


@dataclass(frozen=True)
class Takt:
    seconds: float
    sigma_log: float
    min_factor: float
    max_factor: float
    bottleneck_station: str


@dataclass(frozen=True)
class Reliability:
    mtbf_minutes_start: float
    mtbf_minutes_full: float
    ramp_days: int
    mttr_minutes_min: float
    mttr_minutes_max: float
    short_stop_rate: float
    short_stop_minutes_min: float
    short_stop_minutes_max: float
    power_outage_per_week: float
    power_outage_minutes_min: float
    power_outage_minutes_max: float


@dataclass(frozen=True)
class Quality:
    scrap_share_of_ng: float
    repair_queue_share_of_ng: float
    rework_success: float
    retest_share_of_ng: float
    max_attempts: int
    timeout_rate: float
    incoming_lot_anomaly_day: int
    incoming_lot_anomaly_ng_multiplier: float


@dataclass(frozen=True)
class Supplier:
    code: str
    name: str
    material_code: str
    material_name: str
    lot_prefix: str
    share: float


@dataclass(frozen=True)
class Material:
    code: str
    name: str
    type: str
    unit: str
    per_pack: float


@dataclass(frozen=True)
class Operator:
    code: str
    name: str
    station: str
    shift: str


@dataclass(frozen=True)
class Agv:
    code: str
    trolley: str


@dataclass(frozen=True)
class LineConfig:
    meta: dict[str, Any]
    days: int
    packs_per_day: int
    end_at: str
    shifts: tuple[Shift, ...]
    work_minutes: tuple[tuple[int, int], ...]
    break_minutes: tuple[tuple[int, int], ...]
    break_names: tuple[str, ...]
    calendar: Calendar
    products: tuple[Product, ...]
    routes: tuple[Route, ...]
    stations: tuple[Station, ...]
    takt: Takt
    reliability: Reliability
    quality: Quality
    suppliers: tuple[Supplier, ...]
    materials: tuple[Material, ...]
    operators: tuple[Operator, ...]
    agv: tuple[Agv, ...]
    defects: dict[str, DefectCode]
    defect_groups: dict[str, str]
    causes: tuple[DowntimeCause, ...]
    cause_groups: dict[str, str]
    source: str = field(default="", compare=False)

    # -- 便捷索引 ---------------------------------------------------------- #
    @property
    def line_code(self) -> str:
        return str(self.meta.get("line_code", ""))

    @property
    def line_name(self) -> str:
        return str(self.meta.get("line_name", ""))

    @property
    def factory_name(self) -> str:
        return str(self.meta.get("factory_name", ""))

    @property
    def customer_name(self) -> str:
        return str(self.meta.get("customer_name", ""))

    def station(self, code: str) -> Station:
        for st in self.stations:
            if st.code == code:
                return st
        raise ConfigError(f"工位 {code!r} 不存在")

    def process(self, code: str) -> Process:
        for st in self.stations:
            for pr in st.processes:
                if pr.code == code:
                    return pr
        raise ConfigError(f"工序 {code!r} 不存在")

    def product(self, code: str) -> Product:
        for p in self.products:
            if p.code == code:
                return p
        raise ConfigError(f"产品 {code!r} 不存在")

    def route(self, code: str) -> Route:
        for r in self.routes:
            if r.code == code:
                return r
        raise ConfigError(f"工艺路线 {code!r} 不存在")

    def equipment(self, code: str) -> Equipment:
        for st in self.stations:
            for eq in st.equipment:
                if eq.code == code:
                    return eq
        raise ConfigError(f"设备 {code!r} 不存在")

    def all_processes(self) -> Iterator[Process]:
        for st in self.stations:
            yield from st.processes

    def processes_of(self, station: str) -> tuple[Process, ...]:
        return self.station(station).processes

    def operators_of(self, station: str, shift: str) -> tuple[Operator, ...]:
        """取某工位某班次的操作员；``shift`` 可传班次编码或班次名称。"""
        token = shift
        for candidate in self.shifts:
            if shift in (candidate.code, candidate.name):
                token = candidate.code
                break
        return tuple(o for o in self.operators if o.station == station and o.shift == token)

    def causes_for(self, station: str) -> tuple[DowntimeCause, ...]:
        return tuple(c for c in self.causes if not c.stations or station in c.stations)

    def defects_of(self, process: str) -> tuple[DefectCode, ...]:
        return tuple(
            d
            for d in self.defects.values()
            if not d.processes or process in d.processes
        )

    def stations_seconds(self) -> dict[str, float]:
        return {st.code: st.seconds for st in self.stations}


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _req(d: dict[str, Any], key: str, where: str) -> Any:
    if key not in d:
        raise ConfigError(f"{where} 缺少必填键 {key!r}")
    return d[key]


def _minutes(value: Any, where: str) -> tuple[tuple[int, int], ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise ConfigError(f"{where} 必须是非空的 [[start, end], ...]")
    out: list[tuple[int, int]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ConfigError(f"{where} 的区间必须是 [start, end]：{item!r}")
        start, end = int(item[0]), int(item[1])
        if not (0 <= start < end <= DAY_MINUTES):
            raise ConfigError(f"{where} 区间越界：{item!r}（要求 0 <= start < end <= 1440）")
        out.append((start, end))
    out.sort()
    for prev, cur in zip(out, out[1:]):
        if cur[0] < prev[1]:
            raise ConfigError(f"{where} 区间重叠：{prev!r} 与 {cur!r}")
    return tuple(out)


def _table_name(name: str, where: str) -> str:
    if not any(name.startswith(p) for p in TABLE_PREFIXES):
        raise ConfigError(f"{where} 表名 {name!r} 不在白名单前缀 {TABLE_PREFIXES} 内")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name):
        raise ConfigError(f"{where} 表名 {name!r} 含非法字符")
    return name


def _code(value: Any, where: str) -> str:
    text = str(value or "")
    if not CODE_RE.fullmatch(text):
        raise ConfigError(f"{where} 的码 {text!r} 不合法（只允许 [A-Za-z0-9_-]，1~32 位）")
    return text


# --------------------------------------------------------------------------- #
# 解析
# --------------------------------------------------------------------------- #
def _parse_products(raw: list[dict[str, Any]]) -> tuple[Product, ...]:
    if not raw:
        raise ConfigError("products 不能为空")
    out: list[Product] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        where = f"products[{i}]"
        code = _code(_req(item, "code", where), where)
        if code in seen:
            raise ConfigError(f"{where} 产品码 {code} 重复")
        seen.add(code)
        p = Product(
            code=code,
            name=str(_req(item, "name", where)),
            pack_type=str(_req(item, "pack_type", where)),
            customer_part_no=str(_req(item, "customer_part_no", where)),
            share=float(_req(item, "share", where)),
            modules=int(_req(item, "modules", where)),
            cells_per_module=int(_req(item, "cells_per_module", where)),
            cell_series=int(item.get("cell_series", 0)),
            cell_parallel=int(item.get("cell_parallel", 0)),
            nominal_kwh=float(item.get("nominal_kwh", 0)),
            weight_kg=float(_req(item, "weight_kg", where)),
            route_code=_code(_req(item, "route_code", where), where),
            recipe_code=str(item.get("recipe_code", "")),
            program_no=str(item.get("program_no", "")),
            module_type=int(item.get("module_type", 1)),
        )
        if p.share <= 0:
            raise ConfigError(f"{where} share 必须 > 0")
        if p.modules <= 0 or p.cells_per_module <= 0:
            raise ConfigError(f"{where} modules / cells_per_module 必须 > 0")
        out.append(p)
    total = sum(p.share for p in out)
    if abs(total - 1.0) > 1e-6:
        raise ConfigError(f"products 的 share 之和必须为 1，当前 {total:.6f}")
    return tuple(out)


def _parse_stations(raw: list[dict[str, Any]]) -> tuple[Station, ...]:
    if not raw:
        raise ConfigError("stations 不能为空")
    out: list[Station] = []
    seen_station: set[str] = set()
    seen_process: set[str] = set()
    seen_equipment: set[str] = set()
    for i, item in enumerate(raw):
        where = f"stations[{i}]"
        code = _code(_req(item, "code", where), where)
        if code in seen_station:
            raise ConfigError(f"{where} 工位号 {code} 重复")
        seen_station.add(code)

        equipment: list[Equipment] = []
        for j, eq in enumerate(_req(item, "equipment", where)):
            eq_where = f"{where}.equipment[{j}]"
            eq_code = _code(_req(eq, "code", eq_where), eq_where)
            if eq_code in seen_equipment:
                raise ConfigError(f"{eq_where} 设备号 {eq_code} 重复")
            seen_equipment.add(eq_code)
            equipment.append(
                Equipment(
                    code=eq_code,
                    name=str(_req(eq, "name", eq_where)),
                    model=int(eq.get("model", 0)),
                    auto=int(eq.get("auto", 1)),
                    mes_control=int(eq.get("mes_control", 1)),
                    station=code,
                )
            )
        if not equipment:
            raise ConfigError(f"{where} 至少需要一台设备")

        processes: list[Process] = []
        for j, pr in enumerate(_req(item, "processes", where)):
            pr_where = f"{where}.processes[{j}]"
            pr_code = _code(_req(pr, "code", pr_where), pr_where)
            if pr_code in seen_process:
                raise ConfigError(f"{pr_where} 工序号 {pr_code} 重复（全厂唯一）")
            seen_process.add(pr_code)
            seconds = float(_req(pr, "seconds", pr_where))
            if seconds <= 0:
                raise ConfigError(f"{pr_where} seconds 必须 > 0")

            sub_raw = pr.get("sub")
            sub: SubStep | None = None
            if sub_raw:
                count = int(_req(sub_raw, "count", f"{pr_where}.sub"))
                sub_seconds = float(_req(sub_raw, "seconds", f"{pr_where}.sub"))
                if count <= 0 or sub_seconds <= 0:
                    raise ConfigError(f"{pr_where}.sub count/seconds 必须 > 0")
                if count * sub_seconds > seconds + 1e-6:
                    raise ConfigError(
                        f"{pr_where}.sub 装不下：{count} × {sub_seconds}s = "
                        f"{count * sub_seconds}s > 父工序 {seconds}s"
                    )
                sub = SubStep(
                    count=count,
                    seconds=sub_seconds,
                    name=str(sub_raw.get("name", "第{index}步")),
                )
                if "{index}" not in sub.name:
                    raise ConfigError(f"{pr_where}.sub.name 必须含 {{index}} 占位符")

            tables_raw = pr.get("tables") or {}
            if not isinstance(tables_raw, dict):
                raise ConfigError(f"{pr_where}.tables 必须是 {{表名: 行数}} 映射")
            tables: list[tuple[str, Any]] = []
            for table, expr in tables_raw.items():
                _table_name(table, pr_where)
                if not isinstance(expr, int) and expr not in ("@modules", "@cells"):
                    raise ConfigError(
                        f"{pr_where}.tables[{table}] 只能是整数或 @modules/@cells，当前 {expr!r}"
                    )
                if isinstance(expr, int) and expr <= 0:
                    raise ConfigError(f"{pr_where}.tables[{table}] 行数必须 > 0")
                if sub is not None and isinstance(expr, int) and expr > sub.count:
                    raise ConfigError(
                        f"{pr_where}.tables[{table}] 行数 {expr} 超过子工步数 {sub.count}"
                    )
                tables.append((table, expr))

            eq_code = _code(_req(pr, "equipment", pr_where), pr_where)
            if eq_code not in {e.code for e in equipment}:
                raise ConfigError(
                    f"{pr_where} 引用的设备 {eq_code} 不属于工位 {code}"
                    f"（该工位设备：{[e.code for e in equipment]}）"
                )

            processes.append(
                Process(
                    code=pr_code,
                    name=str(_req(pr, "name", pr_where)),
                    name_en=str(pr.get("name_en", "")),
                    process_type=int(pr.get("process_type", 1)),
                    seconds=seconds,
                    equipment=eq_code,
                    ng_rate=float(pr.get("ng_rate", 0.0)),
                    ng_codes=tuple(_code(c, pr_where) for c in pr.get("ng_codes") or ()),
                    tables=tuple(tables),
                    sub=sub,
                    sample_every=int(pr.get("sample_every", 1)),
                    station=code,
                    sort=0,
                )
            )
        if not processes:
            raise ConfigError(f"{where} 至少需要一道工序")
        out.append(
            Station(
                code=code,
                name=str(_req(item, "name", where)),
                name_en=str(item.get("name_en", "")),
                line_side=str(item.get("line_side", "L1")),
                equipment=tuple(equipment),
                processes=tuple(processes),
            )
        )

    # 工序序号在整条线上连续编号（跨工位），用于 ProcessOrder / StepOrder。
    order = 0
    renumbered: list[Station] = []
    for st in out:
        procs: list[Process] = []
        for pr in st.processes:
            order += 1
            procs.append(
                Process(
                    code=pr.code,
                    name=pr.name,
                    name_en=pr.name_en,
                    process_type=pr.process_type,
                    seconds=pr.seconds,
                    equipment=pr.equipment,
                    ng_rate=pr.ng_rate,
                    ng_codes=pr.ng_codes,
                    tables=pr.tables,
                    sub=pr.sub,
                    sample_every=pr.sample_every,
                    station=pr.station,
                    sort=order,
                )
            )
        renumbered.append(
            Station(
                code=st.code,
                name=st.name,
                name_en=st.name_en,
                line_side=st.line_side,
                equipment=st.equipment,
                processes=tuple(procs),
            )
        )
    return tuple(renumbered)


def _parse_defects(raw: dict[str, Any]) -> tuple[dict[str, DefectCode], dict[str, str]]:
    groups: dict[str, str] = {}
    for i, item in enumerate(_req(raw, "groups", "mock_defect_codes")):
        where = f"mock_defect_codes.groups[{i}]"
        code = _code(_req(item, "code", where), where)
        groups[code] = str(_req(item, "name", where))
    codes: dict[str, DefectCode] = {}
    for i, item in enumerate(_req(raw, "codes", "mock_defect_codes")):
        where = f"mock_defect_codes.codes[{i}]"
        code = _code(_req(item, "code", where), where)
        if code in codes:
            raise ConfigError(f"{where} 缺陷码 {code} 重复")
        group = _code(_req(item, "group", where), where)
        if group not in groups:
            raise ConfigError(f"{where} 缺陷组 {group} 未在 groups 里定义")
        severity = str(item.get("severity", "major"))
        if severity not in ("major", "minor"):
            raise ConfigError(f"{where} severity 只能是 major/minor，当前 {severity!r}")
        disposition = str(item.get("disposition", "rework"))
        if disposition not in ("rework", "scrap", "concession"):
            raise ConfigError(
                f"{where} disposition 只能是 rework/scrap/concession，当前 {disposition!r}"
            )
        codes[code] = DefectCode(
            code=code,
            name=str(_req(item, "name", where)),
            name_en=str(item.get("name_en", "")),
            group=group,
            severity=severity,
            processes=tuple(str(p) for p in item.get("processes") or ()),
            disposition=disposition,
        )
    if not codes:
        raise ConfigError("mock_defect_codes.codes 不能为空")
    return codes, groups


def _parse_causes(raw: dict[str, Any]) -> tuple[tuple[DowntimeCause, ...], dict[str, str]]:
    groups: dict[str, str] = {}
    for i, item in enumerate(_req(raw, "groups", "mock_downtime_causes")):
        where = f"mock_downtime_causes.groups[{i}]"
        code = _code(_req(item, "code", where), where)
        groups[code] = str(_req(item, "name", where))
    out: list[DowntimeCause] = []
    seen: set[str] = set()
    for i, item in enumerate(_req(raw, "causes", "mock_downtime_causes")):
        where = f"mock_downtime_causes.causes[{i}]"
        code = _code(_req(item, "code", where), where)
        if code in seen:
            raise ConfigError(f"{where} 根因码 {code} 重复")
        seen.add(code)
        group = _code(_req(item, "group", where), where)
        if group not in groups:
            raise ConfigError(f"{where} 根因组 {group} 未在 groups 里定义")
        lo, hi = item.get("mttr_minutes", [5, 30])
        if not (0 < float(lo) <= float(hi)):
            raise ConfigError(f"{where} mttr_minutes 必须 0 < lo <= hi，当前 {item.get('mttr_minutes')!r}")
        weight = float(item.get("weight", 1))
        if weight <= 0:
            raise ConfigError(f"{where} weight 必须 > 0")
        out.append(
            DowntimeCause(
                code=code,
                name=str(_req(item, "name", where)),
                name_en=str(item.get("name_en", "")),
                group=group,
                level=str(item.get("level", "warn")),
                mttr_minutes=(float(lo), float(hi)),
                weight=weight,
                stations=tuple(str(s) for s in item.get("stations") or ()),
                owner=str(item.get("owner", "")),
            )
        )
    if not out:
        raise ConfigError("mock_downtime_causes.causes 不能为空")
    return tuple(out), groups


def load_config(path: Path | str = CONFIG_PATH) -> LineConfig:
    """读取并校验配置，任何不闭环都抛 :class:`ConfigError`。"""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:  # pragma: no cover - 部署错误
        raise ConfigError(f"配置文件不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path.name} 不是合法 JSON：{exc}") from exc

    meta = _req(raw, "meta", "mock_line_config")
    window = _req(raw, "window", "mock_line_config")
    days = int(_req(window, "days", "window"))
    packs_per_day = int(_req(window, "packs_per_day", "window"))
    if days <= 0 or packs_per_day <= 0:
        raise ConfigError("window.days / window.packs_per_day 必须 > 0")

    shifts: list[Shift] = []
    for i, item in enumerate(_req(raw, "shifts", "mock_line_config")):
        where = f"shifts[{i}]"
        shifts.append(
            Shift(
                code=_code(_req(item, "code", where), where),
                name=str(_req(item, "name", where)),
                start_minute=int(_req(item, "start_minute", where)),
                end_minute=int(_req(item, "end_minute", where)),
                operator_prefix=str(item.get("operator_prefix", "")),
            )
        )
    shifts.sort(key=lambda s: s.start_minute)
    for prev, cur in zip(shifts, shifts[1:]):
        if cur.start_minute < prev.end_minute:
            raise ConfigError(f"shifts 重叠：{prev.code} 与 {cur.code}")
    if shifts[0].start_minute != 0 or shifts[-1].end_minute != DAY_MINUTES:
        raise ConfigError("shifts 必须首尾相接覆盖整个生产日（0..1440）")

    template = _req(raw, "day_template", "mock_line_config")
    work_minutes = _minutes(_req(template, "work_minutes", "day_template"), "day_template.work_minutes")
    break_minutes = _minutes(
        template.get("break_minutes", []), "day_template.break_minutes"
    ) if template.get("break_minutes") else ()
    for brk in break_minutes:
        for work in work_minutes:
            if brk[0] < work[1] and work[0] < brk[1]:
                raise ConfigError(f"day_template 休息区间 {brk!r} 与工作区间 {work!r} 重叠")

    cal_raw = _req(raw, "calendar", "mock_line_config")
    holidays = tuple(
        dt.date.fromisoformat(str(d)) for d in cal_raw.get("holidays") or ()
    )
    calendar = Calendar(
        rest_weekday=int(cal_raw.get("rest_weekday", 6)),
        rest_work_minutes=_minutes(
            cal_raw.get("rest_work_minutes", [[0, 240]]), "calendar.rest_work_minutes"
        ),
        stocktake_day_of_month=int(cal_raw.get("stocktake_day_of_month", 0) or 0),
        stocktake_work_minutes=_minutes(
            cal_raw.get("stocktake_work_minutes", [[0, DAY_MINUTES]]),
            "calendar.stocktake_work_minutes",
        ),
        holidays=holidays,
        holiday_work_minutes=_minutes(
            cal_raw.get("holiday_work_minutes", [[0, 240]]), "calendar.holiday_work_minutes"
        ),
        changeover_every_days=int(cal_raw.get("changeover_every_days", 0) or 0),
        changeover_minutes=float(cal_raw.get("changeover_minutes", 0) or 0),
    )

    products = _parse_products(_req(raw, "products", "mock_line_config"))

    routes: list[Route] = []
    for i, item in enumerate(_req(raw, "routes", "mock_line_config")):
        where = f"routes[{i}]"
        routes.append(
            Route(
                code=_code(_req(item, "code", where), where),
                name=str(_req(item, "name", where)),
                type=str(item.get("type", "PACK")),
                version=str(item.get("version", "V1.0")),
                production_code=str(item.get("production_code", "")),
                production_name=str(item.get("production_name", "")),
                product_type=str(item.get("product_type", "PACK")),
            )
        )
    route_codes = {r.code for r in routes}
    for p in products:
        if p.route_code not in route_codes:
            raise ConfigError(f"产品 {p.code} 引用的工艺路线 {p.route_code} 未定义")

    stations = _parse_stations(_req(raw, "stations", "mock_line_config"))

    takt_raw = _req(raw, "takt", "mock_line_config")
    takt = Takt(
        seconds=float(_req(takt_raw, "seconds", "takt")),
        sigma_log=float(takt_raw.get("sigma_log", 0.12)),
        min_factor=float(takt_raw.get("min_factor", 0.7)),
        max_factor=float(takt_raw.get("max_factor", 1.5)),
        bottleneck_station=_code(takt_raw.get("bottleneck_station", stations[-1].code), "takt"),
    )
    station_seconds = {st.code: st.seconds for st in stations}
    if takt.bottleneck_station not in station_seconds:
        raise ConfigError(f"takt.bottleneck_station {takt.bottleneck_station} 不是已定义工位")
    slowest = max(station_seconds.values())
    if slowest > takt.seconds + 1e-6:
        worst = max(station_seconds, key=lambda k: station_seconds[k])
        raise ConfigError(
            f"工位 {worst} 的工序总时长 {slowest:.1f}s 超过节拍 {takt.seconds:.1f}s，产线排不出来"
        )

    rel_raw = _req(raw, "reliability", "mock_line_config")
    reliability = Reliability(
        mtbf_minutes_start=float(rel_raw.get("mtbf_minutes_start", 300)),
        mtbf_minutes_full=float(rel_raw.get("mtbf_minutes_full", 720)),
        ramp_days=int(rel_raw.get("ramp_days", 10)),
        mttr_minutes_min=float(rel_raw.get("mttr_minutes_min", 6)),
        mttr_minutes_max=float(rel_raw.get("mttr_minutes_max", 45)),
        short_stop_rate=float(rel_raw.get("short_stop_rate", 0.05)),
        short_stop_minutes_min=float(rel_raw.get("short_stop_minutes_min", 1)),
        short_stop_minutes_max=float(rel_raw.get("short_stop_minutes_max", 3)),
        power_outage_per_week=float(rel_raw.get("power_outage_per_week", 0.5)),
        power_outage_minutes_min=float(rel_raw.get("power_outage_minutes_min", 12)),
        power_outage_minutes_max=float(rel_raw.get("power_outage_minutes_max", 40)),
    )

    q_raw = _req(raw, "quality", "mock_line_config")
    quality = Quality(
        scrap_share_of_ng=float(q_raw.get("scrap_share_of_ng", 0.15)),
        repair_queue_share_of_ng=float(q_raw.get("repair_queue_share_of_ng", 0.10)),
        rework_success=float(q_raw.get("rework_success", 0.74)),
        retest_share_of_ng=float(q_raw.get("retest_share_of_ng", 0.55)),
        max_attempts=int(q_raw.get("max_attempts", 2)),
        timeout_rate=float(q_raw.get("timeout_rate", 0.002)),
        incoming_lot_anomaly_day=int(q_raw.get("incoming_lot_anomaly_day", -1)),
        incoming_lot_anomaly_ng_multiplier=float(
            q_raw.get("incoming_lot_anomaly_ng_multiplier", 3.0)
        ),
    )
    for field_name in (
        "scrap_share_of_ng",
        "repair_queue_share_of_ng",
        "rework_success",
        "retest_share_of_ng",
        "timeout_rate",
    ):
        value = getattr(quality, field_name)
        if not 0 <= value < 1:
            raise ConfigError(f"quality.{field_name} 必须在 [0,1) 内，当前 {value}")

    suppliers = tuple(
        Supplier(
            code=_code(_req(item, "code", f"supplier[{i}]"), f"supplier[{i}]"),
            name=str(_req(item, "name", f"supplier[{i}]")),
            material_code=str(item.get("material_code", "")),
            material_name=str(item.get("material_name", "")),
            lot_prefix=str(item.get("lot_prefix", "")),
            share=float(item.get("share", 1)),
        )
        for i, item in enumerate(_req(raw, "supplier", "mock_line_config"))
    )
    if not suppliers:
        raise ConfigError("supplier 不能为空")
    sup_total = sum(s.share for s in suppliers)
    if abs(sup_total - 1.0) > 1e-6:
        raise ConfigError(f"supplier 的 share 之和必须为 1，当前 {sup_total:.6f}")

    materials = tuple(
        Material(
            code=str(_req(item, "code", f"materials[{i}]")),
            name=str(_req(item, "name", f"materials[{i}]")),
            type=str(item.get("type", "")),
            unit=str(item.get("unit", "PCS")),
            per_pack=float(item.get("per_pack", 1)),
        )
        for i, item in enumerate(_req(raw, "materials", "mock_line_config"))
    )

    operators = tuple(
        Operator(
            code=_code(_req(item, "code", f"operators[{i}]"), f"operators[{i}]"),
            name=str(_req(item, "name", f"operators[{i}]")),
            station=_code(_req(item, "station", f"operators[{i}]"), f"operators[{i}]"),
            shift=str(_req(item, "shift", f"operators[{i}]")),
        )
        for i, item in enumerate(_req(raw, "operators", "mock_line_config"))
    )
    station_codes = {st.code for st in stations}
    for op in operators:
        if op.station not in station_codes:
            raise ConfigError(f"操作工 {op.code} 的工位 {op.station} 未定义")
    for st in stations:
        for sh in shifts:
            if not any(o.station == st.code and o.shift == sh.code for o in operators):
                raise ConfigError(f"工位 {st.code} 的 {sh.code} 班没有操作工，工步会没有 OperatorCode")

    agv = tuple(
        Agv(
            code=_code(_req(item, "code", f"agv[{i}]"), f"agv[{i}]"),
            trolley=_code(_req(item, "trolley", f"agv[{i}]"), f"agv[{i}]"),
        )
        for i, item in enumerate(_req(raw, "agv", "mock_line_config"))
    )

    defects, defect_groups = _parse_defects(
        json.loads(DEFECT_PATH.read_text(encoding="utf-8"))
    )
    causes, cause_groups = _parse_causes(
        json.loads(DOWNTIME_PATH.read_text(encoding="utf-8"))
    )

    # 工序引用的缺陷码必须存在，且缺陷码声明的工序必须存在。
    all_process_codes = {p.code for p in _iter_processes(stations)}
    for pr in _iter_processes(stations):
        for code in pr.ng_codes:
            if code not in defects:
                raise ConfigError(f"工序 {pr.code} 引用了未定义的缺陷码 {code!r}")
    for d in defects.values():
        for code in d.processes:
            if code not in all_process_codes:
                raise ConfigError(f"缺陷码 {d.code} 引用了未定义的工序 {code!r}")

    return LineConfig(
        meta=dict(meta),
        days=days,
        packs_per_day=packs_per_day,
        end_at=str(window.get("end_at", "now")),
        shifts=tuple(shifts),
        work_minutes=work_minutes,
        break_minutes=break_minutes,
        break_names=tuple(str(n) for n in template.get("break_names") or ()),
        calendar=calendar,
        products=products,
        routes=tuple(routes),
        stations=stations,
        takt=takt,
        reliability=reliability,
        quality=quality,
        suppliers=suppliers,
        materials=materials,
        operators=operators,
        agv=agv,
        defects=defects,
        defect_groups=defect_groups,
        causes=causes,
        cause_groups=cause_groups,
        source=str(path),
    )


def _iter_processes(stations: Iterable[Station]) -> Iterator[Process]:
    for st in stations:
        yield from st.processes


# --------------------------------------------------------------------------- #
# 日历
# --------------------------------------------------------------------------- #
def day_kind(cfg: LineConfig, day: dt.date) -> str:
    """生产日类型：``holiday`` / ``stocktake`` / ``rest`` / ``normal``。

    优先级：节假日 > 盘点日 > 周日休息 > 正常。盘点日若同时是周日，按盘点日算
    （盘点要人，不能因为周日就跳过）。
    """
    if day in cfg.calendar.holidays:
        return "holiday"
    if cfg.calendar.stocktake_day_of_month and day.day == cfg.calendar.stocktake_day_of_month:
        return "stocktake"
    if day.weekday() == cfg.calendar.rest_weekday:
        return "rest"
    return "normal"


def work_windows(cfg: LineConfig, day: dt.date) -> tuple[tuple[int, int], ...]:
    """某生产日的工作区间（分钟偏移，相对当天 08:00）。"""
    kind = day_kind(cfg, day)
    if kind == "holiday":
        return cfg.calendar.holiday_work_minutes
    if kind == "stocktake":
        return cfg.calendar.stocktake_work_minutes
    if kind == "rest":
        return cfg.calendar.rest_work_minutes
    return cfg.work_minutes


def work_minutes_of(cfg: LineConfig, day: dt.date) -> int:
    """某生产日的**可用工作分钟数**（不含休息）。"""
    return sum(end - start for start, end in work_windows(cfg, day))


def shift_of(cfg: LineConfig, minute: int) -> Shift:
    """分钟偏移 → 班次。超出 0..1440 的先按生产日取模。"""
    m = minute % DAY_MINUTES
    for sh in cfg.shifts:
        if sh.contains(m):
            return sh
    return cfg.shifts[-1]


def day_anchor(day: dt.date) -> dt.datetime:
    """生产日的零点锚：当天 08:00。"""
    return dt.datetime.combine(day, dt.time(DAY_ANCHOR_HOUR, 0))


def day_serial(day: dt.date) -> int:
    """生产日在 ``Id`` 里的序号（相对 :data:`ID_EPOCH`，允许为负但本项目不会）。"""
    return (day - ID_EPOCH).days


def range_days(end: dt.datetime, days: int) -> list[dt.date]:
    """从 ``end`` 倒推 ``days`` 个生产日（含当天），按时间升序返回。"""
    last = (end - dt.timedelta(hours=DAY_ANCHOR_HOUR)).date()
    return [last - dt.timedelta(days=days - 1 - i) for i in range(days)]
