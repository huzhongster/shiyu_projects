# -*- coding: utf-8 -*-
"""离线测试用的假模型。

``langchain_core`` 自带的 ``FakeListChatModel`` 在 ``bind_tools`` 上直接
``NotImplementedError``，而 deepagents 一定会调用 ``bind_tools``（哪怕工具为
空），所以它没法跑真实图。这里补一个最小的 ``BaseChatModel`` 实现：

* ``bind_tools`` 返回自身（记录最后一次工具清单，供断言）；
* ``_generate`` 按顺序吐出预设的 ``AIMessage``（可含 tool_calls）；
* 队列耗尽后重复最后一条，避免测试因为计数偏差炸掉。
"""
from __future__ import annotations

import json
from typing import Any, Callable, Iterator, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult


class FakeToolChatModel(BaseChatModel):
    """可绑定工具、按脚本回复的假模型。"""

    responses: list[AIMessage] = []
    bound_tools: list[str] = []
    calls: int = 0
    responder: Callable[[list[BaseMessage]], AIMessage] | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-tool-chat-model"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "FakeToolChatModel":
        for item in tools:
            if isinstance(item, dict):
                name = item.get("name") or (item.get("function") or {}).get("name")
            else:
                name = getattr(item, "name", getattr(item, "__name__", str(item)))
            if name and name not in self.bound_tools:
                self.bound_tools.append(name)
        return self

    def _next(self, messages: list[BaseMessage]) -> AIMessage:
        if self.responder is not None:
            return self.responder(messages)
        if not self.responses:
            return AIMessage(content="（假模型：无预设回复）")
        index = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return self.responses[index]

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = self._next(messages)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        """真流式：正文切片 + 工具调用分块，覆盖 chat_runtime 的增量路径。

        ``BaseChatModel._stream`` 默认直接抛 ``NotImplementedError``，
        ``astream_events`` 就不会产生 ``on_chat_model_stream``，
        流式相关的断言（增量 token / 旁白 reset）也就无法验证。
        """
        message = self._next(messages)
        content = message.content if isinstance(message.content, str) else ""
        if content:
            step = max(1, len(content) // 4)
            for start in range(0, len(content), step):
                yield ChatGenerationChunk(
                    message=AIMessageChunk(content=content[start:start + step])
                )
        for index, call in enumerate(message.tool_calls or []):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": call.get("name"),
                            "args": json.dumps(call.get("args") or {}, ensure_ascii=False),
                            "id": call.get("id"),
                            "index": index,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
            )
        if not content and not message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content=""))


def scripted(*contents: str) -> FakeToolChatModel:
    return FakeToolChatModel(responses=[AIMessage(content=text) for text in contents])
