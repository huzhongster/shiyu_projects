# -*- coding: utf-8 -*-
"""subagents._loader —— 子 Agent 提示词加载器。

提示词写在外置 `.md` 里而不是 Python 字符串里，原因有三：

1. markdown 里能直接写表格和围栏代码块，可读性远好于 ``\\n`` 拼接的字符串；
2. 改口径不用碰代码，diff 干净；
3. 可以被 ``skills/_shared/check_skills.py`` 之外的人工评审直接打开看。

缺文件时**不静默返回空串**：子 Agent 没有系统提示词会退化成无约束的聊天模型，
那比启动失败更危险。所以这里抛 ``FileNotFoundError``，由 ``subagents.__init__``
统一捕获并降级——**降级点只能有一处**，散落在各模块里就没人知道到底少了什么。

同理，**内容过短也算失败**：一个只有 ``# TODO`` 的 `.md` 在文件系统层面完全合法，
但在行为层面等于没有提示词。``MIN_PROMPT_CHARS`` 是这条断言的阈值。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

#: 提示词最小长度。低于这个值说明是占位文件/被误清空，按"缺失"处理。
MIN_PROMPT_CHARS = 400


@lru_cache(maxsize=32)
def load(name: str) -> str:
    """加载 ``subagents/prompts/<name>.md``（去首尾空白，带缓存）。

    Raises:
        FileNotFoundError: 文件不存在。
        ValueError: 文件存在但内容短于 :data:`MIN_PROMPT_CHARS`。
    """
    path = PROMPTS_DIR / f"{name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"子 Agent 提示词缺失：{path}")
    text = path.read_text(encoding="utf-8").strip()
    if len(text) < MIN_PROMPT_CHARS:
        raise ValueError(
            f"子 Agent 提示词过短（{len(text)} < {MIN_PROMPT_CHARS} 字符）：{path}"
            "——占位文件会让子 Agent 退化成无约束聊天模型"
        )
    return text


def exists(name: str) -> bool:
    """``load`` 是否会成功（不抛异常）。供自检与 /health 使用。"""
    try:
        load(name)
    except (FileNotFoundError, ValueError):
        return False
    return True


__all__ = ["PROMPTS_DIR", "MIN_PROMPT_CHARS", "load", "exists"]
