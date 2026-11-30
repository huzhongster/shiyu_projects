# -*- coding: utf-8 -*-
"""质量运营结论工具：EOL、拧紧、焊接、涂胶。

这些工具直接调用 ``services/quality_ops_service.py``，返回已经按业务口径算好
的结论，而不是让模型自己拼 SQL 重算。口径固定为：

* EOL：首测 = 同包窗口内第一条，最终 = 最后一条；
* 拧紧：按 ``BatteryPackCode + TightenPositionId`` 取首测/末次；
* 焊接：按包关联参数与检测结果，不按 Position 硬连；
* 涂胶：只使用启用中的规格限，越界占比过高时提示规格错配，不直接判 NG。

所有工具吞异常并返回可读原因。数据库/服务不可用时必须明说，不能编数字。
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


def _fail(exc: Exception) -> str:
    detail = getattr(exc, "message", "") or str(exc)
    hint = getattr(exc, "hint", "") or ""
    lines = [f"取数失败：{detail}"]
    if hint:
        lines.append(f"提示：{hint}")
    lines.append("不要在没有数据的情况下编造指标，请如实说明缺什么。")
    return "\n".join(lines)


def _window_line(window: dict[str, Any]) -> str:
    return (
        f"窗口 {window.get('start', '—')} → {window.get('stop', '—')}"
        f"（{_num(window.get('hours'), 1)} h，{_num(window.get('days'), 1)} 天）"
    )


def _filters(filters: dict[str, Any]) -> str:
    parts = []
    if filters.get("station"):
        parts.append(f"工位 {filters['station']}")
    if filters.get("product"):
        parts.append(f"产品 {filters['product']}")
    if filters.get("workOrder"):
        parts.append(f"工单 {filters['workOrder']}")
    return "；".join(parts) or "全线 / 全产品"


def _empty(quality: dict[str, Any], source: str) -> list[str]:
    if not quality.get("empty"):
        return []
    return [
        f"> 数据源为空：{source} 在窗口内没有记录。",
        "> 这不是「0 个不良」，而是没有取到测试/工艺数据；请先确认数据采集与时间窗。",
    ]


@tool
def quality_ops_overview(
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> str:
    """质量运营总览：EOL 首测/最终良率、拧紧点级合格率、焊接 NG、涂胶规格窗口。

    参数：
    * window：相对窗口，默认 ``-30d``；也可用 ``start`` / ``stop`` 显式指定。
    * station / product：工位、产品型号筛选，留空为全线。

    返回四个质量域的头部 KPI，并明确每个域的数据源是否为空。需要下钻时再调用
    ``eol_quality`` / ``screw_quality`` / ``welding_quality`` / ``glue_window``。
    """
    try:
        from services import quality_ops_service

        payload = quality_ops_service.overview(
            window=window, start=start, stop=stop, station=station, product=product
        )
    except Exception as exc:  # noqa: BLE001 - 工具层统一降级
        return _fail(exc)

    eol = payload.get("eol") or {}
    screw = payload.get("screw") or {}
    welding = payload.get("welding") or {}
    glue = payload.get("glue") or {}
    lines = ["## 质量运营总览", _window_line(payload.get("window") or {})]
    lines.append(f"范围：{_filters({'station': station, 'product': product})}")
    lines.append("### EOL 终检")
    lines.append(
        f"- 测试包数 {_num(eol.get('packs'))}；首测通过率 "
        f"{_pct(eol.get('fpy'))}；最终良率 {_pct(eol.get('finalYield'))}；"
        f"复测率 {_pct(eol.get('retestRate'))}"
    )
    lines.append(f"- 首测 NG {_num(eol.get('firstNg'))} 包")
    lines.append("### 拧紧")
    lines.append(
        f"- 拧紧点 {_num(screw.get('points'))}；点级首测 "
        f"{_pct(screw.get('pointFirstPass'))} / 末次 "
        f"{_pct(screw.get('pointFinalPass'))}；包级首测 "
        f"{_pct(screw.get('packFirstPass'))}"
    )
    lines.append(f"- 首测 NG 包 {_num(screw.get('firstNgPacks'))}")
    lines.append("### 焊接")
    lines.append(
        f"- 检测包数 {_num(welding.get('packs'))}；检测点 NG 率 "
        f"{_pct(welding.get('pointNgRate'))}；末次 NG 包率 "
        f"{_pct(welding.get('finalNgPackRate'))}"
    )
    lines.append(f"- 末次 NG 包 {_num(welding.get('finalNgPacks'))}")
    lines.append("### 涂胶")
    lines.append(
        f"- 涂胶包数 {_num(glue.get('packs'))}；NG 率 "
        f"{_pct(glue.get('ngRate'))}；规格限错配 "
        f"{'是' if glue.get('specMismatch') else '否'}"
    )
    if payload.get("quality", {}).get("empty"):
        lines.append("")
        lines.extend(
            [
                "> EOL 与拧紧数据源在窗口内都为空。",
                "> 先确认 Pack_TestEOL / Pack_BatteryScrew 的采集时间窗，不要把空表解释成 0 不良。",
            ]
        )
    lines.append("")
    lines.append(
        "> 口径：EOL 首测/最终按同包首末条；拧紧按包+拧紧点首末次；"
        "焊接按包关联参数；涂胶只使用启用中的规格限。"
    )
    return "\n".join(lines)


@tool
def eol_quality(
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
    work_order: str = "",
) -> str:
    """EOL 终检下钻：首测通过率、最终良率、复测恢复、NG 测试项 Pareto 与近期 NG 包。

    参数：
    * window / start / stop：时间窗口。
    * station / product / work_order：工位、产品、工单筛选。

    首测 = 同包窗口内第一条，最终 = 最后一条。窗口边界把同一包拆到两个窗口时，
    会按两个包计，回答时必须带上窗口。
    """
    try:
        from services import quality_ops_service

        payload = quality_ops_service.eol_quality(
            window=window,
            start=start,
            stop=stop,
            station=station,
            product=product,
            work_order=work_order,
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    kpis = payload.get("kpis") or {}
    recovery = payload.get("recovery") or {}
    lines = ["## EOL 终检", _window_line(payload.get("window") or {})]
    lines.append(f"范围：{_filters(payload.get('filters') or {})}")
    lines.extend(_empty(payload.get("quality") or {}, "Pack_TestEOL"))
    lines.append("### KPI")
    lines.append(
        f"- 测试 {_num(kpis.get('tests'))} 次 / {_num(kpis.get('packs'))} 包；"
        f"首测通过率 {_pct(kpis.get('fpy'))}（{_num(kpis.get('firstOk'))} OK / "
        f"{_num(kpis.get('firstNg'))} NG）"
    )
    lines.append(
        f"- 最终良率 {_pct(kpis.get('finalYield'))}；复测率 "
        f"{_pct(kpis.get('retestRate'))}（{_num(kpis.get('retestPacks'))} 包复测）"
    )
    lines.append(
        f"- NG 测试项 {_num(kpis.get('ngTests'))} 次；首测转 OK "
        f"{_num(recovery.get('firstNgToOk'))} 包，首测 NG 最终仍 NG "
        f"{_num(recovery.get('firstNgToNg'))} 包"
    )

    programs = payload.get("ngByProgram") or []
    if programs:
        lines.append("### NG 测试项 Top")
        lines.append("| 测试项 | NG 次数 | 涉及包 |")
        lines.append("| --- | ---: | ---: |")
        for row in programs[:8]:
            lines.append(
                f"| {row.get('program') or '—'} | {_num(row.get('count'))} "
                f"| {_num(row.get('packs'))} |"
            )

    by_product = payload.get("ngByProduct") or []
    if by_product:
        lines.append("### NG 产品分布")
        lines.append(
            "；".join(
                f"{row.get('key')} {_num(row.get('tests'))} 次/{_num(row.get('packs'))} 包"
                for row in by_product[:5]
            )
        )

    recent = payload.get("recentNg") or []
    if recent:
        lines.append("### 近期 NG 包")
        for row in recent[:5]:
            failed = "、".join(row.get("failedPrograms") or []) or "未解析测试项"
            lines.append(
                f"- {row.get('packCode')} @ {row.get('endTime') or row.get('startTime')}"
                f"（{row.get('station') or '—'}）：{failed}"
            )
    lines.append("")
    lines.append(
        "> 口径：首测=同包窗口内第一条；最终=最后一条。窗口边界会把跨窗包拆成两个包。"
    )
    return "\n".join(lines)


@tool
def screw_quality(
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> str:
    """拧紧质量下钻：点级/包级首测与末次合格率、重试分布、高 NG 工位与点位。

    不能直接按行算合格率：同一颗螺丝可能重试多次，首测失败但末次合格。工具
    已按 ``BatteryPackCode + TightenPositionId`` 取首测/末次，点级与包级分母不同。
    """
    try:
        from services import quality_ops_service

        payload = quality_ops_service.screw_quality(
            window=window, start=start, stop=stop, station=station, product=product
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    kpis = payload.get("kpis") or {}
    lines = ["## 拧紧质量", _window_line(payload.get("window") or {})]
    lines.append(f"范围：{_filters(payload.get('filters') or {})}")
    lines.extend(_empty(payload.get("quality") or {}, "Pack_BatteryScrew"))
    lines.append("### KPI")
    lines.append(
        f"- 原始行 {_num(kpis.get('rows'))}；包 {_num(kpis.get('packs'))}；"
        f"拧紧点 {_num(kpis.get('points'))}；原始 NG 行 {_num(kpis.get('ngRows'))}"
    )
    lines.append(
        f"- 点级首测 {_pct(kpis.get('pointFirstPass'))}（NG "
        f"{_num(kpis.get('firstNgPoints'))} 点）；点级末次 "
        f"{_pct(kpis.get('pointFinalPass'))}（NG {_num(kpis.get('finalNgPoints'))} 点）"
    )
    lines.append(
        f"- 包级首测 {_pct(kpis.get('packFirstPass'))}；首测 NG 包 "
        f"{_num(kpis.get('firstNgPacks'))}；末次 NG 包 {_num(kpis.get('finalNgPacks'))}"
    )

    by_station = payload.get("byStation") or []
    if by_station:
        lines.append("### 工位")
        lines.append("| 工位 | 点数 | 首测 NG 点 | NG 包 |")
        lines.append("| --- | ---: | ---: | ---: |")
        for row in by_station[:8]:
            lines.append(
                f"| {row.get('station') or '—'} | {_num(row.get('points'))} "
                f"| {_num(row.get('ngPoints'))} | {_num(row.get('ngPacks'))} |"
            )

    by_position = payload.get("byPosition") or []
    if by_position:
        lines.append("### 高 NG 点位")
        for row in by_position[:6]:
            lines.append(
                f"- {row.get('station') or '—'} / 点位 {row.get('position') or '—'}"
                f"（{row.get('processName') or '—'}）：首测 NG "
                f"{_num(row.get('ngPoints'))}/{_num(row.get('points'))} 点"
            )

    retry = payload.get("retryDistribution") or []
    if retry:
        lines.append("### 重试分布")
        lines.append(
            "；".join(
                f"{_num(row.get('attempts'))} 次 {_num(row.get('points'))} 点"
                for row in retry[:8]
            )
        )

    params = payload.get("parameterStats") or {}
    if params:
        lines.append("### 首测参数")
        for key, label in (("ok", "OK"), ("ng", "NG")):
            item = params.get(key) or {}
            torque = item.get("torque") or {}
            angle = item.get("angle") or {}
            if item.get("n"):
                lines.append(
                    f"- {label} n={_num(item.get('n'))}：扭矩均值 "
                    f"{_num(torque.get('avg'), 2)}（{_num(torque.get('min'), 2)}~"
                    f"{_num(torque.get('max'), 2)}），角度均值 {_num(angle.get('avg'), 1)}"
                )
    lines.append("")
    lines.append(
        "> 口径：按 BatteryPackCode + TightenPositionId 取首测/末次；"
        "点级与包级合格率分母不同，不能混用。"
    )
    return "\n".join(lines)


@tool
def welding_quality(
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> str:
    """焊接质量下钻：检测点/包 NG、参数分箱与参数覆盖缺口。

    参数与检测结果按包关联，不按 Position 硬连；两者交集不足时只能提示覆盖缺口，
    不能把未关联的包判成 OK。
    """
    try:
        from services import quality_ops_service

        payload = quality_ops_service.welding_quality(
            window=window, start=start, stop=stop, station=station, product=product
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    kpis = payload.get("kpis") or {}
    coverage = payload.get("coverage") or {}
    lines = ["## 焊接质量", _window_line(payload.get("window") or {})]
    lines.append(f"范围：{_filters(payload.get('filters') or {})}")
    lines.extend(_empty(payload.get("quality") or {}, "Pack_WeldingTest"))
    lines.append("### KPI")
    lines.append(
        f"- 检测 {_num(kpis.get('tests'))} 次 / {_num(kpis.get('packs'))} 包；"
        f"OK {_num(kpis.get('ok'))}、NG {_num(kpis.get('ng'))}、未判定 "
        f"{_num(kpis.get('unknown'))}"
    )
    lines.append(
        f"- 检测点 {_num(kpis.get('points'))}；首测 NG 点 "
        f"{_num(kpis.get('firstNgPoints'))}；末次 NG 点 {_num(kpis.get('finalNgPoints'))}"
    )
    lines.append(
        f"- 点级 NG 率 {_pct(kpis.get('pointNgRate'))}；末次 NG 包率 "
        f"{_pct(kpis.get('finalNgPackRate'))}（{_num(kpis.get('finalNgPacks'))} 包）"
    )
    lines.append(
        f"- 参数覆盖：检测包 {_num(coverage.get('testPacks'))}，参数包 "
        f"{_num(coverage.get('parameterPacks'))}，成功关联 "
        f"{_num(coverage.get('joinedPacks'))}"
    )

    params = payload.get("parameterStats") or {}
    if params:
        lines.append("### 参数对比（OK vs NG 包均值）")
        lines.append("| 参数 | OK 均值 | NG 均值 | OK n | NG n |")
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for key in ("outerPower", "defocus", "speed", "gasFlow"):
            item = params.get(key) or {}
            ok = item.get("ok") or {}
            ng = item.get("ng") or {}
            lines.append(
                f"| {item.get('label') or key} | {_num(ok.get('mean'), 3)} "
                f"| {_num(ng.get('mean'), 3)} | {_num(ok.get('n'))} | {_num(ng.get('n'))} |"
            )
        for key in ("outerPower", "speed"):
            bins = (params.get(key) or {}).get("bins") or []
            if bins:
                lines.append(f"#### {params[key].get('label') or key} 分箱")
                for row in bins[:5]:
                    lines.append(
                        f"- {row.get('label')}：{_num(row.get('packs'))} 包，NG "
                        f"{_num(row.get('ngPacks'))}（{_pct(row.get('ngRate'))}）"
                    )

    risk = payload.get("riskPacks") or []
    if risk:
        lines.append("### 高风险 NG 包")
        for row in risk[:5]:
            lines.append(
                f"- {row.get('packCode')}：末次 NG 点 {_num(row.get('finalNgPoints'))}"
                f"/{_num(row.get('points'))}，首测 NG 点 "
                f"{_num(row.get('firstNgPoints'))}"
            )
    lines.append("")
    lines.append(
        "> 口径：Pack_Welding 与 Pack_WeldingTest 按包关联，不按 Position 硬连；"
        "Result=0 为未判定，不并入 OK。"
    )
    return "\n".join(lines)


@tool
def glue_window(
    window: str = "-30d",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> str:
    """涂胶窗口：出胶量/胶宽/胶型比/线速分布、NG 率与规格限错配提示。

    规格限只使用 ``enabled=true`` 的条目。旧 mock 的 GlueWidth / GlueVolume 限值
    已停用；越界占比超过 50% 时返回「规格错配」，只提示风险，不直接判 NG。
    """
    try:
        from services import quality_ops_service

        payload = quality_ops_service.glue_window(
            window=window, start=start, stop=stop, station=station, product=product
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    kpis = payload.get("kpis") or {}
    parameters = payload.get("parameters") or {}
    lines = ["## 涂胶窗口", _window_line(payload.get("window") or {})]
    lines.append(f"范围：{_filters(payload.get('filters') or {})}")
    lines.extend(_empty(payload.get("quality") or {}, "Pack_GlueData"))
    lines.append("### KPI")
    lines.append(
        f"- 涂胶 {_num(kpis.get('rows'))} 行 / {_num(kpis.get('packs'))} 包；"
        f"OK {_num(kpis.get('ok'))}、NG {_num(kpis.get('ng'))}，NG 率 "
        f"{_pct(kpis.get('ngRate'))}"
    )
    lines.append("### 参数分布")
    for key, item in parameters.items():
        lines.append(
            f"- {item.get('label') or key}（{item.get('unit') or '—'}）：均值 "
            f"{_num(item.get('avg'), 3)}，范围 {_num(item.get('min'), 3)} ~ "
            f"{_num(item.get('max'), 3)}"
        )

    checks = payload.get("specChecks") or []
    if checks:
        lines.append("### 规格限检查（仅启用项）")
        lines.append("| 参数 | 下限 | 上限 | 样本 | 越界 | 越界率 | 判定 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | --- |")
        for item in checks:
            verdict = "规格错配" if item.get("mismatch") else "窗口内"
            lines.append(
                f"| {item.get('column')} | {_num(item.get('lsl'), 3)} "
                f"| {_num(item.get('usl'), 3)} | {_num(item.get('total'))} "
                f"| {_num(item.get('outside'))} | {_pct(item.get('outsideRate'))} "
                f"| {verdict} |"
            )
    if payload.get("specMismatch"):
        lines.append(
            "> ⚠ 至少一个启用规格限的越界占比超过 50%。优先怀疑字段语义/量纲或限值配置，"
            "不要直接判成设备能力不足。"
        )
    lines.append("")
    lines.append(
        "> 口径：GlueRatio 已按 A/B 胶比例校准为 0.85~1.17；"
        "GlueWidth / GlueVolume 旧 mock 限值已停用，待字段映射确认后再启用。"
    )
    return "\n".join(lines)


QUALITY_OPS_TOOLS = [
    quality_ops_overview,
    eol_quality,
    screw_quality,
    welding_quality,
    glue_window,
]
