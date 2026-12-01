# -*- coding: utf-8 -*-
"""抢救被并发写坏的图片描述缓存：按行解析，逐条 JSON 解码"""
import json, re, sys
sys.stdout.reconfigure(encoding="utf-8")
P = r"D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/raw/img_desc.json"
raw = open(P, "rb").read().decode("utf-8", "replace")
out, bad = {}, 0
for line in raw.splitlines():
    m = re.match(r'^\s*"([0-9a-f]{32})":\s*"(.*)"\s*,?\s*$', line)
    if not m:
        continue
    k, v = m.group(1), m.group(2)
    try:
        out[k] = json.loads('"' + v + '"')
    except Exception:
        bad += 1
tmp = P + ".tmp"
json.dump(out, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
import os; os.replace(tmp, P)
print(f"抢救成功 {len(out)} 条，丢弃损坏 {bad} 条")
