from pathlib import Path

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("db_fetch_prompt.md")

DB_FETCH_SUBAGENT: SubAgent = {
    "name": "db-fetch",
    "description": (
        "负责执行由 text2sql 或 complex-query-subagent 生成的 SQL，"
        "调用 execute_sqls 工具并返回 CSV 文件路径。"
        "。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}
