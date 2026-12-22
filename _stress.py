"""复现并发段错误：多个线程同时打同一批接口。用后即删。"""
from __future__ import annotations

import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = "http://127.0.0.1:8090"
API = f"{BASE}/api/v1"

c = httpx.Client(base_url=BASE, timeout=30)
c.post(f"{API}/testing/reset-rate-limit")
email = f"stress_{uuid.uuid4().hex[:8]}@example.com"
r = c.post(f"{API}/auth/register", json={"email": email, "password": "Passw0rd123", "display_name": "并发测试"})
if r.status_code != 201:
    print("注册失败", r.status_code, r.text[:200]); sys.exit(1)
token = r.json()["tokens"]["access_token"]
H = {"Authorization": f"Bearer {token}"}

c.post(f"{API}/skills/install-all", headers=H)
slugs = [s["slug"] for s in c.get(f"{API}/skills", params={"limit": 60}).json()["items"]]
print(f"准备 {len(slugs)} 个技能，开始并发压测…")

PATHS = ["/skills?limit=60", "/skills/stats", "/skills/installed", "/me/activation",
         "/skills/battery-coating/detail", "/skills/welding-quality/detail"]

def hit(i: int) -> tuple[int, str]:
    with httpx.Client(base_url=BASE, timeout=30) as cl:
        p = PATHS[i % len(PATHS)]
        r = cl.get(f"{API}{p}", headers=H)
        return r.status_code, (p if r.status_code != 200 else "")

read_codes: dict[int, int] = {}
bad: list[str] = []
with ThreadPoolExecutor(max_workers=12) as pool:
    for code, path in pool.map(hit, range(120)):
        read_codes[code] = read_codes.get(code, 0) + 1
        if code != 200:
            bad.append(f"{code} {path}")

print(f"并发只读码分布：{dict(sorted(read_codes.items()))}")
for b in bad[:10]:
    print("   异常响应:", b)

# 并发写：安装 + 卸载交替
def toggle(i: int) -> tuple[int, str]:
    slug = slugs[i % len(slugs)]
    with httpx.Client(base_url=BASE, timeout=30) as cl:
        if i % 2 == 0:
            r = cl.post(f"{API}/skills/{slug}/install", headers=H)
        else:
            r = cl.delete(f"{API}/skills/{slug}/install", headers=H)
        detail = ""
        if r.status_code >= 500:
            try:
                detail = f"{slug} | {r.text[:220]}"
            except Exception:
                detail = slug
        return r.status_code, detail

codes: dict[int, int] = {}
errs: list[str] = []
with ThreadPoolExecutor(max_workers=10) as pool:
    for code, detail in pool.map(toggle, range(80)):
        codes[code] = codes.get(code, 0) + 1
        if detail:
            errs.append(detail)
print("并发读写码分布：", dict(sorted(codes.items())))
for e in errs[:5]:
    print("   500 详情:", e)

r = c.get("/health")
print("压测后健康检查：", r.status_code, r.json().get("status"))
c.delete(f"{API}/skills/installed", headers=H)
print("OK 服务存活")
