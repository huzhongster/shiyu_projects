# -*- coding: utf-8 -*-
"""子代理目录与总协调器路由的一致性契约。"""
from __future__ import annotations

from pathlib import Path

from subagents.registry import load_subagents


def test_catalog_count_matches_registry(project_root: Path) -> None:
    agents = load_subagents()
    text = (project_root / "subagents" / "SUBAGENT_CATALOG.md").read_text(encoding="utf-8")
    first = text.splitlines()[0]
    assert first.startswith(f"# {len(agents)} 个 MES 子代理目录"), first
    assert f"共 **{len(agents)}** 个子代理。" in text
    for agent in agents:
        assert f"`{agent['name']}`" in text, agent["name"]


def test_catalog_generator_is_in_sync(project_root: Path) -> None:
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, str(project_root / "tools" / "gen_subagent_catalog.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_orchestrator_routes_ops_and_quality_ops(project_root: Path) -> None:
    prompt = (project_root / "subagents" / "orchestrator_prompt.md").read_text(encoding="utf-8")
    for token in (
        "mes-ops-analyst",
        "mes-oee-analyst",
        "fmg-mes-ops-board",
        "fmg-mes-quality-ops",
        "data_source_status",
    ):
        assert token in prompt, token
    # 旧文档里同一行重复了两次「现有技能都不覆盖…」，只允许保留一条。
    assert prompt.count("现成技能都不覆盖") == 1
    assert prompt.count("现有技能都不覆盖") == 0


def test_key_agents_have_service_tools() -> None:
    agents = {agent["name"]: agent for agent in load_subagents()}
    expected = {
        "mes-test-quality-analyst": {"quality_ops_overview", "eol_quality", "data_source_status"},
        "mes-ng-rootcause-analyst": {"quality_ops_overview", "screw_quality", "welding_quality", "glue_window"},
        "mes-oee-analyst": {"oee_readiness", "oee_loss_tree", "oee_downtime_summary"},
        "mes-ops-analyst": {"oee_readiness", "oee_loss_tree", "oee_downtime_summary", "quality_ops_overview"},
        "mes-equipment-analyst": {"data_source_status", "list_mes_devices", "list_device_points"},
        "mes-traceability": {"trace_pack_profile", "trace_module_profile"},
    }
    for name, tools in expected.items():
        assert name in agents, name
        available = {getattr(tool, "name", "") for tool in agents[name]["tools"]}
        missing = tools - available
        assert not missing, f"{name} 缺工具 {missing}"
