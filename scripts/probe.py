# -*- coding: utf-8 -*-
"""探测 PDF 基本信息：页数、页面尺寸、是否有可提取文本"""
import pymupdf, sys, io
sys.stdout.reconfigure(encoding="utf-8")

PDF = r"D:/workbuddy_workplace/黑湖小工单pdf识别/黑湖小工单案例.pdf"
doc = pymupdf.open(PDF)
print("页数:", doc.page_count)
total_chars = 0
for i, page in enumerate(doc):
    txt = page.get_text("text").strip()
    imgs = page.get_images(full=True)
    total_chars += len(txt)
    r = page.rect
    print(f"p{i+1:02d} size={r.width:.0f}x{r.height:.0f} textlen={len(txt):5d} imgs={len(imgs)} | {txt[:60].replace(chr(10),' ')}")
print("总字符:", total_chars)
