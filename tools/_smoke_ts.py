# -*- coding: utf-8 -*-
"""临时冒烟脚本：services.ts 三个端点 payload 的形状核对（用完即删）。"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.api_errors import ApiError
from services import ts

out = []

p2 = ts.points("tool")
out.append(f"tool totals={p2['totals']}")
out.append("tool groups=" + str([(g["group"], g["pointCount"], g["capable"], g["analyzable"]) for g in p2["groups"]]))

t0 = time.time()
s = ts.samples("tightening", "LH-01", days=3)
out.append(
    "tightening raw %.2fs count=%s total=%s stats=%s"
    % (time.time() - t0, s["count"], s["totalCount"],
       {k: s["stats"][k] for k in ("n", "min", "max", "mean", "sd", "p50", "nok", "nStatus", "intervalMs")})
)
out.append("  guard=" + json.dumps(s["guard"], ensure_ascii=False))
out.append("  window=" + json.dumps(s["window"], ensure_ascii=False) + " bucketMs=" + str(s["bucketMs"]))
out.append("  dataWindow=" + json.dumps(s["dataWindow"], ensure_ascii=False))
out.append("  first3=" + json.dumps(s["samples"][:3], ensure_ascii=False))
out.append("  notes=" + json.dumps(s["notes"], ensure_ascii=False))

t0 = time.time()
d = ts.samples("tightening", "LH-01", days=90, profile="decimated", max_points=200)
out.append(
    "decimated %.2fs count=%s total=%s bucketMs=%s stats.n=%s p50=%s sd=%s truncated=%s"
    % (time.time() - t0, d["count"], d["totalCount"], d["bucketMs"], d["stats"]["n"],
       d["stats"]["p50"], d["stats"]["sd"], d["truncated"])
)

t0 = time.time()
e = ts.samples("env", "ENV-01", "P-TMT", days=7)
out.append(
    "env %.2fs count=%s total=%s label=%s unit=%s stats=%s"
    % (time.time() - t0, e["count"], e["totalCount"], e["label"], e["unit"],
       {k: e["stats"][k] for k in ("n", "min", "max", "mean", "sd", "p50")})
)
out.append("  guard=" + json.dumps(e["guard"], ensure_ascii=False))

try:
    ts.samples("tightening", "LH-01", days=90, max_points=100)
    out.append("!! cap guard MISSING")
except ApiError as ex:
    out.append("cap error: %s %s | %s" % (ex.code, ex.message, ex.hint))

for bad in ({"source": "nope"}, {"source": "tightening", "entity": "ZZ-99"}, {"source": "tool", "entity": "PT-011"}):
    try:
        ts.samples(**bad)
        out.append("!! expected error for %s" % bad)
    except ApiError as ex:
        out.append("err %s -> %s %s" % (bad, ex.code, ex.message))

print("\n".join(out))
