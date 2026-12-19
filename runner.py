#!/usr/bin/env python3
import subprocess, sys
r = subprocess.run(["/usr/bin/python3", "/deepagent_plc/gen_charts_v2.py"], capture_output=True, text=True, timeout=120)
print("STDOUT:", r.stdout)
print("STDERR:", r.stderr)
print("RC:", r.returncode)
