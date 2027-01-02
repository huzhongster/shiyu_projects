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

import logging
import os
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

logger = logging.getLogger("jac_s800.llm")

#: 配置文件基名。真实路径由 ``core.config_env`` 解析：
#: ``config/llm_config.json`` 为底，``config/env/{JAC_ENV}/llm_config.json`` 覆盖。
_CONFIG_NAME = "llm_config.json"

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
            logger.warning("LLM 环境变量 %s 不是合法浮点数，已忽略", key)
            return None
    if key in ("max_tokens",):
        try:
            return int(value)
        except ValueError:
            logger.warning("LLM 环境变量 %s 不是合法整数，已忽略", key)
            return None
    return value


def _load_llm_config() -> dict[str, Any]:
    """加载 LLM 配置：基础文件 + 环境覆盖文件，再由 ``LLM_*`` 环境变量覆盖。

    文件合并由 ``core.config_env`` 完成（section 级深合并），这里只处理
    「环境变量优先级最高」与字段类型转换。
    """
    cfg: dict[str, Any] = {}
    try:
        from core import config_env  # noqa: PLC0415

        raw = config_env.load_config_json(_CONFIG_NAME)
        if isinstance(raw.get("llm"), dict):
            cfg = dict(raw["llm"])
        else:  # 兼容平铺写法
            cfg = {k: v for k, v in raw.items() if not k.startswith("_")}
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM 配置加载失败（将使用内置默认值）| %s", e)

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


LLM_CONFIG: dict[str, Any] = {}
LLM_MODEL: str = "deepseek-v4-flash"
LLM_BASE_URL: str = "https://api.deepseek.com/v1"
LLM_TEMPERATURE: float = 0.1
LLM_MAX_TOKENS: int = 4096
LLM_TIMEOUT_S: float = 120.0
LLM_MAX_RETRIES: int = 2
LLM_DISABLE_THINKING: bool = True
LLM_SEED: int | None = None
_API_KEY: str = ""
_API_KEY_MISSING: bool = True


def _apply_config(cfg: dict[str, Any]) -> None:
    """把配置 dict 落到模块级常量上（导入期与 reload 共用）。"""
    global LLM_CONFIG, LLM_MODEL, LLM_BASE_URL, LLM_TEMPERATURE, LLM_MAX_TOKENS
    global LLM_TIMEOUT_S, LLM_MAX_RETRIES, LLM_DISABLE_THINKING, LLM_SEED
    global _API_KEY, _API_KEY_MISSING

    LLM_CONFIG = cfg
    LLM_MODEL = str(cfg.get("model") or "deepseek-v4-flash")
    LLM_BASE_URL = str(cfg.get("base_url") or "https://api.deepseek.com/v1")
    LLM_TEMPERATURE = float(cfg.get("temperature", 0.1))
    LLM_MAX_TOKENS = int(cfg.get("max_tokens", 4096))
    LLM_TIMEOUT_S = float(cfg.get("timeout_s", 120))
    LLM_MAX_RETRIES = int(cfg.get("max_retries", 2))
    LLM_DISABLE_THINKING = bool(cfg.get("disable_thinking", True))
    LLM_SEED = cfg.get("seed") or None

    _API_KEY = str(cfg.get("api_key") or "")
    _API_KEY_MISSING = not _API_KEY
    if _API_KEY_MISSING:
        logger.warning(
            "LLM_API_KEY 未配置（config/llm_config.json 不含密钥，环境变量 LLM_API_KEY / "
            "DEEPSEEK_API_KEY 均为空）。Agent 调用将返回鉴权失败——请在项目根 .env 里填入密钥。"
        )
        # 占位符只为了构造对象不抛异常，真正的鉴权错误会在首次调用时浮现
        _API_KEY = "sk-placeholder"


_apply_config(_load_llm_config())



def _rca_timeout_s() -> float:
    """判异根因分析后台任务专用超时（默认 45s，可用环境变量覆盖）。"""
    raw = os.environ.get("JAC_TIGHTENING_RCA_LLM_TIMEOUT_S")
    try:
        value = float(raw) if raw not in (None, "") else min(LLM_TIMEOUT_S, 45.0)
    except (TypeError, ValueError):
        value = min(LLM_TIMEOUT_S, 45.0)
    return max(5.0, min(value, max(5.0, LLM_TIMEOUT_S)))


def _build_llm(
    *,
    timeout_s: float | None = None,
    max_retries: int | None = None,
    stream_usage: bool = True,
) -> Any:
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
        "timeout": LLM_TIMEOUT_S if timeout_s is None else float(timeout_s),
        "max_retries": LLM_MAX_RETRIES if max_retries is None else int(max_retries),
        # 流式响应携带真实 usage，否则 /chat/stream 采不到 token 用量
        "stream_usage": bool(stream_usage),
    }
    if extra_body:
        kwargs["extra_body"] = extra_body
    if LLM_SEED is not None:
        try:  # seed 仅部分端点支持，失败不影响主流程
            kwargs["seed"] = int(LLM_SEED)
        except (TypeError, ValueError):
            pass

    logger.info("LLM runtime initialized | api_key_configured=%s", bool(_API_KEY))
    try:
        return ChatOpenAI(**kwargs)  # type: ignore[call-arg]
    except Exception:
        logger.exception(
            "LLM runtime initialization failed",
        )
        raise


# 模块级单例：deepagents 的 create_deep_agent 需要一个"模型对象"，
# 而不是工厂函数。惰性构造以免 import 期就连外网。
_llm_instance: Any = None
# 后台根因分析专用实例：单次短超时、不重试，失败后快速落兜底结果，
# 避免沿用主会话 120s×retries 的长尾导致前端轮询误判“生成失败”。
_rca_llm_instance: Any = None


def get_llm() -> Any:
    """返回 LLM 单例（首次调用时构造）。"""
    global _llm_instance
    if _llm_instance is None:
        _llm_instance = _build_llm()
    return _llm_instance


def get_rca_llm() -> Any:
    """返回判异根因分析后台任务专用 LLM（短超时、0 客户端重试）。"""
    global _rca_llm_instance
    if _rca_llm_instance is None:
        _rca_llm_instance = _build_llm(
            timeout_s=_rca_timeout_s(),
            max_retries=0,
            stream_usage=False,
        )
    return _rca_llm_instance


def reload_llm_config() -> dict[str, Any]:
    """重新读取配置并丢弃已构造的模型实例。

    仅用于测试、工具脚本与排查：**运行中的服务不会自动换环境**，
    切换 test/prod 必须重启进程（配置与环境变量在启动期确定）。
    """
    global _llm_instance, _rca_llm_instance
    _apply_config(_load_llm_config())
    _llm_instance = None
    _rca_llm_instance = None
    logger.info("LLM configuration reloaded")
    return dict(LLM_CONFIG)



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
    try:
        from core import config_env  # noqa: PLC0415

        env = config_env.current_env()
        path = config_env.config_path(_CONFIG_NAME)
    except Exception:  # noqa: BLE001 —— /health 不该因为配置层异常而 500
        env, path = "", ""
    return {
        "model": LLM_MODEL,
        "base_url": LLM_BASE_URL,
        "temperature": LLM_TEMPERATURE,
        "max_tokens": LLM_MAX_TOKENS,
        "disable_thinking": LLM_DISABLE_THINKING,
        "seed": LLM_SEED,
        "api_key_configured": not _API_KEY_MISSING,
        "api_key_masked": masked,
        "env": env,
        "config_path": path,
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
    "get_rca_llm",
    "reload_llm_config",
]
