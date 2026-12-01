# -*- coding: utf-8 -*-
"""临时脚本：时序库连不上时 /ts/* 的降级契约（用完即删）。

起一个端口 8013 的实例，把 JAC_INFLUXDB_URL 指向一个没人监听的端口，
验证：
  * /ts/sources 仍 200 且 available=false（前端据此显示"未连接 + 重试"）
  * /ts/points 503 STORE_UNAVAILABLE（不能拿空列表掩盖故障）
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8013


def wait_port(port, timeout=90.0):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.3)
    return False


def get(path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/v1/{path}", timeout=120) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


env = dict(os.environ)
env.update(
    {
        "JAC_PORT": str(PORT),
        "JAC_INFLUXDB_URL": "http://127.0.0.1:59999",  # 没人监听
        "JAC_INFLUXDB_BUCKET": "poc_ts",
    }
)
proc = subprocess.Popen(
    [sys.executable, "server.py"],
    cwd=ROOT,
    env=env,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.STDOUT,
)
ok = bad = 0
try:
    if not wait_port(PORT):
        print("FAIL 服务未能启动")
        sys.exit(1)
    # 再等两个调度周期，确保 startup 完成
    time.sleep(2)

    def check(name, cond, extra=""):
        global ok, bad
        if cond:
            ok += 1
            print(f"  PASS {name} {extra}")
        else:
            bad += 1
            print(f"  FAIL {name} {extra}")

    st, d = get("ts/sources")
    check("/ts/sources 200", st == 200, st)
    check("available=false", d["data"]["available"] is False, d["data"]["available"])
    check("每源带 reason", all(s["reason"] for s in d["data"]["sources"]), d["data"]["sources"][0]["reason"])
    check("totals 归零", d["data"]["totals"]["pointCount"] == 0 and d["data"]["totals"]["available"] == 0)

    st, d = get("ts/points?source=tightening")
    check("/ts/points 503", st == 503, (st, d.get("message")))
    check("错误码 STORE_UNAVAILABLE", d["code"] == 50301, d["code"])
    check("hint 指向 JAC_INFLUXDB", "JAC_INFLUXDB" in (d.get("error", {}).get("hint") or ""), d.get("error", {}).get("hint"))

    st, d = get("ts/samples?source=tightening&entity=LH-01")
    check("/ts/samples 503", st == 503, (st, d.get("message")))
finally:
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()

print(f"\n[RESULT] PASS={ok} FAIL={bad}")
sys.exit(1 if bad else 0)
