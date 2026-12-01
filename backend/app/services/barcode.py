"""条码几何生成（纯 Python，输出矢量几何，由前端渲染 SVG）。

设计取舍
--------
* **不在服务端出图**：A4 套打 / 标签打印对清晰度要求高，位图打印会糊；
  这里只算「条 / 空 的宽度序列」与「QR 模块矩阵」，页面用 ``<svg>`` 直接画，
  ``rect`` 的宽度是毫米级的，任何 DPI 下都锐利。
* **零依赖（QR 除外）**：Code128 的编码表是标准常量，自己实现比拉一个
  图形库更可控；QR 的纠错与掩码算法复杂，复用 ``qrcode``（纯 Python）。

对外契约（``GET /labels/barcode``）::

    {"symbology": "CODE128", "text": "WO202508150001", "modules": 143,
     "bars": [2, 1, 2, 2, ...], "quietZone": 10, "height": 40}

``bars`` 是**从左到右交替**的黑白宽度序列，第一个元素是黑条；
前端渲染为 ``x = quietZone + Σ(前序宽度)`` 的 ``<rect>``。
"""

from __future__ import annotations

from typing import Any

from app.core.errors import AppError, ErrorCode

#: Code128 各码值的模块宽度序列（值 0..105 为 6 段，106 STOP 为 7 段）
CODE128_PATTERNS: tuple[str, ...] = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213",
    "122312", "132212", "221213", "221312", "231212", "112232", "122132",
    "122231", "113222", "123122", "123221", "223211", "221132", "221231",
    "213212", "223112", "312131", "311222", "321122", "321221", "312212",
    "322112", "322211", "212123", "212321", "232121", "111323", "131123",
    "131321", "112313", "132113", "132311", "211313", "231113", "231311",
    "112133", "112331", "132131", "113123", "113321", "133121", "313121",
    "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111",
    "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114",
    "413111", "241112", "134111", "111242", "121142", "121241", "114212",
    "124112", "124211", "411212", "421112", "421211", "212141", "214121",
    "412121", "111143", "111341", "131141", "114113", "114311", "411113",
    "411311", "113141", "114131", "311141", "411131", "211412", "211214",
    "211232", "2331112",
)

START_A = 103
START_B = 104
START_C = 105
STOP = 106

#: Code B 的字符取值范围（ASCII 32..126）
_CODE_B_OFFSET = 32

SUPPORTED = ("CODE128", "QR")

#: 文本长度上限：超出基本打印不出可扫码的条码，直接拒绝而不是给一坨黑块
MAX_TEXT_LEN = 512


def _pattern(value: int) -> str:
    if not 0 <= value < len(CODE128_PATTERNS):
        raise AppError(ErrorCode.VALIDATION, f"Code128 码值越界：{value}")
    return CODE128_PATTERNS[value]


def _code_b_values(text: str) -> list[int]:
    values: list[int] = []
    for char in text:
        code = ord(char)
        if not _CODE_B_OFFSET <= code <= 126:
            raise AppError(
                ErrorCode.VALIDATION,
                f"Code128 不支持字符 {char!r}（仅支持 ASCII 32~126）",
                detail={"field": "text", "char": char},
            )
        values.append(code - _CODE_B_OFFSET)
    return values


def _code_c_values(text: str) -> list[int]:
    """纯数字且偶数长度：按两位一组编码，密度翻倍。"""
    return [int(text[i:i + 2]) for i in range(0, len(text), 2)]


def encode_code128(text: str) -> dict[str, Any]:
    """把文本编码成 Code128 的宽度序列。

    * 纯数字且长度为偶数 → 全程 Code C（标签上最常见：工单号尾部流水）；
    * 其余 → Code B（ASCII 32~126，覆盖字母数字与常用符号）。
    """
    raw = str(text or "").strip()
    if not raw:
        raise AppError(ErrorCode.MISSING_PARAM, "条码内容不能为空", detail={"field": "text"})
    if len(raw) > MAX_TEXT_LEN:
        raise AppError(
            ErrorCode.VALIDATION, f"条码内容过长（上限 {MAX_TEXT_LEN} 字符）",
            detail={"field": "text"},
        )

    use_c = raw.isdigit() and len(raw) % 2 == 0 and len(raw) >= 4
    if use_c:
        start = START_C
        values = _code_c_values(raw)
    else:
        start = START_B
        values = _code_b_values(raw)

    # 校验位：起始符 + Σ(位序 × 码值)，对 103 取模
    checksum = start + sum(index * value for index, value in enumerate(values, start=1))
    checksum %= 103

    codes = [start, *values, checksum, STOP]
    bars: list[int] = []
    for code in codes:
        bars.extend(int(width) for width in _pattern(code))
    return {
        "symbology": "CODE128",
        "text": raw,
        "codeSet": "C" if use_c else "B",
        "codes": codes,
        "checksum": checksum,
        "modules": sum(bars),
        "bars": bars,
        # 静区：左右各 10 个模块，扫码枪才好对齐
        "quietZone": 10,
    }


def encode_qr(text: str, *, error_correction: str = "M") -> dict[str, Any]:
    """生成 QR 模块矩阵（含静区）。"""
    raw = str(text or "")
    if not raw:
        raise AppError(ErrorCode.MISSING_PARAM, "二维码内容不能为空", detail={"field": "text"})
    if len(raw) > MAX_TEXT_LEN:
        raise AppError(
            ErrorCode.VALIDATION, f"二维码内容过长（上限 {MAX_TEXT_LEN} 字符）",
            detail={"field": "text"},
        )
    try:
        import qrcode
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可读提示
        raise AppError(
            ErrorCode.INTERNAL, "服务端缺少 qrcode 依赖，无法生成二维码"
        ) from exc

    levels = {
        "L": qrcode.constants.ERROR_CORRECT_L,
        "M": qrcode.constants.ERROR_CORRECT_M,
        "Q": qrcode.constants.ERROR_CORRECT_Q,
        "H": qrcode.constants.ERROR_CORRECT_H,
    }
    level = levels.get(str(error_correction or "M").upper(), qrcode.constants.ERROR_CORRECT_M)
    code = qrcode.QRCode(version=None, error_correction=level, box_size=1, border=2)
    code.add_data(raw)
    code.make(fit=True)
    matrix = code.get_matrix()
    return {
        "symbology": "QR",
        "text": raw,
        "size": len(matrix),
        "cells": [[1 if cell else 0 for cell in row] for row in matrix],
    }


def encode(text: str, symbology: str = "CODE128", **options: Any) -> dict[str, Any]:
    """统一入口，供接口层直接调用。"""
    kind = str(symbology or "CODE128").upper().replace("-", "")
    if kind in ("CODE128", "C128", "128"):
        return encode_code128(text)
    if kind in ("QR", "QRCODE", "QRC"):
        return encode_qr(text, error_correction=str(options.get("errorCorrection") or "M"))
    raise AppError(
        ErrorCode.VALIDATION, f"不支持的条码类型：{symbology}",
        detail={"field": "symbology", "supported": list(SUPPORTED)},
    )


__all__ = [
    "CODE128_PATTERNS",
    "MAX_TEXT_LEN",
    "SUPPORTED",
    "encode",
    "encode_code128",
    "encode_qr",
]
