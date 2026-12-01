"""ASR（语音识别）提供方抽象。

设计约束
--------
1. **识别永远不是主链路的硬依赖**：任何 ASR 失败都必须能让工人退回文本/扫码报工，
   因此本层只负责「把音频变成文字」，失败语义统一交给调用方转成 ``degraded``。
2. **凭据不下发**：``api_secret`` 只在本层内参与 HMAC 签名，绝不进入返回值、
   不写日志、不落库。
3. 提供方通过 ``app.services.asr.provider_of()`` 工厂获取，业务代码不直接 import
   具体实现，方便 CI 用 ``mock`` 提供方跑通全流程。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

#: 归一化后的音频格式标识（前端录音 → 后端转码 → 提供方）
AUDIO_PCM = "pcm"
AUDIO_MP3 = "mp3"


@dataclass(slots=True)
class AsrResult:
    """一次语音识别的结果。

    ``degraded=True`` 表示**没有拿到可用文本**，调用方必须回落到文本/扫码录入，
    而不是把异常抛给工人。
    """

    text: str = ""
    #: 识别出的原始文本（含标点，未做数字归一化）；与 ``text`` 多数场景一致
    raw_text: str = ""
    provider: str = ""
    #: 识别耗时（毫秒），写入 ``voice_log.transcribe_ms``
    duration_ms: int = 0
    degraded: bool = False
    #: 降级原因（给工人看的一句话），``degraded=False`` 时为空
    reason: str = ""
    #: 错误码（``ErrorCode`` 的整数值或内部字符串标记），便于统计
    code: int | str | None = None
    #: 降级出口：``TEXT``（手输）/ ``SCAN``（扫码）
    fallback: str | None = None
    #: 置信度（提供方支持时给出，0~1）
    confidence: float | None = None
    #: 提供方附加信息（如讯飞 sid），**不得含任何密钥**
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.text) and not self.degraded


@runtime_checkable
class AsrProvider(Protocol):
    """ASR 提供方协议：把一段音频转成文字。"""

    name: str

    async def transcribe(
        self, audio: bytes, *, fmt: str = AUDIO_PCM, sample_rate: int = 16000
    ) -> AsrResult:
        """返回识别结果；不可恢复的错误应抛出 ``AppError`` 由调用方降级。"""
        ...


@dataclass(slots=True)
class TranscribeRequest:
    """音频入参（上传接口与内部调用共用）。"""

    audio: bytes
    fmt: str = "webm"
    sample_rate: int = 16000
    mode: str = "REPORT"
    duration_ms: int | None = None


__all__ = [
    "AUDIO_MP3",
    "AUDIO_PCM",
    "AsrProvider",
    "AsrResult",
    "TranscribeRequest",
]
