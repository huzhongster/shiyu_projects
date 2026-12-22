"""后端 API 冒烟测试：真实 HTTP 调用，覆盖认证、目录、安装关系与异常路径。

用 httpx 直连跑起来的服务，断言全部关键契约。
    python scripts/smoke_api.py [--base http://127.0.0.1:8090]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

RESULTS: list[tuple[str, bool, str]] = []


def chk(name: str, cond: bool, extra: object = "") -> None:
    RESULTS.append((name, bool(cond), str(extra)))
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {extra}" if extra != "" else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8090")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    api = f"{base}/api/v1"

    c = httpx.Client(base_url=base, timeout=20.0)

    # ── 健康检查 ────────────────────────────────────────────────────────
    r = c.get("/health")
    chk("GET /health 200", r.status_code == 200, r.status_code)
    r = c.get("/ready")
    chk("GET /ready 报告 55 个技能", r.json().get("skills_loaded") == 55, r.json().get("skills_loaded"))

    # ── 匿名浏览 ────────────────────────────────────────────────────────
    r = c.get(f"{api}/skills", params={"limit": 5})
    chk("匿名可浏览技能列表", r.status_code == 200, r.status_code)
    body = r.json()
    chk("列表 total=55", body["total"] == 55, body["total"])
    chk("limit 生效", body["returned"] == 5, body["returned"])
    chk("匿名 installed 全为 false", all(not i["installed"] for i in body["items"]))

    r = c.get(f"{api}/skills/stats")
    st = r.json()
    chk("stats total_skills=55", st["total_skills"] == 55, st["total_skills"])
    chk("stats categories=12", st["total_categories"] == 12, st["total_categories"])
    chk("stats metrics=239", st["total_metrics"] == 239, st["total_metrics"])
    chk("stats root_causes=174", st["total_root_causes"] == 174, st["total_root_causes"])

    # ── 未认证写操作应 401 ──────────────────────────────────────────────
    r = c.post(f"{api}/skills/line-analysis/install")
    chk("未认证安装 -> 401", r.status_code == 401, r.status_code)
    chk("401 结构含 error.code", "error" in r.json() and "code" in r.json()["error"],
        r.json().get("error", {}).get("code"))
    r = c.get(f"{api}/skills/installed")
    chk("未认证查已装 -> 401", r.status_code == 401, r.status_code)

    # ── 注册 ────────────────────────────────────────────────────────────
    email = f"smoke_{uuid.uuid4().hex[:8]}@example.com"
    password = "Passw0rd123"
    r = c.post(f"{api}/auth/register",
               json={"email": email, "password": password, "display_name": "冒烟账号"})
    chk("注册 -> 201", r.status_code == 201, r.status_code)
    reg = r.json()
    access = reg["tokens"]["access_token"]
    refresh = reg["tokens"]["refresh_token"]
    chk("注册返回 access+refresh", bool(access) and bool(refresh))
    chk("注册返回 user", reg["user"]["email"] == email, reg["user"].get("email"))
    chk("密码未回传", "password" not in str(reg).lower())
    chk("响应带 X-Request-Id", "x-request-id" in {k.lower() for k in r.headers})

    # 重复注册 -> 409
    r = c.post(f"{api}/auth/register",
               json={"email": email, "password": password, "display_name": "冒烟账号"})
    chk("重复注册 -> 409", r.status_code == 409, r.status_code)
    chk("重复注册 code 正确", r.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED",
        r.json()["error"]["code"])

    # 弱密码 -> 422
    r = c.post(f"{api}/auth/register",
               json={"email": f"weak_{uuid.uuid4().hex[:6]}@example.com",
                     "password": "allletters", "display_name": "弱密码"})
    chk("纯字母密码 -> 422", r.status_code == 422, r.status_code)

    # ── 登录 ────────────────────────────────────────────────────────────
    r = c.post(f"{api}/auth/login", json={"email": email, "password": password})
    chk("登录 -> 200", r.status_code == 200, r.status_code)
    login = r.json()
    access = login["tokens"]["access_token"]
    refresh = login["tokens"]["refresh_token"]
    auth = {"Authorization": f"Bearer {access}"}

    r = c.post(f"{api}/auth/login", json={"email": email, "password": "WrongPass123"})
    chk("错误密码 -> 401", r.status_code == 401, r.status_code)
    chk("错误密码 code 正确", r.json()["error"]["code"] == "INVALID_CREDENTIALS",
        r.json()["error"]["code"])

    # ── /me ─────────────────────────────────────────────────────────────
    r = c.get(f"{api}/auth/me", headers=auth)
    chk("GET /me 200", r.status_code == 200, r.status_code)
    chk("/me 邮箱匹配", r.json()["email"] == email)

    # ── 安装 / 卸载 ─────────────────────────────────────────────────────
    r = c.post(f"{api}/skills/line-analysis/install", headers=auth)
    chk("安装 -> 200", r.status_code == 200, r.status_code)
    chk("安装 changed=True", r.json()["changed"] is True)
    chk("安装计数=1", r.json()["installed_total"] == 1, r.json()["installed_total"])

    r = c.post(f"{api}/skills/line-analysis/install", headers=auth)
    chk("重复安装幂等 changed=False", r.json()["changed"] is False)
    chk("重复安装计数仍=1", r.json()["installed_total"] == 1, r.json()["installed_total"])

    r = c.get(f"{api}/skills", params={"limit": 200}, headers=auth)
    target = next(i for i in r.json()["items"] if i["slug"] == "line-analysis")
    chk("列表反映 installed=True", target["installed"] is True)

    r = c.get(f"{api}/skills/installed", headers=auth)
    chk("已装列表长度=1", len(r.json()) == 1, len(r.json()))

    r = c.delete(f"{api}/skills/line-analysis/install", headers=auth)
    chk("卸载 -> 200", r.status_code == 200, r.status_code)
    chk("卸载计数=0", r.json()["installed_total"] == 0, r.json()["installed_total"])

    r = c.delete(f"{api}/skills/line-analysis/install", headers=auth)
    chk("重复卸载 -> 409", r.status_code == 409, r.status_code)
    chk("重复卸载 code 正确", r.json()["error"]["code"] == "NOT_INSTALLED",
        r.json()["error"]["code"])

    r = c.post(f"{api}/skills/not-a-real-skill/install", headers=auth)
    chk("安装不存在技能 -> 404", r.status_code == 404, r.status_code)

    # ── 批量 ────────────────────────────────────────────────────────────
    r = c.post(f"{api}/skills/install-all", headers=auth)
    chk("一键全装 installed=55", r.json()["installed"] == 55, r.json()["installed"])
    chk("一键全装 skipped=0", r.json()["skipped"] == 0, r.json()["skipped"])
    r = c.get(f"{api}/skills/installed", headers=auth)
    chk("已装列表=55", len(r.json()) == 55, len(r.json()))

    r = c.delete(f"{api}/skills/installed", headers=auth)
    chk("清空 removed=55", r.json()["removed"] == 55, r.json()["removed"])

    # ── 搜索与过滤 ──────────────────────────────────────────────────────
    r = c.get(f"{api}/skills", params={"q": "焊接"})
    chk("搜索『焊接』有结果", 0 < r.json()["total"] < 55, r.json()["total"])
    r = c.get(f"{api}/skills", params={"category": "电池集群"})
    chk("分类过滤=6", r.json()["total"] == 6, r.json()["total"])
    r = c.get(f"{api}/skills", params={"priority": "P0"})
    chk("P0 过滤=19", r.json()["total"] == 19, r.json()["total"])
    r = c.get(f"{api}/skills", params={"sort": "metrics", "limit": 1})
    chk("按指标数排序可用", r.status_code == 200)

    # ── 技能详情 ────────────────────────────────────────────────────────
    r = c.get(f"{api}/skills/battery-coating/detail")
    chk("详情 200（匿名可读）", r.status_code == 200, r.status_code)
    d = r.json()
    chk("详情含 SKILL.md 正文", len(d["skill_md"]) > 500, len(d["skill_md"]))
    chk("详情指标数=5", len(d["metrics"]) == 5, len(d["metrics"]))
    chk("详情根因规则=3", len(d["root_causes"]) == 3, len(d["root_causes"]))
    chk("指标带 LSL/USL 窗口",
        d["metrics"][0]["lsl"] == 3000 and d["metrics"][0]["usl"] == 6000,
        f'{d["metrics"][0]["lsl"]}/{d["metrics"][0]["usl"]}')
    chk("指标带漂移窗口", d["metrics"][0]["drift_window"] == 25, d["metrics"][0]["drift_window"])
    chk("根因带置信度", d["root_causes"][0]["confidence"] == 0.88, d["root_causes"][0]["confidence"])
    chk("根因带判据与动作",
        bool(d["root_causes"][0]["evidence"]) and bool(d["root_causes"][0]["action"]))
    chk("详情含文件清单", len(d["files"]) > 3, len(d["files"]))
    chk("详情含数据源配置", d["datasource"].get("type") == "csv", d["datasource"].get("type"))
    chk("详情含分级动作", len(d["actions"]) == 4, len(d["actions"]))
    chk("详情 installed=false（匿名）", d["installed"] is False)

    r = c.get(f"{api}/skills/not-a-real-skill/detail")
    chk("不存在技能的详情 -> 404", r.status_code == 404, r.status_code)
    r = c.get(f"{api}/skills/..%2f..%2fetc%2fpasswd/detail")
    chk("详情路径穿越被拒", r.status_code == 404, r.status_code)

    # ── 生效层 ──────────────────────────────────────────────────────────
    r = c.get(f"{api}/me/activation")
    chk("未登录查生效配置 -> 401", r.status_code == 401, r.status_code)

    r = c.get(f"{api}/me/activation", headers=auth)
    chk("生效配置 200", r.status_code == 200, r.status_code)
    act = r.json()
    chk("生效目录来自 .env 默认值", act["root_source"] == "env", act["root_source"])
    chk("生效模式默认 copy", act["mode"] == "copy", act["mode"])
    default_root = Path(act["root"])
    chk("生效根目录已存在", default_root.is_dir(), act["root"])
    chk("当前无生效技能", act["active_count"] == 0, act["active_count"])

    # 安装 -> 立即落盘生效
    r = c.post(f"{api}/skills/battery-coating/install", headers=auth)
    chk("安装返回 activation.ok=true", r.json()["activation"]["ok"] is True,
        r.json()["activation"].get("error"))
    chk("activation 带落盘路径", bool(r.json()["activation"].get("path")))

    r = c.get(f"{api}/me/activation", headers=auth)
    act = r.json()
    user_dir = Path(act["user_dir"])
    chk("生效数量=1", act["active_count"] == 1, act["active_count"])
    chk("落盘 SKILL.md", (user_dir / "battery-coating" / "SKILL.md").is_file())
    chk("落盘 skill.json", (user_dir / "battery-coating" / "skill.json").is_file())
    chk("落盘 manifest.json", (user_dir / "battery-coating" / "manifest.json").is_file())
    chk("生成 ACTIVE_SKILLS.json 索引", (user_dir / "ACTIVE_SKILLS.json").is_file())
    index = json.loads((user_dir / "ACTIVE_SKILLS.json").read_text(encoding="utf-8"))
    chk("索引 count=1", index["count"] == 1, index["count"])
    chk("索引带 user_id 与生成时间", index["user_id"] > 0 and bool(index["generated_at"]))
    chk("索引条目含源目录", bool(index["skills"][0]["source_path"]))

    # 卸载 -> 落盘消失
    r = c.delete(f"{api}/skills/battery-coating/install", headers=auth)
    chk("卸载返回 deactivated=true", r.json()["activation"]["deactivated"] is True,
        r.json()["activation"])
    chk("落盘目录已删除", not (user_dir / "battery-coating").exists())

    # 批量安装 -> 55 个全部生效
    c.post(f"{api}/skills/install-all", headers=auth)
    r = c.get(f"{api}/me/activation", headers=auth)
    chk("批量后生效数量=55", r.json()["active_count"] == 55, r.json()["active_count"])

    # 手工改生效目录 -> 迁移 + 清旧位置
    custom = Path(tempfile.mkdtemp(prefix="skillhub_act_"))
    r = c.put(f"{api}/me/activation", headers=auth,
              json={"root": str(custom), "mode": "copy"})
    chk("改生效目录 -> 200", r.status_code == 200, r.status_code)
    chk("配置来源变为 runtime", r.json()["root_source"] == "runtime", r.json()["root_source"])
    chk("改目录后自动同步 55 个", r.json()["active_count"] == 55, r.json()["active_count"])
    chk("新目录已落盘", any(custom.rglob("SKILL.md")))
    chk("旧目录已清理", not (user_dir / "battery-coating").exists())

    # 拒绝危险路径
    chk("拒绝磁盘根目录 -> 422",
        c.put(f"{api}/me/activation", headers=auth, json={"root": "D:/"}).status_code == 422)
    chk("拒绝技能源目录 -> 422",
        c.put(f"{api}/me/activation", headers=auth, json={"root": "../../skills"}).status_code == 422)
    chk("拒绝未知模式 -> 422",
        c.put(f"{api}/me/activation", headers=auth, json={"mode": "hardlink"}).status_code == 422)

    # 重新同步 / 清空
    r = c.post(f"{api}/me/activation/sync", headers=auth)
    chk("重新同步 55 个", r.json()["synced"] == 55, r.json()["synced"])
    r = c.delete(f"{api}/me/activation", headers=auth)
    chk("清空生效产物 ok=true", r.json()["ok"] is True, r.json().get("warnings"))
    chk("清空生效产物 removed=55", r.json()["removed"] == 55, r.json()["removed"])
    chk("清空后生效数=0", r.json()["active_count"] == 0, r.json()["active_count"])
    # 磁盘侧复核：这次清的是当前配置的自定义目录，必须真的空了
    # （只信接口返回的 active_count 是不够的——扫描不到目录也会报 0）
    uid = Path(act["user_dir"]).name
    custom_udir = custom / uid
    left = sorted(p.name for p in custom_udir.iterdir()) if custom_udir.is_dir() else []
    chk("生效目录已从磁盘清空", left == [], left)
    r = c.get(f"{api}/skills/installed", headers=auth)
    chk("清空生效不影响安装记录（仍 55）", len(r.json()) == 55, len(r.json()))

    # 复位配置并清场，避免影响后续用例
    c.put(f"{api}/me/activation", headers=auth, json={"root": "", "mode": "copy"})
    c.delete(f"{api}/skills/installed", headers=auth)
    r = c.get(f"{api}/me/activation", headers=auth)
    chk("配置已复位回 .env", r.json()["root_source"] == "env", r.json()["root_source"])

    # ── 令牌刷新与轮换 ──────────────────────────────────────────────────
    r = c.post(f"{api}/auth/refresh", json={"refresh_token": refresh})
    chk("刷新 -> 200", r.status_code == 200, r.status_code)
    new_refresh = r.json()["tokens"]["refresh_token"]
    chk("刷新后拿到新 refresh", new_refresh != refresh)

    r = c.post(f"{api}/auth/refresh", json={"refresh_token": refresh})
    chk("旧 refresh 已作废 -> 401", r.status_code == 401, r.status_code)

    r = c.post(f"{api}/auth/refresh", json={"refresh_token": "x" * 60})
    chk("伪造 refresh -> 401", r.status_code == 401, r.status_code)

    r = c.get(f"{api}/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    chk("伪造 access -> 401", r.status_code == 401, r.status_code)

    # ── 跨用户隔离 ──────────────────────────────────────────────────────
    email2 = f"smoke2_{uuid.uuid4().hex[:8]}@example.com"
    r = c.post(f"{api}/auth/register",
               json={"email": email2, "password": password, "display_name": "第二账号"})
    auth2 = {"Authorization": f"Bearer {r.json()['tokens']['access_token']}"}
    c.post(f"{api}/skills/apqp-project/install", headers=auth2)
    r = c.get(f"{api}/skills/installed", headers=auth2)
    chk("用户B 只看到自己的 1 个安装", len(r.json()) == 1, len(r.json()))
    r = c.get(f"{api}/skills/installed", headers=auth)
    chk("用户A 的安装不受影响（0）", len(r.json()) == 0, len(r.json()))

    # ── 登出 ────────────────────────────────────────────────────────────
    r = c.post(f"{api}/auth/logout", json={"refresh_token": new_refresh})
    chk("登出 -> 204", r.status_code == 204, r.status_code)
    r = c.post(f"{api}/auth/refresh", json={"refresh_token": new_refresh})
    chk("登出后 refresh 失效 -> 401", r.status_code == 401, r.status_code)

    # ── 并发读写：SQLite 连接绝不能跨线程共享 ────────────────────────────
    # 这条用例守着一个真实故障：曾用 StaticPool 让所有线程共用一条
    # sqlite3 连接，并发时原生层踩内存 —— 轻则返回莫名的 401/404，
    # 重则整个进程段错误退出。这里用并发请求把它钉死。
    c.post(f"{api}/skills/install-all", headers=auth)
    read_targets = [
        "/skills?limit=60", "/skills/stats", "/skills/installed",
        "/me/activation", "/skills/battery-coating/detail",
    ]

    def _read_once(i: int) -> int:
        with httpx.Client(base_url=base, timeout=30) as cl:
            return cl.get(f"{api}{read_targets[i % len(read_targets)]}", headers=auth).status_code

    read_codes: dict[int, int] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        for code in pool.map(_read_once, range(120)):
            read_codes[code] = read_codes.get(code, 0) + 1
    chk("并发 120 次只读全部 200", read_codes.get(200) == 120, read_codes)

    write_slugs = ["battery-coating", "welding-quality", "line-analysis", "torque-assembly"]

    def _write_once(i: int) -> int:
        slug = write_slugs[i % len(write_slugs)]
        with httpx.Client(base_url=base, timeout=30) as cl:
            if i % 2 == 0:
                return cl.post(f"{api}/skills/{slug}/install", headers=auth).status_code
            return cl.delete(f"{api}/skills/{slug}/install", headers=auth).status_code

    write_codes: dict[int, int] = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
        for code in pool.map(_write_once, range(80)):
            write_codes[code] = write_codes.get(code, 0) + 1
    chk("并发 80 次读写无 5xx", not any(k >= 500 for k in write_codes), write_codes)

    r = c.get("/health")
    chk("压测后服务仍健康", r.status_code == 200 and r.json().get("status") == "ok", r.status_code)
    c.delete(f"{api}/skills/installed", headers=auth)

    # ── 安全头 ──────────────────────────────────────────────────────────
    r = c.get("/health")
    hdr = {k.lower(): v for k, v in r.headers.items()}
    chk("X-Content-Type-Options 存在", hdr.get("x-content-type-options") == "nosniff",
        hdr.get("x-content-type-options"))
    chk("X-Frame-Options 存在", hdr.get("x-frame-options") == "SAMEORIGIN",
        hdr.get("x-frame-options"))

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n==== TOTAL {passed}/{len(RESULTS)} PASS ====")
    for n, ok, e in RESULTS:
        if not ok:
            print("  FAILED:", n, e)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
