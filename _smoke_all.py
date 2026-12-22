# -*- coding: utf-8 -*-
"""批量冒烟测试：对全部 55 个 skill 跑一遍「生成示例数据 -> 分析 -> 出报告」。"""

import os
import subprocess
import sys

PY = r"C:/Users/74755/.workbuddy/binaries/python/versions/3.13.12/python.exe"
ROOT = r"D:\workbuddy_workplace\agent市场创建任务\skills"

ok, fail = [], []
for cat in sorted(os.listdir(ROOT)):
    cd = os.path.join(ROOT, cat)
    if not os.path.isdir(cd):
        continue
    for slug in sorted(os.listdir(cd)):
        d = os.path.join(cd, slug)
        if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "rules.json")):
            continue
        r = subprocess.run([PY, "scripts/gen_sample.py"], cwd=d,
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            fail.append((slug, "gen_sample", r.stderr[-200:]))
            continue
        r2 = subprocess.run([PY, "scripts/run.py", "--out", "out"], cwd=d,
                            capture_output=True, text=True, encoding="utf-8")
        if r2.returncode != 0:
            fail.append((slug, "run", (r2.stderr or r2.stdout)[-200:]))
            continue
        ok.append((slug, r2.stdout.strip().splitlines()[0]))

print("PASS: %d" % len(ok))
print("FAIL: %d" % len(fail))
for s, st, msg in fail:
    print("  [%s] %s: %s" % (st, s, msg.replace("\n", " ")))
print()
for s, line in ok[:8]:
    print("  %-28s %s" % (s, line))
