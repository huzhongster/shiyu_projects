# -*- coding: utf-8 -*-
"""由 gen_sample.py 生成，仅用于离线自测。可安全删除。"""

import csv
import json
import os
import random
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

with open(os.path.join(SKILL_DIR, "rules.json"), "r", encoding="utf-8") as f:
    RULES = json.load(f)

TABLE = RULES["table"]
N = 120
random.seed(20261003)

cols = ["ts"] + [m["col"] for m in RULES["metrics"]]
rows = []
base = dt.datetime.now() - dt.timedelta(minutes=N)

for i in range(N):
    rec = {"ts": (base + dt.timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")}
    for m in RULES["metrics"]:
        lo, hi = m.get("lsl"), m.get("usl")
        if lo is None and hi is None:
            val = random.uniform(50, 100)
        elif lo is None:
            val = random.uniform(hi * 0.7, hi * 0.95)
        elif hi is None:
            val = random.uniform(lo * 1.05, lo * 1.3)
        else:
            val = random.uniform(lo + (hi - lo) * 0.35, lo + (hi - lo) * 0.65)
        rec[m["col"]] = round(val, 3)
    rows.append(rec)

# 在尾部注入一处漂移/越限，让根因规则能够命中
inj = RULES["metrics"][0]
for i in range(N - 12, N):
    v = rows[i][inj["col"]]
    rows[i][inj["col"]] = round(v * 1.18, 3)

out_dir = os.path.join(SKILL_DIR, "data")
os.makedirs(out_dir, exist_ok=True)
out = os.path.join(out_dir, TABLE + ".csv")
with open(out, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)

print("已生成示例数据：%s（%d 行，%d 列）" % (out, len(rows), len(cols)))
