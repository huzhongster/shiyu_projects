"""把 ``LlmClient`` 适配成 LangChain ``BaseChatModel``。

为什么需要这层：

* ``deepagents`` / ``langgraph`` 只认 LangChain 的 ChatModel 协议；
* 而本项目的**唯一出网口**是 :class:`app.services.llm_client.LlmClient`
  —— 密钥解密、错误话术、超时、MockTransport 注入都在那里。绕开它直接
  ``httpx`` 会让测试无法桩替，也会把密钥散落到第二个地方。

因此这里只做**协议翻译**：LangChain 消息 ⇄ OpenAI 兼容 dict，其余全部委托。

已知限制：不支持 token 级流式（工具调用与流式拼装冲突，收益不值复杂度）。
前端拿到的是完整回答，需要打字机效果可以自行逐字渲染。
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    ChatMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agents.tools.context import tool_session
from app.services.llm_client import LlmClient


def _text_of(content: Any) -> str:
    """LangChain 的 content 可能是 str 或 block 列表，统一压成纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") in (None, "text") and block.get("text"):
                    parts.append(str(block["text"]))
        return "".join(parts)
    return str(content or "")


def to_openai_message(message: BaseMessage) -> dict[str, Any]:
    """LangChain 消息 → OpenAI 兼容 dict（含 tool_calls / tool 角色）。"""
    if isinstance(message, SystemMessage):
        return {"role": "system", "content": _text_of(message.content)}
    if isinstance(message, HumanMessage):
        return {"role": "user", "content": _text_of(message.content)}
    if isinstance(message, ToolMessage):
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": _text_of(message.content),
        }
    if isinstance(message, AIMessage):
        payload: dict[str, Any] = {"role": "assistant",
                                   "content": _text_of(message.content)}
        calls = []
        for call in (message.tool_calls or []):
            calls.append({
                "id": call.get("id") or "",
                "type": "function",
                "function": {
                    "name": call.get("name") or "",
                    "arguments": json.dumps(call.get("args") or {}, ensure_ascii=False),
                },
            })
        if calls:
            payload["tool_calls"] = calls
        return payload
    if isinstance(message, ChatMessage):
        return {"role": message.role, "content": _text_of(message.content)}
    return {"role": "user", "content": _text_of(message.content)}


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class BlacklakeChatModel(BaseChatModel):
    """走 ``LlmClient`` 的 ChatModel。"""

    temperature: float | None = None
    max_tokens: int | None = None

    @property
    def _llm_type(self) -> str:
        return "blacklake"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"temperature": self.temperature, "max_tokens": self.max_tokens}

    # ---------------------------------------------------------- 工具绑定
    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None,
                   **kwargs: Any) -> Any:
        formatted = [convert_to_openai_tool(item) for item in tools]
        bound_kwargs: dict[str, Any] = {"tools": formatted, **kwargs}
        if tool_choice is not None:
            bound_kwargs["tool_choice"] = tool_choice
        return self.bind(**bound_kwargs)

    # ---------------------------------------------------------- 生成
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload = [to_openai_message(item) for item in messages]
        tools = kwargs.get("tools")
        async with tool_session() as session:
            client = LlmClient(session)
            result = await client.chat(
                payload,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                tools=tools,
            )
        tool_calls = [
            {
                "name": call.get("name") or "",
                "args": _parse_arguments(call.get("arguments")),
                "id": call.get("id") or "",
                "type": "tool_call",
            }
            for call in (result.tool_calls or ())
        ]
        message = AIMessage(
            content=result.content,
            tool_calls=tool_calls,
            response_metadata={
                "model": result.model,
                "finish_reason": result.finish_reason,
            },
            usage_metadata={
                "input_tokens": result.prompt_tokens,
                "output_tokens": result.completion_tokens,
                "total_tokens": result.total_tokens,
            },
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError(
            "BlacklakeChatModel 只支持异步调用（ainvoke/astream_events）"
        )


__all__ = ["BlacklakeChatModel", "to_openai_message"]
