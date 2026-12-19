from pathlib import Path

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("query_complexity_classifier_prompt.md")

QUERY_COMPLEXITY_SUBAGENT: SubAgent = {
    "name": "query-complexity-classifier",
    "description": (
        "查询复杂度分类器：判断用户自然语言查询是 simple 还是 complex，"
        "并返回直观的中文分类结论和建议模块。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}
