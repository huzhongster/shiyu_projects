"""大模型调用封装（OpenAI 兼容协议）。

本模块是**唯一**的 LLM 出网口（除 ``AiConfigService`` 的连通性探测外）。
所有 AI 功能都必须经过这里，好处是：配置读取、密钥解密、错误话术、
超时与重试只写一遍。

三条约定：

* **密钥只在进程内出现** —— :class:`LlmConfig` 不序列化、不打日志；
* **失败一律转成可读的 :class:`AppError`** —— ``ai_model_config.enabled = 0``、
  密钥没配、上游 401、超时，前端看到的都该是「请去系统设置里配一下」，
  而不是 500；
* **测试靠注入 ``transport``** —— 构造时传 ``httpx.MockTransport``，
  与 ``AiConfigService.HTTP_TRANSPORT`` 同一套路。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Iterable, Mapping, Sequence

try:  # pragma: no cover - 依赖缺失时给出可读错误
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

from app.core.errors import AppError, ErrorCode
from app.services.ai_config_service import AiConfigService

#: 测试注入点（``httpx.MockTransport``）
HTTP_TRANSPORT: Any = None

#: 上游返回的最大字符数，防止异常响应把内存打爆
MAX_CONTENT_CHARS = 200_000

#: JSON 解析失败时允许的修补次数
JSON_RETRY = 1


@dataclass(frozen=True)
class LlmConfig:
    """一次调用所需的全部参数（含明文密钥，禁止外泄）。"""

    base_url: str
    model: str
    api_key: str
    temperature: float = 0.3
    max_tokens: int = 1024
    timeout_sec: int = 30

    def __repr__(self) -> str:  # 避免密钥进日志
        return (
            f"LlmConfig(base_url={self.base_url!r}, model={self.model!r}, "
            f"api_key='***', temperature={self.temperature}, max_tokens={self.max_tokens})"
        )


@dataclass(frozen=True)
class LlmResult:
    content: str
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    #: 上游结束原因：``stop`` 正常，``length`` 表示被 max_tokens 截断（内容可能为空）
    finish_reason: str = ""
    #: 工具调用（OpenAI 兼容格式）：``({"id", "name", "arguments"}, ...)``
    #: 只有传了 ``tools`` 才可能有值；Agent 运行时靠它驱动 ReAct 循环。
    tool_calls: tuple[dict[str, Any], ...] = ()

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def strip_code_fence(text: str) -> str:
    """去掉大模型习惯性包上的 ````` ```json ``` 围栏。"""
    body = (text or "").strip()
    if not body.startswith("```"):
        return body
    lines = body.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_json_object(text: str) -> dict[str, Any]:
    """从模型输出里抠出一个 JSON 对象，容忍前后废话与围栏。"""
    body = strip_code_fence(text)
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        start = body.find("{")
        end = body.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("模型输出里没有 JSON 对象") from None
        data = json.loads(body[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型输出的 JSON 不是对象")
    return data


def _not_configured(reason: str) -> AppError:
    return AppError(
        ErrorCode.FEATURE_DISABLED,
        f"智能问数暂不可用：{reason}",
        detail={"hint": "请在「系统设置 → 大模型」中完成配置并启用"},
    )


class LlmClient:
    """OpenAI 兼容的对话客户端（支持非流式与 SSE 流式）。"""

    def __init__(self, session, *, transport: Any = None) -> None:
        self.session = session
        self._transport = transport
        self._config: LlmConfig | None = None

    # ------------------------------------------------------------------ 配置
    async def config(self) -> LlmConfig:
        if self._config is not None:
            return self._config
        data = await AiConfigService(self.session).resolve_secret()
        if not data.get("configured"):
            raise _not_configured("尚未填写接口地址或模型名")
        if not data.get("enabled"):
            raise _not_configured("大模型功能已关闭")
        config = LlmConfig(
            base_url=AiConfigService._normalize_base_url(data.get("baseUrl")),
            model=str(data.get("model") or ""),
            api_key=str(data.get("apiKey") or ""),
            temperature=float(data.get("temperature") or 0.3),
            max_tokens=int(data.get("maxTokens") or 1024),
            timeout_sec=int(data.get("timeoutSec") or 30),
        )
        self._config = config
        return config

    # ------------------------------------------------------------------ 底层
    def _client(self, config: LlmConfig):
        if httpx is None:  # pragma: no cover
            raise AppError(ErrorCode.EXTERNAL_ERROR, "服务端缺少 httpx 依赖，无法调用大模型")
        transport = self._transport if self._transport is not None else HTTP_TRANSPORT
        return httpx.AsyncClient(
            timeout=config.timeout_sec, transport=transport, follow_redirects=True
        )

    @staticmethod
    def _headers(config: LlmConfig) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "blacklake-ai-ask/1.0",
        }
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        return headers

    @staticmethod
    def _body(
        config: LlmConfig,
        messages: Sequence[Mapping[str, Any]],
        *,
        stream: bool,
        json_mode: bool,
        temperature: float | None,
        max_tokens: int | None,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": config.model,
            "messages": list(messages),
            "temperature": config.temperature if temperature is None else temperature,
            "max_tokens": config.max_tokens if max_tokens is None else max_tokens,
            "stream": stream,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:
            # Agent 运行时用：OpenAI 兼容的 function calling 声明
            body["tools"] = [dict(item) for item in tools]
            body["tool_choice"] = "auto"
        return body

    @staticmethod
    def _raise_for_status(status: int, snippet: str) -> None:
        if status in (401, 403):
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "大模型鉴权失败，请检查 API Key 是否正确",
                detail={"hint": "系统设置 → 大模型 → 重新填写 API Key"},
            )
        if status == 404:
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "大模型接口地址不存在，请确认 Base URL 是否包含版本段（如 /v1）",
                detail={"hint": "常见正确值：https://api.deepseek.com/v1"},
            )
        if status == 429:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "大模型服务限流，请稍后重试",
                detail={"upstream": snippet[:200]},
            )
        raise AppError(
            ErrorCode.EXTERNAL_ERROR,
            f"大模型返回 HTTP {status}",
            detail={"upstream": snippet[:200]},
        )

    # ------------------------------------------------------------------ 非流式
    async def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> LlmResult:
        config = await self.config()
        body = self._body(
            config,
            messages,
            stream=False,
            json_mode=json_mode,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        started = time.perf_counter()
        try:
            async with self._client(config) as client:
                resp = await client.post(
                    f"{config.base_url}/chat/completions",
                    headers=self._headers(config),
                    json=body,
                )
        except httpx.TimeoutException:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"大模型响应超时（{config.timeout_sec}s），请稍后重试或改用更短的问法",
            ) from None
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR, f"无法连接大模型服务：{type(exc).__name__}"
            ) from None
        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code != 200:
            self._raise_for_status(resp.status_code, resp.text)

        data = resp.json()
        choices = data.get("choices") or []
        content = ""
        finish_reason = ""
        tool_calls: tuple[dict[str, Any], ...] = ()
        if choices:
            message = choices[0].get("message") or {}
            content = str(message.get("content") or "")
            finish_reason = str(choices[0].get("finish_reason") or "")
            tool_calls = tuple(
                {
                    "id": str(call.get("id") or ""),
                    "name": str((call.get("function") or {}).get("name") or ""),
                    "arguments": (call.get("function") or {}).get("arguments") or "{}",
                }
                for call in (message.get("tool_calls") or [])
                if (call.get("function") or {}).get("name")
            )
        usage = data.get("usage") or {}
        return LlmResult(
            content=content[:MAX_CONTENT_CHARS],
            model=str(data.get("model") or config.model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency_ms=latency,
            finish_reason=finish_reason,
            tool_calls=tool_calls,
        )

    async def chat_json(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """要一个 JSON 对象。解析失败时带着错误信息重问一次。"""
        thread: list[dict[str, Any]] = [dict(item) for item in messages]
        last_error = ""
        for attempt in range(JSON_RETRY + 1):
            result = await self.chat(
                thread,
                json_mode=True,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            try:
                return parse_json_object(result.content)
            except (ValueError, TypeError) as exc:
                last_error = str(exc)
                if attempt >= JSON_RETRY:
                    break
                thread = [
                    *thread,
                    {"role": "assistant", "content": result.content[:2000]},
                    {
                        "role": "user",
                        "content": (
                            f"上面的输出不是合法 JSON（{last_error}）。"
                            "请只输出一个 JSON 对象，不要任何解释文字或代码围栏。"
                        ),
                    },
                ]
        # 这条文案会被 AI 问数、语音报工等多条链路复用，不能写成只适合某一条的说法
        raise AppError(
            ErrorCode.EXTERNAL_ERROR,
            "大模型这次的回答没法解析，请再试一次或换一种说法",
            detail={"reason": last_error},
        )

    # ------------------------------------------------------------------ 流式
    async def chat_stream(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        """逐 token 产出文本增量（OpenAI 兼容 SSE）。"""
        config = await self.config()
        body = self._body(
            config,
            messages,
            stream=True,
            json_mode=False,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        try:
            async with self._client(config) as client:
                async with client.stream(
                    "POST",
                    f"{config.base_url}/chat/completions",
                    headers=self._headers(config),
                    json=body,
                ) as resp:
                    if resp.status_code != 200:
                        text = (await resp.aread()).decode("utf-8", "replace")
                        self._raise_for_status(resp.status_code, text)
                    async for line in resp.aiter_lines():
                        chunk = _parse_stream_line(line)
                        if chunk is None:
                            continue
                        if chunk == "":
                            continue
                        yield chunk
        except httpx.TimeoutException:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"大模型响应超时（{config.timeout_sec}s），请稍后重试",
            ) from None
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR, f"无法连接大模型服务：{type(exc).__name__}"
            ) from None


def _parse_stream_line(line: str) -> str | None:
    """解析一行 SSE。返回 ``None`` 表示无关行，``""`` 表示空增量。"""
    text = (line or "").strip()
    if not text or not text.startswith("data:"):
        return None
    payload = text[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        data = json.loads(payload)
    except ValueError:
        return None
    choices = data.get("choices") or []
    if not choices:
        return None
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    return str(content) if content else ""


async def collect(stream: AsyncIterator[str]) -> str:
    """把流拼成整段文本（同步接口 / 测试用）。"""
    parts: list[str] = []
    async for text in stream:
        parts.append(text)
    return "".join(parts)


def build_messages(system: str, turns: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """system + 若干轮对话。"""
    return [{"role": "system", "content": system}, *[dict(item) for item in turns]]


__all__ = [
    "HTTP_TRANSPORT",
    "LlmClient",
    "LlmConfig",
    "LlmResult",
    "build_messages",
    "collect",
    "parse_json_object",
    "strip_code_fence",
]
