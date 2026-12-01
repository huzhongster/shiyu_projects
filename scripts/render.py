# -*- coding: utf-8 -*-
"""把 PDF 每页渲染成 PNG 图片"""
import pymupdf, os, sys, time
sys.stdout.reconfigure(encoding="utf-8")

PDF = r"D:/workbuddy_workplace/黑湖小工单pdf识别/黑湖小工单案例.pdf"
OUT = r"D:/workbuddy_workplace/黑湖小工单pdf识别/pages"
ZOOM = 2.0  # 960x540pt -> 1920x1080px

os.makedirs(OUT, exist_ok=True)
doc = pymupdf.open(PDF)
mat = pymupdf.Matrix(ZOOM, ZOOM)
t0 = time.time()
for i, page in enumerate(doc):
    path = os.path.join(OUT, f"page_{i+1:03d}.png")
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        continue
    pix = page.get_pixmap(matrix=mat, alpha=False)
    pix.save(path)
    if (i + 1) % 10 == 0 or i == 0:
        print(f"渲染 {i+1}/{doc.page_count}  {pix.width}x{pix.height}  {os.path.getsize(path)//1024}KB")

files = sorted(f for f in os.listdir(OUT) if f.endswith(".png"))
total = sum(os.path.getsize(os.path.join(OUT, f)) for f in files)
print(f"完成：{len(files)} 张，共 {total/1024/1024:.1f} MB，耗时 {time.time()-t0:.1f}s")
