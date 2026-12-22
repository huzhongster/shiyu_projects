"""临时验证：安装 -> 生效目录落盘 -> 卸载 -> 消失。用后即删。"""
from __future__ import annotations

import json
from pathlib import Path
import httpx

BASE = "http://127.0.0.1:8090"
API = f"{BASE}/api/v1"
ROOT = Path(r"D:/workbuddy_workplace/agent市场创建任务/runtime/activation")

c = httpx.Client(base_url=BASE, timeout=20.0)
c.post(f"{API}/testing/reset-rate-limit")

email = "activation_probe@example.com"
pwd = "Passw0rd123"
r = c.post(f"{API}/auth/register", json={"email": email, "password": pwd, "display_name": "生效探针"})
if r.status_code == 409:
    r = c.post(f"{API}/auth/login", json={"email": email, "password": pwd})
token = r.json()["tokens"]["access_token"]
uid = r.json()["user"]["id"]
H = {"Authorization": f"Bearer {token}"}
print(f"账号 id={uid}")

# 清干净
c.delete(f"{API}/skills/installed", headers=H)

print("\n[1] 安装前，生效目录内容：")
print("   ", sorted(p.name for p in ROOT.iterdir()) if ROOT.exists() else "(目录不存在)")

r = c.post(f"{API}/skills/battery-coating/install", headers=H)
act = r.json().get("activation") or {}
print(f"\n[2] 安装 battery-coating -> HTTP {r.status_code}")
print("    activation.ok   :", act.get("ok"))
print("    activation.mode :", act.get("mode"))
print("    activation.path :", act.get("path"))
print("    warnings        :", act.get("warnings"))

udir = ROOT / str(uid)
print("\n[3] 落盘文件：")
for p in sorted(udir.rglob("*")):
    print("   ", p.relative_to(ROOT).as_posix(), f"({p.stat().st_size} B)" if p.is_file() else "")

idx = udir / "ACTIVE_SKILLS.json"
if idx.is_file():
    data = json.loads(idx.read_text(encoding="utf-8"))
    print(f"\n[4] 索引 ACTIVE_SKILLS.json: count={data['count']}, skills={[s['slug'] for s in data['skills']]}")

print("\n[5] 生效接口状态：")
st = c.get(f"{API}/me/activation", headers=H).json()
print("    root        :", st["root"])
print("    mode        :", st["mode"], f"(来源 {st['mode_source']})")
print("    active_count:", st["active_count"])

print("\n[6] 卸载 -> 生效目录应清空")
r = c.delete(f"{API}/skills/battery-coating/install", headers=H)
print("    HTTP", r.status_code, "| activation:", r.json().get("activation"))
print("    目录残留:", sorted(p.name for p in udir.iterdir()) if udir.exists() else "(已删除)")

print("\n[7] 路径穿越防护：")
for bad in ["../../etc/passwd", "..%2f..%2fsecret", "UPPER_CASE"]:
    rr = c.get(f"{API}/skills/{bad}/detail")
    print(f"    {bad!r:26} -> HTTP {rr.status_code} {rr.json().get('error',{}).get('code','')}")

print("\n[8] 改生效目录到自定义路径：")
custom = Path(r"D:/workbuddy_workplace/agent市场创建任务/runtime/custom-target")
r = c.put(f"{API}/me/activation", headers=H, json={"root": str(custom), "mode": "copy"})
print("    HTTP", r.status_code, "| root:", r.json().get("root"), "| 来源:", r.json().get("root_source"))
c.post(f"{API}/skills/battery-coating/install", headers=H)
landed = custom / str(uid) / "battery-coating"
print("    新路径落盘存在:", landed.is_dir(), "| 文件:", sorted(p.name for p in landed.iterdir()) if landed.is_dir() else [])

print("\n[9] 拒绝危险路径：")
for badroot in [str(ROOT), r"D:/", r"D:/workbuddy_workplace/agent市场创建任务/skills"]:
    rr = c.put(f"{API}/me/activation", headers=H, json={"root": badroot})
    code = rr.json().get("error", {}).get("code", "")
    print(f"    {badroot[:52]:54} -> HTTP {rr.status_code} {code}")

print("\n[10] 复位为默认 + 清理")
c.put(f"{API}/me/activation", headers=H, json={"root": ""})
c.delete(f"{API}/skills/installed", headers=H)
c.delete(f"{API}/me/activation", headers=H)
print("    当前 root:", c.get(f"{API}/me/activation", headers=H).json()["root"])
