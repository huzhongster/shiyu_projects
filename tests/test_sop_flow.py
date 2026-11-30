# -*- coding: utf-8 -*-
"""SOP 主流程：技能 → 工具 → 子代理 → 编排器（离线可跑）。

这条链路是项目的"业务流程"，任何一环错位都会让 agent 答不出话：
1. 技能目录被 ``SkillsMiddleware`` 看到；
2. 技能可经 ``run_mes_skill`` 工具执行；
3. 子代理的每个工具都真实存在于 ``TOOL_REGISTRY``；
4. 编排器提示词里列出了全部子代理与路由规则。
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage

from subagents.registry import catalog_text, load_subagents
from subagents.tools import TOOL_REGISTRY
from subagents.tools.skill_tools import SKILL_TOOLS
from tests.support.fake_llm import FakeToolChatModel, scripted


def test_subagent_tools_all_exist_in_registry() -> None:
    known = {id(tool) for tool in TOOL_REGISTRY.values()}
    for spec in load_subagents():
        for tool in spec["tools"]:
            assert id(tool) in known, f"{spec['name']} 用了未注册的工具 {getattr(tool, 'name', tool)}"


def test_skill_tools_are_registered() -> None:
    names = {tool.name for tool in SKILL_TOOLS}
    assert names == {"run_mes_skill", "list_mes_skills"}
    assert names <= set(TOOL_REGISTRY)


def test_run_mes_skill_executes_a_real_skill() -> None:
    output = TOOL_REGISTRY["run_mes_skill"].invoke({"skill": "fmg-mes-dict", "argv": ["stats"]})
    assert "表" in output and "失败" not in output[:20]


def test_run_mes_skill_reports_unknown_skill() -> None:
    output = TOOL_REGISTRY["run_mes_skill"].invoke({"skill": "fmg-mes-not-exists"})
    assert "未知技能" in output or "不存在" in output


def test_orchestrator_prompt_contains_catalog_and_rules() -> None:
    from subagents.orchestrator import build_system_prompt

    prompt = build_system_prompt()
    assert "{{SUBAGENT_CATALOG}}" not in prompt, "占位符没被替换"
    for spec in load_subagents():
        assert spec["name"] in prompt, spec["name"]
    assert catalog_text()[:40] in prompt


def test_every_subagent_prompt_lists_its_tools() -> None:
    for spec in load_subagents():
        for tool in spec["tools"]:
            assert f"`{tool.name}`" in spec["system_prompt"], (spec["name"], tool.name)


def test_agent_executes_a_tool_and_answers() -> None:
    """走完 LLM → tools → LLM 的真实循环（模型是假的，图是真的）。"""
    from core.agent_factory import build_agent

    model = FakeToolChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "list_mes_skills", "args": {}, "id": "call_1"}],
            ),
            AIMessage(content="已列出全部技能。"),
        ]
    )
    agent = build_agent(llm=model)
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "有哪些技能？"}]},
        config={"configurable": {"thread_id": "sop-tool"}},
    )

    messages = result["messages"]
    tool_messages = [m for m in messages if type(m).__name__ == "ToolMessage"]
    assert tool_messages, "工具调用没被执行"
    assert "fmg-mes-dict" in str(tool_messages[0].content)
    assert messages[-1].content == "已列出全部技能。"
    assert "list_mes_skills" in model.bound_tools
    assert "run_mes_skill" in model.bound_tools


def test_agent_tool_budget_blocks_a_loop() -> None:
    """模型被要求无限调工具时，预算中间件必须中止（不无限循环）。"""
    from core.agent_factory import build_agent

    model = FakeToolChatModel(
        responder=lambda _messages: AIMessage(
            content="",
            tool_calls=[{"name": "list_mes_skills", "args": {}, "id": "loop"}],
        )
    )
    agent = build_agent(llm=model)
    with pytest.raises(Exception):  # noqa: B017 - 预算/递归上限的具体类型由框架决定
        agent.invoke(
            {"messages": [{"role": "user", "content": "死循环测试"}]},
            config={"configurable": {"thread_id": "sop-loop"}, "recursion_limit": 12},
        )
    assert model.calls < 12, "模型调用次数超出预算"


def test_collect_answer_returns_text_and_messages() -> None:
    from core.agent_factory import build_agent
    from core.chat_runtime import collect_answer

    agent = build_agent(llm=scripted("好的", "最终回答"))
    result = collect_answer(agent, "你好", thread_id="sop-test")
    assert result["text"]
    assert result["messages"]
