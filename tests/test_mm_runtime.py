# -*- coding: utf-8 -*-
"""多模态运行时的降级语义（不调用真实视觉模型）。"""
from __future__ import annotations

import pytest

from core import mm_runtime


def test_disabled_vision_returns_error_not_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MM_ENABLED", "0")
    mm_runtime.clear_cache()

    result = mm_runtime.describe_image(b"\x89PNG\r\n\x1a\nfake", ext=".png")

    assert result["ok"] is False
    assert "未启用" in result["error"]
    assert result["text"] == ""


def test_pdf_pages_without_pages_is_a_clean_error() -> None:
    result = mm_runtime.describe_pdf_pages("no-such.pdf", [])
    assert result["ok"] is False
    assert result["text"] == ""
    assert result["error"]


def test_missing_vision_key_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MM_ENABLED", "1")
    monkeypatch.setenv("MM_API_KEY", "")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    # 配置文件里可能有真实 key；直接改 mm_config 的返回值，避免打到外部服务
    monkeypatch.setattr(
        mm_runtime,
        "mm_config",
        lambda: {
            "enabled": True, "model": "m", "base_url": "", "api_key": "",
            "timeout_s": 1, "max_tokens": 10, "max_image_mb": 10,
            "pdf_vision_pages": 1, "pdf_vision_dpi": 72, "disable_thinking": True,
        },
    )
    result = mm_runtime.describe_image(b"\x89PNG\r\n\x1a\nfake", ext=".png")
    assert result["ok"] is False
    assert "密钥" in result["error"]
