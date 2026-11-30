# -*- coding: utf-8 -*-
"""core.llm_runtime — LLM 配置加载、ChatOpenAI 实例与模型侧中间件。

与 deepagent_plc/core/llm_runtime.py 同构，差异仅三点：
  1. 日志器名为 ``changcheng_agent``；
  2. 配置目录走本项目的 ``core.paths.CONFIG_DIR``（``config/llm_config.json``）；
  3. 默认模型名改为 ``deepseek-v4-flash``。

本模块职责单一：只产出「模型对象 + 中间件」，不装配 Agent、不碰路由。
"""
from __future__ import annotations

import json
import logging
import os

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from core.paths import CONFIG_DIR

logger = logging.getLogger("changcheng_agent")


def _load_llm_config() -> dict:
    """加载 LLM 配置（config/llm_config.json 为底，环境变量 LLM_* 覆盖）。

    环境变量优先级最高，便于 Docker / 云部署时不改镜像内文件。
    """
    config_path = CONFIG_DIR / "llm_config.json"
    logger.info("加载 LLM 配置: %s", config_path)
    cfg: dict = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    else:
        logger.warning("LLM 配置文件不存在: %s", config_path)

    _env_overrides = {
        "model": "LLM_MODEL",
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "temperature": "LLM_TEMPERATURE",
        "max_tokens": "LLM_MAX_TOKENS",
    }
    for _key, _env in _env_overrides.items():
        _val = os.environ.get(_env)
        if not _val:
            continue
        if _key in ("temperature", "max_tokens"):
            try:
                cfg[_key] = float(_val) if _key == "temperature" else int(_val)
            except ValueError:
                logger.warning("LLM 环境变量 %s 值非法，忽略: %s", _env, _val)
        else:
            cfg[_key] = _val

    # DEEPSEEK_API_KEY 作为 api_key 的次选环境变量（团队内更常见的命名）
    if not cfg.get("api_key"):
        cfg["api_key"] = os.environ.get("DEEPSEEK_API_KEY", "")

    logger.info("LLM 配置加载成功 | model=%s base_url=%s", cfg.get("model"),
                cfg.get("base_url"))
    return cfg


LLM_CONFIG = _load_llm_config()
LLM_MODEL = LLM_CONFIG.get("model", "deepseek-v4-flash")

# 配置文件里 api_key 留空（不入库密钥），此处兜底为占位符；
# 真实密钥由 LLM_API_KEY / DEEPSEEK_API_KEY 注入，缺失时调用方会收到明确的鉴权错误。
_API_KEY = LLM_CONFIG.get("api_key") or "sk-placeholder"
if not _API_KEY or _API_KEY == "sk-placeholder":
    logger.warning("LLM api_key 未配置（config/llm_config.json 为空且未设置 "
                   "LLM_API_KEY / DEEPSEEK_API_KEY），Agent 调用将返回鉴权失败")

from langchain_openai import ChatOpenAI  # noqa: E402

logger.info("初始化 ChatOpenAI 实例 | model=%s temperature=%s max_tokens=%s",
            LLM_MODEL, LLM_CONFIG.get("temperature", 0.1),
            LLM_CONFIG.get("max_tokens", 4096))

_llm_instance = ChatOpenAI(  # type: ignore[call-arg]
    model=LLM_MODEL,
    api_key=_API_KEY,
    base_url=LLM_CONFIG.get("base_url", "https://api.deepseek.com/v1"),
    temperature=LLM_CONFIG.get("temperature", 0.1),
    max_tokens=LLM_CONFIG.get("max_tokens", 4096),
    extra_body={"thinking": {"type": "disabled"}},
    # 流式响应携带真实 usage（OpenAI stream_options.include_usage），
    # 否则 /chat/stream 无法采集 token 用量（用量统计与计费依赖此项）
    stream_usage=True,
)
logger.info("ChatOpenAI 实例创建完成")


# ── DeepSeek 文本专用中间件：过滤多模态内容块 ──
# DeepSeek API 不支持 image_url / audio / video 等多模态 content block，
# 而 deepagents 的 FilesystemMiddleware 在 read_file 读取图片时会生成
# {"type": "image", ...} 的 content_block，经 langchain-openai 转换后变成
# image_url → DeepSeek 400 错误。本中间件在每次模型调用前，把消息中的
# 非 text 内容块替换为占位文本，保证请求可被 DeepSeek 接受。
from langchain.agents.middleware.types import (  # noqa: E402
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
)


class _DeepSeekTextOnlyMiddleware(AgentMiddleware):
    """Strips non-text (image/audio/video) content blocks for DeepSeek compatibility."""

    @staticmethod
    def _strip_non_text_content(msg: BaseMessage) -> BaseMessage:
        """返回把非文本块替换为占位文本后的消息副本（无变化时原样返回）。"""
        if isinstance(msg.content, str):
            return msg
        if not isinstance(msg.content, list):
            return msg

        text_parts: list[str] = []
        has_non_text = False
        for block in msg.content:
            if not isinstance(block, dict):
                text_parts.append(str(block))
                continue
            block_type = block.get("type", "")
            if block_type == "text":
                text_parts.append(str(block.get("text", "")))
            elif block_type in ("image", "image_url", "audio", "video"):
                has_non_text = True
                mime = block.get("mime_type", block_type)
                text_parts.append(f"[非文本内容已过滤: {mime}]")
            else:
                text_parts.append(str(block))

        if not has_non_text:
            return msg

        new_content = "\n".join(p for p in text_parts if p)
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

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler,
    ) -> ModelResponse | AIMessage:
        filtered = [self._strip_non_text_content(m) for m in request.messages]
        if filtered != request.messages:
            request = request.override(messages=filtered)
        return await handler(request)


_deepseek_text_middleware = _DeepSeekTextOnlyMiddleware()
logger.info("DeepSeek TextOnlyMiddleware 已创建")

__all__ = [
    "LLM_CONFIG",
    "LLM_MODEL",
    "_DeepSeekTextOnlyMiddleware",
    "_deepseek_text_middleware",
    "_llm_instance",
    "_load_llm_config",
]
