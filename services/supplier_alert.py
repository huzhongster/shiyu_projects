# -*- coding: utf-8 -*-
"""services.supplier_alert —— 供应商风险预警规则引擎（docx 1.4.4 / 1.4.5）。

## 为什么要单独一层

"画像 → 预警 → 整改"是三个不同节奏的动作：
画像是**离线算分**（周快照），预警是**规则判定**（每条规则一套阈值与档位），
整改是**流程动作**（派单 / 8D / 闭环）。把规则写成代码会让"改阈值要发版"，
所以阈值全部外置到 ``conf/supplier_alert_rules.json``，本模块只做三件事：

1. :func:`evaluate` —— 拿一张算分卡（``jac_supplier_scorecard`` 一行）+ 该供应商
   当前未闭环的 SPC 判异规则码，跑一遍规则字典，返回命中清单；
2. :func:`push` —— 把命中清单落成 ``jac_supplier_alert`` 推送记录
   （``alert_id = {snapshot_date}-{code}``，与 ``/supplier/alerts`` 的投影 id 对齐，
   否则前端点击派单会 404）；
3. :func:`close_superseded` —— 新一期快照复评后，把上一期仍未闭环的推送记录置为
   ``closed``。**只在复评真的跑过之后才调**，否则会把还没人看的预警静默关掉。

## 规则字典的约定

* ``op``：``eq / ne / gt / gte / lt / lte / in / drop``。``drop`` 专指"评级较上期
  下降 N 档"（A>B>C>D>E），因为评级是枚举，用数值比较没有意义。
* ``metric`` 默认取 ``metrics`` 里的键；另支持派生键 ``risk_level / grade /
  score / riskScore / childScore / score_delta / vetO``。
* ``escalate``：同一指标的二级阈值（如 Cpk < 1.33 判异、< 1.0 红灯）。命中二级
  阈值时直接抬档，不再叠加两条预警 —— 一条指标只出一条记录，否则推送列表会被
  同一件事刷屏。
* 阈值单位跟随 ``metrics``：``iqc_pass_rate`` / ``otd_rate`` 是**百分数**
  （``91.67`` 表示 91.67%），不是 0-1 小数。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Sequence

from core.cache import ttl_cache
from core.paths import CONF_DIR
from dao import base as dao_base
from routes.api_v1.envelope import as_float, fmt_time, nn, now, round_or_none

__all__ = [
    "GRADE_RANK",
    "LEVEL_ORDER",
    "RULES_FILE",
    "close_superseded",
    "evaluate",
    "push",
    "rule",
    "rules",
    "summary",
]

RULES_FILE = CONF_DIR / "supplier_alert_rules.json"

#: 评级优劣序（数字越大越好），``drop`` 规则靠它算档差
GRADE_RANK: dict[str, int] = {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}
#: 报警档位优先级，红灯最前
LEVEL_ORDER: dict[str, int] = {"红灯": 0, "判异": 1, "预警": 2}

_TIMESTAMP = "%Y-%m-%d %H:%M:%S"


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _num(value: Any) -> float | None:
    """宽松转 float；``True/False`` 转 1/0（``veto`` 这类布尔指标要用）。"""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return as_float(value)


@ttl_cache(600, name="supplier_alert_rules")
def rules() -> list[dict[str, Any]]:
    """读规则字典（``conf/supplier_alert_rules.json``，缺文件返回空表）。

    缓 10 分钟：规则是**配置**，改完不该等重启，但也不必每张算分卡都读盘。
    """
    import json

    try:
        payload = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = payload.get("rules") if isinstance(payload, dict) else payload
    out: list[dict[str, Any]] = []
    for item in raw or []:
        code = _text(item.get("code"))
        if not code:
            continue
        out.append({
            "code": code,
            "name": _text(item.get("name")) or code,
            "dim": _text(item.get("dim")) or "overall",
            "metric": _text(item.get("metric")) or "score",
            "op": _text(item.get("op")) or "lt",
            "value": item.get("value"),
            "level": _text(item.get("level")) or "预警",
            "escalate": item.get("escalate") or None,
            "target": _text(item.get("target")) or "质量部",
            "action": _text(item.get("action")),
            "scoreDelta": _num(item.get("scoreDelta")) or 0.0,
            "push": 1 if item.get("push") else 0,
            "enabled": 1 if item.get("enabled", 1) else 0,
        })
    return out


def rule(code: str) -> dict[str, Any] | None:
    """按规则码取单条规则（``SUP-SPC-R1`` 这种带前缀的写法也认）。"""
    key = _text(code)
    if not key:
        return None
    return next((r for r in rules() if r["code"] == key), None)


# ══════════════════════════════════════════════════════════════════════
# 规则运算
# ══════════════════════════════════════════════════════════════════════
def _bare_rule(code: Any) -> str:
    """``SUP-SPC-R1`` / ``SUP-SPC-R1`` 前缀归一成裸 ``R1``（两侧都要归一）。

    判异明细的 ``ruleCode`` 对外是带前缀的（``SUP-SPC-R1``），而规则字典里
    ``value`` 写的是裸 ``R1`` —— 不归一就永远命中不了，且这种错配不会报错，
    只会静默少推预警。
    """
    text = _text(code)
    for prefix in ("SUP-SPC-", "SUP-"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _cmp(op: str, actual: Any, threshold: Any) -> bool:
    """单条比较。返回 ``False`` 表示"无法判定"或"未命中"。"""
    if op == "in":
        # 集合型指标（spc_rules）：actual 是规则码列表，threshold 是一个码
        bucket = actual if isinstance(actual, (list, tuple, set)) else [actual]
        return _bare_rule(threshold) in {_bare_rule(x) for x in bucket}
    if op == "drop":
        # 评级档差由 evaluate() 用 _grade_drop() 处理（枚举不能当数值比）
        return False
    left, right = _num(actual), _num(threshold)
    if left is None or right is None:
        return False
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if op == "gt":
        return left > right
    if op == "gte":
        return left >= right
    if op == "lte":
        return left <= right
    return left < right


def _grade_drop(current: Any, previous: Any) -> int | None:
    """评级下降了几档（``None`` = 无法比较，比如上期无卡）。"""
    cur = GRADE_RANK.get(_text(current))
    prev = GRADE_RANK.get(_text(previous))
    if cur is None or prev is None:
        return None
    return prev - cur


def _metric_map(
    card: dict[str, Any],
    *,
    prev_grade: str | None = None,
    spc_rules: Iterable[str] | None = None,
) -> dict[str, Any]:
    """把算分卡摊平成"指标 → 值"，供规则统一取值。"""
    metrics = card.get("metrics") or {}
    values: dict[str, Any] = dict(metrics) if isinstance(metrics, dict) else {}
    score, prev_score = _num(card.get("score")), _num(card.get("prevScore"))
    values.update({
        "risk_level": _text(card.get("risk")),
        "grade": _text(card.get("grade")),
        "grade_drop": _grade_drop(card.get("grade"), prev_grade),
        "score": score,
        "riskScore": _num(card.get("riskScore")),
        "childScore": _num(card.get("childScore")),
        "veto": 1.0 if card.get("veto") else 0.0,
        "score_delta": None if score is None or prev_score is None else round(score - prev_score, 2),
        "spc_rules": sorted({_text(x) for x in (spc_rules or []) if _text(x)}),
    })
    return values


def evaluate(
    card: dict[str, Any],
    *,
    prev_grade: str | None = None,
    spc_rules: Iterable[str] | None = None,
    only_push: bool = False,
) -> list[dict[str, Any]]:
    """跑规则字典，返回命中清单（红灯在前，同级按规则字典顺序）。

    Args:
        card: 算分卡（``supplier_score.scorecard()`` 的输出）。
        prev_grade: 上一期评级，``drop`` 规则与 ``grade_drop`` 指标要用。
        spc_rules: 该供应商当前未闭环的 SPC 规则码（裸 ``R1`` 或带前缀都行）。
        only_push: 只返回 ``push=1`` 的规则（自动推送整改任务时用）。
    """
    values = _metric_map(card, prev_grade=prev_grade, spc_rules=spc_rules)
    hits: list[dict[str, Any]] = []
    for item in rules():
        if not item["enabled"] or (only_push and not item["push"]):
            continue
        metric = item["metric"]
        op = item["op"]
        actual = values.get(metric)
        hit = False
        level = item["level"]
        threshold = item["value"]
        if op == "drop":
            drop = _grade_drop(actual, prev_grade)
            hit = drop is not None and drop >= (_num(threshold) or 1)
        elif op == "eq" and metric in ("risk_level", "grade"):
            hit = _text(actual) == _text(threshold)
        else:
            hit = _cmp(op, actual, threshold)
        # 二级阈值：命中即抬档（Cpk < 1.0 → 红灯），但只出一条记录
        escalate = item.get("escalate")
        if hit and isinstance(escalate, dict):
            if _cmp(_text(escalate.get("op")) or "lt", actual, escalate.get("value")):
                level = _text(escalate.get("level")) or level
                threshold = escalate.get("value")
                op = _text(escalate.get("op")) or op
        if not hit:
            continue
        hits.append({
            "ruleCode": item["code"],
            "ruleName": item["name"],
            "dimCode": item["dim"],
            "metricKey": metric,
            "metricValue": round_or_none(_num(actual), 4) if not isinstance(actual, list) else None,
            "thresholdValue": round_or_none(_num(threshold), 4)
            if not isinstance(threshold, str) else None,
            "op": op,
            "threshold": threshold,
            "alarmLevel": level,
            "scoreDelta": item["scoreDelta"],
            "targetDept": item["target"],
            "action": item["action"],
            "push": item["push"],
        })
    hits.sort(key=lambda h: (LEVEL_ORDER.get(h["alarmLevel"], 9), h["ruleCode"]))
    return hits


# ══════════════════════════════════════════════════════════════════════
# 推送 / 闭环
# ══════════════════════════════════════════════════════════════════════
def _fingerprint(code: str, date_part: str, hits: Sequence[dict[str, Any]]) -> str:
    """幂等指纹：同一供应商同一快照日的主规则只留一条推送记录。"""
    primary = hits[0]["ruleCode"] if hits else "NONE"
    return f"{code}|{date_part}|{primary}"[:48]


def _content(
    code: str, name: str, date_part: str, card: dict[str, Any], hits: Sequence[dict[str, Any]]
) -> str:
    """推送正文：把"为什么推"写清楚，责任人不用再点进系统猜。"""
    head = (
        f"供应商 {name or code}（{code}）在快照 {date_part} 综合评分 "
        f"{card.get('score')}（{card.get('grade') or '-'} "
        f"{card.get('gradeLabel') or ''}），风险等级 {card.get('risk') or '-'}，"
        f"风险分 {card.get('riskScore')}。"
    )
    lines = [
        f"· [{h['alarmLevel']}] {h['ruleName']}（{h['ruleCode']}）："
        f"{h['metricKey']} = {h['metricValue'] if h['metricValue'] is not None else h['threshold']}，"
        f"阈值 {h['threshold']}；要求：{h['action'] or '按标准 8D 流程响应'}"
        for h in hits
    ]
    return ("\n".join([head, *lines]))[:2048]


def push(
    card: dict[str, Any],
    hits: Sequence[dict[str, Any]],
    *,
    date_part: str | None = None,
    prev_grade: str | None = None,
    target_dept: str | None = None,
    target_person: str | None = None,
    supplier_name: str | None = None,
) -> dict[str, Any] | None:
    """命中清单 → ``jac_supplier_alert`` 推送记录（``alert_id={date}-{code}``）。

    返回 ``None`` 表示没有可推送的命中（此供应商当期不预警）。
    """
    code = _text(card.get("code"))
    if not code or not hits:
        return None
    date_part = _text(date_part) or _text(card.get("snapshotDate")) or str(now())[:10]
    primary = hits[0]
    name = _text(supplier_name) or _text(card.get("name")) or code
    dept = _text(target_dept) or primary["targetDept"] or "质量部"
    person = _text(target_person) or "待指定"
    payload = {
        "alert_id": f"{date_part}-{code}"[:64],
        "target_dept": dept,
        "target_person": person,
        "supplier_code": code,
        "supplier_name": name,
        "title": f"供应商 {code} 质量预警（{primary['alarmLevel']}）：{primary['ruleName']}"[:200],
        "content": _content(code, name, date_part, card, hits),
        "level": _text(card.get("risk")) or "中",
        "snapshot_date": date_part,
        "grade": _text(card.get("grade")) or None,
        "risk_score": round_or_none(_num(card.get("riskScore")), 2),
        "alarm_level": primary["alarmLevel"],
        "rule_code": primary["ruleCode"],
        "rule_name": primary["ruleName"],
        "dim_code": primary["dimCode"],
        "metric_key": primary["metricKey"],
        "metric_value": primary["metricValue"],
        "threshold_value": primary["thresholdValue"],
        "score_delta": round_or_none(
            None if _num(card.get("score")) is None or _num(card.get("prevScore")) is None
            else _num(card.get("score")) - _num(card.get("prevScore")), 2
        ),
        "status": "open",
        "fingerprint": _fingerprint(code, date_part, hits),
        "closed_at": None,
        "pushed_at": fmt_time(now()),
    }
    dao_base.upsert(
        "jac_supplier_alert",
        payload,
        update_columns=[
            "target_dept", "target_person", "supplier_name", "title", "content",
            "level", "grade", "risk_score", "alarm_level", "rule_code", "rule_name",
            "dim_code", "metric_key", "metric_value", "threshold_value",
            "score_delta", "fingerprint", "pushed_at",
        ],
    )
    return {**payload, "hits": list(hits), "generatedAt": fmt_time(now())}


def close_superseded(latest: str) -> int:
    """新一期快照复评完成后，把上一期仍处于 ``open/acked`` 的推送记录闭环。

    只动 ``snapshot_date < latest`` 的行：当期预警必须人工处理，不能被"下一轮
    扫一遍"自动关掉 —— 那等于把问题藏起来。
    """
    stamp = _text(latest)[:10]
    if not stamp:
        return 0
    sql = (
        "UPDATE jac_supplier_alert SET status='closed', closed_at=%s "
        "WHERE status IN ('open','acked') AND snapshot_date IS NOT NULL "
        "AND snapshot_date < %s"
    )
    return dao_base.execute(sql, [fmt_time(now()), stamp]) or 0


def summary() -> dict[str, Any]:
    """规则字典概要（前端展示"当前生效多少条规则"）。"""
    items = rules()
    by_dim: dict[str, int] = {}
    by_level: dict[str, int] = {}
    for item in items:
        by_dim[item["dim"]] = by_dim.get(item["dim"], 0) + 1
        by_level[item["level"]] = by_level.get(item["level"], 0) + 1
    return {
        "total": len(items),
        "enabled": sum(1 for x in items if x["enabled"]),
        "pushable": sum(1 for x in items if x["push"]),
        "byDim": by_dim,
        "byLevel": by_level,
        "generatedAt": fmt_time(datetime.now()),
    }
