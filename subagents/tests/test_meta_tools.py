# -*- coding: utf-8 -*-
"""元技能工具：能力检索、白名单、预算、兜底链路。

关键契约：
* 覆盖不足时必须**明说**「覆盖不足」，不能把沾边技能当答案；
* 元技能白名单之外的技能一律拒绝（领域口径归主代理）；
* 预算上限必须真的拦住，防止模型把元技能当万能锤子反复试探。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from subagents.tools import meta_tools  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_budget():
    meta_tools.reset_meta_budget()
    yield
    meta_tools.reset_meta_budget()


def _call(tool, **kwargs) -> str:
    return tool.invoke(kwargs)


def test_find_capability_prefers_domain_skill() -> None:
    text = _call(meta_tools.find_capability, need="按设备分组算 Cp/Cpk 过程能力")
    assert "## 建议：先用" in text or "## 线索：" in text
    assert "mes-spc-cpk-analyst" in text or "fmg-mes-spc-cpk" in text
    assert "覆盖不足" not in text


def test_find_capability_flags_uncovered_need() -> None:
    """词面重合很弱时必须给出「覆盖不足」，而不是硬推一个技能。"""
    text = _call(meta_tools.find_capability, need="量子退火排程与能耗博弈优化")
    assert "覆盖不足" in text or "没有任何技能或子代理" in text
    assert "run_meta_pipeline" in text


def test_find_capability_respects_kind_filter() -> None:
    text = _call(meta_tools.find_capability, need="涂胶胶宽分布", kind="agent")
    assert "| 技能 |" not in text


def test_run_meta_skill_rejects_domain_skill() -> None:
    text = _call(meta_tools.run_meta_skill, skill="fmg-mes-gluing", argv=["sql"])
    assert "不在元技能白名单里" in text
    assert "run_mes_skill" in text


def test_run_meta_skill_runs_offline_meta_skill() -> None:
    text = _call(meta_tools.run_meta_skill, skill="fmg-mes-sql-forge", argv=["catalog"])
    assert "histogram" in text
    assert "工具问题，不是数据问题" not in text


def test_meta_budget_blocks_after_limit() -> None:
    for _ in range(meta_tools._META_TURN_BUDGET):
        text = _call(meta_tools.find_capability, need="涂胶")
        assert "已达上限" not in text
    blocked = _call(meta_tools.find_capability, need="涂胶")
    assert "已达上限" in blocked
    assert meta_tools.meta_budget_state()["used"] == meta_tools._META_TURN_BUDGET


def test_pipeline_stops_when_locate_fails(monkeypatch) -> None:
    """定位失败必须立刻终止，不能拿空表名去取数。"""
    monkeypatch.setattr(
        meta_tools,
        "_run",
        lambda skill, argv, **kwargs: {"ok": False, "kind": "exit", "message": "boom"},
    )
    text = _call(meta_tools.run_meta_pipeline, question="随便问问")
    assert "步骤 1 / 3 · 定位表 —— **失败**" in text
    assert "链路终止" in text


def test_pipeline_reports_broken_step(monkeypatch) -> None:
    """取数失败要指出是哪一步断的，并且不得伪造分析结果。"""
    calls: list[list[str]] = []

    def fake_run(skill, argv, **kwargs):
        calls.append([skill, *argv])
        if skill == "fmg-mes-sql-forge":
            return {"ok": True, "stdout": "## 建议起点：`Pack_GlueData`\n"}
        return {"ok": False, "kind": "exit", "message": "导出失败：磁盘只读"}

    monkeypatch.setattr(meta_tools, "_run", fake_run)
    text = _call(meta_tools.run_meta_pipeline, question="涂胶胶宽分布", max_rows=50)
    assert "步骤 2 / 3 · 取数落 CSV —— **失败**" in text
    assert "磁盘只读" in text
    assert "步骤 3 / 3" not in text
    # 取数失败后不允许再调代码生成（否则会拿旧 CSV 出结论）
    assert not any(skill == "fmg-mes-analysis-codegen" for skill, *_ in calls)
