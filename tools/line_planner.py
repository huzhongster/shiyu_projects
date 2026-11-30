#!/usr/bin/env python3
"""把 :mod:`tools.line_model` 的静态产线模型展开成电池包的**完整生产旅程**。

本模块是纯计算层：不读数据库、不写文件、不 import pandas。输入是
:class:`tools.line_model.LineConfig`，输出是 :class:`LinePlan`：

* ``packs``   每个电池包从上线到下线（或报废 / 转返修区）的进站、工序、子工步、
  返修、复测时间线，以及电芯/模组谱系、物料批次、测量值；
* ``stops``   工位级停机事件（含人机料法环测动力七大根因、责任方、处置人）；
* ``calls``   安灯呼叫（物料/质量/设备/工艺）；
* ``work_orders`` 按生产日汇总的工单与产出。

时间轴约定
----------
生产日 ``day`` 的零点锚是**当天 08:00**（:func:`tools.line_model.day_anchor`），
一个生产日覆盖 ``[08:00, 次日 08:00)`` 共 1440 分钟，白班 0–720、夜班 720–1440。
日历由 ``work_windows()`` 决定：周日短班、25 号盘点、节假日、以及每天 4 段休息。

随机性
------
全部使用 ``random.Random``，按 ``seed`` + 生产日 + 序号派生，**同一 seed 与
同一 ``as_of`` 必然得到同一份数据**，因此 ``--top-up`` 可以幂等重算。
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
import random
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional, Sequence

from tools.line_model import (
    DefectCode,
    DowntimeCause,
    LineConfig,
    Operator,
    Process,
    Product,
    Station,
    day_anchor,
    day_kind,
    day_serial,
    range_days,
    shift_of,
    work_minutes_of,
    work_windows,
    DAY_MINUTES,
)


# --------------------------------------------------------------------------- #
# 枚举（与 Pack_RouteProcessLifeCycle / Pack_BatteryPackInfo 字典注释一一对应）
# --------------------------------------------------------------------------- #
PACK_IN_PROGRESS = 0   # PackStatus 0=生产中
PACK_FINISHED = 1      # PackStatus 1=完成下线
PACK_SCRAPPED = 2      # PackStatus 2=NG/报废
PACK_REWORKING = 3     # PackStatus 3=返修上线

STEP_RUNNING = 1       # Pack_RouteProcessLifeCycle.Status 1=进行中
STEP_DONE = 2          # 2=已完成

RESULT_OK = 1          # Result 1=OK
RESULT_NG = 2          # 2=NG
RESULT_SKIP = 3        # 3=跳过
RESULT_TIMEOUT = 4     # 4=超时

EXEC_NORMAL = 0        # ExecutionType 0=正常
EXEC_REWORK = 1        # 1=返修
EXEC_RETEST = 2        # 2=复测

LEVEL_PROCESS = 0      # StepLevel 0=顶层工序
LEVEL_STEP = 1         # 1=一级子工步

CALL_MATERIAL = 1
CALL_QUALITY = 2
CALL_EQUIPMENT = 3
CALL_PROCESS = 4

#: 每完成一件产品在该工位产生的「进站/出站」两条过站记录之间的运输时间（秒）
TRANSPORT_SECONDS = (45, 150)

#: 产能计算的安全系数：理论节拍上再留 5% 余量，保证末件不在休息/跨天处排队
CAPACITY_MARGIN = 1.05


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class CellSpec:
    """一颗电芯的谱系与来料检验数据。"""

    barcode: str
    seq: int
    supplier: str
    lot_no: str
    ocv: float          # 开路电压
    ir: float           # 交流内阻 mΩ
    capacity: float     # 容量 Ah
    weight: float       # 重量 g
    grade: str          # A / B


@dataclass(slots=True)
class ModuleSpec:
    """一个模组的谱系。"""

    barcode: str
    index: int
    name: str
    cells: list[CellSpec]
    ocv: float
    ir: float
    voltage: float
    weight: float


@dataclass(slots=True)
class StepRun:
    """一次工步执行（对应一条 ``Pack_RouteProcessLifeCycle``）。"""

    process: Process
    level: int
    start: dt.datetime
    end: Optional[dt.datetime]
    result: Optional[int]
    status: int
    attempt: int
    execution_type: int
    step_order: Optional[int]
    step_key: str
    order_title: str
    equipment_code: str
    station_code: str
    operator_code: str
    location: str
    ng_count: int = 0
    error_code: str = ""
    error_message: str = ""
    remark: str = ""
    measured: dict = field(default_factory=dict)
    defects: list[DefectCode] = field(default_factory=list)
    sub_steps: list["StepRun"] = field(default_factory=list)
    previous: Optional["StepRun"] = None
    module_index: int = 0

    @property
    def cycle_seconds(self) -> int:
        if self.end is None:
            return 0
        return int(round((self.end - self.start).total_seconds()))


@dataclass(slots=True)
class Visit:
    """一次进站（对应 ``Pack_StationCrossInfo`` 的两条记录）。"""

    station: Station
    index: int
    in_at: dt.datetime
    out_at: Optional[dt.datetime]
    steps: list[StepRun] = field(default_factory=list)
    agv_code: str = ""
    trolley_code: str = ""
    operator_code: str = ""

    @property
    def cycle_seconds(self) -> int:
        if self.out_at is None:
            return 0
        return int(round((self.out_at - self.in_at).total_seconds()))


@dataclass(slots=True)
class PackJourney:
    """一个电池包从上线到下线（或报废 / 转返修区）的全过程。"""

    code: str
    product: Product
    day: dt.date
    seq: int
    work_order_no: str
    release_at: dt.datetime
    visits: list[Visit] = field(default_factory=list)
    modules: list[ModuleSpec] = field(default_factory=list)
    lots: dict[str, str] = field(default_factory=dict)
    run_code: str = ""
    serial_no: str = ""
    recipe: str = ""
    program: str = ""
    pack_status: int = PACK_IN_PROGRESS
    end_at: Optional[dt.datetime] = None
    scrap_at: Optional[dt.datetime] = None
    repair_area: bool = False
    anomaly_lot: bool = False
    label_code: str = ""
    box_code: str = ""

    # -- 派生视图 ---------------------------------------------------------- #
    @property
    def steps(self) -> list[StepRun]:
        return [s for v in self.visits for s in v.steps]

    def all_steps(self) -> Iterator[StepRun]:
        for visit in self.visits:
            for step in visit.steps:
                yield step
                for sub in step.sub_steps:
                    yield sub

    @property
    def top_steps(self) -> list[StepRun]:
        return [s for v in self.visits for s in v.steps if s.level == LEVEL_PROCESS]

    @property
    def finish_at(self) -> Optional[dt.datetime]:
        """最后一个工序的结束时间（未完成的包返回 ``None``）。"""
        for visit in reversed(self.visits):
            for step in reversed(visit.steps):
                if step.end is not None:
                    return step.end
        return None

    @property
    def cycle_seconds(self) -> int:
        end = self.finish_at
        if end is None:
            return 0
        return int(round((end - self.release_at).total_seconds()))


@dataclass(slots=True)
class StopEvent:
    """工位/设备停机事件。"""

    cause: DowntimeCause
    station_code: str
    equipment_code: str
    start: dt.datetime
    end: dt.datetime
    operator_code: str
    day: dt.date

    @property
    def minutes(self) -> float:
        return round((self.end - self.start).total_seconds() / 60.0, 1)


@dataclass(slots=True)
class CallEvent:
    """安灯呼叫。"""

    call_type: int
    station_code: str
    equipment_code: str
    call_at: dt.datetime
    respond_at: Optional[dt.datetime]
    close_at: Optional[dt.datetime]
    operator_code: str
    responder_code: str
    reason: str
    pack_code: str = ""


@dataclass(slots=True)
class DayPlan:
    """一个生产日的产量与日历快照。"""

    day: dt.date
    kind: str
    work_minutes: int
    capacity: int
    target: int
    anomaly: bool = False
    released: int = 0
    finished: int = 0
    scrapped: int = 0
    work_order_no: str = ""
    required_qty: int = 0
    produced_qty: int = 0
    ng_qty: int = 0

    @property
    def yield_rate(self) -> float:
        if not self.produced_qty:
            return 0.0
        return round(1 - self.ng_qty / self.produced_qty, 4)


@dataclass(slots=True)
class LinePlan:
    """整份计划，供 ``line_rows`` / 校验脚本消费。"""

    cfg: LineConfig
    as_of: dt.datetime
    days: list[dt.date]
    day_plans: list[DayPlan]
    packs: list[PackJourney]
    stops: list[StopEvent]
    calls: list[CallEvent]

    # -- 汇总 -------------------------------------------------------------- #
    @property
    def day_index(self) -> dict[dt.date, DayPlan]:
        return {d.day: d for d in self.day_plans}

    @property
    def total_work_minutes(self) -> int:
        return sum(d.work_minutes for d in self.day_plans)

    def packs_of(self, day: dt.date) -> list[PackJourney]:
        return [p for p in self.packs if p.day == day]

    def stops_of(self, day: dt.date) -> list[StopEvent]:
        return [s for s in self.stops if s.day == day]

    def stats(self) -> dict:
        """供 CLI / 校验打印的概要。"""
        total = len(self.packs)
        status: dict[int, int] = {}
        for pack in self.packs:
            status[pack.pack_status] = status.get(pack.pack_status, 0) + 1
        steps = sum(len(p.top_steps) for p in self.packs)
        lead = [p.cycle_seconds for p in self.packs if p.cycle_seconds]
        inline = [
            sum(v.cycle_seconds for v in p.visits) for p in self.packs if p.visits
        ]
        downtime = sum(s.minutes for s in self.stops)
        return {
            "days": len(self.days),
            "work_minutes": self.total_work_minutes,
            "packs": total,
            "pack_status": status,
            "top_steps": steps,
            "scrap_rate": round(status.get(PACK_SCRAPPED, 0) / total, 4) if total else 0,
            "avg_inline_minutes": round(sum(inline) / len(inline) / 60, 1) if inline else 0,
            "avg_lead_minutes": round(sum(lead) / len(lead) / 60, 1) if lead else 0,
            "downtime_minutes": round(downtime, 1),
            "stop_count": len(self.stops),
            "calls": len(self.calls),
            "per_day": round(total / len(self.days), 2) if self.days else 0,
        }


# --------------------------------------------------------------------------- #
# 时间轴工具
# --------------------------------------------------------------------------- #
def _merge(intervals: Iterable[tuple[dt.datetime, dt.datetime]]) -> list[tuple[dt.datetime, dt.datetime]]:
    out: list[list[dt.datetime]] = []
    for lo, hi in sorted(intervals):
        if hi <= lo:
            continue
        if out and lo <= out[-1][1]:
            if hi > out[-1][1]:
                out[-1][1] = hi
        else:
            out.append([lo, hi])
    return [(a, b) for a, b in out]


def _complement(
    intervals: Sequence[tuple[dt.datetime, dt.datetime]],
    lo: dt.datetime,
    hi: dt.datetime,
) -> list[tuple[dt.datetime, dt.datetime]]:
    out: list[tuple[dt.datetime, dt.datetime]] = []
    cursor = lo
    for start, end in intervals:
        if start > cursor:
            out.append((cursor, min(start, hi)))
        cursor = max(cursor, end)
        if cursor >= hi:
            break
    if cursor < hi:
        out.append((cursor, hi))
    return [(a, b) for a, b in out if b > a]


class BlockedTime:
    """「这个时刻设备不可用」的并集查询器。

    每个工位一份：``休息 + 夜间 + 该工位停机`` 的合并区间。查询是
    ``O(log n)``，因为区间按起点排序后用 ``bisect`` 定位。
    """

    def __init__(self, blocked: list[tuple[dt.datetime, dt.datetime]]) -> None:
        self._ivs = blocked
        self._starts = [a for a, _ in blocked]

    def next_available(self, moment: dt.datetime) -> dt.datetime:
        current = moment
        for _ in range(64):
            idx = bisect.bisect_right(self._starts, current) - 1
            if idx >= 0:
                start, end = self._ivs[idx]
                if start <= current < end:
                    current = end
                    continue
            return current
        return current

    def is_blocked(self, moment: dt.datetime) -> bool:
        idx = bisect.bisect_right(self._starts, moment) - 1
        if idx < 0:
            return False
        start, end = self._ivs[idx]
        return start <= moment < end

    def next_fit(self, moment: dt.datetime, seconds: float) -> dt.datetime:
        """找一个能整段装下 ``seconds`` 秒的最早可用时刻。

        只判断「开始时刻没被占」还不够：一段 700s 的工序如果从休息前 2 分钟
        开始，会跨休息继续加工，与「设备停机」的语义矛盾。这里保证整段落在
        同一个可工作区间内。
        """
        span = dt.timedelta(seconds=seconds)
        current = self.next_available(moment)
        for _ in range(64):
            idx = bisect.bisect_right(self._starts, current) - 1
            if idx + 1 >= len(self._ivs):
                return current
            boundary = self._ivs[idx + 1][0]
            if current + span <= boundary:
                return current
            current = self.next_available(boundary)
        return current


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth 采样；``lam`` 较大时退化为正态近似（避免长循环）。"""
    if lam <= 0:
        return 0
    if lam > 32:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    limit = math.exp(-lam)
    k = 0
    p = 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= limit:
            return k - 1


