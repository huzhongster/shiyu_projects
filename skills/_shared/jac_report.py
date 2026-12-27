# -*- coding: utf-8 -*-
"""jac_report —— 报告拼装（Markdown，无模板引擎依赖）。

设计取舍
--------
不引 Jinja2：报告结构只有五六种块，用函数拼比模板更可控，
也避免 agent 拿到模板语法后写出 ``{{ }}`` 转义错误。

**结论必须带证据**
    ``conclusion(claim, evidence)`` 强制把每个结论和一个证据列表绑在一起。
    没有证据的结论在报告里显示为 ⚠，让模型自己看得见它哪句话是空口说的。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

__all__ = [
    "md_header", "md_table", "md_kv", "md_list", "md_code", "md_quote",
    "conclusion", "confidence_badge", "section", "assemble", "save",
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def md_header(title: str, *, subtitle: str = "", level: int = 1,
              with_time: bool = True) -> str:
    """标题块。"""
    lines = [f"{'#' * level} {title}"]
    if subtitle:
        lines.append(f"*{subtitle}*")
    if with_time:
        lines.append(f"<sub>生成时间：{_now()}</sub>")
    return "\n\n".join(lines)


def md_table(rows: Sequence[dict[str, Any]], columns: Sequence[str] | None = None,
             *, max_rows: int = 100, empty: str = "_（无数据）_") -> str:
    """把 dict 列表渲染成 Markdown 表格。

    ``max_rows`` 截断并显式说明"已截断 N 行"——
    不说明的话读者会以为那就是全部，结论会建立在残缺数据上。
    """
    if not rows:
        return empty
    cols = list(columns) if columns else []
    if not cols:
        seen: list[str] = []
        for r in rows:
            for k in r:
                if k not in seen:
                    seen.append(k)
        cols = seen
    truncated = len(rows) > max_rows
    view = rows[:max_rows]

    def cell(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, float):
            return f"{v:g}"
        text = str(v).replace("|", "\\|").replace("\n", " ")
        return text

    lines = [
        "| " + " | ".join(cols) + " |",
        "|" + "|".join("---" for _ in cols) + "|",
    ]
    for r in view:
        lines.append("| " + " | ".join(cell(r.get(c)) for c in cols) + " |")
    out = "\n".join(lines)
    if truncated:
        out += f"\n\n> 已截断：仅显示前 {max_rows} 行，实际共 {len(rows)} 行。"
    return out


def md_kv(pairs: dict[str, Any]) -> str:
    """键值对列表。"""
    if not pairs:
        return "_（无）_"
    return "\n".join(f"- **{k}**：{v if v is not None else '—'}" for k, v in pairs.items())


def md_list(items: Iterable[Any], *, ordered: bool = False) -> str:
    """列表。"""
    items = list(items)
    if not items:
        return "_（无）_"
    marker = (lambda i: f"{i + 1}.") if ordered else (lambda i: "-")
    return "\n".join(f"{marker(i)} {x}" for i, x in enumerate(items))


def md_code(text: str, lang: str = "") -> str:
    """代码块。"""
    return f"```{lang}\n{text.strip()}\n```"


def md_quote(text: str) -> str:
    """引用块（用于口径说明/警告）。"""
    return "\n".join(f"> {line}" for line in text.strip().splitlines())


def confidence_badge(confidence: float | str | None) -> str:
    """把置信度渲染成 A/B/C 徽标。"""
    if confidence is None:
        return "⬜ 未评级"
    if isinstance(confidence, str):
        return {"A": "🟢 A（高置信）", "B": "🟡 B（中等）",
                "C": "🟠 C（低置信，需验证）"}.get(confidence.upper(),
                                                  f"⬜ {confidence}")
    if confidence >= 0.80:
        return f"🟢 A（{confidence:.2f}）"
    if confidence >= 0.50:
        return f"🟡 B（{confidence:.2f}）"
    if confidence >= 0.30:
        return f"🟠 C（{confidence:.2f}）"
    return f"🔴 证据不足（{confidence:.2f}）"


def conclusion(claim: str, evidence: Sequence[str] = (), *,
               confidence: float | str | None = None,
               caveat: str = "") -> str:
    """结论块：**主张 + 证据 + 置信度**。

    没有 evidence 的结论会带上 ⚠ 标记 —— 这是刻意的：
    报告里最危险的句子是那些"听起来对但没数据支撑"的句子。
    """
    lines = [f"**结论**：{claim}"]
    if confidence is not None:
        lines.append(f"**置信度**：{confidence_badge(confidence)}")
    if evidence:
        lines.append("**证据**：")
        lines.extend(f"  - `{e}`" if len(e) < 60 else f"  - {e}" for e in evidence)
    else:
        lines.append("**证据**：⚠ 无（该结论尚未由数据支撑，请勿直接用于决策）")
    if caveat:
        lines.append(f"**口径限制**：{caveat}")
    return "\n\n".join(lines)


def section(title: str, body: str, *, level: int = 2) -> str:
    """一节 = 标题 + 正文。"""
    return f"{'#' * level} {title}\n\n{body.strip()}"


def assemble(*blocks: str, footer: str = "") -> str:
    """把若干块拼成完整报告（块间空一行）。"""
    parts = [b.strip() for b in blocks if b and b.strip()]
    if footer:
        parts.append("---\n\n" + footer.strip())
    return "\n\n".join(parts) + "\n"


def save(markdown: str, path) -> str:
    """写报告文件并返回绝对路径（父目录自动创建）。"""
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(markdown, encoding="utf-8")
    return str(p.resolve())
