"""标签机指令生成（WM-036~040）：TSPL / CPCL / ZPL。

输入是 :class:`~app.services.label_service.LabelService` 渲染出的卡片坐标
（毫米），输出是可直接蓝牙/串口/网口下发的指令文本。三种协议共用同一份
坐标，因此「屏幕预览」「A4 套打」「标签机」三处走位一致。

坐标换算：203dpi 打印机 = 8 dot/mm（300dpi 用 ``dpi=300`` → 11.81 dot/mm）。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from app.core.errors import AppError, ErrorCode

#: 支持的打印协议
PROTOCOLS = ("TSPL", "CPCL", "ZPL")

#: 协议默认纸宽（mm），模板未给宽度时兜底
_DEFAULT_WIDTH_MM = 60.0


def _dot(mm: float, dpi: int) -> int:
    return int(round(float(mm) * dpi / 25.4))


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _protocol(value: str | None) -> str:
    code = str(value or "TSPL").strip().upper()
    if code not in PROTOCOLS:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"不支持的打印协议：{value}",
            detail={"field": "protocol", "allowed": list(PROTOCOLS)},
        )
    return code


def _escape(value: str) -> str:
    """指令里的双引号必须转义，否则 TSPL 解析到引号就截断。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _card_of(card: Mapping[str, Any]) -> Mapping[str, Any]:
    return card.get("card") or {}


