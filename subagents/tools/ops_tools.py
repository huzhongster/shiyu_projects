# -*- coding: utf-8 -*-
"""生产运营工具：计划达成、停机帕累托、改善建议。

与 ``production_tools.py`` 那类「只产出 SQL 文本」的工具不同，这三个工具**直接
调用服务层**并返回已经算好、已经贴好口径的结论文本。原因：

* 计划达成与停机帕累托的分子分母都在服务层定死（生产日切分、区间并集去重、
  声明式计划/非计划划分）。让模型自己拼 SQL，等于把口径重新发明一遍，而且
  一定会和看板上的数字对不上。
* 服务层已经做了降级与门禁：取不到的指标给 ``value=null`` + ``missing`` 清单，
  而不是 0。工具必须原样透传这个「算不出来」，**不允许**用别的字段凑一个数。

返回的都是纯文本（不是 JSON）：LLM 直接读，省一次结构化解析，且能顺带把
「不能相加」「两套时长」「声明口径」这些提醒写在数字旁边。

所有工具吞异常并返回可读原因 —— 工具层失败不应该让模型去编数字。
"""
from __future__ import annotations

from typing import Any

from subagents.core.tooling import tool

#: 一个工具最多回多少行明细，避免把上下文塞满。
_MAX_ROWS = 12


def _text(seconds: Any) -> str:
    """秒 → 便于阅读的时长。空值给 ``—``，绝不写 0。"""
    if seconds is None:
        return "—"
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return "—"
    if value < 60:
        return f"{value:.0f} s"
    if value < 3600:
        return f"{value / 60:.1f} min"
    return f"{value / 3600:.2f} h"


def _pct(ratio: Any, digits: int = 1) -> str:
    if ratio is None:
        return "—"
    try:
        return f"{float(ratio) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _num(value: Any, digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _clip(text: Any, limit: int = 160) -> str:
    raw = " ".join(str(text or "").split())
    return raw if len(raw) <= limit else raw[: limit - 1] + "…"


def _fail(exc: Exception) -> str:
    detail = getattr(exc, "message", "") or str(exc)
    hint = getattr(exc, "hint", "") or ""
    lines = [f"取数失败：{detail}"]
    if hint:
        lines.append(f"提示：{hint}")
    lines.append("不要在没有数据的情况下编造指标，请如实说明缺什么。")
    return "\n".join(lines)


