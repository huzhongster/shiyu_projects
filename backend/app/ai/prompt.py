"""提示词组装。

**顺序是刚性的，别乱动**：``system`` → 目录 → 指标 → 约定 → 选中表 →
自定义字段 → 示例 → 问题。前四段在同一个租户内是稳定的，放在最前面可以吃到
DeepSeek / OpenAI 的 **前缀缓存**；租户差异（自定义字段）放最后。

三段提示词各管一件事：

* :func:`planner_messages` —— 让模型输出**一个 JSON 查询计划**（不许只说人话）
* :func:`narrator_messages` —— 拿着**真实数据行**写结论（不许编数字）
* :func:`sql_repair_messages` —— SQL 被守卫拒绝时带着原因重写一次

所有渲染函数都是**纯函数**，同样输入必须产出同样字节，否则前缀缓存就废了。
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Sequence

from app.ai.schema_card import SchemaCard, TableCard

#: 单表最多渲染多少字段（正常表 40 来个，全给也没问题，这里只防畸形数据）
MAX_FIELDS_PER_TABLE = 60

#: 示例最多几条
MAX_EXAMPLES = 6

#: 叙述时最多给模型看多少行真实数据
MAX_NARRATE_ROWS = 30

#: 固定的角色与数据规则
SYSTEM_PROMPT = """你是「草莓工业AI小工单」里的数据分析助手，服务对象是中小制造企业的车间主管、生产经理和老板。

你的工作分两步：
1. 把用户的中文问题翻译成一个查询计划（JSON）；
2. 拿到系统返回的真实数据后，用简体中文写 2~4 句结论。

【必须遵守的数据规则】
- 产量、良率、工时、计件工资一律以「报工记录」表为事实来源。
- 已冲销的红冲单不算数：只统计 approve_status IN ('NONE','APPROVED') 且 is_reverse = 0。
- 工单表上的 good_qty_total / output_qty_total 是冗余汇总列，可能滞后，禁止用它当产量。
- 不良明细表（report_defect）与报工表 JOIN 后不能再对报工表求 SUM，否则数据翻倍。
- 比率类指标（良率、不良率）用「分子合计 ÷ 分母合计」，不要对行级比率求平均。
- 金额、数量保留 2 位小数；百分比保留 1 位小数。
- tenant_id 由系统自动注入，你的 SQL 里不能出现 tenant_id 条件。

【工具规则】
- 优先用 report 工具：系统里有现成的固定报表，口径已经校准，覆盖大部分常见问题。
- 只有固定报表确实回答不了（跨表自由组合、特殊口径）时，才用 sql 工具。
- 你没有权限修改任何数据：只允许一条 SELECT。
- 用户没提时间范围时，默认最近 30 天，并在 why 里说明这一点。
- 用户说的日期要换算成 YYYY-MM-DD；"上个月"、"本月" 由你按今天推算。

