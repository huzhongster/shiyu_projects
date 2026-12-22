"""端到端验证：任务 / 投产 / 交付物 / 会议的 新增-修改-删除 及角色权限边界。

对照需求：
  1. 全面补齐 CRUD（任务、投产任务、交付物、会议）
  2. 删除为软删除（is_deleted 标记，数据保留）
  3. 新增 / 删除 仅 PM 与 ADMIN；编辑维持原有规则
"""
from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8710"
PASSWORD = "Faurecia@2026"

# 后缀随时间变化，保证脚本可重复执行而不撞历史测试数据
import time
SUF = str(int(time.time()))[-6:]

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def login(username: str) -> tuple[dict, httpx.Client]:
    c = httpx.Client(base_url=BASE, timeout=20)
    r = c.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    if r.status_code != 200:
        raise SystemExit(f"登录失败 {username}: {r.status_code} {r.text[:200]}")
    tok = r.json()["access_token"]
    c.headers["Authorization"] = f"Bearer {tok}"
    me = c.get("/api/v1/auth/me").json()
    return me, c


def main() -> int:
    pm, pmc = login("fan.shuling")
    psl, pslc = login("zhang.hao")
    check("登录 PM / PSL 成功", True, f"PM perms={len(pm['permissions'])} PSL perms={len(psl['permissions'])}")

    # ---------- 1. 任务：新增 ----------
    payload = {
        "wbs_code": f"ZZ-TEST-{SUF}",
        "phase_code": "Phase 3",
        "task_name": "【CDP 冒烟】新增任务验证",
        "owner_role": "PSL",
        "task_nature": "普通项",
        "priority": "P2",
        "key_points": "验证新增链路",
        "schedule": {"start_week": 5, "end_week": 8},
    }
    r = pmc.post("/api/v1/tasks", json=payload)
    ok = r.status_code == 201
    task = r.json() if ok else {}
    check("PM 新增任务 (201)", ok, f"{r.status_code} {task.get('wbs_code','')} status={task.get('status','')}")
    if not ok:
        print(r.text[:400])
    check("新任务起步为红灯", task.get("status") == "红", str(task.get("status")))
    check("新任务全字段回填", bool(task.get("task_name")) and task.get("schedule") is not None,
          f"schedule={task.get('schedule')}")

    # WBS 重复 -> 409
    r = pmc.post("/api/v1/tasks", json=payload)
    check("WBS 重复返回 409", r.status_code == 409, str(r.status_code))

    # 非法阶段 -> 422
    bad = dict(payload, wbs_code=f"ZZ-TEST-{SUF}X", phase_code="P9")
    r = pmc.post("/api/v1/tasks", json=bad)
    check("非法阶段返回 422", r.status_code == 422, str(r.status_code))

    # PSL 无权新增 -> 403
    r = pslc.post("/api/v1/tasks", json=dict(payload, wbs_code=f"ZZ-TEST-{SUF}Y"))
    check("PSL 新增任务被拒 403", r.status_code == 403, str(r.status_code))

    tid = task.get("id")

    # ---------- 2. 任务：修改 ----------
    r = pmc.patch(f"/api/v1/tasks/{tid}", json={"priority": "P1", "task_name": "【CDP 冒烟】新增任务验证-已改"})
    check("PM 修改任务 (200)", r.status_code == 200 and r.json().get("priority") == "P1",
          f"{r.status_code} priority={r.json().get('priority') if r.status_code==200 else ''}")

    # PSL 编辑本人口径任务 -> 允许
    r = pslc.patch(f"/api/v1/tasks/{tid}", json={"key_points": "PSL 口径编辑"})
    check("PSL 编辑本人口径任务 (200)", r.status_code == 200, str(r.status_code))

    # 直接写 status -> 应被拒绝（白名单外字段）
    r = pmc.patch(f"/api/v1/tasks/{tid}", json={"status": "绿"})
    check("直写 status 被拒 422", r.status_code == 422, str(r.status_code))

    # ---------- 3. 任务：删除（软删除） ----------
    r = pslc.delete(f"/api/v1/tasks/{tid}")
    check("PSL 删除任务被拒 403", r.status_code == 403, str(r.status_code))

    r = pmc.delete(f"/api/v1/tasks/{tid}")
    d = r.json() if r.status_code == 200 else {}
    check("PM 软删除任务 (200)", r.status_code == 200 and d.get("deleted") is True,
          f"{r.status_code} deleted_at={d.get('deleted_at')}")

    # 列表不再出现
    rows = pmc.get("/api/v1/tasks").json()["items"]
    check("软删除后列表不再出现", all(t["id"] != tid for t in rows), f"列表 {len(rows)} 条")
    # 详情 404
    check("软删除后详情返回 404", pmc.get(f"/api/v1/tasks/{tid}").status_code == 404, "")
    # 重复删除 -> 409
    check("重复删除返回 409", pmc.delete(f"/api/v1/tasks/{tid}").status_code == 409, "")

    # ---------- 4. 投产任务 CRUD ----------
    r = pmc.post("/api/v1/launch/tasks", json={
        "wbs_code": f"L0-TEST-{SUF}", "task_name": "【CDP 冒烟】投产任务", "owner_role": "PML",
        "task_nature": "关键项", "priority": "P1", "start_week": 3, "end_week": 6,
    })
    lid = r.json().get("id") if r.status_code == 201 else None
    check("PM 新增投产任务 (201)", r.status_code == 201, f"{r.status_code} week_window={r.json().get('week_window') if lid else ''}")

    r = pslc.post("/api/v1/launch/tasks", json={
        "wbs_code": f"L0-TEST-{SUF}X", "task_name": "越权", "owner_role": "PML"})
    check("PSL 新增投产任务被拒 403", r.status_code == 403, str(r.status_code))

    r = pmc.patch(f"/api/v1/launch/tasks/{lid}", json={"status": "黄", "priority": "P0"})
    check("PM 修改投产任务 (200)", r.status_code == 200 and r.json().get("status") == "黄",
          f"{r.status_code} status={r.json().get('status') if r.status_code==200 else ''}")

    r = pmc.delete(f"/api/v1/launch/tasks/{lid}")
    check("PM 软删除投产任务 (200)", r.status_code == 200 and r.json().get("deleted") is True, str(r.status_code))

    # ---------- 5. 交付物 CRUD ----------
    r = pmc.post("/api/v1/launch/deliverables", json={
        "name": "【CDP 冒烟】交付物", "owner_role": "PDL", "track": "project",
        "wbs_code": f"ZZ-TEST-{SUF}", "verification": "文件评审", "milestone": "GR3", "status": "未开始",
    })
    did = r.json().get("id") if r.status_code == 201 else None
    check("PM 新增交付物 (201)", r.status_code == 201, f"{r.status_code} id={did}")

    r = pslc.post("/api/v1/launch/deliverables", json={"name": "越权", "owner_role": "PDL"})
    check("PSL 新增交付物被拒 403", r.status_code == 403, str(r.status_code))

    r = pmc.patch(f"/api/v1/launch/deliverables/{did}", json={"status": "进行中", "verification": "现场验证"})
    check("PM 修改交付物 (200)", r.status_code == 200 and r.json().get("status") == "进行中",
          f"{r.status_code} status={r.json().get('status') if r.status_code==200 else ''}")

    r = pmc.delete(f"/api/v1/launch/deliverables/{did}")
    check("PM 软删除交付物 (200)", r.status_code == 200 and r.json().get("deleted") is True, str(r.status_code))

    # ---------- 6. 会议 CRUD ----------
    r = pmc.post("/api/v1/meetings", json={
        "title": "【CDP 冒烟】新增会议", "track": "project", "series": "周会",
        "schedule_text": "每周三 09:00", "location": "会议室 A", "meeting_date": "2026-10-08",
        "time_text": "09:00-10:00", "agenda": "验证会议新增", "attendee_count": 6,
        "attendee_scope": "项目管理团队", "state": "计划中",
    })
    mid = r.json().get("id") if r.status_code == 201 else None
    check("PM 新增会议 (201)", r.status_code == 201, f"{r.status_code} id={mid} meeting_date={r.json().get('meeting_date') if mid else ''}")

    r = pslc.post("/api/v1/meetings", json={"title": "越权", "track": "project"})
    check("PSL 新增会议被拒 403", r.status_code == 403, str(r.status_code))

    r = pmc.patch(f"/api/v1/meetings/{mid}", json={"state": "待召开", "location": "会议室 B"})
    check("PM 修改会议 (200)", r.status_code == 200 and r.json().get("state") == "待召开",
          f"{r.status_code} state={r.json().get('state') if r.status_code==200 else ''}")

    r = pmc.delete(f"/api/v1/meetings/{mid}")
    check("PM 软删除会议 (200)", r.status_code == 200 and r.json().get("deleted") is True, str(r.status_code))

    # ---------- 7. 审计与计数一致性 ----------
    rows = pmc.get("/api/v1/meetings").json()["items"]
    check("软删除会议后列表不再出现", all(m["id"] != mid for m in rows), f"会议 {len(rows)} 条")

    # ---------- 汇总 ----------
    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print("\n" + "=" * 62)
    print(f"CRUD 端到端验证：{passed}/{total} 通过")
    print("=" * 62)
    for name, ok, detail in results:
        if not ok:
            print(f"  未通过：{name} {detail}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
