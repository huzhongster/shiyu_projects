"""AI 生产简报引擎（P0）。

设计纪律
--------
1. **AI 不做算术**：所有数字来自 ``HomeService.overview()`` / ``todos()`` /
   ``trends()`` 这些确定性 SQL 聚合，本服务只把它们摊平成一个「事实包」；
2. **分级用确定性公式**（``_grade()``），不用大模型 —— 同一时刻同一数据
   必须得出同一结论，才能被单测钉住；
3. **大模型只做三件事**：挑重点、排先后、写人话。它返回的 ``key`` 必须命中
   事实包，否则该条直接丢弃（``_sanitize``）；一条都不剩或调用失败 → 走
   ``_template()`` 规则文案，``degraded = 1``，页面照常可读；
4. **快照落库**：同一 ``fact_hash`` 只生成一次，看板、大屏、晨会打印复用同一条，
   保证大家看到的是同一份结论。

``facts`` 里每条形如::

    {"key": "prod.woDelayed", "label": "逾期未完工工单", "value": 3,
     "unit": "张", "level": "high", "reason": "3 张工单计划完工日已过",
     "group": "生产", "link": "/rs/RS-01", "delta": null}
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from typing import Any, Mapping, Sequence

from sqlalchemy import select

from app.core.errors import AppError
from app.core.logging import get_logger
from app.infra.db import transactional
from app.models.ai import AiBriefing
from app.services.base import BaseService, dec, get
from app.services.home_service import HomeService
from app.services.llm_client import LlmClient, parse_json_object

logger = get_logger("app.ai.briefing")

#: 大模型超时/限流时的兜底等待上限（秒）—— 简报是首屏内容，不能让页面卡住
BRIEFING_TEMPERATURE = 0.2
#: 800 曾把「思考 + JSON」一起挤爆，上游直接回空 content；留足余量
BRIEFING_MAX_TOKENS = 1400
#: 推理型模型会先把预算花在思考上（``finish_reason=length``、content 为空）。
#: 首次不够就翻倍重试，但给个上限，避免一次简报到分钟级。
BRIEFING_MAX_TOKENS_CAP = 4000
#: 模型偶尔会漏出解释文字或代码围栏，允许「带着错误重问一次」
JSON_REPAIR = 1
#: 事实包里 value 为 0 的指标仍保留给大模型（「今天没报工」本身就是信息），
#: 但只有以下这些 key 在 0 值时会进入「平稳指标」而不是风险区
LEVEL_ORDER = {"high": 0, "medium": 1, "low": 2}

LEVEL_LABELS = {"high": "高风险", "medium": "需关注", "low": "平稳"}


# ---------------------------------------------------------------- 工具函数
def canonical_json(payload: Any) -> str:
    """稳定序列化：同一份数据必得同一串字符（用于指纹与单测断言）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fact_hash(facts: Sequence[Mapping[str, Any]]) -> str:
    """事实包指纹。只喂 AI 会看到的部分，避免 ``asOf`` 秒级变化导致天天重算。"""
    slim = [
        {
            "key": item.get("key"),
            "value": item.get("value"),
            "level": item.get("level"),
        }
        for item in facts
    ]
    return hashlib.sha256(canonical_json(slim).encode("utf-8")).hexdigest()[:32]