【输出格式】
只输出一个 JSON 对象，不要任何解释文字、不要代码围栏：
{
  "tool": "report" | "sql",
  "code": "报表代码，仅 tool=report 时填",
  "params": { "dateFrom": "YYYY-MM-DD", "dateTo": "YYYY-MM-DD", "dimensions": ["..."], "filters": {} },
  "sql": "仅 tool=sql 时填，单条 SELECT，必须带 LIMIT",
  "chartHint": "table | bar | line | pie | number",
  "why": "一句话说明你为什么这么选（给用户看的）"
}"""

#: 固定报表的适用场景（随代码维护，别让模型自己猜）
REPORT_HINTS: dict[str, dict[str, Any]] = {
    "PROD_PROGRESS": {
        "answer": "工单做到哪一步了、谁在做、会不会延期、预计什么时候完工",
        "dims": [],
        "filters": ["statuses", "productId", "woNo"],
    },
    "OUTPUT_STATS": {
        "answer": "某段时间的产量/不良/良率，可按时间、产品、工序、员工、班组、部门、工单、不良项分组",
        "dims": ["time", "product", "process", "employee", "team", "dept", "wo", "defectItem"],
        "filters": ["productId", "processId", "employeeIds", "teamIds"],
    },
    "WO_SUMMARY": {
        "answer": "工单整体执行情况汇总：计划数、完工数、达成率、按期率",
        "dims": [],
        "filters": ["statuses", "productId", "customerId"],
    },
    "WIP": {
        "answer": "在制品有多少、卡在哪道工序、积压多久",
        "dims": [],
        "filters": ["processId", "productId"],
    },
    "DEFECT_ANALYSIS": {
        "answer": "不良集中在哪些不良项/工序/责任人，占比多少",
        "dims": [],
        "filters": ["defectItemId", "processId", "productId"],
    },
    "EMPLOYEE_PERF": {
        "answer": "每个员工/班组做了多少、良率多少、工时多少",
        "dims": [],
        "filters": ["employeeIds", "teamIds"],
    },
    "WAGE_SHEET": {
        "answer": "某段时间的计件工资、明细与合计",
        "dims": [],
        "filters": ["employeeIds", "teamIds"],
    },
    "INV_STOCK": {
        "answer": "库存进出存、期末结存、呆滞情况",
        "dims": [],
        "filters": ["productId", "warehouseIds"],
    },
    "ORDER_MARGIN": {
        "answer": "订单收入、五类成本与毛利、毛利率、亏损订单",
        "dims": [],
        "filters": ["customerId", "keyword", "onlyLoss", "marginThreshold"],
    },
    "AR_AGING": {
        "answer": "客户应收余额按账龄分档、超期金额、信用额度占用",
        "dims": [],
        "filters": ["customerId", "asOf"],
    },
    "AP_AGING": {
        "answer": "供应商应付余额按账龄分档、待付与超期金额",
        "dims": [],
        "filters": ["supplierId", "asOf"],
    },
    "CUSTOMER_STATEMENT": {
        "answer": "客户对账单汇总：期初、发货、退货、核销、收款、期末余额",
        "dims": [],
        "filters": ["customerId"],
    },
}


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=False)


def render_conventions(card: SchemaCard) -> str:
    if not card.conventions:
        return ""
    lines = [f"- {item}" for item in card.conventions]
    if card.counted_predicate:
        lines.append(f"- 有效报工的判定条件：{card.counted_predicate}")
    return "【统计约定】\n" + "\n".join(lines)


def render_catalog(card: SchemaCard) -> str:
    lines = card.catalog_lines()
    if not lines:
        return ""
    return "【可用的表】（一行一张，需要明细再用 tables 段的字段）\n" + "\n".join(lines)


def render_metrics(card: SchemaCard) -> str:
    if not card.metrics:
        return ""
    rows = [metric.brief(card.counted_predicate) for metric in card.metrics.values()]
    return "【指标口径】（问到这些词时按这里的口径算，不要自己发明公式）\n" + _json(rows)


def render_reports(card: SchemaCard) -> str:
    """固定报表目录 + 各自适用场景。``report`` 工具的参数就在这。"""
    from app.services.reports import catalog as report_catalog

    rows: list[dict[str, Any]] = []
    for item in report_catalog():
        hint = REPORT_HINTS.get(str(item["code"]), {})
        row: dict[str, Any] = {
            "code": item["code"],
            "name": item["name"],
            "group": item["group"],
            "when": hint.get("answer", item["name"]),
        }
        if hint.get("dims"):
            row["dimensions"] = hint["dims"]
        if hint.get("filters"):
            row["filters"] = hint["filters"]
        rows.append(row)
    return (
        "【固定报表 report 工具】（能覆盖的问题优先用它，口径已经校准）\n"
        "params 支持：dateFrom、dateTo、granularity(DAY|WEEK|MONTH)、dimensions、filters、pageSize\n"
        + _json(rows)
    )


def render_table(table: TableCard) -> str:
    head = table.brief()
    head["columns"] = [
        field.brief() for field in table.fields[:MAX_FIELDS_PER_TABLE]
    ]
    if table.joins:
        head["joins"] = list(table.joins)
    return _json(head)


def render_tables(card: SchemaCard, names: Iterable[str]) -> str:
    blocks: list[str] = []
    for name in names:
        table = card.table(name)
        if table is None:
            continue
        blocks.append(render_table(table))
    if not blocks:
        return ""
    return (
        "【选中表的字段】(kind 取值 dimension 维度 / measure 度量 / time 时间 / "
        "id 标识 / enum 枚举；also=同义词，enum=取值与中文；custom=true 是租户自定义字段，"
        "列名形如 cf_xxx，筛选请用它们)\n" + "\n".join(blocks)
    )


def render_custom_fields(card: SchemaCard, names: Iterable[str]) -> str:
    rows: list[dict[str, Any]] = []
    for name in names:
        table = card.table(name)
        if table is None:
            continue
        for field in table.custom_fields():
            row: dict[str, Any] = {
                "table": table.name,
                "column": field.name,
                "label": field.label,
                "type": field.type,
            }
            if field.enum:
                row["enum"] = dict(field.enum)
            if not field.aggregatable:
                row["onlyFilter"] = True
            if field.note:
                row["note"] = field.note
            rows.append(row)
    if not rows:
        return ""
    return (
        "【本租户的自定义字段】（由客户自行配置，含义以 label 为准；"
        "查询时用 column 这个列名，系统会自动翻译成对 custom_field_value 的取值）\n"
        + _json(rows)
    )


def render_examples(examples: Sequence[dict[str, Any]]) -> str:
    items = list(examples)[:MAX_EXAMPLES]
    if not items:
        return ""
    return "【参考问法】\n" + "\n".join(
        f"- 问：{item.get('question')}\n  答：{item.get('payload')}" for item in items
    )


def build_static_system(card: SchemaCard) -> str:
    """静态段：角色 + 约定 + 目录 + 指标 + 固定报表。租户内稳定，利于前缀缓存。"""
    parts = [
        SYSTEM_PROMPT,
        render_conventions(card),
        render_catalog(card),
        render_metrics(card),
        render_reports(card),
    ]
    return "\n\n".join(part for part in parts if part)


# ---------------------------------------------------------------------------
# 三个入口
# ---------------------------------------------------------------------------
def planner_messages(
    card: SchemaCard,
    question: str,
    *,
    tables: Iterable[str] = (),
    examples: Sequence[dict[str, Any]] = (),
    today: str = "",
) -> list[dict[str, Any]]:
    """规划阶段：让模型输出查询计划 JSON。"""
    names = list(tables)
    dynamic = "\n\n".join(
        part
        for part in (
            render_tables(card, names),
            render_custom_fields(card, names),
            render_examples(examples),
        )
        if part
    )
    user = (
        f"今天是 {today}。\n\n"
        + (dynamic + "\n\n" if dynamic else "")
        + f"【用户问题】\n{question}\n\n请输出查询计划 JSON。"
    )
    return [
        {"role": "system", "content": build_static_system(card)},
        {"role": "user", "content": user},
    ]


def narrator_messages(
    question: str,
    *,
    plan: dict[str, Any],
    columns: Sequence[dict[str, Any]],
    rows: Sequence[dict[str, Any]],
    summary: Any = None,
    totals: dict[str, Any] | None = None,
    truncated: bool = False,
    error: str = "",
) -> list[dict[str, Any]]:
    """叙述阶段：只依据真实数据写结论，禁止编数字。"""
    system = (
        "你是制造业数据分析助手，现在只需要把已经查好的数据讲清楚。\n"
        "规则：\n"
        "1. 只使用下面给出的数据，一个数字都不许编；数据里没有的就直说没有。\n"
        "2. 先给结论（最大的数、最突出的变化、最差的一项），再给一句原因或建议。\n"
        "3. 2~4 句，简体中文，别用 Markdown 标题、别用表格（前端会单独渲染表格）。\n"
        "4. 如果数据为空，直接说「这段时间没有查到数据」，并给一个可以放宽条件的建议。\n"
        "5. 不要说「根据您提供的数据」这类废话，直接讲内容。"
    )
    payload: dict[str, Any] = {
        "问题": question,
        "查询方式": plan.get("tool"),
        "查询说明": plan.get("why"),
        "列": [column.get("label") or column.get("key") for column in columns],
        "数据行数": len(rows),
        "数据": list(rows)[:MAX_NARRATE_ROWS],
    }
    if totals:
        payload["合计"] = totals
    if summary not in (None, {}, []):
        payload["系统汇总"] = summary
    if truncated:
        payload["提示"] = "数据已截断，只给出了前若干行"
    if error:
        payload["查询异常"] = error
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": _json(payload) + "\n\n请用中文写结论。"},
    ]


def sql_repair_messages(
    question: str,
    sql: str,
    reason: str,
    *,
    card: SchemaCard,
    tables: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """SQL 被守卫拒绝：带着拒绝原因只重写一次。"""
    names = list(tables)
    user = (
        "你上一条 SQL 被系统的安全校验拒绝了，请改写。\n\n"
        f"【原 SQL】\n{sql}\n\n"
        f"【拒绝原因】\n{reason}\n\n"
        f"【用户原问题】\n{question}\n\n"
        + (render_tables(card, names) + "\n\n" if names else "")
        + "请只输出一个 JSON 对象，格式同前：{\"tool\":\"sql\",\"sql\":\"...\",\"why\":\"...\"}"
    )
    return [
        {"role": "system", "content": build_static_system(card)},
        {"role": "user", "content": user},
    ]


__all__ = [
    "MAX_NARRATE_ROWS",
    "REPORT_HINTS",
    "SYSTEM_PROMPT",
    "build_static_system",
    "narrator_messages",
    "planner_messages",
    "render_catalog",
    "render_conventions",
    "render_custom_fields",
    "render_examples",
    "render_metrics",
    "render_reports",
    "render_table",
    "render_tables",
    "sql_repair_messages",
]
