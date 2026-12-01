# -*- coding: utf-8 -*-
"""临时活体验证脚本：/api/v1/ts/* 三个端点的契约与边界（用完即删）。"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request as _url

BASE = "http://127.0.0.1:8012/api/v1"
ok_n = 0
bad_n = 0


def call(path, **params):
    url = f"{BASE}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    t0 = time.time()
    try:
        with _url.urlopen(url, timeout=120) as r:
            return r.status, json.load(r), (time.time() - t0) * 1000
    except urllib.error.HTTPError as e:
        return e.code, json.load(e), (time.time() - t0) * 1000


def check(name, cond, extra=""):
    global ok_n, bad_n
    if cond:
        ok_n += 1
        print(f"  PASS {name} {extra}")
    else:
        bad_n += 1
        print(f"  FAIL {name} {extra}")


print("== /ts/sources")
st, d, cold_ms = call("ts/sources", refresh=1)
check("status 200", st == 200, st)
check("code 0", d["code"] == 0)
t = d["data"]["totals"]
check("3 sources", t["sourceCount"] == 3 and t["available"] == 3, t)
check("136 series", t["pointCount"] == 136, t["pointCount"])
check("rows > 1.4M", t["rowCount"] > 1_400_000, t["rowCount"])
check("spanDays", 80 < (t["spanDays"] or 0) < 120, t["spanDays"])
kinds = {s["source"]: s for s in d["data"]["sources"]}
check("per-source counts", (kinds["tightening"]["pointCount"], kinds["tool"]["pointCount"], kinds["env"]["pointCount"]) == (56, 76, 4))
check("meta query_ms present", "query_ms" in d["meta"], d["meta"]["query_ms"])

st2, d2, warm_ms = call("ts/sources")
check("second call served from cache", d2["meta"]["query_ms"] < 5 and warm_ms < cold_ms / 3, (round(cold_ms), round(warm_ms)))

print("== /ts/points")
st, d, _ = call("ts/points", source="tightening")
check("status 200", st == 200)
check("56 points", d["data"]["totals"]["pointCount"] == 56, d["data"]["totals"])
check("4 door groups", d["data"]["totals"]["groupCount"] == 4, [g["group"] for g in d["data"]["groups"]])
check("all capable", d["data"]["totals"]["capable"] == 56)
p0 = d["data"]["groups"][0]["points"][0]
check("point shape", {"key", "label", "group", "unit", "spec", "stats", "guard"} <= set(p0), sorted(p0))
check("spec limits ordered", p0["spec"]["lsl"] < p0["spec"]["usl"])
check("guard ok", p0["guard"]["code"] == "ok" and p0["guard"]["capable"] is True, p0["guard"])

st, d, _ = call("ts/points", source="tool")
check("tool 76", d["data"]["totals"]["pointCount"] == 76, d["data"]["totals"])
check("tool 3 lines", d["data"]["totals"]["groupCount"] == 3, [g["group"] for g in d["data"]["groups"]])
check("tool capable 0 (no specs)", d["data"]["totals"]["capable"] == 0)
check("tool all analyzable", d["data"]["totals"]["analyzable"] == 76)

st, d, _ = call("ts/points", source="env")
check("env 4", d["data"]["totals"]["pointCount"] == 4)
check("env 2 groups", d["data"]["totals"]["groupCount"] == 2, [g["group"] for g in d["data"]["groups"]])
units = {p["unit"] for g in d["data"]["groups"] for p in g["points"]}
check("env units", units == {"%RH", "℃"}, units)

st, d, _ = call("ts/points", source="tightening", group="左前门")
check("group filter 14", d["data"]["totals"]["pointCount"] == 14, d["data"]["totals"]["pointCount"])

st, d, _ = call("ts/points", source="tightening", keyword="左")
check("keyword hits 30 (含 铰链-车身左)", d["data"]["totals"]["pointCount"] == 30, d["data"]["totals"]["pointCount"])

st, d, _ = call("ts/points", source="tightening", live=0)
check("live=0 fast path", st == 200 and all(g["points"][0]["stats"]["n"] == 0 for g in d["data"]["groups"]))

st, d, _ = call("ts/points", source="nope")
check("unknown source 400", st == 400 and d["code"] == 40001, d["message"])

print("== /ts/samples")
st, d, _ = call("ts/samples", source="tightening", entity="LH-01")
x = d["data"]
check("status 200", st == 200)
check("count == total", x["count"] == x["totalCount"], (x["count"], x["totalCount"]))
check("stats.n == count", x["stats"]["n"] == x["count"])
check("ascending", x["samples"] == sorted(x["samples"], key=lambda r: r["tsMs"]))
check("statuses", {r["status"] for r in x["samples"]} <= {"OK", "NOK", "UNKNOWN"}, {r["status"] for r in x["samples"]})
check("nok matches", x["stats"]["nok"] == sum(1 for r in x["samples"] if r["status"] == "NOK"), x["stats"]["nok"])
check("ts ints", all(isinstance(r["tsMs"], int) for r in x["samples"][:10]))
check("window anchored on data end", x["window"]["stopMs"] == x["dataWindow"]["lastTsMs"], (x["window"]["stopMs"], x["dataWindow"]["lastTsMs"]))

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", days=30, profile="decimated", max_points=200)
y = d["data"]
check("decimated 200", st == 200 and y["count"] <= 200, (st, y.get("count")))
check("bucket > 0", y["bucketMs"] > 0, y["bucketMs"])
check("stats still full", y["stats"]["n"] > y["count"], (y["stats"]["n"], y["count"]))
check("p50 None", y["stats"]["p50"] is None)

st, d, _ = call("ts/samples", source="tool", entity="PT-011", param="P-FLOW", days=7)
check("tool sample", st == 200 and d["data"]["count"] > 0, (st, d["data"].get("count")))
check("tool unit mL/min", d["data"]["unit"] == "mL/min", d["data"]["unit"])

st, d, _ = call("ts/samples", source="env", entity="ENV-01", param="P-TMT", days=7)
check("env sample", st == 200 and d["data"]["count"] > 0)
check("env unit ℃", d["data"]["unit"] == "℃")
check("env no_limits", d["data"]["guard"]["code"] == "no_limits" and d["data"]["guard"]["skip"] is False)

print("== 边界")
st, d, _ = call("ts/samples", source="tightening", entity="LH-01", days=90, max_points=10)
check("over cap 400", st == 400 and d["code"] == 40001, d.get("message"))
check("over cap hint", "decimated" in (d.get("error", {}).get("hint") or ""), d.get("error", {}).get("hint"))

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", start="2026-09-10", end="2026-09-10")
check("start==end 按整天处理", st == 200 and d["data"]["window"]["stopMs"] > d["data"]["window"]["startMs"], (st, d["data"]["window"]))

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", start="2026-09-20", end="2026-09-10")
check("end<start 400", st == 400, (st, d.get("message")))

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", start="2025-01-01", end="2025-02-01")
check("before data empty 200", st == 200 and d["data"]["count"] == 0, (st, d["data"].get("count")))
check("before data guard empty", d["data"]["guard"]["code"] == "empty")

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", start="2027-01-01", end="2027-02-01")
check("after data empty 200", st == 200 and d["data"]["count"] == 0)

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", days=1, max_points=1)
check("max_points=1 400 or 1 row", st in (200, 400), (st, d.get("message")))

st, d, _ = call("ts/samples", source="tightening", entity='LH"-01')
check("quote injection 400", st == 400, (st, d.get("message")))

st, d, _ = call("ts/samples", source="tightening", entity="ZZ-99")
check("unknown point 400", st == 400 and d["code"] == 40001, d.get("message"))

st, d, _ = call("ts/samples", source="tool", entity="PT-011")
check("missing param 400", st == 400, d.get("message"))

st, d, _ = call("ts/samples", source="tightening", entity="LH-01", profile="smooth")
check("bad profile 400", st == 400, d.get("message"))

st, d, _ = call("ping")
check("api_v1 endpoints 125", d["data"]["n_endpoints"] == 125, d["data"]["n_endpoints"])
check("no missing required", d["data"]["missing"] == [], d["data"]["missing"])

print(f"\n[RESULT] PASS={ok_n} FAIL={bad_n}")
sys.exit(1 if bad_n else 0)
