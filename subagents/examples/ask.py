# -*- coding: utf-8 -*-
"""最小示例：向总协调器提问。"""
from dotenv import load_dotenv

from subagents.orchestrator import build_orchestrator

load_dotenv()

QUESTION = "客户投诉电池包 P20261123001，帮我拉完整履历并判断有没有接口断点。"

agent = build_orchestrator()
result = agent.invoke({"messages": [{"role": "user", "content": QUESTION}]})
print(result["messages"][-1].content)
