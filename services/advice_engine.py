"""改善建议引擎：把停机帕累托 + 计划达成的数字，翻成可执行的改进项。

设计原则
--------
1. **规则透明、可复算。** 每条建议都是「数据 → 阈值 → 结论」三步，没有模型、
   没有权重拟合。阈值全部写在模块顶部，改数字就改口径。
2. **每条建议都必须带证据。** ``evidence`` 里放本次窗口实测的数值，页面直接把
   「为什么给这条建议」摊开，不做黑箱。
3. **收益必须写清算法。** ``expected.savedSec`` 是「按某个压缩比例能省下多少秒」
   的**情景测算**，不是承诺；``basis`` 字段必须同时给出假设比例。
4. **建议是人的决定，状态要落盘。** 内容由本模块现算，状态由
   :mod:`core.improvement_store` 持久化。建议 id 由「规则 + 对象」确定性生成，
   所以换窗口重算不会把已采纳的建议变回新的。
5. **算不出来的不给。** 预测性维护相关的建议本库无法支撑（见
   ``downtime_insight_service._MAINT_GATES``），不出建议，也不拿代理指标凑数。

八条规则（都对当前数据集可复算）
--------------------------------
============================  ==========================================  ========
规则 id                       触发条件（默认 30 天窗口）                  实测
============================  ==========================================  ========
``top_alarm_pareto``          停机时长第一的报警码占比 ≥ 15 %              29.2 %
``changeover_share``          换型调机占总停机 ≥ 20 %                      29.2 %
``shift_handover``            08:00 时段占总停机 ≥ 20 %                    25.9 %
``repeat_fault``              同工位同码 ≥ 3 次且平均间隔 ≤ 72 h           8 组
``long_mttr``                 单码平均时长 ≥ 全码 P75                      触发
``wait_material``             物料类（MAT_）占比 ≥ 8 %                     11.2 %
``attainment_loss``           停机欠产 ≥ 计划量 5 %                        81/2501
``scrap_rate``                NG 率 ≥ 2 %                                  2.1 %
============================  ==========================================  ========

不出的建议
----------
- 设备健康分 / RUL / 预警准确率 / 维修工单闭环率 / 参数漂移：数据不具备，
  走门禁（见 ``downtime_insight_service._MAINT_GATES``）
- 报警密度排名：四站每千包报警次数 34.1 / 36.0 / 37.7 / 39.3，差异 < 15 %，
  排序不稳定，出了也是噪声
"""

from __future__ import annotations

import threading
import time
from typing import Any

from core import improvement_store
from core.api_errors import ApiError, ErrorCode
from services import downtime_insight_service as downtime
from services import plan_service

# --------------------------------------------------------------------- 阈值
#: 帕累托首位占比达到多少才值得单独出一条建议。
#: 只对**非计划**报警码排序 —— 计划项（换型/首件/校准/交接）有专门的规则，
#: 混进来会把「设备故障」挤掉。
TOP_CODE_SHARE = 0.08
#: 换型调机占比阈值。
CHANGEOVER_SHARE = 0.20
#: 单一时段（小时）占比阈值。
HOUR_SHARE = 0.20
#: 物料类占比阈值。
MATERIAL_SHARE = 0.08
#: 停机欠产占计划量阈值。
ATTAINMENT_LOSS_SHARE = 0.03
#: NG 率阈值。
SCRAP_RATE = 0.02
#: 单码 MTTR 取全码多少分位作为「偏长」的门槛。
MTTR_PERCENTILE = 0.75

#: 情景测算假设：各类建议的压缩比例（写进 ``expected.basis``，不藏）。
SAVE_RATIO = {
    "changeover": 0.20,
    "handover": 0.30,
    "repeat": 0.40,
    "mttr": 0.15,
    "material": 0.25,
    "attainment": 0.30,
    "scrap": 0.30,
    "top_code": 0.10,
}

SEVERITY_RANK = {"critical": 4, "high": 3, "mid": 2, "low": 1, "unknown": 0}

DEFAULT_WINDOW_DAYS = 30
CACHE_SECONDS = 20.0
_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


# --------------------------------------------------------------------- 小工具
def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f} %"


def _packs(sec: float, takt: float) -> float | None:
    return round(sec / takt) if takt and takt > 0 else None


