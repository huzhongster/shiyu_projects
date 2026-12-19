"""Prompt 加载工具 — 统一注入日期时间变量。"""

from datetime import datetime
from pathlib import Path

_PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(filename: str) -> str:
    """读取 prompt 文件并替换 {{current_datetime}} 为当前日期时间。

    Args:
        filename: prompt 文件名（如 'intent_classifier_prompt.md'）

    Returns:
        替换后的 prompt 文本。
    """
    raw = (_PROMPTS_DIR / filename).read_text(encoding="utf-8")
    now = datetime.now()
    current_datetime = now.strftime("%Y-%m-%d %H:%M")
    return raw.replace("{{current_datetime}}", current_datetime)
