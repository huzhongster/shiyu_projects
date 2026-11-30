# -*- coding: utf-8 -*-
"""OEE 结论工具：就绪度、损失树、停机摘要。

``services/oee_service.py`` 已经把三要素、30 天 P5 理想节拍、停机区间合并和
质量率业务源定死。让模型自己拼 SQL 会把口径重新发明一遍，且一定和
``#/realtimedata`` 页面上的数字对不上。

三个工具都原样透传服务的 ``allowed`` / ``value=null`` / ``missing`` 语义：
算不出来就给「— + 缺什么」，不允许用别的字段凑近似值。
"""
from __future__ import annotations

from typing import Any

from subagents.core.tooling import tool


def _pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _num(value: Any, digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _hours(sec: Any) -> str:
    if sec is None:
        return "—"
    try:
        value = float(sec)
    except (TypeError, ValueError):
        return "—"
    if value < 3600:
        return f"{value / 60:.1f} min"
    return f"{value / 3600:.2f} h"


def _fail(exc: Exception) -> str:
    detail = getattr(exc, "message", "") or str(exc)
    hint = getattr(exc, "hint", "") or ""
    lines = [f"取数失败：{detail}"]
    if hint:
        lines.append(f"提示：{hint}")
    lines.append("不要在没有数据的情况下编造 OEE，请如实说明缺什么。")
    return "\n".join(lines)


def _header(payload: dict[str, Any]) -> list[str]:
    window = payload.get("window") or {}
    device = payload.get("device") or "—"
    lines = [
        "## OEE 就绪度",
        f"设备 {device}；窗口 {window.get('start', '—')} → {window.get('stop', '—')}"
        f"（{_num(window.get('hours'), 1)} h）",
        f"停机来源：{'MES 报警事件流' if payload.get('source') == 'mes' else '工序间隔推断'}"
        f"{'（降级）' if payload.get('source') != 'mes' else ''}",
    ]
    if payload.get("staleWarning"):
        lines.append(f"⚠ {payload['staleWarning']}")
    return lines


@tool
def oee_readiness(
    device: str = "",
    start: str = "",
    stop: str = "",
    with_proxy: bool = True,
) -> str:
    """查询 OEE 三要素就绪度：OEE 整值、可用率、性能率、质量率、门禁与口径提醒。

    参数：
    * device：工位/设备号，如 ``P0260A``；留空取工序记录最完整的默认工位。
    * start / stop：时间窗口，默认 ``-7d``。
    * with_proxy：保留参数，兼容接口；当前服务始终返回完整三要素。

    返回的是**服务层算好的值**。``allowed=false`` 时 OEE 必须是「—」，不要用
    可用率或性能率替代整值。性能率取近 30 天整包循环 P5，不是配置的 720 s。
    """
    try:
        from services import oee_service

        payload = oee_service.readiness(
            device=device, start=start, stop=stop, with_proxy=with_proxy
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    lines = _header(payload)
    gate = payload.get("oee") or {}
    lines.append("### OEE 整值")
    lines.append(f"- 结果：{gate.get('text') or '—'}")
    if not gate.get("allowed"):
        lines.append(f"- 门禁：不可输出；原因：{gate.get('reason') or '—'}")
    lines.append(
        f"- 三要素就绪 {_num(gate.get('elementsReady'))}/"
        f"{_num(gate.get('elementsTotal'))}；阻塞项："
        f"{'、'.join(gate.get('blockers') or []) or '无'}"
    )

    lines.append("### 三要素")
    for item in payload.get("elements") or []:
        status = item.get("statusText") or item.get("status") or "—"
        if item.get("source") == "inferred":
            status = f"{status}（推断）"
        lines.append(
            f"- {item.get('name')}：{_pct(item.get('value'))}（{status}）"
        )
        if item.get("formula"):
            lines.append(f"  公式：{item['formula']}")
        if item.get("missing"):
            lines.append(f"  缺：{'、'.join(item['missing'])}")
        for caveat in (item.get("caveats") or [])[:2]:
            lines.append(f"  口径：{caveat}")

    availability = payload.get("availability") or {}
    if availability:
        lines.append("### 可用率拆分")
        lines.append(
            f"- 运行 {_hours(availability.get('runSec'))} / 日历 "
            f"{_hours(availability.get('windowSec'))}；停机 "
            f"{_hours(availability.get('downSec'))}"
        )
        lines.append(f"- 口径：{availability.get('note') or '—'}")

    downtime = payload.get("downtime") or {}
    totals = downtime.get("totals") or {}
    if totals:
        lines.append("### 停机")
        lines.append(
            f"- 事件 {_num(totals.get('count'))} 条 / {totals.get('text') or _hours(totals.get('seconds'))}；"
            f"来源 {downtime.get('source') or payload.get('source') or '—'}"
        )
    if payload.get("caveats"):
        lines.append("### 口径提醒")
        for caveat in payload["caveats"][:6]:
            lines.append(f"- {caveat}")
    lines.append("")
    lines.append("> 算不出来的指标给「—」，不要用其它字段凑近似值。")
    return "\n".join(lines)


@tool
def oee_loss_tree(
    device: str = "",
    start: str = "",
    stop: str = "",
    takt: float = 0.0,
) -> str:
    """查询六大损失树：计划停机、故障、小停机、速度降低、不良、启动损失。

    参数：
    * device / start / stop：同 ``oee_readiness``。
    * takt：手动覆盖理想节拍（秒）；0 表示自动取 30 天 P5 / 配置节拍。

    损失按「秒」计量。``quantified=false`` 的节点（如启动损失）是**不知道原因或
    无法量化**，不是 0；回答时不要把它加进总损失。
    """
    try:
        from services import oee_service

        payload = oee_service.loss_tree(
            device=device, start=start, stop=stop, takt=takt
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    lines = ["## OEE 损失树"]
    lines.append(
        f"- 量化节点 {_num(payload.get('quantifiedCount'))}/6；"
        f"可归因 {_num(payload.get('attributedCount'))}/6；"
        f"量化损失 {_num(payload.get('quantifiedHours'), 2)} h；"
        f"覆盖率 {_pct(payload.get('coverage'))}"
    )
    lines.append(
        f"- 停机来源：{'MES 报警事件流' if payload.get('source') == 'mes' else '工序间隔推断（降级）'}"
    )
    lines.append("### 六大损失")
    lines.append("| # | 损失 | 要素 | 时长 | 次数 | 可量化 | 可归因 |")
    lines.append("| ---: | --- | --- | ---: | ---: | --- | --- |")
    for node in payload.get("nodes") or []:
        lines.append(
            f"| {node.get('no')} | {node.get('name')} | {node.get('elementName')} "
            f"| {node.get('text') if node.get('quantified') else '—'} "
            f"| {_num(node.get('count')) if node.get('quantified') else '—'} "
            f"| {'是' if node.get('quantified') else '否'} "
            f"| {'是' if node.get('attributed') else '否'} |"
        )
    reasons = [
        node for node in payload.get("nodes") or []
        if node.get("quantified") and node.get("reason")
    ]
    if reasons:
        lines.append("### 说明")
        for node in reasons[:4]:
            lines.append(f"- {node.get('name')}：{node.get('reason')}")
    if payload.get("caveat"):
        lines.append(f"> {payload['caveat']}")
    lines.append("> 「不可量化」不等于 0；不要把它加进总损失，也不要估算。")
    return "\n".join(lines)


@tool
def oee_downtime_summary(
    device: str = "",
    start: str = "",
    stop: str = "",
    source: str = "auto",
    takt: float = 0.0,
) -> str:
    """查询 OEE 口径的停机摘要：事件总数/时长、分档、班次、MTBF/MTTR、损失包数。

    参数：
    * device / start / stop / takt：同 ``oee_readiness``。
    * source：``auto``（默认）/ ``mes``（仅报警表）/ ``inferred``（仅工序间隔推断）。

    与 ``downtime_pareto`` 的区别：这里已经是**区间合并后**的 OEE 口径；停机
    分析页的逐条累加与区间并集是两套数，不能混用。
    """
    try:
        from services import oee_service

        payload = oee_service.downtime_summary(
            device=device, start=start, stop=stop, source=source or "auto", takt=takt
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    totals = payload.get("totals") or {}
    window = payload.get("window") or {}
    lines = [
        "## OEE 停机摘要",
        f"设备 {payload.get('device') or '—'}（{payload.get('deviceName') or '—'}）；"
        f"窗口 {window.get('start', '—')} → {window.get('stop', '—')}"
        f"（{_num(window.get('hours'), 1)} h）",
        f"来源：{payload.get('source') or '—'}；请求 {payload.get('sourceRequested') or 'auto'}"
        f"{'；降级 ' + str(payload.get('sourceFallback')) if payload.get('sourceFallback') else ''}",
        "### 总量",
        f"- 事件 {_num(totals.get('count'))} 条 / {totals.get('text') or _hours(totals.get('seconds'))}；"
        f"原始 {_num(totals.get('allCount'))} 条",
    ]
    quality = payload.get("quality") or {}
    if quality:
        lines.append(
            f"- 质量：剔除 0 秒 {_num(quality.get('droppedZero'))} 条，"
            f"短于 60 s {_num(quality.get('belowFloor'))} 条；{quality.get('ratioNote') or ''}"
        )

    buckets = totals.get("byBucket") or []
    if buckets:
        lines.append("### 分档")
        for row in buckets:
            lines.append(
                f"- {row.get('label') or row.get('code')}：{_num(row.get('count'))} 条 / "
                f"{_hours(row.get('sec'))}"
            )
    shifts = totals.get("byShift") or []
    if shifts:
        lines.append("### 班次")
        lines.append(
            "；".join(
                f"{row.get('label') or row.get('shift')} {_hours(row.get('sec'))}"
                for row in shifts
            )
        )

    mtbf = payload.get("mtbf") or {}
    if mtbf:
        lines.append("### MTBF / MTTR")
        lines.append(
            f"- MTBF {_num(mtbf.get('mtbfHours'), 2)} h；MTTR "
            f"{_num(mtbf.get('mttrMin'), 1)} min；计入事件 "
            f"{_num(mtbf.get('count'))} 条；置信度 {mtbf.get('confidence') or '—'}"
        )
    impact = payload.get("impact") or {}
    if impact:
        lines.append("### 损失折算")
        lines.append(
            f"- 基准 {impact.get('basisLabel') or '—'} "
            f"{_num(impact.get('basisSec'), 2)} s；停机折算 "
            f"{_num(impact.get('lostCycles'), 1)} 包"
        )

    sources = payload.get("sources") or {}
    if sources:
        lines.append("### 数据源")
        for key, item in sources.items():
            lines.append(
                f"- {item.get('label') or key}：{item.get('status') or '—'}"
                f"（{_num(item.get('rows'))} 条）"
                f"{'；' + str(item.get('reason')) if item.get('reason') else ''}"
            )
    lines.append("")
    lines.append(
        "> 这是区间合并后的 OEE 口径；停机分析页的逐条累加值更大，两者不能混用。"
    )
    return "\n".join(lines)


OEE_TOOLS = [oee_readiness, oee_loss_tree, oee_downtime_summary]
