# -*- coding: utf-8 -*-
"""``subagents.tools.ops_tools`` 的契约测试。

这三个工具是仓库里第一批**直接调服务层**的工具（其余都是拼 SQL 文本交给
``run_readonly_sql`` 执行）。所以除了「能跑」，还要钉住两件事：

1. **它们不重算口径**：数字必须来自 ``plan_service`` / ``downtime_insight_service``，
   这里用「同一窗口下工具输出与直接调服务的结果一致」来间接验证；
2. **它们在数据缺失时说「—」**，不允许编造指标，也不允许把门禁的 ``None``
   打印成 0。
"""
from __future__ import annotations

import pytest

from subagents.tools import OPS_TOOLS, TOOL_REGISTRY

OPS_NAMES = ("plan_achievement_board", "downtime_pareto", "improvement_advice")


def _db_ready() -> bool:
    from subagents.core import config

    # ``has_db()`` 覆盖「环境变量 / config/db_config.json / 口令文件」三种来路，
    # 不要再要求某个固定文件存在，否则口令写进 json 时这里会一直 skip。
    return bool(config.has_db())


requires_db = pytest.mark.skipif(not _db_ready(), reason="未配置只读数据库口令")


def _call(name: str, **kwargs: object) -> str:
    tool = TOOL_REGISTRY[name]
    # @tool 包装后是 StructuredTool，直接调 .func 拿原始字符串返回
    return str(tool.func(**kwargs))


def test_tools_registered_and_exported() -> None:
    assert tuple(tool.name for tool in OPS_TOOLS) == OPS_NAMES
    for name in OPS_NAMES:
        assert name in TOOL_REGISTRY, name
        assert TOOL_REGISTRY[name].description, f"{name} 缺描述（注册表门禁会拦）"


def test_tool_docstrings_are_actionable() -> None:
    for name in OPS_NAMES:
        doc = TOOL_REGISTRY[name].description or ""
        assert len(doc) >= 30, f"{name} 描述太短，模型不知道什么时候该用"


@requires_db
def test_plan_board_matches_service() -> None:
    from services import plan_service

    text = _call("plan_achievement_board")
    payload = plan_service.board(parts="kpis", bust=True)

    assert "### KPI" in text
    assert "### 工位分解" in text
    assert "### 数据就绪度门禁" in text
    # 达成率必须与服务的数字一致（四舍五入到 1 位小数的百分比写法）
    expected = payload["kpis"]["attainment"]["text"]
    assert expected in text, f"工具输出里找不到服务的达成率 {expected}"
    # 门禁值一律「—」，不允许被格式化成 0
    assert "门禁" in text and "—" in text


@requires_db
def test_downtime_pareto_reports_both_durations() -> None:
    from services import downtime_insight_service

    text = _call("downtime_pareto")
    payload = downtime_insight_service.board(parts="kpis", bust=True)

    assert "### 总量" in text
    assert "### 时长分档" in text
    assert "### 帕累托" in text
    # 两个时长都要出现，且并集必须更小 —— 这是最容易被混淆的一对数字
    assert payload["kpis"]["unplannedText"] in text
    assert payload["kpis"]["mergedUnplannedText"] in text
    assert payload["kpis"]["mergedUnplannedSeconds"] <= payload["kpis"]["unplannedSeconds"]


@requires_db
def test_improvement_advice_keeps_non_additive_note() -> None:
    from services import advice_engine

    text = _call("improvement_advice")
    payload = advice_engine.generate(bust=True)

    assert "改善建议" in text
    assert "不能直接相加" in text, "潜在收益不可相加这条口径必须随回答一起给出"
    assert payload["summary"]["nettedNote"] in text
    for item in payload["items"][:3]:
        assert item["title"] in text


@requires_db
def test_bad_station_does_not_crash() -> None:
    """查不到数据的工位不能抛未捕获异常 —— 工具层要把它变成可读提示。"""
    text = _call("downtime_pareto", station="XXXXXX")
    assert text.strip()
