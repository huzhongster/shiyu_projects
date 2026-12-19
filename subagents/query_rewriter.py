from pathlib import Path

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("query_rewriter_prompt.md")

QUERY_REWRITER_SUBAGENT: SubAgent = {
    "name": "query-rewriter",
    "description": (
        "多轮对话查询改写专家。"
        "根据用户当前输入和最近5轮对话历史，识别指代词、补全缺失信息、规范化术语，"
        "将口语化/省略/指代不清的输入改写为完整、明确、可独立理解的查询语句。"
        "当用户输入需要结合上下文才能准确理解时，应优先调用此子Agent进行改写。\n\n"
        "**改写能力**：\n"
        "- 指代消解：将'它'、'那个'、'这个'等代词替换为具体实体\n"
        "- 信息补全：从历史对话中补全时间、设备、工站等缺失信息\n"
        "- 意图显式化：将省略/隐含的意图明确表达\n"
        "- 术语规范化：统一口语化表达为标准术语\n\n"
        "**输出格式**：\n"
        "- 需要改写时返回 JSON：{\"rewrite\": true, \"query\": \"改写后的完整句子\"}\n"
        "- 无需改写时返回 JSON：{\"rewrite\": false}"
    ),
    "system_prompt": SYSTEM_PROMPT,
}