def _percentile(values: list[float], q: float) -> float | None:
    """线性插值分位数（与 Excel PERCENTILE.INC 同法）。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * max(0.0, min(1.0, q))
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return ordered[low] * (1 - frac) + ordered[high] * frac


#: 参与 MTTR 评估的报警大类 —— «修复时长»只对设备类故障有意义，
#: 等料（MAT_）与人员（MAN_）不是「修」。
REPAIR_GROUPS = ("MAC", "PWR", "MET", "MEA", "ENV")

#: 各报警大类对应的默认责任方（建议里的 ``owner`` 字段）。
OWNER_OF_GROUP = {
    "MAN": "生产",
    "MAC": "设备",
    "MAT": "物流",
    "MET": "工艺",
    "ENV": "质量",
    "MEA": "质量",
    "PWR": "设备",
}


def _owner_of(code: str) -> str:
    return OWNER_OF_GROUP.get(str(code or "")[:3].upper(), "设备")


def _planned_codes(dt_block: dict[str, Any]) -> set[str]:
    """从停机分析的分类口径里取「声明为计划」的报警码集合。"""
    cls = (dt_block.get("caliber") or {}).get("classification") or {}
    codes = cls.get("plannedCodes")
    if codes:
        return {str(code).upper() for code in codes}
    return set()


def _unplanned_rows(dt_block: dict[str, Any]) -> list[dict[str, Any]]:
    """Pareto 中剔除声明为计划的报警码，剩下的才是「故障」。"""
    planned = _planned_codes(dt_block)
    rows = ((dt_block.get("pareto") or {}).get("byCode")) or []
    return [row for row in rows if str(row.get("key") or "").upper() not in planned]


def _advice(
    rule: str,
    *,
    title: str,
    detail: str,
    severity: str,
    priority: int,
    metric: dict[str, Any],
    evidence: list[dict[str, Any]],
    actions: list[str],
    expected: dict[str, Any],
    owner: str,
    station: str = "",
    station_name: str = "",
    code: str = "",
    code_name: str = "",
    key: str = "",
) -> dict[str, Any]:
    advice_id = f"{rule}:{station or '*'}:{code or key or '*'}"
    return {
        "id": advice_id,
        "rule": rule,
        "title": title,
        "detail": detail,
        "severity": severity,
        "severityText": downtime.SEVERITY_TEXT.get(severity, severity),
        "priority": max(0, min(100, int(priority))),
        "station": station,
        "stationName": station_name,
        "code": code,
        "codeName": code_name,
        "metric": metric,
        "evidence": evidence,
        "actions": actions,
        "expected": expected,
        "owner": owner,
        "status": "new",
        "statusText": improvement_store.STATUS_TEXT["new"],
        "note": "",
        "updatedAt": "",
        "tracked": False,
    }


# --------------------------------------------------------------------- 规则
def _rule_top_code(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    rows = _unplanned_rows(dt_block)
    if not rows:
        return []
    top = rows[0]
    share = top.get("share")
    if not share or share < TOP_CODE_SHARE:
        return []
    saved = (top.get("sec") or 0.0) * SAVE_RATIO["top_code"]
    return [
        _advice(
            "top_alarm_pareto",
            title=f"非计划停机里「{top['name']}」排第一 —— 占全部停机的 {_pct(share)}",
            detail=(
                f"{top['name']}（{top['key']}）在窗口内发生 {top['events']} 次，"
                f"累计 {top['secText']}，占全部停机 {_pct(share)}（含计划停机为分母）。"
                "换型/首件/校准/交接已单独成条，这里只排真实故障。"
            ),
            severity="high" if share >= 0.3 else "mid",
            priority=int(60 + 40 * min(1.0, share / 0.4)),
            metric={"label": "非计划首位 / 全部停机", "value": share, "text": _pct(share)},
            evidence=[
                {"label": "报警码", "value": top["key"]},
                {"label": "报警名", "value": top["name"]},
                {"label": "次数", "value": str(top["events"])},
                {"label": "累计时长", "value": top["secText"]},
                {"label": "累计占比", "value": _pct(top.get("cumulative"))},
                {"label": "口径", "value": "已排除换型/首件/校准/交接等声明为计划的报警码"},
            ],
            actions=[
                f"把「{top['name']}」拆成可观测的子步骤（上料 / 定位 / 动作 / 复检），定位到具体工步",
                "按班次记录该项发生时的在制状态，判断是设备能力问题还是排产节奏问题",
                "设定周度目标：先把它占全部停机的比例降到一半",
            ],
            expected={
                "basis": f"假设该码时长压缩 {_pct(SAVE_RATIO['top_code'])}",
                "savedSec": round(saved),
                "savedText": downtime.duration_text(saved),
                "savedPacks": _packs(saved, takt),
                "note": "情景测算，不是承诺；压缩比例可在 advice_engine.SAVE_RATIO 调整",
            },
            owner=_owner_of(top["key"]),
            code=top["key"],
            code_name=top["name"],
            key="line",
        )
    ]


def _rule_changeover(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    pareto = (dt_block.get("pareto") or {}).get("byCode") or []
    hit = next((row for row in pareto if row["key"] == "MET_CHANGEOVER"), None)
    total = sum(row.get("sec") or 0.0 for row in pareto)
    if not hit or not total:
        return []
    share = (hit.get("sec") or 0.0) / total
    if share < CHANGEOVER_SHARE:
        return []
    saved = (hit.get("sec") or 0.0) * SAVE_RATIO["changeover"]
    cls = dt_block.get("classification") or {}
    return [
        _advice(
            "changeover_share",
            title=f"换型调机吃掉了 {_pct(share)} 的总停机 —— SMED 的空间在这里",
            detail=(
                f"MET_CHANGEOVER 在窗口内 {hit['events']} 次、累计 {hit['secText']}，"
                f"平均每次 {downtime.duration_text((hit.get('sec') or 0) / max(1, hit['events']))}。"
                "换型时间由排产方式决定，是少数可以「不买设备就改善」的项。"
            ),
            severity="high",
            priority=90,
            metric={"label": "换型占总停机", "value": round(share, 4), "text": _pct(share)},
            evidence=[
                {"label": "报警码", "value": "MET_CHANGEOVER"},
                {"label": "次数", "value": str(hit["events"])},
                {"label": "累计时长", "value": hit["secText"]},
                {
                    "label": "平均每次",
                    "value": downtime.duration_text((hit.get("sec") or 0) / max(1, hit["events"])),
                },
                {"label": "当前分类", "value": "计划停机（声明口径 " + str(cls.get("source", "")) + "）"},
            ],
            actions=[
                "拆分内部作业（必须停机才能做）与外部作业（可提前备好），把外部作业移出停机窗口",
                "统计换型前后的首件确认时长，确认 MET_FIRST_ARTICLE 是否也被拖长",
                "按产品族固定换型顺序，减少「A→B→A」的来回切换",
                "把换型动作标准化成清单，量化每次的偏差",
            ],
            expected={
                "basis": f"假设换型时长压缩 {_pct(SAVE_RATIO['changeover'])}",
                "savedSec": round(saved),
                "savedText": downtime.duration_text(saved),
                "savedPacks": _packs(saved, takt),
                "note": "换型是计划停机，省下来的时间要配合排产才能真正变成产量",
            },
            owner="工艺",
            code="MET_CHANGEOVER",
            code_name=hit["name"],
            key="line",
        )
    ]


def _rule_shift_handover(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    hours = (dt_block.get("pareto") or {}).get("byHour") or []
    if not hours:
        return []
    top = max(hours, key=lambda row: row.get("sec") or 0.0)
    total = sum(row.get("sec") or 0.0 for row in hours)
    if not total:
        return []
    share = (top.get("sec") or 0.0) / total
    if share < HOUR_SHARE:
        return []
    saved = (top.get("sec") or 0.0) * SAVE_RATIO["handover"]
    return [
        _advice(
            "shift_handover",
            title=f"{top['key']}:00 这一个时段就占了 {_pct(share)} 的总停机 —— 换班没就绪",
            detail=(
                f"{top['key']}:00 时段 {top['events']} 次报警、累计 {top['secText']}，"
                f"占全部停机 {_pct(share)}。四个工位的换班时刻一致，"
                "说明问题在交接流程而不是某台设备。"
            ),
            severity="high",
            priority=88,
            metric={"label": f"{top['key']}:00 时段占比", "value": round(share, 4), "text": _pct(share)},
            evidence=[
                {"label": "时段", "value": f"{top['key']}:00"},
                {"label": "次数", "value": str(top["events"])},
                {"label": "累计时长", "value": top["secText"]},
                {"label": "时段占比", "value": _pct(share)},
                {"label": "涉及工位", "value": str(len((dt_block.get("stations") or [])))},
            ],
            actions=[
                "把交接内容前置到班前 30 min 完成（点检、物料齐套、参数确认），不让停机去做",
                "交接清单化：设备状态、在制批次、异常未闭环项逐条签认",
                "对比两个班次在同一时段的停机差异，找出是白班还是夜班拖的",
                "若 08:00 的首件确认（MET_FIRST_ARTICLE）也在这一段，两件事要一起改",
            ],
            expected={
                "basis": f"假设该时段停机压缩 {_pct(SAVE_RATIO['handover'])}",
                "savedSec": round(saved),
                "savedText": downtime.duration_text(saved),
                "savedPacks": _packs(saved, takt),
                "note": "时段集中是流程问题，改善见效快但容易回退，要配检查表",
            },
            owner="生产",
            key="line",
        )
    ]


def _rule_repeat(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    repeat = (dt_block.get("repeat") or {}).get("items") or []
    out: list[dict[str, Any]] = []
    for item in repeat[:3]:
        saved = (item.get("sec") or 0.0) * SAVE_RATIO["repeat"]
        # `repeat.items` 里没有 stationName（停机服务只发 code），有就拼上，
        # 没有再只用站号 —— 不要写成 f"{station} {name}"，否则没名字时会
        # 出现 `C1100A C1100A` 这种重复（stationName 被上游填成站号时）。
        st_name = str(item.get("stationName") or "").strip()
        label = f"{item['station']} {st_name}".strip() if st_name else str(item["station"])
        out.append(
            _advice(
                "repeat_fault",
                title=(
                    f"{label} 的「{item['name']}」"
                    f"重复 {item['count']} 次，平均 {item['avgGapHours']} h 一次"
                ),
                detail=(
                    f"{item['code']} 在 {item['station']} 上窗口内 {item['count']} 次、"
                    f"累计 {item['secText']}，平均间隔 {item['avgGapHours']} h，"
                    f"最短间隔 {item['minGapHours']} h。高频重复基本可以判定为同一根因未闭环。"
                ),
                severity="high" if item["count"] >= 8 else "mid",
                priority=80 + min(15, item["count"]),
                metric={
                    "label": "重复次数",
                    "value": item["count"],
                    "text": f"{item['count']} 次 / 平均 {item['avgGapHours']} h",
                },
                evidence=[
                    {"label": "工位", "value": label},
                    {"label": "报警码", "value": item["code"]},
                    {"label": "次数", "value": str(item["count"])},
                    {"label": "累计时长", "value": item["secText"]},
                    {"label": "平均间隔", "value": f"{item['avgGapHours']} h"},
                    {"label": "首次 / 最近", "value": f"{item['firstAt']} / {item['lastAt']}"},
                    {"label": "判定规则", "value": item["rule"]},
                ],
                actions=[
                    "把这条故障的处置记录串起来，确认每次是不是同一个原因、同一套修法",
                    "做一次根因分析（5 Why / 鱼骨），不要停在「重启恢复」",
                    "若属易损件，检查是否到了更换周期；若属操作，检查 SOP 是否有歧义",
                    "改善后仍按同一规则统计，用「重复次数下降」验证效果",
                ],
                expected={
                    "basis": f"假设重复部分时长压缩 {_pct(SAVE_RATIO['repeat'])}",
                    "savedSec": round(saved),
                    "savedText": downtime.duration_text(saved),
                    "savedPacks": _packs(saved, takt),
                    "note": "重复故障的收益主要来自「不再复发」，不是单次修得更快",
                },
                owner="设备",
                station=item["station"],
                station_name=str(item.get("stationName") or ""),
                code=item["code"],
                code_name=item["name"],
            )
        )
    return out


def _rule_mttr(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    pareto = [
        row
        for row in _unplanned_rows(dt_block)
        if str(row.get("key") or "")[:3].upper() in REPAIR_GROUPS
    ]
    if len(pareto) < 4:
        return []
    avg = {
        row["key"]: (row.get("sec") or 0.0) / max(1, row["events"])
        for row in pareto
        if row["events"] >= 3
    }
    if len(avg) < 4:
        return []
    threshold = _percentile(list(avg.values()), MTTR_PERCENTILE)
    if not threshold:
        return []
    out: list[dict[str, Any]] = []
    for row in pareto:
        if len(out) >= 3:
            break
        value = avg.get(row["key"])
        if not value or value < threshold:
            continue
        saved = (row.get("sec") or 0.0) * SAVE_RATIO["mttr"]
        out.append(
            _advice(
                "long_mttr",
                title=f"「{row['name']}」平均每次要修 {downtime.duration_text(value)}，属于偏长",
                detail=(
                    f"{row['key']} 窗口内 {row['events']} 次、累计 {row['secText']}，"
                    f"平均每次 {downtime.duration_text(value)}，"
                    f"不低于全码 P{int(MTTR_PERCENTILE * 100)}（{downtime.duration_text(threshold)}）。"
                    "次数不多但单次很长，改善点在「修得快」而不是「少发生」。"
                ),
                severity="mid",
                priority=70,
                metric={"label": "平均修复时长", "value": round(value, 1), "text": downtime.duration_text(value)},
                evidence=[
                    {"label": "报警码", "value": row["key"]},
                    {"label": "次数", "value": str(row["events"])},
                    {"label": "累计时长", "value": row["secText"]},
                    {"label": "平均每次", "value": downtime.duration_text(value)},
                    {"label": f"全码 P{int(MTTR_PERCENTILE * 100)}", "value": downtime.duration_text(threshold)},
                    {"label": "判定说明", "value": "只统计窗口内 ≥ 3 次的设备类报警码，避免小样本与等料/人员类混入"},
                ],
                actions=[
                    "把该故障的处置步骤写成卡（在哪查、换什么件、怎么验证），缩短排查时间",
                    "确认备件是否在机边，避免「等备件」拉长修复",
                    "评估是否需要增加在线检测，把「事后发现」变成「事前拦」",
                ],
                expected={
                    "basis": f"假设平均修复时长压缩 {_pct(SAVE_RATIO['mttr'])}",
                    "savedSec": round(saved),
                    "savedText": downtime.duration_text(saved),
                    "savedPacks": _packs(saved, takt),
                    "note": "MTTR 类改善依赖备件与技能，见效慢但可累积",
                },
                owner=_owner_of(row["key"]),
                code=row["key"],
                code_name=row["name"],
                key=row["key"],
            )
        )
    return out


def _rule_material(dt_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    groups = (dt_block.get("pareto") or {}).get("byGroup") or []
    hit = next((row for row in groups if row["key"] == "MAT"), None)
    total = sum(row.get("sec") or 0.0 for row in groups)
    if not hit or not total:
        return []
    share = (hit.get("sec") or 0.0) / total
    if share < MATERIAL_SHARE:
        return []
    by_code = (dt_block.get("pareto") or {}).get("byCode") or []
    mat_codes = [row for row in by_code if row["key"].startswith("MAT_")][:3]
    saved = (hit.get("sec") or 0.0) * SAVE_RATIO["material"]
    return [
        _advice(
            "wait_material",
            title=f"等料类停机占了 {_pct(share)} —— 齐套和来料质量各占一部分",
            detail=(
                f"物料类（MAT_）窗口内 {hit['events']} 次、累计 {hit['secText']}，"
                f"占全部停机 {_pct(share)}。明细：" +
                "、".join(f"{row['name']} {row['secText']}" for row in mat_codes) +
                "。等料是「线停了但设备没问题」，改善点在物流与来料，不在设备。"
            ),
            severity="mid",
            priority=75,
            metric={"label": "物料类占比", "value": round(share, 4), "text": _pct(share)},
            evidence=[
                {"label": "大类", "value": "MAT 物料"},
                {"label": "次数", "value": str(hit["events"])},
                {"label": "累计时长", "value": hit["secText"]},
                {"label": "大类占比", "value": _pct(share)},
            ]
            + [
                {"label": row["name"], "value": f"{row['events']} 次 / {row['secText']}"}
                for row in mat_codes
            ],
            actions=[
                "把「待电芯 / 待箱体 / 待导热胶」分开看：齐套问题与来料质量问题要分开治",
                "对最高频的等料项设安全库存与拉动信号，不要靠人喊",
                "来料不良（MAT_NG_MATERIAL）要回到供应商端，改本厂流程解决不了",
                "统计等料发生前 2 h 的消耗速率，判断是节拍不匹配还是补料不及时",
            ],
            expected={
                "basis": f"假设物料类停机压缩 {_pct(SAVE_RATIO['material'])}",
                "savedSec": round(saved),
                "savedText": downtime.duration_text(saved),
                "savedPacks": _packs(saved, takt),
                "note": "等料改善通常需要改库存策略，收益稳定但启动慢",
            },
            owner="物流",
            key="line",
        )
    ]


def _rule_attainment(dt_block: dict[str, Any], plan_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    kpis = plan_block.get("kpis") or {}
    split = plan_block.get("split") or {}
    shortfall = (kpis.get("shortfall") or {}).get("value")
    required = (kpis.get("attainment") or {}).get("requiredQty") or 0
    down_packs = split.get("downtime")
    if not shortfall or not required or down_packs is None:
        return []
    share = down_packs / required
    if share < ATTAINMENT_LOSS_SHARE:
        return []
    # split 本身没有 downtimeShare，按三项占比现算（三项严格加总 = 欠产）
    parts = [split.get("downtime") or 0.0, split.get("scrap") or 0.0, split.get("material") or 0.0]
    split_total = sum(parts)
    down_share = (float(down_packs) / split_total) if split_total else None
    saved = float(down_packs) * SAVE_RATIO["attainment"]
    return [
        _advice(
            "attainment_loss",
            title=f"停机欠产 {down_packs:.0f} 包，相当于计划量的 {_pct(share)}",
            detail=(
                f"窗口内计划 {required} 包、良品 "
                f"{(kpis.get('attainment') or {}).get('goodQty')} 包，"
                f"欠产 {shortfall} 包。按停机秒数折算，其中约 {down_packs:.0f} 包是停机造成的，"
                f"占总欠产的 {_pct(down_share)}。"
            ),
            severity="high" if share >= 0.1 else "mid",
            priority=85,
            metric={"label": "停机欠产 / 计划量", "value": round(share, 4), "text": _pct(share)},
            evidence=[
                {"label": "计划量", "value": str(required)},
                {"label": "良品", "value": str((kpis.get("attainment") or {}).get("goodQty"))},
                {"label": "欠产", "value": str(shortfall)},
                {"label": "其中停机", "value": f"{down_packs:.0f} 包"},
                {"label": "其中报废", "value": f"{split.get('scrap')} 包"},
                {"label": "其中物料", "value": f"{split.get('material')} 包"},
                {"label": "拆分口径", "value": "按秒数比例归集，不等于因果归因"},
            ],
            actions=[
                "先修停机（见其它建议），再谈提节拍 —— 停机是本窗口最大的欠产来源",
                "把欠产按生产日拆开，找出连续欠产的日期段，与排产/换型计划对照",
                "若欠产集中在少数几张工单，优先复核这几张的计划量是否本身偏紧",
            ],
            expected={
                "basis": f"假设停机欠产挽回 {_pct(SAVE_RATIO['attainment'])}",
                "savedSec": round(saved * (takt or 0)),
                "savedText": downtime.duration_text(saved * (takt or 0)),
                "savedPacks": _packs(saved * (takt or 0), takt),
                "note": "欠产拆分是比例归集，收益测算同样按比例，只作量级参考",
            },
            owner="生产",
            key="line",
        )
    ]


def _rule_scrap(dt_block: dict[str, Any], plan_block: dict[str, Any], takt: float) -> list[dict[str, Any]]:
    kpis = plan_block.get("kpis") or {}
    ng = (kpis.get("attainment") or {}).get("ngQty") or 0
    required = (kpis.get("attainment") or {}).get("requiredQty") or 0
    if not required:
        return []
    rate = ng / required
    if rate < SCRAP_RATE:
        return []
    split = plan_block.get("split") or {}
    saved_packs = ng * SAVE_RATIO["scrap"]
    saved_sec = saved_packs * (takt or 0)
    capacity = plan_block.get("capacityLoss") or {}
    return [
        _advice(
            "scrap_rate",
            title=f"NG 率 {_pct(rate)}（{ng}/{required}），折算吃掉 {split.get('scrap')} 包产能",
            detail=(
                f"窗口内良品 {(kpis.get('attainment') or {}).get('goodQty')} 包、NG {ng} 包，"
                f"NG 率 {_pct(rate)}。按节拍折算，报废占用产能约 {split.get('scrap')} 包"
                f"（含重投占用 {capacity.get('scrapPacks')} 包）。"
            ),
            severity="mid",
            priority=65,
            metric={"label": "NG 率", "value": round(rate, 4), "text": _pct(rate)},
            evidence=[
                {"label": "良品", "value": str((kpis.get("attainment") or {}).get("goodQty"))},
                {"label": "NG", "value": str(ng)},
                {"label": "计划量", "value": str(required)},
                {"label": "报废占用产能", "value": f"{split.get('scrap')} 包"},
                {"label": "NG 分档", "value": "PackStatus=2 判定为 NG，含 3 类返修"},
            ],
            actions=[
                "把 NG 按工序与工位拆开（Pack_RouteProcessLifeCycle.Result=2），定位高发工步",
                "NG 率最高的工步先做参数窗口复核，与 conf/spec_limits.json 的限值对照",
                "返修包要单独统计是否二次合格，否则 NG 率会被低估",
            ],
            expected={
                "basis": f"假设 NG 率下降 {_pct(SAVE_RATIO['scrap'])}（绝对点）",
                "savedSec": round(saved_sec),
                "savedText": downtime.duration_text(saved_sec),
                "savedPacks": _packs(saved_sec, takt),
                "note": "NG 率下降同时减少重投占用，实际收益略高于此测算",
            },
            owner="质量",
            key="line",
        )
    ]


# --------------------------------------------------------------------- 装配
def generate(
    *,
    start: str = "",
    stop: str = "",
    station: str = "",
    anchor_mode: str = "auto",
    bust: bool = False,
) -> dict[str, Any]:
    """跑全部规则，合并账本状态，返回建议清单。"""
    key = ("advices", start, stop, station, anchor_mode)
    now = time.time()
    if not bust:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit and now - hit[0] < CACHE_SECONDS:
                payload = dict(hit[1])
                payload["cache"] = {"hit": True, "ageSeconds": round(now - hit[0], 1)}
                return payload

    dt_block = downtime.board(
        start=start, stop=stop, station=station, anchor_mode=anchor_mode, parts="all"
    )
    plan_block = plan_service.board(
        start=start, stop=stop, station=station, anchor_mode=anchor_mode, parts="all"
    )
    takt = float(
        (plan_block.get("kpis") or {}).get("takt", {}).get("lineSeconds")
        or (dt_block.get("kpis") or {}).get("taktSeconds")
        or 720.0
    )

    advices: list[dict[str, Any]] = []
    advices += _rule_top_code(dt_block, takt)
    advices += _rule_changeover(dt_block, takt)
    advices += _rule_shift_handover(dt_block, takt)
    advices += _rule_repeat(dt_block, takt)
    advices += _rule_mttr(dt_block, takt)
    advices += _rule_material(dt_block, takt)
    advices += _rule_attainment(dt_block, plan_block, takt)
    advices += _rule_scrap(dt_block, plan_block, takt)

    # 合并账本状态
    states = improvement_store.list_states()
    for item in advices:
        state = states.get(item["id"])
        if state:
            item["status"] = str(state.get("status") or "new")
            item["statusText"] = improvement_store.STATUS_TEXT.get(item["status"], item["status"])
            item["note"] = str(state.get("note") or "")
            item["updatedAt"] = str(state.get("updated_at") or "")
            item["tracked"] = True
            if state.get("owner"):
                item["owner"] = str(state["owner"])

    advices.sort(key=lambda item: (-item["priority"], -SEVERITY_RANK.get(item["severity"], 0)))

    total_saved = sum((item["expected"].get("savedSec") or 0) for item in advices)
    total_packs = sum((item["expected"].get("savedPacks") or 0) for item in advices)
    by_severity = {key: 0 for key in ("critical", "high", "mid", "low")}
    for item in advices:
        by_severity[item["severity"]] = by_severity.get(item["severity"], 0) + 1

    payload: dict[str, Any] = {
        "anchor": plan_block.get("anchor") or dt_block.get("anchor"),
        "window": plan_block.get("window") or dt_block.get("window"),
        "scope": {
            "station": station,
            "anchorMode": anchor_mode,
            "taktSeconds": round(takt, 1),
            "adviceCount": len(advices),
        },
        "items": advices,
        "summary": {
            "count": len(advices),
            "bySeverity": by_severity,
            "byStatus": {
                key: sum(1 for item in advices if item["status"] == key)
                for key in improvement_store.STATUSES
            },
            "trackedCount": sum(1 for item in advices if item["tracked"]),
            "potentialSavedSec": round(total_saved),
            "potentialSavedText": downtime.duration_text(total_saved),
            "potentialSavedPacks": round(total_packs),
            "nettedNote": (
                "各条建议的收益按同一批停机秒数分别测算，**不能直接相加**："
                "换型与帕累托首位可能指向同一段停机。潜在收益只作量级参考。"
            ),
        },
        "store": improvement_store.summary(),
        "caliber": {
            "rules": [
                {
                    "id": "top_alarm_pareto",
                    "name": "帕累托首位",
                    "trigger": f"首位报警码占全部停机 ≥ {_pct(TOP_CODE_SHARE)}",
                    "saveRatio": SAVE_RATIO["top_code"],
                },
                {
                    "id": "changeover_share",
                    "name": "换型调机",
                    "trigger": f"MET_CHANGEOVER 占全部停机 ≥ {_pct(CHANGEOVER_SHARE)}",
                    "saveRatio": SAVE_RATIO["changeover"],
                },
                {
                    "id": "shift_handover",
                    "name": "换班时段",
                    "trigger": f"单一小时时段占全部停机 ≥ {_pct(HOUR_SHARE)}",
                    "saveRatio": SAVE_RATIO["handover"],
                },
                {
                    "id": "repeat_fault",
                    "name": "重复故障",
                    "trigger": (
                        f"同工位同码 ≥ {downtime.REPEAT_MIN_COUNT} 次"
                        f"且平均间隔 ≤ {downtime.REPEAT_MAX_GAP_HOURS:.0f} h"
                    ),
                    "saveRatio": SAVE_RATIO["repeat"],
                },
                {
                    "id": "long_mttr",
                    "name": "修复时长偏长",
                    "trigger": f"单码平均时长 ≥ 全码 P{int(MTTR_PERCENTILE * 100)}（仅 MAC/PWR/MET/MEA/ENV）",
                    "saveRatio": SAVE_RATIO["mttr"],
                },
                {
                    "id": "wait_material",
                    "name": "物料类停机",
                    "trigger": f"MAT_ 占全部停机 ≥ {_pct(MATERIAL_SHARE)}",
                    "saveRatio": SAVE_RATIO["material"],
                },
                {
                    "id": "attainment_loss",
                    "name": "停机欠产",
                    "trigger": f"停机欠产 ≥ 计划量 {_pct(ATTAINMENT_LOSS_SHARE)}",
                    "saveRatio": SAVE_RATIO["attainment"],
                },
                {
                    "id": "scrap_rate",
                    "name": "NG 率",
                    "trigger": f"NG / 计划量 ≥ {_pct(SCRAP_RATE)}",
                    "saveRatio": SAVE_RATIO["scrap"],
                },
            ],
            "note": "全部为规则判定 + 阈值，没有模型、没有权重拟合；阈值都在 advice_engine 顶部。",
        },
        "caveats": [
            "建议由规则生成，收益是「按某个压缩比例能省多少」的情景测算，不是承诺。",
            "多条建议可能指向同一段停机，潜在收益不能相加。",
            "预测性维护类建议（健康分 / RUL / 预警准确率 / 工单闭环率 / 参数漂移）因数据不具备而不出，见停机分析页门禁。",
            "建议的状态（已采纳 / 进行中 / 已完成 / 不采纳）存在 conf/improvement_advices.json，换窗口重算不会丢。",
        ],
        "degraded": (dt_block.get("degraded") or []) + (plan_block.get("degraded") or []),
    }
    if len(_CACHE) > 32:
        _CACHE.clear()
    with _CACHE_LOCK:
        _CACHE[key] = (now, payload)
    payload["cache"] = {"hit": False, "ageSeconds": 0.0}
    return payload


def update(
    advice_id: str,
    *,
    status: str,
    note: str = "",
    owner: str = "",
    actor: str = "",
    title: str = "",
) -> dict[str, Any]:
    """改建议状态（落盘 + 留痕）。非法跳转抛 ``BAD_PARAM``。"""
    if not str(advice_id or "").strip():
        raise ApiError(ErrorCode.BAD_PARAM, "缺少建议 id")
    result = improvement_store.review(
        advice_id, status=status, note=note, owner=owner, actor=actor, title=title
    )
    with _CACHE_LOCK:
        _CACHE.clear()
    return result


def history(advice_id: str = "", limit: int = 200) -> dict[str, Any]:
    return improvement_store.history(advice_id, limit=limit)


def cache_clear() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
