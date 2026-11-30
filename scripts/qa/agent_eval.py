#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Agent 路由能力评测（静态契约版）。

不调用真实 LLM：检查每个黄金问题声明的「主责子代理 / 工具 / 技能」是否
真实存在且可达。它不能证明模型一定答对，但能防止能力被悄悄删掉、改名或
没挂到代理上——这类回归比措辞漂移更致命。

用法::

    python scripts/qa/agent_eval.py
    python scripts/qa/agent_eval.py --json log/qa/agent-eval.json

退出码：0 全部可达；1 有缺失。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import skill_bridge  # noqa: E402
from subagents.registry import load_subagents  # noqa: E402

DEFAULT_CASES = ROOT / "scripts" / "qa" / "agent_eval_cases.json"


def evaluate(cases: list[dict]) -> dict:
    agents = {agent["name"]: agent for agent in load_subagents()}
    skills = {skill.name: skill for skill in skill_bridge.discover_skills()}
    results = []
    for case in cases:
        case_id = str(case.get("id") or "")
        agent_name = str(case.get("agent") or "")
        tool_names = [str(name) for name in case.get("tools") or []]
        skill_name = str(case.get("skill") or "")
        problems: list[str] = []
        agent = agents.get(agent_name)
        if not agent:
            problems.append(f"子代理不存在：{agent_name}")
        else:
            available = {
                getattr(tool, "name", getattr(tool, "__name__", ""))
                for tool in agent.get("tools") or []
            }
            for name in tool_names:
                if name not in available:
                    problems.append(f"{agent_name} 未挂载工具：{name}")
        if skill_name and skill_name not in skills:
            problems.append(f"技能不存在：{skill_name}")
        results.append(
            {
                "id": case_id,
                "question": case.get("question") or "",
                "agent": agent_name,
                "tools": tool_names,
                "skill": skill_name,
                "ok": not problems,
                "problems": problems,
            }
        )
    failed = [item for item in results if not item["ok"]]
    return {
        "ok": not failed,
        "total": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent 路由能力静态评测")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--json", type=Path, default=None, help="把结果写入 JSON")
    args = parser.parse_args(argv)

    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    report = evaluate(cases)
    for item in report["results"]:
        mark = "✓" if item["ok"] else "✗"
        print(f"{mark} {item['id']} -> {item['agent']} / {item['skill'] or '—'}")
        for problem in item["problems"]:
            print(f"  - {problem}")
    print(
        f"\n{report['passed']}/{report['total']} 通过"
        + (f"，{report['failed']} 失败" if report["failed"] else "")
    )
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已写入 {args.json}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