def _weighted_choice(rng: random.Random, items: Sequence, weights: Sequence[float]):
    total = sum(weights)
    if total <= 0:
        return rng.choice(list(items))
    r = rng.random() * total
    acc = 0.0
    for item, weight in zip(items, weights):
        acc += weight
        if r <= acc:
            return item
    return items[-1]


# --------------------------------------------------------------------------- #
# 计划器
# --------------------------------------------------------------------------- #
class LinePlanner:
    """把产线模型跑成一份 :class:`LinePlan`。

    参数
    ----
    cfg
        已校验的 :class:`~tools.line_model.LineConfig`。
    as_of
        数据截止时刻，默认取当前时间（秒级）。所有事件都不会晚于它。
    seed
        随机种子；相同 seed + 相同 as_of ⇒ 完全相同的计划。
    """

    def __init__(
        self,
        cfg: LineConfig,
        as_of: Optional[dt.datetime] = None,
        seed: int = 20261125,
    ) -> None:
        self.cfg = cfg
        self.as_of = (as_of or dt.datetime.now()).replace(microsecond=0)
        self.seed = seed
        self.days = range_days(self.as_of, cfg.days)
        self.stops: list[StopEvent] = []
        self.calls: list[CallEvent] = []
        self.packs: list[PackJourney] = []
        self.day_plans: list[DayPlan] = []
        self._station_free: dict[str, Optional[dt.datetime]] = {s.code: None for s in cfg.stations}
        self._blocked: dict[str, BlockedTime] = {}
        self._cell_seq = 0
        self._lots: dict[tuple[dt.date, str], str] = {}
        self._build_calendar()

    # -- 日历与停机 -------------------------------------------------------- #
    def _build_calendar(self) -> None:
        cfg = self.cfg
        work: list[tuple[dt.datetime, dt.datetime]] = []
        self._day_windows: dict[dt.date, list[tuple[dt.datetime, dt.datetime]]] = {}
        for day in self.days:
            anchor = day_anchor(day)
            windows = [
                (anchor + dt.timedelta(minutes=lo), anchor + dt.timedelta(minutes=hi))
                for lo, hi in work_windows(cfg, day)
            ]
            self._day_windows[day] = windows
            work.extend(windows)
        work = _merge(work)
        self._work = work
        if not work:
            raise RuntimeError("日历里没有任何工作区间，请检查 mock_line_config.json")
        lo = work[0][0]
        hi = work[-1][1]
        self._span = (lo, hi)
        gaps = _complement(work, lo, hi)
        self._idle = gaps

        self._generate_stops()
        for station in cfg.stations:
            own = [
                (s.start, s.end)
                for s in self.stops
                if s.station_code == station.code and s.end < hi and s.start >= lo
            ]
            self._blocked[station.code] = BlockedTime(_merge(gaps + own))

    def _generate_stops(self) -> None:
        cfg = self.cfg
        rel = cfg.reliability
        for offset, day in enumerate(self.days):
            rng = random.Random(f"{self.seed}:stops:{day.isoformat()}")
            windows = self._day_windows[day]
            total_min = sum((e - s).total_seconds() for s, e in windows) / 60.0
            if total_min <= 0:
                continue
            ramp = min(1.0, offset / max(1, rel.ramp_days))
            mtbf = rel.mtbf_minutes_start + (rel.mtbf_minutes_full - rel.mtbf_minutes_start) * ramp
            shared: list[tuple[dt.datetime, dt.datetime, DowntimeCause]] = []

            # 全厂停电/跳闸：所有工位同时停
            if rng.random() < rel.power_outage_per_week / 7.0:
                cause = self._cause_by_code("PWR_OUTAGE")
                if cause is not None:
                    minutes = rng.uniform(rel.power_outage_minutes_min, rel.power_outage_minutes_max)
                    start = self._random_moment(rng, windows)
                    shared.append((start, start + dt.timedelta(minutes=minutes), cause))

            # 换型：班次开头所有工位一起停
            every = cfg.calendar.changeover_every_days
            if every and day_serial(day) % every == 0:
                cause = self._cause_by_code("MET_CHANGEOVER")
                if cause is not None:
                    start = windows[0][0]
                    shared.append(
                        (
                            start,
                            start + dt.timedelta(minutes=cfg.calendar.changeover_minutes),
                            cause,
                        )
                    )

            for station in cfg.stations:
                candidates = [c for c in cfg.causes_for(station.code) if c.weight > 0]
                if not candidates:
                    continue
                weights = [c.weight for c in candidates]
                count = _poisson(rng, total_min / max(30.0, mtbf))
                for _ in range(count):
                    cause = _weighted_choice(rng, candidates, weights)
                    minutes = rng.uniform(*cause.mttr_minutes)
                    start = self._random_moment(rng, windows)
                    self.stops.append(
                        StopEvent(
                            cause=cause,
                            station_code=station.code,
                            equipment_code=self._equipment_for(station, cause, rng),
                            start=start,
                            end=start + dt.timedelta(minutes=minutes),
                            operator_code=self._operator_code(station.code, start, rng),
                            day=day,
                        )
                    )
                    self._maybe_call(station, cause, start, minutes, rng)
                # 短停（1–3 分钟），不计入 5 分钟以上的停机代理指标
                short = _poisson(rng, total_min / 60.0 * rel.short_stop_rate)
                for _ in range(short):
                    cause = _weighted_choice(rng, candidates, weights)
                    minutes = rng.uniform(rel.short_stop_minutes_min, rel.short_stop_minutes_max)
                    start = self._random_moment(rng, windows)
                    self.stops.append(
                        StopEvent(
                            cause=cause,
                            station_code=station.code,
                            equipment_code=self._equipment_for(station, cause, rng),
                            start=start,
                            end=start + dt.timedelta(minutes=minutes),
                            operator_code=self._operator_code(station.code, start, rng),
                            day=day,
                        )
                    )

            for start, end, cause in shared:
                for station in cfg.stations:
                    self.stops.append(
                        StopEvent(
                            cause=cause,
                            station_code=station.code,
                            equipment_code=self._equipment_for(station, cause, rng),
                            start=start,
                            end=end,
                            operator_code=self._operator_code(station.code, start, rng),
                            day=day,
                        )
                    )
                    self._maybe_call(station, cause, start, (end - start).total_seconds() / 60, rng)

        self.stops.sort(key=lambda s: s.start)

    def _cause_by_code(self, code: str) -> Optional[DowntimeCause]:
        for cause in self.cfg.causes:
            if cause.code == code:
                return cause
        return None

    @staticmethod
    def _random_moment(rng: random.Random, windows: Sequence[tuple[dt.datetime, dt.datetime]]) -> dt.datetime:
        lengths = [(e - s).total_seconds() for s, e in windows]
        total = sum(lengths)
        pick = rng.random() * total
        acc = 0.0
        for (start, _), length in zip(windows, lengths):
            if acc + length >= pick:
                return start + dt.timedelta(seconds=pick - acc)
            acc += length
        return windows[-1][1] - dt.timedelta(minutes=5)

    @staticmethod
    def _equipment_for(station: Station, cause: DowntimeCause, rng: random.Random) -> str:
        keyword = cause.code.split("_", 1)[-1]
        match = [e for e in station.equipment if keyword and keyword.lower() in e.name.lower()]
        pool = match or list(station.equipment)
        return pool[rng.randrange(len(pool))].code

    def _operator_code(self, station_code: str, moment: dt.datetime, rng: random.Random) -> str:
        anchor = day_anchor((moment - dt.timedelta(hours=8)).date())
        minute = int((moment - anchor).total_seconds() // 60) % DAY_MINUTES
        shift = shift_of(self.cfg, minute)
        pool = self.cfg.operators_of(station_code, shift.name)
        if not pool:
            pool = tuple(o for o in self.cfg.operators if o.station == station_code)
        return pool[rng.randrange(len(pool))].code if pool else ""

    def _maybe_call(
        self,
        station: Station,
        cause: DowntimeCause,
        start: dt.datetime,
        minutes: float,
        rng: random.Random,
    ) -> None:
        mapping = {
            "MAT": CALL_MATERIAL,
            "MAC": CALL_EQUIPMENT,
            "PWR": CALL_EQUIPMENT,
            "MEA": CALL_EQUIPMENT,
            "ENV": CALL_PROCESS,
            "MET": CALL_PROCESS,
            "MAN": CALL_QUALITY,
        }
        call_type = mapping.get(cause.group)
        if call_type is None or minutes < 4:
            return
        respond = start + dt.timedelta(minutes=rng.uniform(1.0, min(8.0, minutes)))
        close = start + dt.timedelta(minutes=minutes)
        self.calls.append(
            CallEvent(
                call_type=call_type,
                station_code=station.code,
                equipment_code=self._equipment_for(station, cause, rng),
                call_at=start,
                respond_at=respond,
                close_at=close,
                operator_code=self._operator_code(station.code, start, rng),
                responder_code=self._responder(call_type, rng),
                reason=cause.name,
            )
        )

    def _responder(self, call_type: int, rng: random.Random) -> str:
        pools = {
            CALL_MATERIAL: ["EM2001", "EM2002"],
            CALL_QUALITY: ["QE3001", "QE3002"],
            CALL_EQUIPMENT: ["ME4001", "ME4002"],
            CALL_PROCESS: ["PE5001", "PE5002"],
        }
        pool = pools.get(call_type, ["EM2001"])
        return pool[rng.randrange(len(pool))]

    # -- 物料批次 ---------------------------------------------------------- #
    def _lot(self, material_code: str, day: dt.date, rng: random.Random) -> str:
        key = (day, material_code)
        if key not in self._lots:
            self._lots[key] = f"{material_code[-6:]}-{day:%y%m%d}-{(day_serial(day) % 9) + 1:02d}"
        return self._lots[key]

    def _pick_supplier(self, rng: random.Random):
        return _weighted_choice(rng, self.cfg.suppliers, [s.share for s in self.cfg.suppliers])

    # -- 电芯 / 模组 ------------------------------------------------------- #
    def _make_modules(
        self,
        pack_code: str,
        product: Product,
        day: dt.date,
        rng: random.Random,
        anomaly: bool = False,
    ) -> list[ModuleSpec]:
        modules: list[ModuleSpec] = []
        for index in range(1, product.modules + 1):
            module_code = f"{pack_code}-M{index:02d}"
            cells: list[CellSpec] = []
            for slot in range(1, product.cells_per_module + 1):
                self._cell_seq += 1
                supplier = self._pick_supplier(rng)
                cell = CellSpec(
                    barcode=f"{supplier.code}{day:%y%m%d}{self._cell_seq:07d}",
                    seq=self._cell_seq,
                    supplier=supplier.code,
                    lot_no=self._lot(supplier.material_code, day, rng),
                    ocv=round(rng.gauss(3.298, 0.006), 4),
                    ir=round(max(0.15, rng.gauss(0.62, 0.05)), 3),
                    capacity=round(rng.gauss(100.4, 0.7), 2),
                    weight=round(rng.gauss(1980.0, 12.0), 1),
                    grade="A",
                )
                if anomaly and rng.random() < 0.06:
                    cell.grade = "B"
                    cell.ocv = round(cell.ocv - rng.uniform(0.02, 0.06), 4)
                cells.append(cell)
            ocv = round(sum(c.ocv for c in cells) / len(cells), 4)
            if anomaly and rng.random() < 0.25:
                ocv = round(ocv - rng.uniform(0.004, 0.015), 4)
            modules.append(
                ModuleSpec(
                    barcode=module_code,
                    index=index,
                    name=f"模组{index}",
                    cells=cells,
                    ocv=ocv,
                    ir=round(rng.gauss(0.58, 0.03), 3),
                    voltage=round(ocv * product.cell_series, 3),
                    weight=round(sum(c.weight for c in cells) / 1000.0, 2),
                )
            )
        return modules

    # -- 测量值 ------------------------------------------------------------ #
    def _measure(self, process: Process, rng: random.Random, ng: bool) -> dict:
        """为工序/子工步生成测量值；``ng=True`` 时把主参数推出规格。"""
        code = process.code
        if code in {"P210"}:  # 拧紧
            torque = rng.gauss(9.4, 0.35)
            angle = rng.gauss(92.0, 4.0)
            if ng:
                torque = rng.uniform(4.5, 6.9)
            return {"torque": round(torque, 2), "angle": round(angle, 1)}
        if code in {"P120"}:  # 涂胶
            weight = rng.gauss(2.4, 0.18)
            if ng:
                weight = rng.uniform(0.6, 1.4)
            return {
                "glue_weight": round(weight, 3),
                "glue_width": round(rng.gauss(12.0, 0.6), 2),
                "glue_height": round(rng.gauss(4.2, 0.25), 2),
                "glue_ratio": round(rng.gauss(1.02, 0.03), 3),
            }
        if code == "P140":  # 激光焊
            width = rng.gauss(1.25, 0.06)
            if ng:
                width = rng.uniform(0.55, 0.75)
            return {
                "weld_width": round(width, 3),
                "weld_power": round(rng.gauss(2.85, 0.1), 3),
                "weld_speed": round(rng.gauss(95.0, 3.0), 1),
                "weld_depth": round(rng.gauss(0.92, 0.04), 3),
                "protect_gas": round(rng.gauss(18.0, 0.6), 1),
            }
        if code == "P240":  # 气密
            leak = rng.gauss(0.9, 0.35)
            if ng:
                leak = rng.uniform(6.0, 24.0)
            return {
                "pressure": round(rng.gauss(30.0, 0.4), 2),
                "leak": round(max(0.05, leak), 2),
                "operate": round(rng.gauss(238.0, 6.0), 1),
            }
        if code == "P310":  # 绝缘耐压
            resistance = rng.gauss(120.0, 12.0)
            if ng:
                resistance = rng.uniform(18.0, 48.0)
            return {
                "resistance": round(max(5.0, resistance), 1),
                "voltage": 3000.0,
                "leakage": round(rng.gauss(0.42, 0.06), 3),
            }
        if code == "P320":  # DCR
            dcr = rng.gauss(18.6, 0.5)
            if ng:
                dcr = rng.uniform(21.5, 25.0)
            return {"dcr": round(dcr, 3), "voltage": round(rng.gauss(52.4, 0.2), 2)}
        if code == "P330":  # 容量
            capacity = rng.gauss(100.6, 0.9)
            if ng:
                capacity = rng.uniform(92.0, 96.0)
            return {
                "capacity": round(capacity, 2),
                "energy": round(capacity * 0.0524, 3),
                "resistance": round(rng.gauss(18.8, 0.6), 3),
            }
        if code == "P350":  # OCV 复测
            ocv = rng.gauss(3.297, 0.005)
            if ng:
                ocv = rng.uniform(3.240, 3.265)
            return {"ocv": round(ocv, 4), "ir": round(rng.gauss(0.6, 0.04), 3)}
        if code == "P220":  # 称重
            weight = rng.gauss(128.6, 0.9)
            if ng:
                weight = rng.uniform(133.0, 137.0)
            return {"weight": round(weight, 2)}
        if code == "P110":  # 水冷板清洗
            return {
                "pressure": round(rng.gauss(4.2, 0.2), 2),
                "flow": round(rng.gauss(18.0, 0.8), 2),
                "temperature": round(rng.gauss(48.0, 1.5), 1),
                "duration": round(rng.uniform(110.0, 125.0), 1),
            }
        if code == "P030":  # 极柱寻址
            return {
                "offset_x": round(rng.gauss(0.0, 0.08), 3),
                "offset_y": round(rng.gauss(0.0, 0.08), 3),
                "angle": round(rng.gauss(0.0, 0.05), 3),
            }
        if code == "P040":  # 极柱清洗
            return {
                "clean_level": round(rng.gauss(9.4, 0.3), 2),
                "residue": round(max(0.0, rng.gauss(1.6, 0.7)), 2),
            }
        if code == "P360":  # EOL
            return {
                "voltage": round(rng.gauss(52.4, 0.25), 2),
                "resistance": round(rng.gauss(18.7, 0.6), 3),
                "soc": round(rng.gauss(48.5, 1.2), 1),
            }
        return {}

    # -- 采样判定 ---------------------------------------------------------- #
    def _sampled(self, day: dt.date, seq: int, every: int) -> bool:
        if every <= 1:
            return True
        return (day_serial(day) + seq) % every == 0

    # -- 单包仿真 ---------------------------------------------------------- #
    def _simulate_pack(
        self,
        day: dt.date,
        seq: int,
        release: dt.datetime,
        anomaly: bool,
    ) -> PackJourney:
        cfg = self.cfg
        rng = random.Random(f"{self.seed}:pack:{day.isoformat()}:{seq}")
        product = _weighted_choice(rng, cfg.products, [p.share for p in cfg.products])
        route = cfg.route(product.route_code)
        work_order_no = f"WO-{day:%Y%m%d}-01"
        code = f"{product.code}-{day:%y%m%d}-{seq:04d}"
        pack = PackJourney(
            code=code,
            product=product,
            day=day,
            seq=seq,
            work_order_no=work_order_no,
            release_at=release,
            run_code=f"RUN-{day:%y%m%d}-{seq:04d}",
            serial_no=f"SN{day:%y%m%d}{seq:05d}",
            recipe=product.recipe_code,
            program=product.program_no,
            anomaly_lot=anomaly,
            box_code=f"BOX-{day:%y%m%d}-{seq:04d}",
            label_code=f"LBL{day:%y%m%d}{seq:05d}",
        )
        pack.modules = self._make_modules(code, product, day, rng, anomaly)
        for material in cfg.materials:
            pack.lots[material.code] = self._lot(material.code, day, rng)

        ready = release
        ng_multiplier = cfg.quality.incoming_lot_anomaly_ng_multiplier if anomaly else 1.0
        stop_pack = False

        for station_index, station in enumerate(cfg.stations):
            if stop_pack:
                break
            free = self._station_free[station.code]
            ready = max(ready, free) if free else ready
            # 整站加工时长（含抖动余量）必须落在同一个可工作区间里
            arrive = self._blocked[station.code].next_fit(
                ready, station.seconds * 1.2 + 120
            )
            visit = Visit(
                station=station,
                index=station_index + 1,
                in_at=arrive,
                out_at=None,
                agv_code=cfg.agv[(seq + station_index) % len(cfg.agv)].code,
                trolley_code=cfg.agv[(seq + station_index) % len(cfg.agv)].trolley,
                operator_code=self._operator_code(station.code, arrive, rng),
            )
            station_factor = min(1.20, max(0.85, math.exp(rng.gauss(0.0, 0.055))))
            cursor = arrive
            previous_step: Optional[StepRun] = None

            for process in station.processes:
                if process.sample_every > 1 and not self._sampled(day, seq, process.sample_every):
                    skip = StepRun(
                        process=process,
                        level=LEVEL_PROCESS,
                        start=cursor,
                        end=cursor,
                        result=RESULT_SKIP,
                        status=STEP_DONE,
                        attempt=1,
                        execution_type=EXEC_NORMAL,
                        step_order=process.sort,
                        step_key=f"PROCESS_{process.code}",
                        order_title=f"{process.sort}",
                        equipment_code=process.equipment,
                        station_code=station.code,
                        operator_code=visit.operator_code,
                        location=station.code,
                        remark="按抽样频次跳过",
                    )
                    visit.steps.append(skip)
                    continue

                factor = station_factor * math.exp(rng.gauss(0.0, 0.03))
                duration = max(20.0, process.seconds * factor)
                start_at = self._blocked[station.code].next_fit(cursor, duration)
                step = StepRun(
                    process=process,
                    level=LEVEL_PROCESS,
                    start=start_at,
                    end=start_at + dt.timedelta(seconds=duration),
                    result=RESULT_OK,
                    status=STEP_DONE,
                    attempt=1,
                    execution_type=EXEC_NORMAL,
                    step_order=process.sort,
                    step_key=f"PROCESS_{process.code}",
                    order_title=f"{process.sort}",
                    equipment_code=process.equipment,
                    station_code=station.code,
                    operator_code=visit.operator_code,
                    location=station.code,
                )
                self._fill_sub_steps(step, rng, duration)
                self._judge(step, rng, ng_multiplier)
                cursor = step.end

                # 返修 / 复测附加工步
                if step.result == RESULT_NG:
                    terminal = self._terminal_decision(step, rng)
                    if terminal is None:
                        extra = self._rework_step(step, rng, cursor)
                        visit.steps.append(step)
                        visit.steps.append(extra)
                        cursor = extra.end
                        # 终检类工序返修合格后补写复测记录
                        if step.process.process_type == 2 and rng.random() < cfg.quality.retest_share_of_ng:
                            retest = self._retest_step(step, rng, cursor)
                            visit.steps.append(retest)
                            cursor = retest.end
                        continue
                    if terminal == PACK_SCRAPPED:
                        step.remark = "报废下线"
                        visit.steps.append(step)
                        pack.scrap_at = step.end
                        pack.pack_status = PACK_SCRAPPED
                        stop_pack = True
                        cursor = step.end
                        break
                    if terminal == "repair":
                        step.remark = "转返修区待修"
                        visit.steps.append(step)
                        pack.repair_area = True
                        # 一部分作为「在制」留在返修区排队，一部分作为「返修上线」
                        pack.pack_status = (
                            PACK_IN_PROGRESS if rng.random() < 0.6 else PACK_REWORKING
                        )
                        stop_pack = True
                        cursor = step.end
                        break
                    # 让步接收
                    step.remark = "让步接收放行"
                elif step.result == RESULT_TIMEOUT:
                    step.remark = "工序超时放行"

                visit.steps.append(step)

            if visit.steps:
                visit.out_at = visit.steps[-1].end
                self._station_free[station.code] = visit.out_at
            pack.visits.append(visit)
            ready = (visit.out_at or arrive) + dt.timedelta(
                seconds=rng.uniform(*TRANSPORT_SECONDS)
            )

        if pack.pack_status not in (PACK_SCRAPPED,) and not pack.repair_area:
            pack.pack_status = PACK_FINISHED
        return pack

    def _fill_sub_steps(self, step: StepRun, rng: random.Random, duration: float) -> None:
        sub = step.process.sub
        if sub is None:
            return
        weights = [sub.seconds for _ in range(sub.count)]
        total_weight = sum(weights) or 1.0
        remaining = duration
        for index in range(1, sub.count + 1):
            if index == sub.count:
                child_duration = max(5.0, remaining)
            else:
                share = weights[index - 1] / total_weight
                child_duration = max(5.0, duration * share * math.exp(rng.gauss(0.0, 0.05)))
                remaining -= child_duration
            child = StepRun(
                process=step.process,
                level=LEVEL_STEP,
                start=None,  # 稍后统一排布
                end=None,
                result=RESULT_OK,
                status=STEP_DONE,
                attempt=1,
                execution_type=EXEC_NORMAL,
                step_order=index,
                step_key=f"POSITION_{index:02d}",
                order_title=f"{step.process.sort}.{index}",
                equipment_code=step.equipment_code,
                station_code=step.station_code,
                operator_code=step.operator_code,
                location=f"{step.station_code}-P{index:02d}",
                measured=self._measure(step.process, rng, False),
            )
            child.remark = ""
            child.measured["_duration"] = child_duration
            step.sub_steps.append(child)
        cursor = step.start
        for child in step.sub_steps:
            seconds = child.measured.pop("_duration")
            child.start = cursor
            child.end = cursor + dt.timedelta(seconds=seconds)
            cursor = child.end

    def _judge(self, step: StepRun, rng: random.Random, multiplier: float) -> None:
        """决定工序结果：OK / NG / 超时，并把 NG 落到某个子工步上。"""
        cfg = self.cfg
        process = step.process
        if rng.random() < cfg.quality.timeout_rate:
            step.result = RESULT_TIMEOUT
            return
        if rng.random() >= process.ng_rate * multiplier:
            self._attach_measurements(step, rng, ng=False)
            return
        candidates = [d for d in cfg.defects_of(process.code) if d.code in process.ng_codes]
        if not candidates:
            candidates = [cfg.defects[d] for d in process.ng_codes if d in cfg.defects]
        if not candidates:
            self._attach_measurements(step, rng, ng=False)
            return
        defect = _weighted_choice(
            rng, candidates, [1.0 if d.severity == "major" else 0.7 for d in candidates]
        )
        step.result = RESULT_NG
        step.ng_count = 1
        step.error_code = defect.code
        step.error_message = f"{defect.name}（{defect.severity}）"
        step.defects.append(defect)
        self._attach_measurements(step, rng, ng=True)
        if step.sub_steps:
            victim = step.sub_steps[rng.randrange(len(step.sub_steps))]
            victim.result = RESULT_NG
            victim.ng_count = 1
            victim.error_code = defect.code
            victim.error_message = step.error_message
            victim.defects.append(defect)

    def _attach_measurements(self, step: StepRun, rng: random.Random, ng: bool) -> None:
        has_sub = bool(step.sub_steps)
        step.measured = self._measure(step.process, rng, ng)
        if not has_sub:
            return
        # 子工步各取一份独立测量，只有出错那条按 NG 处理
        for child in step.sub_steps:
            child_ng = ng and child.result == RESULT_NG
            child.measured = self._measure(step.process, rng, child_ng)
            if not child_ng and child.result == RESULT_OK:
                child.ng_count = 0

    def _terminal_decision(self, step: StepRun, rng: random.Random) -> Optional[object]:
        """一次 NG 之后走向何处：``None``=返修合格继续，否则报废 / 转返修 / 让步。"""
        cfg = self.cfg
        defect = step.defects[0] if step.defects else None
        reworkable = defect is None or defect.disposition != "scrap"
        if reworkable and rng.random() < cfg.quality.rework_success:
            return None
        roll = rng.random()
        if roll < cfg.quality.scrap_share_of_ng:
            return PACK_SCRAPPED
        if roll < cfg.quality.scrap_share_of_ng + cfg.quality.repair_queue_share_of_ng:
            return "repair"
        return "concession"

    def _rework_step(self, step: StepRun, rng: random.Random, cursor: dt.datetime) -> StepRun:
        seconds = step.process.seconds * rng.uniform(0.6, 1.2)
        start_at = self._blocked[step.station_code].next_fit(cursor, seconds)
        rework = StepRun(
            process=step.process,
            level=LEVEL_PROCESS,
            start=start_at,
            end=start_at + dt.timedelta(seconds=seconds),
            result=RESULT_OK,
            status=STEP_DONE,
            attempt=step.attempt + 1,
            execution_type=EXEC_REWORK,
            step_order=step.step_order,
            step_key=step.step_key,
            order_title=step.order_title,
            equipment_code=step.equipment_code,
            station_code=step.station_code,
            operator_code=step.operator_code,
            location=step.location,
            remark="返修后合格",
        )
        rework.measured = self._measure(step.process, rng, False)
        rework.previous = step
        rework.defects = list(step.defects)
        for index in range(1, len(step.sub_steps) + 1):
            source = step.sub_steps[index - 1]
            slot = (rework.end - rework.start) / len(step.sub_steps)
            child = StepRun(
                process=step.process,
                level=LEVEL_STEP,
                start=rework.start + slot * (index - 1),
                end=rework.start + slot * index,
                result=RESULT_OK,
                status=STEP_DONE,
                attempt=rework.attempt,
                execution_type=EXEC_REWORK,
                step_order=index,
                step_key=f"POSITION_{index:02d}",
                order_title=f"{step.process.sort}.{index}",
                equipment_code=step.equipment_code,
                station_code=step.station_code,
                operator_code=step.operator_code,
                location=f"{step.station_code}-P{index:02d}",
                measured=self._measure(step.process, rng, False),
            )
            child.previous = source
            rework.sub_steps.append(child)
        return rework

    def _retest_step(self, step: StepRun, rng: random.Random, cursor: dt.datetime) -> StepRun:
        seconds = step.process.seconds * rng.uniform(0.7, 1.0)
        start_at = self._blocked[step.station_code].next_fit(cursor, seconds)
        retest = StepRun(
            process=step.process,
            level=LEVEL_PROCESS,
            start=start_at,
            end=start_at + dt.timedelta(seconds=seconds),
            result=RESULT_OK,
            status=STEP_DONE,
            attempt=step.attempt + 2,
            execution_type=EXEC_RETEST,
            step_order=step.step_order,
            step_key=step.step_key,
            order_title=step.order_title,
            equipment_code=step.equipment_code,
            station_code=step.station_code,
            operator_code=step.operator_code,
            location=step.location,
            remark="返修后复测合格",
        )
        retest.measured = self._measure(step.process, rng, False)
        retest.previous = step
        return retest

    # -- 交期截断 ---------------------------------------------------------- #
    def _truncate(self, pack: PackJourney) -> None:
        """把晚于 ``as_of`` 的内容裁掉，未完成的工步标记为进行中。"""
        as_of = self.as_of
        if pack.release_at >= as_of:
            pack.visits.clear()
            return
        for visit in pack.visits:
            kept: list[StepRun] = []
            for step in visit.steps:
                if step.start >= as_of:
                    continue
                if step.end is not None and step.end > as_of:
                    step.end = None
                    step.result = None
                    step.status = STEP_RUNNING
                    step.sub_steps = []
                    step.remark = "数据截止时仍在执行"
                kept.append(step)
            visit.steps = kept
            if visit.steps and visit.steps[-1].end is None:
                visit.out_at = None
            elif visit.steps:
                visit.out_at = visit.steps[-1].end
        pack.visits = [v for v in pack.visits if v.steps]
        if pack.pack_status == PACK_FINISHED:
            if not pack.visits or pack.visits[-1].out_at is None:
                pack.pack_status = PACK_IN_PROGRESS
        pack.end_at = pack.finish_at
        if pack.scrap_at is not None and pack.end_at is not None:
            pack.end_at = max(pack.end_at, pack.scrap_at)
        if pack.pack_status == PACK_FINISHED and pack.end_at is None:
            pack.pack_status = PACK_IN_PROGRESS

    # -- 主流程 ------------------------------------------------------------ #
    def _release_times(self, day: dt.date, target: int) -> list[dt.datetime]:
        windows = self._day_windows[day]
        lengths = [(e - s).total_seconds() for s, e in windows]
        total = sum(lengths)
        if target <= 0 or total <= 0:
            return []
        step = total / target
        out: list[dt.datetime] = []
        for index in range(target):
            offset = (index + 0.5) * step
            acc = 0.0
            for (start, _end), length in zip(windows, lengths):
                if acc + length > offset:
                    out.append(start + dt.timedelta(seconds=offset - acc))
                    break
                acc += length
            else:
                out.append(windows[-1][1])
        return out

    def plan(self) -> LinePlan:
        cfg = self.cfg
        anomaly_index = cfg.quality.incoming_lot_anomaly_day
        for offset, day in enumerate(self.days):
            kind = day_kind(cfg, day)
            minutes = work_minutes_of(cfg, day)
            # 留 5% 尾部余量：末件要在工作窗口内做完，否则会跨过休息/跨天排队
            capacity = int(minutes * 60 // (cfg.takt.seconds * CAPACITY_MARGIN))
            target = int(min(cfg.packs_per_day, capacity))
            anomaly = anomaly_index >= 0 and offset == anomaly_index
            releases = [
                moment for moment in self._release_times(day, target) if moment <= self.as_of
            ]
            day_rng = random.Random(f"{self.seed}:day:{day.isoformat()}")
            for seq, release in enumerate(releases, start=1):
                pack = self._simulate_pack(day, seq, release, anomaly)
                self.packs.append(pack)
                if day_rng.random() < 0.15:  # 随机质量呼叫（补充安灯记录）
                    moment = release + dt.timedelta(minutes=day_rng.uniform(20, 600))
                    if moment <= self.as_of:
                        station = cfg.stations[day_rng.randrange(len(cfg.stations))]
                        self.calls.append(
                            CallEvent(
                                call_type=CALL_QUALITY,
                                station_code=station.code,
                                equipment_code=station.equipment[0].code,
                                call_at=moment,
                                respond_at=moment + dt.timedelta(minutes=day_rng.uniform(2, 9)),
                                close_at=moment + dt.timedelta(minutes=day_rng.uniform(10, 45)),
                                operator_code=self._operator_code(station.code, moment, day_rng),
                                responder_code=self._responder(CALL_QUALITY, day_rng),
                                reason="来料/装配质量异常确认",
                                pack_code=pack.code,
                            )
                        )
            self.day_plans.append(
                DayPlan(
                    day=day,
                    kind=kind,
                    work_minutes=minutes,
                    capacity=capacity,
                    target=target,
                    anomaly=anomaly,
                    released=len(releases),
                    work_order_no=f"WO-{day:%Y%m%d}-01",
                )
            )

        for pack in self.packs:
            self._truncate(pack)
        self.packs = [p for p in self.packs if p.visits]
        self.calls.sort(key=lambda c: c.call_at)
        self.stops = [s for s in self.stops if s.start <= self.as_of]

        index = {d.day: d for d in self.day_plans}
        for pack in self.packs:
            plan = index.get(pack.day)
            if plan is None:
                continue
            plan.finished += 1
            if pack.pack_status in (PACK_FINISHED, PACK_SCRAPPED):
                plan.produced_qty += 1
            if pack.pack_status == PACK_SCRAPPED:
                plan.scrapped += 1
                plan.ng_qty += 1
            plan.required_qty = plan.target
        return LinePlan(
            cfg=cfg,
            as_of=self.as_of,
            days=list(self.days),
            day_plans=self.day_plans,
            packs=self.packs,
            stops=self.stops,
            calls=self.calls,
        )


def build_plan(
    cfg: Optional[LineConfig] = None,
    as_of: Optional[dt.datetime] = None,
    seed: int = 20261125,
) -> LinePlan:
    """便捷入口：默认加载配置文件并跑完整个时间窗。"""
    if cfg is None:
        from tools.line_model import load_config

        cfg = load_config()
    return LinePlanner(cfg, as_of=as_of, seed=seed).plan()


__all__ = [
    "PACK_IN_PROGRESS",
    "PACK_FINISHED",
    "PACK_SCRAPPED",
    "PACK_REWORKING",
    "STEP_RUNNING",
    "STEP_DONE",
    "RESULT_OK",
    "RESULT_NG",
    "RESULT_SKIP",
    "RESULT_TIMEOUT",
    "EXEC_NORMAL",
    "EXEC_REWORK",
    "EXEC_RETEST",
    "LEVEL_PROCESS",
    "LEVEL_STEP",
    "CALL_MATERIAL",
    "CALL_QUALITY",
    "CALL_EQUIPMENT",
    "CALL_PROCESS",
    "CellSpec",
    "ModuleSpec",
    "StepRun",
    "Visit",
    "PackJourney",
    "StopEvent",
    "CallEvent",
    "DayPlan",
    "LinePlan",
    "BlockedTime",
    "LinePlanner",
    "build_plan",
]