def _ratio(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round((numerator - denominator) / denominator * 100, 1)


# ---------------------------------------------------------------- 分级规则
def _grade(key: str, value: float, ctx: Mapping[str, Any]) -> tuple[str, str]:
    """把一条事实翻译成 ``(level, reason)``。

    阈值全部写死在这里而不是配置表：它们需要被单测逐个边界钉住，
    也要能在审计时一眼看懂「为什么今天判了高风险」。
    """
    if key == "prod.woDelayed":
        if value >= 5:
            return "high", f"{value:g} 张工单计划完工日已过，仍在流转"
        if value > 0:
            return "high", f"{value:g} 张工单计划完工日已过"
        return "low", "没有逾期工单"
    if key == "prod.woDueSoon":
        if value >= 5:
            return "medium", f"{value:g} 张工单 3 天内到期，需排产优先级"
        if value > 0:
            return "medium", f"{value:g} 张工单 3 天内到期"
        return "low", "近期无到期工单"
    if key == "prod.todayDefectRate":
        if value >= 5:
            return "high", f"今日不良率 {value:g}%，高于 5% 警戒线"
        if value >= 3:
            return "medium", f"今日不良率 {value:g}%，接近警戒线"
        return "low", "不良率处于正常区间" if value > 0 else "今日暂无不良"
    if key == "prod.todayGoodQty":
        if value <= 0:
            return "medium", "今日尚无计入报工，需确认车间是否开工"
        return "low", "今日已正常报工"
    if key == "qc.openDefects":
        if value >= 5:
            return "high", f"{value:g} 条不良记录待处理，可能影响交付"
        if value > 0:
            return "medium", f"{value:g} 条不良记录待处理"
        return "low", "无待处理不良"
    if key == "qc.reworkOpen":
        if value >= 3:
            return "medium", f"{value:g} 张返工单未完成，占用产能"
        if value > 0:
            return "medium", f"{value:g} 张返工单未完成"
        return "low", "无未完成返工"
    if key == "pur.overdueLines":
        if value >= 3:
            return "high", f"{value:g} 条采购行交期已过且未收满"
        if value > 0:
            return "medium", f"{value:g} 条采购行交期已过"
        return "low", "采购交期正常"
    if key == "sal.overdue":
        if value >= 3:
            return "high", f"{value:g} 张销售订单交货日期已过"
        if value > 0:
            return "medium", f"{value:g} 张销售订单交货日期已过"
        return "low", "发货交期正常"
    if key == "inv.belowSafety":
        if value >= 10:
            return "high", f"{value:g} 个 SKU 低于安全库存，存在断料风险"
        if value > 0:
            return "medium", f"{value:g} 个 SKU 低于安全库存"
        return "low", "库存水位正常"
    if key == "inv.openAlerts":
        if value > 0:
            return "medium", f"{value:g} 条库存预警未处理"
        return "low", "无库存预警"
    if key == "todo.approval":
        if value >= 10:
            return "medium", f"{value:g} 笔报工待审批，会延迟计入产量与工资"
        if value > 0:
            return "medium", f"{value:g} 笔报工待审批"
        return "low", "报工审批已清空"
    if key == "todo.dispatch":
        if value >= 10:
            return "medium", f"{value:g} 道工序待派工，下游会空转"
        if value > 0:
            return "medium", f"{value:g} 道工序待派工"
        return "low", "任务均已派工"
    if key == "todo.pendingAudit":
        if value >= 5:
            return "medium", f"{value:g} 张单据待审核，阻塞后续执行"
        if value > 0:
            return "low", f"{value:g} 张单据待审核"
        return "low", "无待审核单据"
    if key == "todo.andon":
        if value > 0:
            return "high", f"{value:g} 条安灯超时未响应，需立刻指派责任人"
        return "low", "安灯响应均在时限内"
    if key == "todo.device":
        if value >= 3:
            return "medium", f"{value:g} 台设备保养已到期"
        if value > 0:
            return "low", f"{value:g} 台设备保养已到期"
        return "low", "设备保养均在期内"
    if key == "andon.lineStop":
        if value > 0:
            return "high", f"当前 {value:g} 条安灯处于停线状态，产能正在流失"
        return "low", "无停线异常"
    if key == "andon.overdueResponse":
        if value > 0:
            return "high", f"{value:g} 条安灯已过响应时限仍无人接单"
        return "low", "安灯响应均在时限内"
    if key == "andon.unacked":
        if value >= 3:
            return "medium", f"{value:g} 条安灯待响应"
        if value > 0:
            return "low", f"{value:g} 条安灯待响应"
        return "low", "安灯均已接单"
    if key == "andon.open":
        return "low", "未闭环安灯"
    if key == "wage.payableAmount":
        return "low", "工资应付金额"
    # 其余指标只作背景信息，不参与风险判定
    return "low", ""


# ---------------------------------------------------------------- 事实包
def build_facts(
    overview: Mapping[str, Any],
    todos: Mapping[str, Any],
    trends: Mapping[str, Any],
) -> list[dict]:
    """把三份聚合结果摊平成扁平事实包（约 40 条），供分级与 AI 叙述共同使用。"""
    production = overview.get("production") or {}
    inventory = overview.get("inventory") or {}
    purchase = overview.get("purchase") or {}
    sales = overview.get("sales") or {}
    quality = overview.get("quality") or {}
    wage = overview.get("wage") or {}

    todo_index = {str(item.get("key")): item for item in todos.get("items") or []}
    facts: list[dict] = []

    def add(
        key: str,
        label: str,
        value: float,
        unit: str,
        group: str,
        link: str,
        *,
        delta: float | None = None,
        grade: bool = True,
    ) -> None:
        level, reason = _grade(key, value, overview) if grade else ("low", "")
        facts.append(
            {
                "key": key,
                "label": label,
                "value": round(float(value), 4),
                "unit": unit,
                "group": group,
                "link": link,
                "delta": delta,
                "level": level,
                "reason": reason,
            }
        )

    # ---- 生产
    add(
        "prod.todayGoodQty",
        "今日良品数",
        dec(production.get("todayGoodQty")),
        "件",
        "生产",
        "/rs/RS-01",
        delta=_ratio(
            float(dec(production.get("todayGoodQty"))),
            float(dec(production.get("yesterdayGoodQty"))),
        ),
    )
    add(
        "prod.todayDefectQty",
        "今日不良数",
        dec(production.get("todayDefectQty")),
        "件",
        "生产",
        "/qc/QC-01",
    )
    add(
        "prod.todayDefectRate",
        "今日不良率",
        dec(production.get("todayDefectRate")),
        "%",
        "生产",
        "/qc/QC-01",
        delta=round(
            float(dec(production.get("todayDefectRate")))
            - float(dec(production.get("last7DefectRate"))),
            2,
        ),
    )
    add("prod.woOpen", "在制工单", dec(production.get("woOpen")), "张", "生产", "/rs/RS-01")
    add(
        "prod.woDelayed",
        "逾期未完工工单",
        dec(production.get("woDelayed")),
        "张",
        "生产",
        "/rs/RS-01",
    )
    add(
        "prod.woDueSoon",
        "3 天内到期工单",
        dec(production.get("woDueSoon")),
        "张",
        "生产",
        "/rs/RS-01",
    )
    add(
        "prod.avgProgress",
        "工单平均进度",
        dec(production.get("avgProgress")),
        "%",
        "生产",
        "/rs/RS-01",
    )
    add(
        "prod.last7GoodQty",
        "近 7 日良品数",
        dec(production.get("last7GoodQty")),
        "件",
        "生产",
        "/rs/RS-01",
        grade=False,
    )
    add(
        "prod.last7DefectRate",
        "近 7 日不良率",
        dec(production.get("last7DefectRate")),
        "%",
        "生产",
        "/qc/QC-01",
        grade=False,
    )

    # ---- 库存
    add(
        "inv.totalSku",
        "在用 SKU 数",
        dec(inventory.get("skuCount")),
        "个",
        "库存",
        "/inv/INV-01",
        grade=False,
    )
    add(
        "inv.belowSafety",
        "低于安全库存 SKU",
        dec(inventory.get("belowSafetyCount")),
        "个",
        "库存",
        "/inv/INV-10",
    )
    add(
        "inv.openAlerts",
        "未处理库存预警",
        dec(inventory.get("openAlertCount")),
        "条",
        "库存",
        "/inv/INV-10",
    )
    add(
        "inv.totalAmount",
        "库存总金额",
        dec(inventory.get("totalAmount")),
        "元",
        "库存",
        "/inv/INV-01",
        grade=False,
    )

    # ---- 采购 / 销售
    add(
        "pur.openOrders",
        "在途采购单",
        dec(purchase.get("openOrders")),
        "张",
        "采购",
        "/pur/PUR-01",
        grade=False,
    )
    add(
        "pur.overdueLines",
        "逾期采购行",
        dec(purchase.get("overdueLines")),
        "条",
        "采购",
        "/pur/PUR-06",
    )
    add(
        "pur.pendingQty",
        "待收货数量",
        dec(purchase.get("pendingQty")),
        "件",
        "采购",
        "/pur/PUR-06",
        grade=False,
    )
    add(
        "sal.openOrders",
        "在执行销售单",
        dec(sales.get("openOrders")),
        "张",
        "销售",
        "/sal/SAL-03",
        grade=False,
    )
    add(
        "sal.overdue",
        "逾期未发货订单",
        dec(sales.get("overdue")),
        "张",
        "销售",
        "/sal/SAL-03",
    )
    add(
        "sal.pendingQty",
        "待发货数量",
        dec(sales.get("pendingQty")),
        "件",
        "销售",
        "/sal/SAL-03",
        grade=False,
    )

    # ---- 质量
    add(
        "qc.openDefects",
        "待处理不良记录",
        dec(quality.get("openDefects")),
        "条",
        "质量",
        "/qc/QC-01",
    )
    add(
        "qc.reworkOpen",
        "未完成返工单",
        dec(quality.get("reworkOpen")),
        "张",
        "质量",
        "/qc/QC-02",
    )
    add(
        "qc.topItemQty",
        f"不良 TOP1：{quality.get('topItem') or '无'}",
        dec(quality.get("topItemQty")),
        "件",
        "质量",
        "/qc/QC-01",
        grade=False,
    )

    # ---- 工资
    add(
        "wage.payableAmount",
        f"{wage.get('periodMonth') or '本期'}应付工资",
        dec(wage.get("payableAmount")),
        "元",
        "工资",
        "/rpt/RPT-10",
        grade=False,
    )

    # ---- 安灯（AI-023）：停线与超时响应优先级最高，排在待办之前
    andon = overview.get("andon") or {}
    add(
        "andon.lineStop",
        "停线安灯",
        dec(andon.get("lineStop")),
        "条",
        "安灯",
        "/mf/MF-03",
    )
    add(
        "andon.overdueResponse",
        "安灯超时未响应",
        dec(andon.get("overdueResponse")),
        "条",
        "安灯",
        "/mf/MF-03",
    )
    add(
        "andon.unacked",
        "安灯待接单",
        dec(andon.get("unacked")),
        "条",
        "安灯",
        "/mf/MF-03",
    )
    add(
        "andon.open",
        "未闭环安灯",
        dec(andon.get("open")),
        "条",
        "安灯",
        "/mf/MF-03",
        grade=False,
    )

    # ---- 待办（与上方指标有重叠，但待办带的是准确深链与文案）
    todo_specs = [
        ("andon", "安灯超时未响应", "条"),
        ("approval", "待审批报工", "笔"),
        ("dispatch", "待派工任务", "道"),
        ("pendingAudit", "待审核单据", "张"),
        ("stockAlert", "库存预警", "条"),
        ("defect", "待处理不良", "条"),
        ("rework", "未完成返工", "张"),
        ("device", "设备保养到期", "台"),
    ]
    for todo_key, label, unit in todo_specs:
        item = todo_index.get(todo_key)
        count = dec(item.get("count")) if item else dec(0)
        link = str(item.get("link")) if item else ""
        facts.append(
            {
                "key": f"todo.{todo_key}",
                "label": label,
                "value": round(float(count), 4),
                "unit": unit,
                "group": "待办",
                "link": link,
                "delta": None,
                "level": _grade(f"todo.{todo_key}", float(count), overview)[0],
                "reason": _grade(f"todo.{todo_key}", float(count), overview)[1],
            }
        )

    # ---- 趋势（近 7 日斜率），用于图上打点与「趋势」类叙述
    spark = list(production.get("spark") or [])[-7:]
    if len(spark) >= 3:
        values = [float(dec(row.get("goodQty"))) for row in spark]
        half = len(values) // 2
        early = sum(values[:half]) / max(half, 1)
        late = sum(values[half:]) / max(len(values) - half, 1)
        slope = round((late - early) / early * 100, 1) if early else None
        facts.append(
            {
                "key": "trend.goodQtySlope",
                "label": "近 7 日产量走势",
                "value": slope if slope is not None else 0.0,
                "unit": "%",
                "group": "趋势",
                "link": "/rs/RS-01",
                "delta": None,
                "level": "medium" if slope is not None and slope <= -20 else "low",
                "reason": (
                    f"近 3 日日均比前段下滑 {abs(slope):g}%"
                    if slope is not None and slope <= -20
                    else "产量走势平稳"
                ),
            }
        )
    return facts


# ---------------------------------------------------------------- 提示词
def briefing_messages(facts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """简报提示词。事实包只放数字与既有分级，不给大模型任何计算空间。"""
    slim = [
        {
            "key": item.get("key"),
            "label": item.get("label"),
            "value": item.get("value"),
            "unit": item.get("unit"),
            "level": item.get("level"),
        }
        for item in facts
    ]
    system = (
        "你是离散制造工厂生产经理的助理。用户会给出一份来自 MES 系统的事实包（JSON 数组），"
        "每条形如 {key, label, value, unit, level}，其中 level 已经由系统按阈值判定好。\n"
        "请写一份管理者上班第一眼要看的「今日生产简报」。\n\n"
        "硬性要求：\n"
        "1. 只能引用事实包中出现的数字，禁止自己加减、汇总、估算或编造任何数字；\n"
        "2. 先给结论，再给依据，不要复述所有指标，只挑今天最需要管理者动手的 1~3 件事；\n"
        "3. 简体中文，口语化，像同事当面汇报；不要 Markdown 标题、表格、代码块、emoji；\n"
        "4. risks 与 actions 里的 key 必须严格来自事实包，找不到对应项就少写几条；\n"
        "5. 若事实包里没有任何 high / medium 项，就直说整体平稳，并给出唯一一条建议关注项。\n\n"
        "只输出一个 JSON 对象，不要任何解释文字或代码围栏，结构为：\n"
        '{"headline": "一句话结论（不超过 30 字）",'
        ' "risks": [{"key": "事实包中的 key", "reason": "为什么值得关注（不超过 40 字）"}],'
        ' "actions": [{"text": "具体动作，动词开头（不超过 30 字）", "key": "关联的事实包 key"}],'
        ' "narrative": "2~4 句连贯的说明（不超过 160 字）"}'
    )
    user = "事实包：\n" + canonical_json(slim)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


# ---------------------------------------------------------------- 校验
def _sanitize(
    raw: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
    todo_links: Mapping[str, str],
) -> tuple[dict, list[str]]:
    """白名单校验：命不中事实包的 key 一律丢弃。

    返回 ``(清洗后的 payload, 丢弃原因列表)``。丢弃原因用于 ``degrade_reason``
    与单测断言，也让线上排障时能看出「模型胡编了哪些 key」。
    """
    index = {str(item.get("key")): item for item in facts}
    dropped: list[str] = []

    def pick_risk(item: Any) -> dict | None:
        if not isinstance(item, Mapping):
            dropped.append("risks: 非对象")
            return None
        key = str(item.get("key") or "").strip()
        fact = index.get(key)
        if fact is None:
            dropped.append(f"risks: 未知 key {key!r}")
            return None
        return {
            "key": key,
            "label": fact.get("label"),
            "value": fact.get("value"),
            "unit": fact.get("unit"),
            "level": fact.get("level"),
            "reason": str(item.get("reason") or fact.get("reason") or "")[:80],
            "link": fact.get("link") or "",
        }

    def pick_action(item: Any) -> dict | None:
        if not isinstance(item, Mapping):
            dropped.append("actions: 非对象")
            return None
        text = str(item.get("text") or "").strip()[:60]
        if not text:
            dropped.append("actions: 空文本")
            return None
        key = str(item.get("key") or "").strip()
        link = ""
        if not key:
            # 没指 key 的动作是纯建议，保留但不可点；指了未知 key 就是幻觉，丢弃
            return {"text": text, "key": "", "link": ""}
        if key in index:
            link = str(index[key].get("link") or "")
        elif key.removeprefix("todo.") in todo_links:
            link = todo_links[key.removeprefix("todo.")]
        else:
            dropped.append(f"actions: 未知 key {key!r}")
            return None
        return {"text": text, "key": key, "link": link}

    risks = [r for r in (pick_risk(i) for i in (raw.get("risks") or [])) if r]
    actions = [a for a in (pick_action(i) for i in (raw.get("actions") or [])) if a]
    payload = {
        "headline": str(raw.get("headline") or "").strip()[:60],
        "risks": risks[:5],
        "actions": actions[:4],
        "narrative": str(raw.get("narrative") or "").strip()[:400],
    }
    return payload, dropped


# ---------------------------------------------------------------- 模板降级
def _template(
    facts: Sequence[Mapping[str, Any]],
    todo_links: Mapping[str, str],
) -> dict:
    """规则文案：大模型不可用时的兜底，质量必须能直接给老板看。"""
    ranked = sorted(
        [item for item in facts if item.get("level") in ("high", "medium")],
        key=lambda item: (LEVEL_ORDER[str(item.get("level"))], -float(item.get("value") or 0)),
    )
    high = [item for item in ranked if item.get("level") == "high"]
    if ranked:
        top = ranked[0]
        headline = f"{top['label']}{_fmt_value(top)}，建议今天优先处理"
        if high:
            headline = f"{len(high)} 项高风险，最急的是「{top['label']}」"
        risk_items = [
            {
                "key": item["key"],
                "label": item["label"],
                "value": item.get("value"),
                "unit": item.get("unit"),
                "level": item.get("level"),
                "reason": item.get("reason") or "",
                "link": item.get("link") or "",
            }
            for item in ranked[:5]
        ]
        action_items = [
            {
                "text": f"处理{item['label']}（{_fmt_value(item)}）",
                "key": item["key"],
                "link": item.get("link") or "",
            }
            for item in ranked[:3]
        ]
        narrative = "；".join(
            f"{item['label']}{_fmt_value(item)}" for item in ranked[:3]
        ) + "。系统按既定阈值判定以上项目需要今天跟进，其余指标可正常观察。"
    else:
        headline = "今日各项指标整体平稳"
        risk_items = []
        action_items = [
            {
                "text": "查看近 7 日产量走势",
                "key": "trend.goodQtySlope",
                "link": todo_links.get("dispatch") or "/rs/RS-01",
            }
        ]
        narrative = (
            "逾期工单、不良、库存预警、采购与发货交期均未触发阈值。"
            "建议保持当前节奏，重点关注近 7 日产量走势是否出现下滑。"
        )
    return {
        "headline": headline,
        "risks": risk_items,
        "actions": action_items,
        "narrative": narrative,
    }


def _fmt_value(fact: Mapping[str, Any]) -> str:
    value = float(dec(fact.get("value")))
    unit = str(fact.get("unit") or "")
    text = f"{value:g}"
    return f"{text}{unit}"


class AiBriefingService(BaseService):
    """今日 AI 生产简报：事实包 → 分级 → 大模型叙述 → 快照。"""

    # ------------------------------------------------------------ 对外入口
    @transactional
    async def briefing(self, params: Mapping[str, Any] | None = None) -> dict:
        """取今日简报；``refresh=1`` 时忽略快照强制重算。"""
        force = bool(get(params, "refresh"))
        today = dt.date.today()

        overview = await HomeService(self.session).overview({})
        todos = await HomeService(self.session).todos({})
        facts = build_facts(overview, todos, {})
        fingerprint = fact_hash(facts)

        snapshot = await self._load_snapshot(today)
        if snapshot and snapshot.fact_hash == fingerprint and not force:
            payload = dict(snapshot.payload or {})
            payload.update(
                {
                    "date": today.isoformat(),
                    "cached": True,
                    "degraded": bool(snapshot.degraded),
                    "factHash": snapshot.fact_hash,
                    "model": snapshot.model or "",
                    "elapsedMs": snapshot.elapsed_ms,
                }
            )
            return payload

        return await self._generate(today, facts, fingerprint, overview, todos)

    # ------------------------------------------------------------ 生成
    async def _generate(
        self,
        today: dt.date,
        facts: list[dict],
        fingerprint: str,
        overview: Mapping[str, Any],
        todos: Mapping[str, Any],
    ) -> dict:
        todo_links = {
            str(item.get("key")): str(item.get("link") or "")
            for item in todos.get("items") or []
        }
        started = time.perf_counter()
        model = ""
        token_in = token_out = 0
        degraded = False
        reasons: list[str] = []

        content: dict[str, Any] = {}
        messages = briefing_messages(facts)
        llm = LlmClient(self.session)
        raw: dict[str, Any] = {}
        budget = BRIEFING_MAX_TOKENS
        try:
            for attempt in range(JSON_REPAIR + 1):
                result = await llm.chat(
                    messages,
                    json_mode=True,
                    temperature=BRIEFING_TEMPERATURE,
                    max_tokens=budget,
                )
                model = result.model
                token_in += result.prompt_tokens
                token_out += result.completion_tokens
                try:
                    if not (result.content or "").strip():
                        # 上游偶尔给回空 content（常见于 reasoning 类模型把预算耗在思考上）。
                        # 此时把空串塞进 assistant 轮次只会让模型继续沉默，故换一句直白催问。
                        raise ValueError("模型返回了空内容")
                    raw = parse_json_object(result.content)
                    break
                except (ValueError, TypeError) as exc:
                    # 排障用：降级原因只给用户看一句「输出不是合法 JSON」，
                    # 真正要判断是「被 max_tokens 截断」还是「模型跑偏」得看原文。
                    logger.warning(
                        "briefing llm output not json (attempt=%s, chars=%s, finish=%s, tokens=%s/%s): %r",
                        attempt,
                        len(result.content or ""),
                        result.finish_reason or "-",
                        result.prompt_tokens,
                        result.completion_tokens,
                        (result.content or "")[:800],
                    )
                    if attempt >= JSON_REPAIR:
                        degraded = True
                        if not (result.content or "").strip():
                            reasons.append("llm: 模型没有返回内容")
                        else:
                            reasons.append(f"llm: 输出不是合法 JSON（{str(exc)[:60]}）")
                        break
                    if result.finish_reason == "length":
                        # 被 max_tokens 截断：重问同一句也没用，先把预算翻倍
                        budget = min(budget * 2, BRIEFING_MAX_TOKENS_CAP)
                    # 与 ``LlmClient.chat_json`` 同一套「带着错误重问一次」策略；
                    # 空输出时不回填空 assistant 轮次，直接催一次。
                    messages = [
                        *messages,
                        *(
                            [{"role": "assistant", "content": result.content[:2000]}]
                            if (result.content or "").strip()
                            else []
                        ),
                        {
                            "role": "user",
                            "content": (
                                "上面的输出不是合法 JSON。请只输出一个 JSON 对象，"
                                "不要任何解释文字或代码围栏。"
                            )
                            if (result.content or "").strip()
                            else "请直接输出那个 JSON 对象，不要任何解释文字或代码围栏。",
                        },
                    ]
        except AppError as exc:
            # 未配置 / 关闭 / 超时 / 上游报错 —— 全部降级，页面不能白屏
            reasons.append(f"llm:{exc.code}")
            degraded = True
        else:
            if raw:
                content, dropped = _sanitize(raw, facts, todo_links)
                reasons.extend(dropped)
                if not content["headline"] or not content["narrative"]:
                    degraded = True
                    reasons.append("llm: 输出缺少 headline / narrative")

        if degraded or not content:
            content = _template(facts, todo_links)
            degraded = True
        else:
            # 大模型挑的重点若全被白名单砍掉，也补上规则结论，避免空页面
            if not content["risks"]:
                content["risks"] = _template(facts, todo_links)["risks"]
            if not content["actions"]:
                content["actions"] = _template(facts, todo_links)["actions"]

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        payload = self._assemble(
            today=today,
            content=content,
            facts=facts,
            todos=todos,
            overview=overview,
            fingerprint=fingerprint,
            model=model,
            elapsed_ms=elapsed_ms,
            degraded=degraded,
            reasons=reasons,
        )
        await self._save_snapshot(
            today=today,
            fingerprint=fingerprint,
            payload=payload,
            model=model,
            token_in=token_in,
            token_out=token_out,
            elapsed_ms=elapsed_ms,
            degraded=degraded,
            reason="; ".join(reasons)[:255],
        )
        return payload

    # ------------------------------------------------------------ 组装
    def _assemble(
        self,
        *,
        today: dt.date,
        content: Mapping[str, Any],
        facts: Sequence[Mapping[str, Any]],
        todos: Mapping[str, Any],
        overview: Mapping[str, Any],
        fingerprint: str,
        model: str,
        elapsed_ms: int,
        degraded: bool,
        reasons: Sequence[str],
    ) -> dict:
        counted = {key: 0 for key in LEVEL_ORDER}
        for item in facts:
            counted[str(item.get("level"))] = counted.get(str(item.get("level")), 0) + 1
        stable = [
            {
                "key": item["key"],
                "label": item["label"],
                "value": item.get("value"),
                "unit": item.get("unit"),
                "link": item.get("link") or "",
            }
            for item in facts
            if item.get("level") == "low"
        ]
        return {
            "date": today.isoformat(),
            "generatedAt": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "headline": str(content.get("headline") or ""),
            "narrative": str(content.get("narrative") or ""),
            "risks": list(content.get("risks") or []),
            "actions": list(content.get("actions") or []),
            "stable": stable[:12],
            "stats": {
                "high": counted.get("high", 0),
                "medium": counted.get("medium", 0),
                "low": counted.get("low", 0),
                "todoKinds": int(todos.get("kinds") or 0),
                "todoTotal": int(todos.get("total") or 0),
                "woRunning": int(dec((overview.get("production") or {}).get("woRunning"))),
            },
            "facts": list(facts),
            "degraded": degraded,
            "degradeReason": "; ".join(reasons)[:255],
            "model": model,
            "elapsedMs": elapsed_ms,
            "factHash": fingerprint,
            "cached": False,
        }

    # ------------------------------------------------------------ 快照
    async def _load_snapshot(self, today: dt.date) -> AiBriefing | None:
        """读今日快照；新表尚未迁移 / 查询异常时返回 ``None``（不进风险区）。"""
        try:
            return (
                await self.session.execute(
                    select(AiBriefing).where(
                        AiBriefing.tenant_id == self.tenant_id,
                        AiBriefing.brief_date == today,
                    )
                )
            ).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - 首页不能因为快照不可用而报错
            return None

    async def _save_snapshot(
        self,
        *,
        today: dt.date,
        fingerprint: str,
        payload: Mapping[str, Any],
        model: str,
        token_in: int,
        token_out: int,
        elapsed_ms: int,
        degraded: bool,
        reason: str,
    ) -> None:
        """同一天只保留一条；用 savepoint 隔离，写失败不影响主事务。"""
        try:
            async with self.session.begin_nested():
                row = (
                    await self.session.execute(
                        select(AiBriefing).where(
                            AiBriefing.tenant_id == self.tenant_id,
                            AiBriefing.brief_date == today,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = AiBriefing(tenant_id=self.tenant_id, brief_date=today)
                    self.session.add(row)
                row.fact_hash = fingerprint
                row.payload = dict(payload)
                row.model = model or None
                row.token_in = int(token_in)
                row.token_out = int(token_out)
                row.elapsed_ms = int(elapsed_ms)
                row.degraded = 1 if degraded else 0
                row.degrade_reason = reason or None
                await self.session.flush()
        except Exception:  # noqa: BLE001 - 快照只是加速手段，失败就下次重算
            return
