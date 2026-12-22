"""验证 CODEBUDDY_SAFE_DELETE_ENABLED=0 是否能关掉批量删除守卫。"""
import os
import shutil
import sys
from pathlib import Path

base = Path(r"D:/workbuddy_workplace/agent市场创建任务/runtime/_guardprobe")
shutil.rmtree(base, ignore_errors=True)
(base / "a" / "b").mkdir(parents=True, exist_ok=True)
for i in range(200):
    (base / "a" / "b" / f"f{i}.txt").write_text("x", encoding="utf-8")

flag = os.environ.get("CODEBUDDY_SAFE_DELETE_ENABLED", "<unset>")
print(f"CODEBUDDY_SAFE_DELETE_ENABLED = {flag}")
try:
    shutil.rmtree(base)
    print(f"结果: rmtree 成功, 目录仍存在 = {base.exists()}")
except BaseException as exc:
    print(f"结果: rmtree 抛出 {type(exc).__name__}: {exc}")
    print(f"       目录仍存在 = {base.exists()}")

shutil.rmtree(base, ignore_errors=True)
print("完成")
sys.exit(0)
