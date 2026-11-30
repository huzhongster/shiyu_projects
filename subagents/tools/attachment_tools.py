# -*- coding: utf-8 -*-
"""对话附件的「按需精读」工具。

上传时只把附件摘要（表头 + 前 N 行 + 文本开头）内联进提问，避免几十万字符
的全文顶掉系统提示词。模型需要看长表靠后行、文档更多段落时，用本工具按行
区间取。底层是 ``core.attachment_parse.read_slice``，只认「本轮活跃」的附件，
模型编造一个别的会话的 ID 读不到。
"""
from __future__ import annotations

import json
from typing import Any

from subagents.core.tooling import tool


def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


@tool
def attachment_read(
    attachment_id: str,
    selector: str = "",
    offset: int = 0,
    limit: int = 80,
) -> str:
    """按行区间读取用户本轮上传附件的正文（长表格/长文档的精读入口）。

    用户在「智能问答」里上传的附件，其解析结果已内联在提问里（只含表头 + 前
    若干行）。如果回答需要看更后面的数据，用本工具按区间取，**不要凭空推测**
    后面有什么。

    Args:
        attachment_id: 附件 ID（形如 ``310dbbeb4009``，在提问的「附件 N」
            标题里以 ``attachment_id=...`` 给出）。
        selector: Excel 工作表名（可选）；给了就只看这张表。
        offset: 起始行号（0 开始）。
        limit: 返回行数，最大 400。
    """
    from core import attachment_parse

    aid = str(attachment_id or "").strip()
    if not aid:
        return _dumps({"result": False, "tool": "attachment_read",
                       "error": "attachment_id 不能为空"})
    try:
        result = attachment_parse.read_slice(
            aid,
            selector=str(selector or "").strip(),
            offset=int(offset or 0),
            limit=int(limit or 80),
        )
    except Exception as exc:  # noqa: BLE001 - 工具失败要变成模型可读的 JSON
        return _dumps({
            "result": False,
            "tool": "attachment_read",
            "attachment_id": aid,
            "error": f"{type(exc).__name__}: {exc}",
            "hint": "附件可能已过期、被删除，或不属于当前会话；请让用户重新上传。",
        })
    if not result.get("ok"):
        return _dumps({
            "result": False,
            "tool": "attachment_read",
            "attachment_id": aid,
            "error": str(result.get("error") or "读取失败"),
            "hint": "附件可能过期（TTL）、已删除，或不属于当前会话，请让用户重新上传。",
        })
    return _dumps({
        "result": True,
        "tool": "attachment_read",
        "attachment_id": aid,
        "name": result.get("name"),
        "from_line": result.get("from"),
        "to_line": result.get("to"),
        "total_lines": result.get("total"),
        "text": result.get("text"),
        "note": "若还需更多行，按返回的 to_line 作为下一次 offset 继续读。",
    })


ATTACHMENT_TOOLS = (attachment_read,)

__all__ = ["ATTACHMENT_TOOLS", "attachment_read"]
