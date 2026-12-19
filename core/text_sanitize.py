# -*- coding: utf-8 -*-
"""core.text_sanitize —— 清除模型正文里泄漏的 DeepSeek 原生工具调用标记。

## 现象

``deepseek-v4-flash`` 在并行工具调用场景下，偶尔会把**内部特殊 token 格式**的工具调用
当普通文本写进 ``content`` 通道，同时**又**正常走 ``tool_calls`` 通道。结果前端会看到：

    我先确认数据边界和可用点位，再分域取数。

    <｜｜DSML｜｜ calls>
    <｜｜DSML｜｜ invoke name="mes_sql">
    <｜｜DSML｜｜ parameter name="sql" string="true">SELECT ...</｜｜DSML｜｜ parameter>
    </｜｜DSML｜｜ invoke>
    </｜｜DSML｜｜ calls>

这不是提示词能约束的（它不受模型"意愿"控制，是格式泄漏），也不是 LangChain 的解析
bug（``tool_calls`` 通道是正常的）。只能在**出口**做清洗。

## 为什么不能简单正则替换

SSE 是**逐 token** 下发的。标记会被切成 ``<｜``、``｜DS``、``ML｜``…… 这类碎片，
任何"对单个片段做正则"的做法都匹配不到，于是前端照样会看到残渣。所以这里实现一个
**带缓冲的流式状态机**：

- 正常态：缓冲区里没有 ``<`` 就全部放行；有 ``<`` 就从头判一次。
  - 完整标记 → 进块态（或出块态）
  - **可能是**标记的开头（如 ``<｜｜DSM``）→ 按住不发，等后续 token
  - 确认不是标记（如 ``<br>``、``<div>``）→ 原样放行，不误伤 HTML/Markdown
- 块态：丢弃一切，直到匹配的闭合标记出现。
  流结束时仍在块态 → 整段丢弃（那本来就是个没写完的工具调用）。

## 保守原则

**只认** ``<`` 开头、紧跟 ``|``/``｜``、且含 ``DSML`` 的标记。其余 ``<`` 一律原样透传，
所以正文里的 HTML 片段、数学 ``a < b`` 都不受影响。
"""
from __future__ import annotations

import re
from typing import Final

# 完整标记：<｜｜DSML｜｜ calls> / </｜｜DSML｜｜ invoke> / <||DSML|| parameter ...>
_TAG = re.compile(r"</?[｜|]{1,2}DSML[｜|]{1,2}[^<>]*>")
# 从标记里取出"元素名"（calls / invoke / parameter ...）
_TAG_NAME = re.compile(r"</?[｜|]{1,2}DSML[｜|]{1,2}\s*([A-Za-z_]*)")
# 这些元素会开启一个需要整体丢弃的块（parameter 是自闭合的一组，不单独开块）
_BLOCK_OPENERS: Final[frozenset[str]] = frozenset({"calls", "invoke"})
# 最长可能的"未完成标记"前缀长度，用于判断要不要按住
_MAX_PREFIX = len("<｜｜DSML｜｜ ")

_BARS: Final[tuple[str, ...]] = ("｜｜", "||", "｜", "|")


def _is_partial_tag(fragment: str) -> bool:
    """``fragment`` 是 ``<`` 开头的残片，判断它是否**可能**正在长成一个 DSML 标记。"""
    body = fragment[1:]
    if body.startswith("/"):
        body = body[1:]
    for bars in _BARS:
        core = bars + "DSML"
        # 残片是标记开头的子串，或已经超过标记开头（说明是完整标记，交给正则处理）
        if core.startswith(body) or body.startswith(core):
            return True
    return False


def strip_dsml(text: str) -> str:
    """一次性清洗（用于非流式路径与最终兜底）。"""
    if not text:
        return text
    san = StreamSanitizer()
    return san.feed(text) + san.flush()


class StreamSanitizer:
    """流式清洗器：``feed(chunk)`` 返回可安全下发的文本，``flush()`` 收尾。"""

    __slots__ = ("_buf", "_block")

    def __init__(self) -> None:
        self._buf = ""
        self._block: str | None = None

    @property
    def in_block(self) -> bool:
        return self._block is not None

    def feed(self, text: str) -> str:
        if text:
            self._buf += text
        out: list[str] = []
        while self._buf:
            if self._block is not None:
                m = _TAG.search(self._buf)
                if m is None:
                    # 还没等到闭合标记。**必须从最后一个 '<' 开始保留**，否则跨 token
                    # 的闭合标记前半截（`</｜｜`）会被丢掉，永远匹配不上，整篇正文被吞。
                    cut = self._buf.rfind("<")
                    self._buf = self._buf[cut:] if cut >= 0 else self._buf[-64:]
                    break
                name = (_TAG_NAME.match(m.group(0)) or [None, ""])[1]
                self._buf = self._buf[m.end():]
                if m.group(0).startswith("</") and name == self._block:
                    self._block = None  # 块正常闭合，回到正常态
                continue

            i = self._buf.find("<")
            if i < 0:
                out.append(self._buf)
                self._buf = ""
                break
            if i > 0:
                out.append(self._buf[:i])
                self._buf = self._buf[i:]

            m = _TAG.match(self._buf)
            if m is not None:
                name = (_TAG_NAME.match(m.group(0)) or [None, ""])[1]
                self._buf = self._buf[m.end():]
                if not m.group(0).startswith("</") and name in _BLOCK_OPENERS:
                    self._block = name
                continue

            if _is_partial_tag(self._buf):
                break  # 可能是标记的开头，按住等下一个 token
            # 确认不是标记：放行这个 '<'，继续处理后面
            out.append("<")
            self._buf = self._buf[1:]

        return "".join(out)

    def flush(self) -> str:
        """收尾。仍在块态时丢弃残留（未闭合的工具调用标记不属于正文）。"""
        rest = "" if self._block is not None else _TAG.sub("", self._buf)
        self._buf, self._block = "", None
        return rest


__all__ = ["StreamSanitizer", "strip_dsml"]
