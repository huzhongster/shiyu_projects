#!/usr/bin/env python3
"""Run the gen_oee_charts.py script."""
import subprocess
import sys

result = subprocess.run(
    [sys.executable, "/deepagent_plc/gen_oee_charts.py"],
    capture_output=True, text=True, timeout=120
)
print("=== STDOUT ===")
print(result.stdout)
print("=== STDERR ===")
print(result.stderr)
print(f"=== Return code: {result.returncode} ===")
