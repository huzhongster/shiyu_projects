"""ASR 提供方工厂。

业务代码只依赖 ``provider_of()``，不关心具体实现：

* ``""``（未配置）→ ``None``，调用方直接降级为文本录入；
* ``"mock"`` → 不联网的假识别（CI / 本地演示）；
* ``"xfyun"`` → 科大讯飞语音听写流式 WebAPI（需要 appId + apiKey + apiSecret）；
* ``"xfyun_rtasr"`` → 科大讯飞实时语音转写（只需要 appId + apiKey，且**只吃裸 PCM**）。

提供方名称的解析顺序：**租户配置**（``voice_config.asr_provider``）优先，
为空时回落全局 ``settings.voice_asr_provider``。
"""

from __future__ import annotations

from typing import Any, Mapping

from app.core.config import get_settings
from app.core.errors import ErrorCode

from .base import AsrProvider, AsrResult, TranscribeRequest
from .mock import MockAsrProvider
from .xfyun import XfyunIatProvider
from .xfyun_rtasr import XfyunRtasrProvider

#: 支持的管理端可选值
SUPPORTED = ("", "mock", "xfyun", "xfyun_rtasr")

#: 别名 → 规范名（前端/历史配置里可能写成 rtasr）
ALIASES = {"rtasr": "xfyun_rtasr", "xfyun-rtasr": "xfyun_rtasr"}

#: 这些错误码意味着「通道不可用」，调用方应降级为文本录入而不是报错
DEGRADABLE_ASR = {
    ErrorCode.FEATURE_DISABLED,
    ErrorCode.EXTERNAL_ERROR,
    ErrorCode.RATE_LIMITED,
}

#: 管理端展示名
PROVIDER_LABELS = {
    "": "未启用",
    "mock": "内置演示（不联网）",
    "xfyun": "科大讯飞 语音听写",
    "xfyun_rtasr": "科大讯飞 实时语音转写（RTASR）",
}

#: 需要裸 PCM 输入的提供方（其余可直接吃 lame/mp3）
PCM_ONLY = {"xfyun_rtasr"}


def resolve_name(config: Mapping | None = None) -> str:
    """解析生效的提供方名称。"""
    value = ""
    if config:
        raw = config.get("asrProvider")
        if raw is None:
            raw = config.get("asr_provider")
        value = str(raw or "").strip().lower()
    if not value:
        value = str(get_settings().voice_asr_provider or "").strip().lower()
    value = ALIASES.get(value, value)
    return value if value in SUPPORTED else ""


def provider_of(config: Mapping | None = None) -> AsrProvider | None:
    """按配置返回提供方实例；未配置返回 ``None``（由调用方降级）。"""
    name = resolve_name(config)
    if name == "mock":
        return MockAsrProvider()
    if name == "xfyun":
        return XfyunIatProvider.from_settings()
    if name == "xfyun_rtasr":
        return XfyunRtasrProvider.from_settings()
    return None


def degraded_result(reason: str, *, code: Any | None = None,
                    provider: str = "") -> AsrResult:
    """统一的「识别不可用」结果：让前端走文本/扫码录入，而不是报错页。"""
    return AsrResult(
        text="", raw_text="", provider=provider, degraded=True,
        reason=reason, code=code, fallback="TEXT",
    )


__all__ = [
    "ALIASES",
    "PCM_ONLY",
    "PROVIDER_LABELS",
    "SUPPORTED",
    "AsrProvider",
    "AsrResult",
    "MockAsrProvider",
    "TranscribeRequest",
    "XfyunIatProvider",
    "XfyunRtasrProvider",
    "degraded_result",
    "provider_of",
    "resolve_name",
]
