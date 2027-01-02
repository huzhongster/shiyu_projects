# -*- coding: utf-8 -*-
"""临时冒烟脚本：services.ts 端点 payload 形状核对（涂装设备源 equip）。"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.api_errors import ApiError
from services import ts

out = []

p2 = ts.points("equip")
out.append("equip totals=" + json.dumps(p2["totals"], ensure_ascii=False))
out.append("equip groups=" + str([(g["group"], g["pointCount"], g["capable"], g["analyzable"]) for g in p2["groups"]][:5]))

t0 = time.time()
s = ts.samples("equip", "d_ed01_pe201pp101", "temp_c", days=1)
out.append(
    "equip raw %.2fs count=%s total=%s stats=%s"
    % (time.time() - t0, s["count"], s["totalCount"],
       {k: s["stats"][k] for k in ("n", "min", "max", "mean", "sd", "p50", "intervalMs")})
)
out.append("  guard=" + json.dumps(s["guard"], ensure_ascii=False))
out.append("  window=" + json.dumps(s["window"], ensure_ascii=False) + " bucketMs=" + str(s["bucketMs"]))
out.append("  dataWindow=" + json.dumps(s["dataWindow"], ensure_ascii=False))
out.append("  first3=" + json.dumps(s["samples"][:3], ensure_ascii=False))
out.append("  notes=" + json.dumps(s["notes"], ensure_ascii=False))

t0 = time.time()
d = ts.samples("equip", "d_ed01_pe201pp101", "vib_mm_s", days=1, profile="decimated", max_points=200)
out.append(
    "decimated %.2fs count=%s total=%s bucketMs=%s stats.n=%s p50=%s sd=%s truncated=%s"
    % (time.time() - t0, d["count"], d["totalCount"], d["bucketMs"], d["stats"]["n"],
       d["stats"]["p50"], d["stats"]["sd"], d["truncated"])
)

try:
    ts.samples("equip", "d_ed01_pe201pp101", "temp_c", days=1, max_points=10)
    out.append("!! cap guard MISSING")
except ApiError as ex:
    out.append("cap error: %s %s | %s" % (ex.code, ex.message, ex.hint))

for bad in ({"source": "nope"}, {"source": "equip", "entity": "ZZ-99", "param": "temp_c"}):
    try:
        ts.samples(**bad)
        out.append("!! expected error for %s" % bad)
    except ApiError as ex:
        out.append("err %s -> %s %s" % (bad, ex.code, ex.message))

print("\n".join(out))
