# -*- coding: utf-8 -*-
"""Agent 路由能力黄金集：问题 → 子代理/工具/技能必须可达。"""
from __future__ import annotations

import json
from pathlib import Path

from scripts.qa.agent_eval import evaluate


def test_golden_routing_cases_are_reachable(project_root: Path) -> None:
    cases = json.loads(
        (project_root / "scripts" / "qa" / "agent_eval_cases.json").read_text(encoding="utf-8")
    )
    report = evaluate(cases)
    failed = [item for item in report["results"] if not item["ok"]]
    assert not failed, failed
    assert report["total"] >= 18
