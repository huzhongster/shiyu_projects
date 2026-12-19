# -*- coding: utf-8 -*-
"""
通用 Excel 全表提取脚本（排产分析第一步）
用法: python extract_excel.py "<excel路径>" [输出txt路径]
输出: 每个 sheet 的尺寸、合并单元格、全部非空行（原样，不省略）
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import openpyxl

def extract(path, out=None):
    wb = openpyxl.load_workbook(path, data_only=True)
    lines = [f"工作簿共 {len(wb.sheetnames)} 个子表: {wb.sheetnames}\n"]
    for name in wb.sheetnames:
        ws = wb[name]
        lines.append("=" * 80)
        lines.append(f"【Sheet: {name}】 尺寸: {ws.max_row} 行 x {ws.max_column} 列")
        lines.append("=" * 80)
        if ws.merged_cells.ranges:
            lines.append(f"合并单元格: {[str(r) for r in ws.merged_cells.ranges]}")
        for row in ws.iter_rows(values_only=True):
            if all(v is None for v in row):
                continue
            lines.append(" | ".join("" if v is None else str(v) for v in row))
        lines.append("")
    text = "\n".join(lines)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已写出: {out}")
    else:
        print(text)

if __name__ == "__main__":
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else None
    extract(src, dst)
