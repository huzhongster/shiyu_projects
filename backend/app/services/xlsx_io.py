"""表格文件读写（CSV / XLSX）。

`openpyxl` **不在默认依赖里**（仓库没有 requirements，环境也未安装），
所以这里一律延迟导入：缺包时给出「请改用 CSV」的可执行提示，
而不是让整个导入功能 500。

统一口径：
- CSV 先按 UTF-8(BOM) 解码，失败再退 GB18030（Excel 中文另存常见）；
- XLSX 只读第一张工作表，单元格一律转字符串；
- 两者都返回「二维字符串网格」，表头映射留给调用方（它才知道模板列定义）。
"""

from __future__ import annotations

import csv
import io

from app.core.errors import AppError, ErrorCode

XLSX_SUFFIXES = (".xlsx", ".xlsm")


def decode_text(content: bytes) -> str:
    """按 UTF-8(BOM) → GB18030 顺序解码，都失败按 UTF-8 容错解码。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def read_grid(content: bytes, filename: str = "") -> list[list[str]]:
    """把文件内容读成二维字符串网格（第一行通常是表头）。"""
    name = (filename or "").lower()
    if name.endswith(XLSX_SUFFIXES):
        return read_xlsx_grid(content)
    reader = csv.reader(io.StringIO(decode_text(content)))
    return [[str(cell) for cell in row] for row in reader]


def read_xlsx_grid(content: bytes) -> list[list[str]]:
    try:
        from openpyxl import load_workbook  # noqa: PLC0415 — 延迟导入，缺包可降级
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise AppError(
            ErrorCode.VALIDATION,
            "当前环境未安装 openpyxl，无法读取 Excel；请将文件另存为 CSV 后导入",
            detail={"missing": "openpyxl", "hint": "pip install openpyxl"},
        ) from exc

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - 损坏文件统一转业务错误
        raise AppError(ErrorCode.VALIDATION, "Excel 文件无法解析，请确认文件未损坏") from exc

    try:
        sheet = workbook.worksheets[0] if workbook.worksheets else None
        if sheet is None:
            return []
        grid: list[list[str]] = []
        for row in sheet.iter_rows(values_only=True):
            grid.append(["" if cell is None else str(cell) for cell in row])
        return grid
    finally:
        workbook.close()


def write_csv(header: list[str], rows: list[list[object]]) -> bytes:
    """生成带 UTF-8 BOM 的 CSV 字节串（Excel 双击不乱码）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


__all__ = ["decode_text", "read_grid", "read_xlsx_grid", "write_csv", "XLSX_SUFFIXES"]