@tool
def plan_achievement_board(
    start: str = "",
    stop: str = "",
    station: str = "",
    plan_basis: str = "wo",
    anchor: str = "auto",
) -> str:
    """查询生产计划达成情况（Pack 达成率/欠产、按期收尾、节拍、工位分解、瓶颈、工单风险）。

    参数：
    * start/stop：时间窗口，如 ``2026-11-01``；留空表示锚点前 30 个生产日。
    * station：只看某工位，如 ``P0260A``；留空全线。
    * plan_basis：``wo``（默认，Pack 工单计划量按「每包过当前工位」摊到工位）
      或 ``takt``（按工序定额秒数分摊；当前设备目录大多没有定额，计划量显示 ``—``）。
    * anchor：``auto`` = 贴住业务数据最新时刻（演示数据冻结时必须用这个）；
      ``now`` = 数据库当前时间。

    主 KPI 只算 Pack（OrderType=4）：电芯/模组/Pack 的数量单位不同，不能相加。
    工单抽屉仍可通过 ``/api/v1/plan/orders`` 查看全部类型。
    返回文本里已经包含两段必读提醒：时间锚点是否滞后、以及哪些指标算不出来（门禁）。
    """
    try:
        from services import plan_service

        payload = plan_service.board(
            start=start,
            stop=stop,
            station=station,
            anchor_mode=anchor or "auto",
            plan_basis=plan_basis or "wo",
            parts="kpis,stations,bottleneck,risk",
        )
    except Exception as exc:  # noqa: BLE001 - 工具层统一降级
        return _fail(exc)

    anchor_block = payload.get("anchor") or {}
    window = payload.get("window") or {}
    scope = payload.get("scope") or {}
    lines: list[str] = ["## 计划达成看板"]
    lines.append(
        f"窗口 {window.get('start', '—')} → {window.get('stop', '—')}"
        f"（{_num(window.get('hours'), 1)} h，{_num(window.get('days'), 1)} 天）；"
        f"范围：{scope.get('station') or '全线'}"
    )
    if anchor_block.get("is_stale"):
        lines.append(
            f"⚠ 数据滞后 {anchor_block.get('lag_text', '—')}：业务表最新时刻 "
            f"{anchor_block.get('latest_data_at', '—')}，库当前时间 "
            f"{anchor_block.get('db_now', '—')}。所有指标以锚点为准，不是「此刻」。"
        )

    kpis = payload.get("kpis") or {}
    attainment = kpis.get("attainment") or {}
    progress = kpis.get("progress") or {}
    shortfall = kpis.get("shortfall") or {}
    close = kpis.get("onTimeClose") or {}
    takt = kpis.get("takt") or {}
    lines.append("### KPI")
    scope = attainment.get("scope") or "Pack"
    lines.append(
        f"- {scope} 达成率 {attainment.get('text') or _pct(attainment.get('value'), 2)}"
        f"（已生产 {_num(attainment.get('producedQty'))} / 计划 "
        f"{_num(attainment.get('requiredQty'))}，Pack 良品 "
        f"{_num(attainment.get('goodQty'))}，Pack NG {_num(attainment.get('ngQty'))}，"
        f"工单 {_num(attainment.get('orderCount'))}）"
    )
    if progress:
        lines.append(
            f"- 在制工单 {progress.get('orderCode', '—')}：数量进度 "
            f"{_pct(progress.get('qtyProgress'))} vs 时间进度 "
            f"{_pct(progress.get('timeProgress'))}"
            f"（{'健康' if progress.get('healthy') else '落后'}）"
        )
    lines.append(
        f"- 欠产 {_num(shortfall.get('value'))} {shortfall.get('unit') or '包'}"
        f"，涉及 {_num(shortfall.get('orderCount'))} 张工单"
    )
    lines.append(
        f"- 按期收尾 {close.get('text') or _fmt_close(close)}，"
        f"平均超期 {_num(close.get('avgOverdueMinutes'), 1)} min"
    )
    lines.append(
        f"- 实测节拍 {_num(takt.get('lineSeconds'), 1)} s/包 vs 理论 "
        f"{_num(takt.get('theorySeconds'), 1)} s/包"
        f"（{_pct(takt.get('attainment'))}，>100% 表示快于理论）"
    )

    stations = payload.get("stations") or []
    if stations:
        lines.append("### 工位分解")
        lines.append("| 工位 | 计划量 | 实际加工 | 差异 | 节拍 s/包 | NG 率 | 空转 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for row in stations[:_MAX_ROWS]:
            gap = row.get("gapQty") if row.get("gapComparable") else None
            lines.append(
                f"| {row.get('station')} {row.get('stationName') or ''} "
                f"| {_num(row.get('planQty'), 0)} | {_num(row.get('actualPacks'))} "
                f"| {'—' if gap is None else f'{gap:+.0f}'} "
                f"| {_num(row.get('taktSeconds'), 1)} | {_pct(row.get('ngRate'), 2)} "
                f"| {row.get('idleText') or _text(row.get('idleSeconds'))} |"
            )
        if not all(row.get("gapComparable") for row in stations):
            lines.append(
                "> 差异列为 ``—`` 的工位是 ``plan_basis=takt`` 或该工位没有定额秒数："
                "计划量不可派生，不要据此判断哪个工位欠产。"
            )

    bottleneck = payload.get("bottleneck") or {}
    if bottleneck.get("station"):
        lines.append("### 瓶颈")
        lines.append(
            f"- {bottleneck.get('station')} {bottleneck.get('stationName') or ''} "
            f"节拍 {_num(bottleneck.get('taktSeconds'), 1)} s/包，"
            f"最快站 {bottleneck.get('fastestStation')} "
            f"{_num(bottleneck.get('fastestTaktSeconds'), 1)} s/包，"
            f"不均衡 {_pct(bottleneck.get('imbalance'))}；"
            f"折算产能差 {_num(bottleneck.get('lossEstimatePacks'))} 包"
        )
        for step in (bottleneck.get("chain") or [])[:3]:
            lines.append(f"  - {step}")
        if bottleneck.get("note"):
            lines.append(f"  注：{_clip(bottleneck.get('note'))}")

    risk = payload.get("risk") or {}
    counts = risk.get("counts") or {}
    if counts:
        lines.append("### 工单风险")
        lines.append(
            f"- 高风险 {_num(counts.get('high'))} / 关注 {_num(counts.get('mid'))} / "
            f"正常 {_num(counts.get('low'))} / 已逾期 {_num(counts.get('overdue'))} / "
            f"按期 {_num(counts.get('onTime'))} / 已完成 {_num(counts.get('done'))}"
        )
        for item in (risk.get("items") or [])[:5]:
            lines.append(
                f"  - {item.get('orderCode')} 风险 {item.get('levelText') or item.get('level')}"
                f"：{_clip(item.get('reason'), 90)}"
            )

    gates = payload.get("gates") or []
    blocked = [g for g in gates if str(g.get("status") or "") != "ready"]
    if blocked:
        lines.append("### 数据就绪度门禁（算不出来的指标）")
        for gate in blocked[:6]:
            lines.append(
                f"- {gate.get('name')}：—（{gate.get('statusText') or gate.get('status')}）；"
                f"缺 {_clip('、'.join(gate.get('missing') or []), 80)}；"
                f"解锁 {_clip('、'.join(gate.get('unlock') or []), 80)}"
            )
        lines.append("> 这些指标一律显示「—」，不要用其它字段替代，也不要估算。")

    caveats = payload.get("caveats") or []
    if caveats:
        lines.append("### 口径提醒")
        for note in caveats[:4]:
            lines.append(f"- {_clip(note)}")
    return "\n".join(lines)


def _fmt_close(close: dict[str, Any]) -> str:
    return f"{_num(close.get('onTime'))}/{_num(close.get('due'))}"


@tool
def downtime_pareto(
    dimension: str = "byCode",
    top: int = 10,
    start: str = "",
    stop: str = "",
    station: str = "",
    anchor: str = "auto",
) -> str:
    """查询停机分布：总量 KPI + 时长分档 + 计划/非计划划分 + 指定维度的帕累托。

    参数：
    * dimension：``byCode``（报警码，默认）/ ``byGroup``（大类）/ ``byStation``（工位）
      / ``bySeverity``（严重度）/ ``byHour``（小时段，按时间顺序，不是帕累托）。
    * top：明细返回前几名，默认 10。
    * start/stop/station/anchor：同 ``plan_achievement_board``。

    注意：返回的是**逐条累加**的停机时长；同一工位并行报警会各算一次，所以另有
    「合并（区间并集）」的数字。两者不能混用，与 OEE 页对齐要用合并值。
    """
    try:
        from services import downtime_insight_service

        payload = downtime_insight_service.board(
            start=start,
            stop=stop,
            station=station,
            anchor_mode=anchor or "auto",
            parts="kpis,classification,buckets,pareto",
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    anchor_block = payload.get("anchor") or {}
    window = payload.get("window") or {}
    kpis = payload.get("kpis") or {}
    lines = ["## 停机分析"]
    lines.append(
        f"窗口 {window.get('start', '—')} → {window.get('stop', '—')}"
        f"（{_num(window.get('hours'), 1)} h）；范围：{station or '全线'}"
    )
    if anchor_block.get("is_stale"):
        lines.append(
            f"⚠ 数据滞后 {anchor_block.get('lag_text', '—')}，锚点 "
            f"{anchor_block.get('at') or anchor_block.get('latest_data_at')}。"
        )
    lines.append("### 总量")
    lines.append(
        f"- 非计划 {kpis.get('unplannedText') or _text(kpis.get('unplannedSeconds'))}"
        f"（{_num(kpis.get('unplannedEvents'))} 次，占窗口 "
        f"{_pct(kpis.get('unplannedShare'))}）；计划 "
        f"{kpis.get('plannedText') or _text(kpis.get('plannedSeconds'))}"
        f"（{_num(kpis.get('plannedEvents'))} 次）"
    )
    lines.append(
        f"- 合并后非计划（区间并集，去重）"
        f"{kpis.get('mergedUnplannedText') or _text(kpis.get('mergedUnplannedSeconds'))}"
        f"，重叠 {_pct(kpis.get('overlapShare'))}；与 OEE 对账请用这个数"
    )
    lines.append(
        f"- MTTR {_text(kpis.get('mttrSeconds'))}，MTBF {_text(kpis.get('mtbfSeconds'))}；"
        f"窗口停机占比 {_pct(kpis.get('shareOfWindow'))}"
    )

    buckets = payload.get("buckets") or []
    if buckets:
        lines.append("### 时长分档（同一次停机只落一档）")
        for row in buckets:
            lines.append(
                f"- {row.get('name') or row.get('key')}：{_num(row.get('count'))} 条 / "
                f"{row.get('secText') or _text(row.get('sec'))}（{_pct(row.get('share'))}）"
            )

    classification = payload.get("classification") or {}
    planned = classification.get("planned") or []
    if planned:
        lines.append(
            "### 计划 / 非计划划分（声明式口径）\n"
            f"- 计作**计划停机**的报警码："
            f"{'、'.join(str(c.get('code')) + '（' + str(c.get('name')) + '）' for c in planned[:8])}\n"
            "- 其余报警码一律算非计划。库里没有这个字段，换口径会等比例改变非计划时长，"
            "所以任何「计划 vs 非计划」的结论都要带上「声明口径」四个字。"
        )

    pareto = payload.get("pareto") or {}
    rows = pareto.get(dimension) or pareto.get("byCode") or []
    label = {
        "byCode": "报警码",
        "byGroup": "大类",
        "byStation": "工位",
        "bySeverity": "严重度",
        "byHour": "小时段",
    }.get(dimension, dimension)
    lines.append(f"### 帕累托（按{label}）")
    if not rows:
        lines.append(
            "> 窗口内没有停机事件（`Pack_EquipmentAlarmLog` 当前为 0 行），"
            "所以没有帕累托可排；这不是「停机为 0」的业务结论。"
        )
    else:
        total = sum(float(r.get("sec") or 0) for r in rows)
        lines.append(f"| 排名 | {label} | 名称 | 时长 | 占比 | 次数 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        cumulative = 0.0
        for index, row in enumerate(rows[: max(1, int(top or 10))], start=1):
            sec = float(row.get("sec") or 0)
            cumulative += sec
            lines.append(
                f"| {index} | {row.get('key')} | {row.get('name') or ''} "
                f"| {_text(sec)} | {_pct(sec / total if total else None)} "
                f"| {_num(row.get('events'))} |"
            )
        if total:
            lines.append(
                f"- 前 {min(len(rows), int(top or 10))} 项累计占 "
                f"{_pct(cumulative / total)}（这是逐条累加口径）"
            )
        if dimension == "byHour":
            lines.append("> 小时段是按时间排的，不是帕累托排序，不要算累计占比。")
    return "\n".join(lines)


@tool
def improvement_advice(
    start: str = "",
    stop: str = "",
    station: str = "",
    severity: str = "",
    limit: int = 8,
) -> str:
    """生成停机改善建议（8 条固定规则现算，含证据、预期收益与责任方）。

    参数：
    * start/stop/station：同 ``plan_achievement_board``。
    * severity：只保留指定等级，``critical`` / ``high`` / ``mid`` / ``low``；留空全部。
    * limit：最多返回几条，默认 8。

    每条建议的「预期收益」都按同一批停机秒数**分别**测算，**不能相加**（换型与
    帕累托首位可能指向同一段停机）。回答时不要把它们加起来当总收益。
    """
    try:
        from services import advice_engine

        payload = advice_engine.generate(
            start=start, stop=stop, station=station, anchor_mode="auto"
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    wanted = str(severity or "").strip().lower()
    items = [
        item
        for item in (payload.get("items") or [])
        if not wanted or item.get("severity") == wanted
    ]
    summary = payload.get("summary") or {}
    caliber = payload.get("caliber") or {}
    lines = ["## 改善建议"]
    lines.append(
        f"共 {len(items)} 条（全部 {_num(summary.get('count'))} 条；"
        f"严重 {_num((summary.get('bySeverity') or {}).get('critical'))} / "
        f"高 {_num((summary.get('bySeverity') or {}).get('high'))} / "
        f"中 {_num((summary.get('bySeverity') or {}).get('mid'))} / "
        f"低 {_num((summary.get('bySeverity') or {}).get('low'))}）"
    )
    for index, item in enumerate(items[: max(1, int(limit or 8))], start=1):
        metric = item.get("metric") or {}
        expected = item.get("expected") or {}
        lines.append(
            f"### {index}. [{item.get('severityText') or item.get('severity')}] "
            f"{item.get('title')}"
        )
        lines.append(f"- 现象：{_clip(item.get('detail'), 220)}")
        if item.get("station"):
            # `stationName` 在重复故障类建议里是空的（后端不返回），不要拼出「P0260A 」这种尾巴。
            lines.append(
                f"- 位置：{item.get('station')} {item.get('stationName') or ''}".rstrip()
            )
        if item.get("code"):
            lines.append(
                f"- 报警码：{item.get('code')} {item.get('codeName') or ''}".rstrip()
            )
        if metric.get("label"):
            lines.append(f"- 指标：{metric.get('label')} {metric.get('text') or metric.get('value')}")
        if expected.get("savedText"):
            lines.append(
                f"- 预期：{expected.get('savedText')}"
                f"{'（约 ' + str(expected.get('savedPacks')) + ' 包）' if expected.get('savedPacks') else ''}"
                f"；依据：{_clip(expected.get('basis'), 90)}"
            )
        for action in (item.get("actions") or [])[:3]:
            lines.append(f"  - 动作：{_clip(action, 120)}")
        if item.get("owner"):
            lines.append(f"- 责任：{item.get('owner')}；当前状态：{item.get('statusText') or item.get('status')}")
    if summary.get("nettedNote"):
        lines.append(f"> {summary['nettedNote']}")
    if caliber.get("note"):
        lines.append(f"> {_clip(caliber['note'])}")
    return "\n".join(lines)


OPS_TOOLS = [plan_achievement_board, downtime_pareto, improvement_advice]
