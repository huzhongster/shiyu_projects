# -*- coding: utf-8 -*-
"""core.llm_runtime —— DeepSeek LLM 实例与模型侧中间件。

与 ``changcheng_project/core/llm_runtime.py`` 同构，差异有三点：

  1. 配置来自 ``config/llm_config.json`` 的 ``llm`` 段（不是平铺结构）；
  2. 密钥只从环境变量 / ``.env`` 读取（``LLM_API_KEY``），**绝不写进配置文件**；
  3. 关闭 DeepSeek 的 thinking：本项目走「工具取数 → 统计口径 → 结论」的确定性
     链路，推理内容只会污染 SSE 的 token 流并拖长时延。

本模块职责单一：只产出「模型对象 + 中间件」，不装配 Agent、不碰路由。
导入本模块不会连接任何数据库。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

logger = logging.getLogger("jac_s800.llm")

_CONFIG_PATH: Path = Path(__file__).resolve().parent.parent / "config" / "llm_config.json"

# 环境变量 → 配置键。环境变量优先级最高，便于容器部署时不改镜像内文件。
_ENV_OVERRIDES: dict[str, str] = {
    "model": "LLM_MODEL",
    "base_url": "LLM_BASE_URL",
    "api_key": "LLM_API_KEY",
    "temperature": "LLM_TEMPERATURE",
    "max_tokens": "LLM_MAX_TOKENS",
}


def _coerce(key: str, value: str) -> Any:
    """把环境变量字符串转成配置里同类字段的类型。"""
    if key in ("temperature",):
        try:
            return float(value)
        except ValueError:
            logger.warning("LLM 环境变量 %s=%r 不是合法浮点数，已忽略", key, value)
            return None
    if key in ("max_tokens",):
        try:
            return int(value)
        except ValueError:
            logger.warning("LLM 环境变量 %s=%r 不是合法整数，已忽略", key, value)
            return None
    return value


def _load_llm_config() -> dict[str, Any]:
    """加载 LLM 配置：``config/llm_config.json`` 为底，``LLM_*`` 环境变量覆盖。"""
    cfg: dict[str, Any] = {}
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(raw.get("llm"), dict):
            cfg = dict(raw["llm"])
        else:  # 兼容平铺写法
            cfg = {k: v for k, v in raw.items() if not k.startswith("_")}
    except FileNotFoundError:
        logger.warning("LLM 配置文件不存在：%s（将使用内置默认值）", _CONFIG_PATH)
    except (ValueError, OSError) as e:  # noqa: BLE001
        logger.warning("LLM 配置文件解析失败：%s（将使用内置默认值）| %s", _CONFIG_PATH, e)

    for key, env in _ENV_OVERRIDES.items():
        val = os.environ.get(env)
        if not val:
            continue
        coerced = _coerce(key, val)
        if coerced is not None:
            cfg[key] = coerced

    # 常见别名：DEEPSEEK_API_KEY 作为 LLM_API_KEY 的次选
    if not cfg.get("api_key"):
        cfg["api_key"] = os.environ.get("DEEPSEEK_API_KEY", "")
    return cfg


LLM_CONFIG: dict[str, Any] = _load_llm_config()
LLM_MODEL: str = str(LLM_CONFIG.get("model") or "deepseek-v4-flash")
LLM_BASE_URL: str = str(LLM_CONFIG.get("base_url") or "https://api.deepseek.com/v1")
LLM_TEMPERATURE: float = float(LLM_CONFIG.get("temperature", 0.1))
LLM_MAX_TOKENS: int = int(LLM_CONFIG.get("max_tokens", 4096))
LLM_TIMEOUT_S: float = float(LLM_CONFIG.get("timeout_s", 120))
LLM_MAX_RETRIES: int = int(LLM_CONFIG.get("max_retries", 2))
LLM_DISABLE_THINKING: bool = bool(LLM_CONFIG.get("disable_thinking", True))
LLM_SEED: int | None = LLM_CONFIG.get("seed") or None

_API_KEY: str = str(LLM_CONFIG.get("api_key") or "")
_API_KEY_MISSING = not _API_KEY
if _API_KEY_MISSING:
    logger.warning(
        "LLM_API_KEY 未配置（config/llm_config.json 不含密钥，环境变量 LLM_API_KEY / "
        "DEEPSEEK_API_KEY 均为空）。Agent 调用将返回鉴权失败——请在项目根 .env 里填入密钥。"
    )
    # 占位符只为了构造对象不抛异常，真正的鉴权错误会在首次调用时浮现
    _API_KEY = "sk-placeholder"


def _build_llm() -> Any:
    """构造 ChatOpenAI 实例（DeepSeek 兼容端点）。"""
    from langchain_openai import ChatOpenAI

    extra_body: dict[str, Any] = {}
    if LLM_DISABLE_THINKING:
        # DeepSeek v4 默认输出推理内容；关掉后 SSE 的 token 流只含正文。
        extra_body["thinking"] = {"type": "disabled"}

    kwargs: dict[str, Any] = {
        "model": LLM_MODEL,
        "api_key": _API_KEY,
        "base_url": LLM_BASE_URL,
        "temperature": LLM_TEMPERATURE,
        "max_tokens": LLM_MAX_TOKENS,
        "timeout": LLM_TIMEOUT_S,
        "max_retries": LLM_MAX_RETRIES,
        # 流式响应携带真实 usage，否则 /chat/stream 采不到 token 用量
        "stream_usage": True,
    }
    if extra_body:
        kwargs["extra_body"] = extra_body
    if LLM_SEED is not None:
        try:  # seed 仅部分端点支持，失败不影响主流程
            kwargs["seed"] = int(LLM_SEED)
        except (TypeError, ValueError):
            pass

    logger.info(
        "初始化 ChatOpenAI | model=%s base_url=%s temperature=%s max_tokens=%s thinking=%s",
        LLM_MODEL, LLM_BASE_URL, LLM_TEMPERATURE, LLM_MAX_TOKENS,
        "off" if LLM_DISABLE_THINKING else "on",
    )
    return ChatOpenAI(**kwargs)  # type: ignore[call-arg]


# 模块级单例：deepagents 的 create_deep_agent 需要一个"模型对象"，
# 而不是工厂函数。惰性构造以免 import 期就连外网。
_llm_instance: Any = None


def get_llm() -> Any:
    """返回 LLM 单例（首次调用时构造）。"""
    global _llm_instance
    if _llm_instance is None:
        _llm_instance = _build_llm()
    return _llm_instance


def __getattr__(name: str) -> Any:  # 兼容 `from core.llm_runtime import _llm_instance`
    if name == "_llm_instance":
        return get_llm()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── DeepSeek 纯文本中间件 ──
# DeepSeek 兼容端点不接受 image_url / audio / video 等 content block。
# deepagents 的 FilesystemMiddleware 在 read_file 读到图片时会产出
# {"type": "image", ...}，经 langchain-openai 转换后变 image_url → 400。
# 本中间件在每次模型调用前把非文本块替换成占位文本。
from langchain.agents.middleware.types import (  # noqa: E402
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
)


class _DeepSeekTextOnlyMiddleware(AgentMiddleware):
    """把消息里的非文本 content block 降级为占位文本（DeepSeek 兼容）。"""

    _NON_TEXT = frozenset({"image", "image_url", "audio", "video", "file"})

    @classmethod
    def _strip(cls, msg: BaseMessage) -> BaseMessage:
        content = msg.content
        if isinstance(content, str) or not isinstance(content, list):
            return msg

        parts: list[str] = []
        has_non_text = False
        for block in content:
            if isinstance(block, dict):
                btype = str(block.get("type", ""))
                if btype == "text":
                    parts.append(str(block.get("text", "")))
                elif btype in cls._NON_TEXT:
                    has_non_text = True
                    mime = block.get("mime_type") or btype
                    parts.append(f"[非文本内容已过滤: {mime}]")
                else:
                    parts.append(str(block))
            else:
                parts.append(str(block))

        if not has_non_text:
            return msg
        new_content = "\n".join(p for p in parts if p)
        if isinstance(msg, HumanMessage):
            return HumanMessage(content=new_content, id=msg.id)
        if isinstance(msg, AIMessage):
            return AIMessage(content=new_content, id=msg.id)
        if isinstance(msg, ToolMessage):
            return ToolMessage(
                content=new_content,
                tool_call_id=msg.tool_call_id,
                name=msg.name,
                id=msg.id,
            )
        return type(msg)(content=new_content, id=msg.id)  # type: ignore[call-arg]

    async def awrap_model_call(self, request: ModelRequest, handler) -> ModelResponse | AIMessage:
        filtered = [self._strip(m) for m in request.messages]
        if filtered != request.messages:
            request = request.override(messages=filtered)
        return await handler(request)

    def wrap_model_call(self, request: ModelRequest, handler) -> ModelResponse | AIMessage:
        filtered = [self._strip(m) for m in request.messages]
        if filtered != request.messages:
            request = request.override(messages=filtered)
        return handler(request)


_deepseek_text_middleware = _DeepSeekTextOnlyMiddleware()


def describe() -> dict[str, Any]:
    """运行期 LLM 概况（密钥打码，可安全暴露在 /health）。"""
    key = LLM_CONFIG.get("api_key") or ""
    if key:
        masked = key[:6] + "…" + key[-4:] if len(key) > 12 else "***"
    else:
        masked = ""
    return {
        "model": LLM_MODEL,
        "base_url": LLM_BASE_URL,
        "temperature": LLM_TEMPERATURE,
        "max_tokens": LLM_MAX_TOKENS,
        "disable_thinking": LLM_DISABLE_THINKING,
        "seed": LLM_SEED,
        "api_key_configured": not _API_KEY_MISSING,
        "api_key_masked": masked,
        "config_path": str(_CONFIG_PATH),
    }


__all__ = [
    "LLM_CONFIG",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "LLM_TEMPERATURE",
    "LLM_MAX_TOKENS",
    "LLM_DISABLE_THINKING",
    "_DeepSeekTextOnlyMiddleware",
    "_deepseek_text_middleware",
    "describe",
    "get_llm",
]
