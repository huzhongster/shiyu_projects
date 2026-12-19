#!/usr/bin/env python3
"""Run equipment comparison on real CSV data and generate charts."""
import subprocess
import sys

csv_path = "/log/output/sql_result_767b1017_oee_daily_summary.csv"
output_dir = "/deepagent_plc/data"

result = subprocess.run(
    [sys.executable, "/deepagent_plc/skills/capacity-analysis/scripts/capacity_equipment_compare.py", 
     csv_path, "--output-dir", output_dir],
    capture_output=True, text=True
)

print("STDOUT:", result.stdout)
print("STDERR:", result.stderr)
print("Return code:", result.returncode)