def _items(card: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for item in card.get("items") or []:
        if isinstance(item, Mapping):
            yield item


def _table_rows(item: Mapping[str, Any], limit: int = 8) -> list[Mapping[str, Any]]:
    rows = item.get("rows") or []
    return [row for row in rows if isinstance(row, Mapping)][:limit]


# --------------------------------------------------------------------------- TSPL
def to_tspl(card: Mapping[str, Any], *, copies: int = 1, dpi: int = 203,
            speed: int = 4, density: int = 10) -> str:
    """TSPL（TSC 系）：``SIZE`` + ``GAP`` + 各元素 + ``PRINT``。"""
    page = card.get("page") or {}
    size = _card_of(card) or page
    width = float(size.get("w") or page.get("w") or _DEFAULT_WIDTH_MM)
    height = float(size.get("h") or page.get("h") or 40)
    lines = [
        f"SIZE {width:g} mm,{height:g} mm",
        "GAP 2 mm,0 mm",
        "DIRECTION 1",
        f"SPEED {int(speed)}",
        f"DENSITY {int(density)}",
        "CLS",
    ]
    for item in _items(card):
        kind = str(item.get("type") or "text")
        x = _dot(item.get("x") or 0, dpi)
        y = _dot(item.get("y") or 0, dpi)
        if kind == "text":
            font_size = item.get("size") or 6
            # 6pt ≈ 2mm，TSPL 字体 1 ≈ 8dot；用字号换算出可读的 1~5 号字
            multiplier = max(1, min(5, int(round(float(font_size) / 3))))
            text = _escape(_text(item.get("value") if item.get("value") is not None
                                 else item.get("label")))
            lines.append(f'BLOCK {x},{y},{_dot(item.get("w") or width, dpi)},'
                         f'{_dot(item.get("h") or 6, dpi)},"0",0,{multiplier},0,0,"{text}"')
        elif kind == "barcode":
            content = _escape(_text(item.get("text")))
            if not content:
                continue
            height_dot = max(_dot(item.get("h") or 10, dpi), 20)
            lines.append(
                f'BARCODE {x},{y},"128",{height_dot},1,0,2,4,"{content}"'
            )
        elif kind == "qr":
            content = _escape(_text(item.get("text")))
            if not content:
                continue
            # QRCODE x,y,eccLevel,cellWidth,mode,rotation,"content"
            lines.append(f'QRCODE {x},{y},"M",4,A,0,"{content}"')
        elif kind == "table":
            row_h = 5
            for index, row in enumerate(_table_rows(item)):
                text = "  ".join(_text(value) for value in row.values() if value not in (None, ""))
                lines.append(
                    f'BLOCK {x},{y + _dot(index * row_h, dpi)},{_dot(item.get("w") or width, dpi)},'
                    f'{_dot(row_h, dpi)},"0",0,1,0,0,"{_escape(text)}"'
                )
    lines.append(f"PRINT {max(int(copies), 1)},1")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- CPCL
def to_cpcl(card: Mapping[str, Any], *, copies: int = 1, dpi: int = 203) -> str:
    """CPCL（Zebra 移动机 / 部分国产机型）：``! 0 200 200 h 1``。"""
    page = card.get("page") or {}
    size = _card_of(card) or page
    width = float(size.get("w") or page.get("w") or _DEFAULT_WIDTH_MM)
    height = float(size.get("h") or page.get("h") or 40)
    lines = [
        f"! 0 200 200 {_dot(height, dpi)} {max(int(copies), 1)}",
        "PAGE-WIDTH " + str(_dot(width, dpi)),
    ]
    for item in _items(card):
        kind = str(item.get("type") or "text")
        x = _dot(item.get("x") or 0, dpi)
        y = _dot(item.get("y") or 0, dpi)
        if kind == "text":
            font_size = item.get("size") or 6
            multiplier = max(1, min(4, int(round(float(font_size) / 3))))
            text = _text(item.get("value") if item.get("value") is not None
                         else item.get("label"))
            lines.append(f"T 7 0 {x} {y} {multiplier} {multiplier} {text}")
        elif kind == "barcode":
            content = _text(item.get("text"))
            if not content:
                continue
            height_dot = max(_dot(item.get("h") or 10, dpi), 20)
            lines.append(f"B 128 2 1 {height_dot} {x} {y} {content}")
        elif kind == "qr":
            content = _text(item.get("text"))
            if not content:
                continue
            lines.append(f"B QR 2 M 2 U {x} {y} M 2 U 6 {content}")
    lines.append("FORM")
    lines.append("PRINT")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- ZPL
def to_zpl(card: Mapping[str, Any], *, copies: int = 1, dpi: int = 203) -> str:
    """ZPL II（Zebra 桌面机）：``^XA`` ... ``^XZ``。"""
    page = card.get("page") or {}
    lines = ["^XA", "^CI28", f"^PW{_dot(float(page.get('w') or _DEFAULT_WIDTH_MM), dpi)}"]
    for item in _items(card):
        kind = str(item.get("type") or "text")
        x = _dot(item.get("x") or 0, dpi)
        y = _dot(item.get("y") or 0, dpi)
        if kind == "text":
            font_size = float(item.get("size") or 6)
            height_dot = max(_dot(font_size / 2.83, dpi), 12)
            text = _text(item.get("value") if item.get("value") is not None
                         else item.get("label"))
            lines.append(f"^FO{x},{y}^A0N,{height_dot},{height_dot}^FD{text}^FS")
        elif kind == "barcode":
            content = _text(item.get("text"))
            if not content:
                continue
            height_dot = max(_dot(item.get("h") or 10, dpi), 20)
            lines.append(f"^FO{x},{y}^BCN,{height_dot},N,N,N^FD{content}^FS")
        elif kind == "qr":
            content = _text(item.get("text"))
            if not content:
                continue
            lines.append(f"^FO{x},{y}^BQN,2,6^FDLA,{content}^FS")
        elif kind == "table":
            row_h = _dot(5, dpi)
            for index, row in enumerate(_table_rows(item)):
                text = "  ".join(_text(value) for value in row.values() if value not in (None, ""))
                lines.append(f"^FO{x},{y + index * row_h}^A0N,{row_h},{row_h}^FD{text}^FS")
    lines.append(f"^PQ{max(int(copies), 1)}")
    lines.append("^XZ")
    return "\n".join(lines) + "\n"


_RENDERERS = {"TSPL": to_tspl, "CPCL": to_cpcl, "ZPL": to_zpl}


def render(cards: Sequence[Mapping[str, Any]], *, protocol: str | None = None,
           copies: int = 1, dpi: int = 203) -> dict[str, Any]:
    """把多张卡片渲染成一份指令文本（复合机一次下发多张）。"""
    code = _protocol(protocol)
    renderer = _RENDERERS[code]
    chunks = [renderer(card, copies=copies, dpi=dpi) for card in cards]
    content = "".join(chunks)
    return {
        "protocol": code,
        "dpi": int(dpi),
        "copies": max(int(copies), 1),
        "labelCount": len(chunks),
        "content": content,
        "bytes": len(content.encode("utf-8")),
    }


__all__ = ["PROTOCOLS", "render", "to_cpcl", "to_tspl", "to_zpl"]
