# -*- coding: utf-8 -*-
"""subagents.query_rewriter —— 多轮问题改写子 Agent（纯文本）。"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from subagents._loader import load

QUERY_REWRITER = {
    "name": "query_rewriter",
    "description": (
        "涂装域多轮对话问题改写：消解指代（「那 MQ-03 呢」「这台设备呢」）、补全省略"
        "（「11 月 3 号那批」→ 具体日期与 LOT-MQ-2610-B）、澄清口径（良率按 79 个生产日的"
        "车级 FTT 还是点级合格率）、拆分一句话里的多个问题。保留 point_id、设备 uid、"
        "涂料批次号、VIN、缺陷码等专有编码逐字不变。"
        "只改写不回答，不引入历史中不存在的事实。当用户问题含'那…呢''上面说的''再看看'"
        "等指代词，或首轮问题明显不完整时使用。"
    ),
    "system_prompt": load("query_rewriter"),
    # 显式空列表：deepagents 的 SubAgent 若省略 tools 会**继承父 Agent 的全部工具**，
    # 文本型子 Agent 会因此乱调数据工具（既费 token 又可能污染上下文）。
    #
    # ⚠️ 但 ``tools: []`` **不等于没有工具**：中间件注入的工具是叠加的，不是被覆盖的
    # （langchain ``factory.py``: ``available_tools = middleware_tools + regular_tools``）。
    # 子 Agent 的固定栈里有 FilesystemMiddleware，而本项目 backend 是
    # LocalShellBackend（实现 SandboxBackendProtocol），所以它仍然拿得到
    # ``ls / read_file / write_file / edit_file / glob / grep / execute / write_todos``。
    # 这里去掉的只是 10 个**自定义取数工具**（mes_sql / ts_query / graph_trace …），
    # 也就是「它不会去查库」，而不是「它什么都不能做」。
    "tools": [],
    # 子 Agent **不继承**父级 middleware，所以 DeepSeek 的多模态 content 剥离必须自己挂。
    "middleware": [_deepseek_text_middleware],
    # 子 Agent **不继承**父级 skills=，想让它能看到技能目录（哪怕只是名字+描述）就得显式写。
    # 写的是**技能源目录**（POSIX、相对 backend 根），不是 SKILL.md 路径。
    "skills": ["skills"],
}

__all__ = ["QUERY_REWRITER"]
