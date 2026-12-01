"""Mock ASR 提供方（CI / 本地演示 / 无凭据环境）。

文本来源优先级：
1. 显式注入 ``MockAsrProvider(text=...)``；
2. 环境变量 ``APP_VOICE_ASR_MOCK_TEXT``；
3. 内置默认句「三号工序完成三十件不良两件」。

之所以要有它，是因为语音链路必须能在**不联网、不花钱**的前提下被端到端测试，
否则 `/voice/transcribe` → `/voice/parse` 的契约就只能靠人工点。
"""

from __future__ import annotations

import os
import time

from app.core.errors import AppError, ErrorCode

from .base import AsrResult

DEFAULT_TEXT = "三号工序完成三十件不良两件"


class MockAsrProvider:
    """不联网的假 ASR。"""

    name = "mock"

    def __init__(self, text: str | None = None, *, delay_ms: int = 0) -> None:
        self._text = text
        self._delay_ms = max(0, int(delay_ms))

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        return os.environ.get("APP_VOICE_ASR_MOCK_TEXT", DEFAULT_TEXT)

    async def transcribe(
        self, audio: bytes, *, fmt: str = "pcm", sample_rate: int = 16000
    ) -> AsrResult:
        if not audio:
            raise AppError(ErrorCode.VALIDATION, "音频内容为空")
        started = time.time() - self._delay_ms / 1000
        text = self.text
        return AsrResult(
            text=text,
            raw_text=text,
            provider=self.name,
            duration_ms=int(max(0.0, (time.time() - started) * 1000)),
        )


__all__ = ["DEFAULT_TEXT", "MockAsrProvider"]
