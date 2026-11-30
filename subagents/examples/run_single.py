# -*- coding: utf-8 -*-
"""最小示例：绕过总协调器，直接运行一个子代理。

用法：
    python -m subagents.examples.run_single mes-traceability "追溯 P001"
"""
from __future__ import annotations

import sys

from deepagents import create_deep_agent
from dotenv import load_dotenv

from subagents.core import config
from subagents.registry import load_subagents


def main() -> int:
    load_dotenv()
    if len(sys.argv) < 3:
        print("用法：python -m subagents.examples.run_single <agent-name> <question>")
        return 2
    name, question = sys.argv[1], " ".join(sys.argv[2:])
    agents = {agent["name"]: agent for agent in load_subagents()}
    if name not in agents:
        print(f"未知代理：{name}")
        return 2
    profile = agents[name]
    agent = create_deep_agent(
        model=config.MODEL,
        tools=profile["tools"],
        system_prompt=profile["system_prompt"],
    )
    result = agent.invoke({"messages": [{"role": "user", "content": question}]})
    print(result["messages"][-1].content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
