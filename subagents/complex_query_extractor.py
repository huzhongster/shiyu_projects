from pathlib import Path

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("complex_query_time_extraction_prompt.md")

COMPLEX_QUERY_SUBAGENT: SubAgent = {
    "name": "complex-query-extractor",
    "description": (
        "从复杂的自然语言查询中提取明确的时间范围并生成对应的 SQL 列表，"
        "。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}
