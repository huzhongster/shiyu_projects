# -*- coding: utf-8 -*-
"""从草莓AI-汽车制造全场景Agent清单 xlsx 抽取结构化数据 -> agents.json"""
import json
import openpyxl

SRC = r"C:\Users\74755\Downloads\20261001草莓AI-汽车制造全场景Agent清单 (2） 的副本.xlsx"
OUT = r"D:\workbuddy_workplace\agent市场创建任务\agents.json"

wb = openpyxl.load_workbook(SRC, data_only=True)
ws = wb["全场景Agent明细"]

HEADERS = [
    "seq", "name", "category", "scene", "capability", "value",
    "priority", "reuse", "data_detail", "data_source", "data_nature",
]

agents = []
for row in ws.iter_rows(min_row=2, values_only=True):
    if row is None or row[0] is None:
        continue
    rec = {}
    for i, key in enumerate(HEADERS):
        v = row[i] if i < len(row) else None
        rec[key] = "" if v is None else str(v).strip()
    agents.append(rec)

# 总览表
ws2 = wb["Agent总览"]
overview = []
for row in ws2.iter_rows(min_row=2, values_only=True):
    if row is None or row[0] is None:
        continue
    overview.append({
        "category": str(row[0]).strip(),
        "count": str(row[1]).strip() if row[1] is not None else "",
        "scenes": str(row[2]).strip() if row[2] is not None else "",
        "value": str(row[3]).strip() if row[3] is not None else "",
        "priority": str(row[4]).strip() if row[4] is not None else "",
    })

ws3 = wb["实施路线图"]
roadmap = []
for row in ws3.iter_rows(min_row=2, values_only=True):
    if row is None or row[0] is None:
        continue
    roadmap.append({
        "phase": str(row[0]).strip(),
        "time": str(row[1]).strip() if row[1] is not None else "",
        "focus": str(row[2]).strip() if row[2] is not None else "",
        "milestone": str(row[3]).strip() if row[3] is not None else "",
    })

data = {"agents": agents, "overview": overview, "roadmap": roadmap}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print("agents:", len(agents))
cats = {}
for a in agents:
    cats.setdefault(a["category"], []).append(a["name"])
for c, ns in cats.items():
    print("%-28s %2d  %s" % (c, len(ns), "、".join(ns)))
