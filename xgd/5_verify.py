# -*- coding: utf-8 -*-
"""交付体检：图片引用完整性、占位符残留、每篇字数与配图识别覆盖"""
import os, re, sys, glob
sys.stdout.reconfigure(encoding="utf-8")
MDD = r"D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/md"
files = sorted(f for f in os.listdir(MDD) if f.endswith(".md"))
print(f"md 文件 {len(files)} 个\n")
bad = []
tot = 0
for f in files:
    s = open(os.path.join(MDD, f), encoding="utf-8").read()
    tot += len(s)
    if "\x00" in s:
        bad.append((f, "占位符残留"))
    if "识别失败" in s:
        bad.append((f, "有图片识别失败"))
    imgs = re.findall(r"!\[图 \d+\]\(([^)]+)\)", s)
    for rel in imgs:
        p = os.path.normpath(os.path.join(MDD, rel))
        if not os.path.exists(p):
            bad.append((f, "图片缺失 " + rel))
    descs = s.count("多模态识别")
    if imgs and descs < len(imgs):
        bad.append((f, f"图片{len(imgs)}张但描述{descs}段"))
    print(f"  {f[:58]:60s} {len(s):6d}字 图{len(imgs):2d} 描述{descs:2d}")
print(f"\n总字数 {tot}")
print("问题:", bad if bad else "无")
