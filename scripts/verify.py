# -*- coding: utf-8 -*-
"""合并结果体检"""
import os, re, sys
sys.stdout.reconfigure(encoding="utf-8")
ROOT = r"D:/workbuddy_workplace/黑湖小工单pdf识别"
MD = os.path.join(ROOT, "pages_md")
md_file = os.path.join(ROOT, "黑湖小工单案例.md")

lens = []
for n in range(1, 107):
    p = os.path.join(MD, f"page_{n:03d}.md")
    t = open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""
    lens.append((n, len(t)))

print("页数文件:", len(lens))
print("总字数(分页):", sum(l for _, l in lens))
short = [x for x in lens if x[1] < 80]
print("偏短页(<80字):", short)
big = sorted(lens, key=lambda x: -x[1])[:5]
print("最长5页:", big)

s = open(md_file, encoding="utf-8").read()
print("合并文件字数:", len(s), " 页分隔符:", s.count("<!-- ===== 第"))
print("代码围栏残留:", s.count("```"))
print("首行:", s.split("\n")[0])
