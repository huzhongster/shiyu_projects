"""把 AgentSpec 组装成可运行的 deepagents 图。

组装顺序固定，任何一步都不能省：

1. **模型** —— ``BlacklakeChatModel``（走 LlmClient，天然受系统设置控制）；
2. **工具** —— 来自 ``tools.catalog``，按 spec 声明裁剪；
3. **系统提示** —— ``BASE_PROMPT`` + 每个 agent 的专属提示；
4. **技能** —— ``SkillsMiddleware`` 指向 ``app/agents/skills``，渐进披露
   （先给名字和描述，需要时才读全文），避免每轮把几万字塞进上下文；
5. **子代理** —— 由 ``subagents.SUBAGENT_WHITELIST`` 决定；
6. **人工确认** —— 写工具（派工/升级）必须 ``interrupt_on``，模型不能自己落库。

**不注册 shell / 文件写入工具**：多租户单进程 + ContextVar 携带租户，
给模型执行任意命令的能力等于开放宿主机。
"""

from __future__ import annotations

from typing import Any

from app.agents import prompts as prompt_lib
from app.agents.registry import AgentSpec, require_spec
from app.agents.subagents import subagents_for
from app.core.logging import get_logger

logger = get_logger(__name__)

#: skills 目录（相对 app/agents），FilesystemBackend 的虚拟根
SKILLS_SOURCE = "/skills/"


def _write_interrupts(tool_names: tuple[str, ...]) -> dict[str, bool]:
    from app.agents.tools.catalog import WRITE_TOOLS

    return {name: True for name in tool_names if name in WRITE_TOOLS}


def build_checkpointer() -> Any:
    """内存检查点：对话型 Agent 需要跨轮记忆，重启即失效（可接受）。"""
    try:
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    except Exception as exc:  # noqa: BLE001
        logger.warning("agent checkpointer 不可用：%s", exc)
        return None


def build_backend() -> Any:
    from app.agents import AGENTS_DIR
    from deepagents.backends import FilesystemBackend

    return FilesystemBackend(root_dir=str(AGENTS_DIR), virtual_mode=True)


def build_middleware(backend: Any) -> list[Any]:
    from deepagents.middleware.skills import SkillsMiddleware

    return [SkillsMiddleware(backend=backend, sources=[SKILLS_SOURCE])]


def build_subagents(spec: AgentSpec) -> list[dict[str, Any]]:
    """按白名单组装子代理，并注入父级的工具（子代理只做取数/排序/写作）。

    工具必须显式注入：``SubAgent`` 不声明 ``tools`` 时会继承父级全部工具，
    那样「取数专员」也能派工，白名单就白做了。
    """
    from app.agents.tools.catalog import TOOLS

    out: list[dict[str, Any]] = []
    for payload in subagents_for(spec.code):
        name = str(payload.get("name") or "")
        names = _SUBAGENT_TOOLS.get(name, ())
        tools = [TOOLS[key] for key in names if key in TOOLS]
        item = {**payload}
        if tools:
            item["tools"] = tools
        out.append(item)
    return out


_SUBAGENT_TOOLS: dict[str, tuple[str, ...]] = {
    "fact_collector": (
        "get_todo_signals", "get_home_overview", "list_overdue_work_orders",
        "list_shortage_materials", "get_defect_trend", "get_capacity_load",
        "get_andon_backlog", "find_work_order", "get_work_order", "list_wo_tasks",
        "list_wo_materials", "list_wo_defects",
    ),
    "evidence_ranker": (
        "get_people_evidence", "get_machine_evidence", "get_material_evidence",
        "get_method_evidence", "get_environment_evidence", "get_defect_trend",
        "list_wo_defects",
    ),
    "action_writer": (
        "get_exception_route", "get_andon_detail", "list_open_andons",
        "list_wo_tasks", "list_pending_tasks", "list_task_candidates",
    ),
}


def build_agent(spec: AgentSpec | str, *, checkpointer: Any = None,
                with_subagents: bool = True) -> Any:
    """构建 deepagents 图。调用前必须已通过 ``capability.require_runtime()``。"""
    from deepagents import create_deep_agent

    from app.agents.tools.catalog import build_tools

    if isinstance(spec, str):
        spec = require_spec(spec)

    model = _build_model()
    tools = build_tools(spec.code)
    backend = build_backend()

    system_prompt = prompt_lib.compose(
        prompt_lib.BASE_PROMPT,
        prompt_lib.load_prompt(spec.prompt),
        _output_hint(spec),
    )

    kwargs: dict[str, Any] = {
        "model": model,
        "tools": tools,
        "system_prompt": system_prompt,
        "backend": backend,
        "middleware": build_middleware(backend),
        "name": spec.code,
    }
    interrupts = _write_interrupts(spec.tools)
    if interrupts:
        kwargs["interrupt_on"] = interrupts
    if with_subagents:
        subs = build_subagents(spec)
        if subs:
            kwargs["subagents"] = subs
    if checkpointer is not None:
        kwargs["checkpointer"] = checkpointer

    logger.info("agent build: code=%s tools=%d subs=%d", spec.code, len(tools),
                len(kwargs.get("subagents") or ()))
    return create_deep_agent(**kwargs)


def _build_model() -> Any:
    """Agent 专用模型实例。

    这里**显式**传 ``agent_max_tokens``：租户在「大模型」页配的 ``maxTokens``
    （默认 1024）是给「AI 问答」这类短回答用的，而 Agent 的产出是结构化
    JSON，1024 经常被思考过程吃光，导致 content 为空 → 运行降级成
    「未产出结果」。两套预算分开配，互不影响。
    """
    from app.agents.runtime.model import BlacklakeChatModel
    from app.core.config import get_settings

    return BlacklakeChatModel(max_tokens=int(get_settings().agent_max_tokens or 4096))


def _output_hint(spec: AgentSpec) -> str:
    """统一的输出约束 —— 各 agent 的 JSON 结构已在专属提示里写死。"""
    lines = [
        "# 输出纪律",
        "",
        "* 最终回答必须是一个 JSON 对象，**不要**包 ``` 围栏，不要加解释性前言；",
        f"* 本次运行的 agentCode 是 `{spec.code}`；",
        "* 取不到的数据写 `null` 并在 `dataGaps` 里说明，绝不编造数字；",
        "* 每条结论都要能指回具体单据或指标，禁止「整体良好」这类空话。",
    ]
    if spec.chat:
        lines.append("* 这是对话场景：直接回答问题，不要输出 JSON，用中文短句。")
    return "\n".join(lines)


__all__ = [
    "SKILLS_SOURCE",
    "build_agent",
    "build_backend",
    "build_checkpointer",
    "build_middleware",
    "build_subagents",
]
