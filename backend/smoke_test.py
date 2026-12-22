"""端到端冒烟测试：直接打真实 HTTP 端点，覆盖认证、任务、门评审、投产、SSE。

用法::

    python smoke_test.py                     # 打已有服务 http://127.0.0.1:8710
    python smoke_test.py --base-url URL       # 指定服务地址
    python smoke_test.py --auto               # 自动用规范夹具拉起临时服务（推荐，可重复）

说明
----
* ``--auto`` 会基于 ``tests/fixtures/canonical_seed.json`` 起一个**临时库 + 临时服务**，
  测试结束即销毁；演示库 ``backend/data/faurecia_pms.db`` 全程只读。
* 期望的固定计数（46 任务 / 28 投产 / 15 会议 …）优先从夹具推导，缺夹具时回退到字面量。
* **本套件会写库**（任务状态流转、GR3 六票 Go + 归档、整改措施闭环、会议邀请…）。
  因此直连任意服务时默认**拒跑**，除非该服务自报 ``APP_ENV=test``（临时服务）或显式
  传 ``--allow-write`` / ``SMOKE_ALLOW_WRITE=1``。这是为了防止测试污染演示库
  （曾经发生过：GR3 被冒烟测试投成 Go 并归档）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from tests import harness

BASE = harness.DEFAULT_BASE
RESULT = harness.Result("端到端冒烟测试")

# 固定口径计数：优先从规范夹具推导，保证与演示库口径一致且可维护
_FIXTURE = harness.load_fixture() if harness.CANONICAL_FIXTURE.exists() else None


def expect(table: str, default: int) -> int:
    if _FIXTURE and table in _FIXTURE:
        return len(_FIXTURE[table])
    return default


def _gate_id(code: str):
    for g in (_FIXTURE or {}).get("gate_reviews", []):
        if g.get("code") == code:
            return g.get("id")
    return None


def gate_children(code: str, table: str, default: int) -> int:
    gid = _gate_id(code)
    if gid is None:
        return default
    return len([r for r in (_FIXTURE or {}).get(table, []) if r.get("gate_id") == gid])


def distinct_owners(default: int) -> int:
    rows = (_FIXTURE or {}).get("tasks")
    if not rows:
        return default
    return len({r.get("owner_role") for r in rows})



def call(method: str, path: str, *, token: str | None = None,
         body: dict | None = None, timeout: int = 20):
    return harness.http(BASE, method, path, token=token, body=body, timeout=timeout)


def check(name: str, cond: bool, extra: str = "") -> None:
    RESULT.check(name, cond, extra)


def section(title: str) -> None:
    RESULT.section(title)


def _run() -> int:
    # ---------------------------------------------------------- 1 健康检查
    section("1. 健康检查与就绪探针")
    st, body = call("GET", "/health")
    check("GET /health 返回 200", st == 200 and body.get("status") == "ok")
    st, body = call("GET", "/ready")
    check("GET /ready 数据库连通", st == 200 and body["checks"]["database"] == "ok")

    # ---------------------------------------------------------- 2 认证
    section("2. 认证：登录 / 未授权拦截 / 当前用户")
    st, body = call("GET", "/api/v1/tasks")
    check("无令牌访问受保护端点返回 401", st == 401,
          f"got {st} code={body.get('error', {}).get('code') if isinstance(body, dict) else ''}")

    st, body = call("POST", "/api/v1/auth/login",
                    body={"username": "fan.shuling", "password": "wrong-pass"})
    check("错误口令返回 401", st == 401)

    st, login = call("POST", "/api/v1/auth/login",
                     body={"username": "fan.shuling", "password": "Faurecia@2026"})
    check("PM 登录成功", st == 200 and "access_token" in login)
    token = login["access_token"]
    refresh = login["refresh_token"]

    st, me = call("GET", "/api/v1/auth/me", token=token)
    check("GET /auth/me 返回角色", st == 200 and me["role_code"] == "PM",
          f"role={me.get('role_code')} perms={len(me.get('permissions', []))}")

    st, refreshed = call("POST", "/api/v1/auth/refresh", body={"refresh_token": refresh})
    check("刷新令牌可换取新令牌", st == 200 and "access_token" in refreshed)
    old_access = refreshed.get("access_token")
    st, body2 = call("POST", "/api/v1/auth/refresh", body={"refresh_token": refresh})
    check("旧刷新令牌轮换后不可复用（吊销生效）", st == 401, f"got {st}")
    token = old_access or token

    # 角色越权：PMC 不能改任务
    st, pmc = call("POST", "/api/v1/auth/login",
                   body={"username": "feng.dezhu", "password": "Faurecia@2026"})
    pmc_token = pmc["access_token"]
    st, body = call("GET", "/api/v1/tasks/dispatch", token=pmc_token)
    check("PMC 可读取派工视图", st == 200 and len(body["groups"]) > 0)

    # ---------------------------------------------------------- 3 项目
    section("3. 项目信息与阶段数据")
    st, proj = call("GET", "/api/v1/project", token=token)
    check("GET /project 返回项目", st == 200 and proj["project_code"] == "PRJ-FAU-2026-018",
          f"{proj.get('name')}")

    exp_phases = expect("pms_phases", 5)
    st, phases = call("GET", "/api/v1/project/phases", token=token)
    check(f"PMS 阶段 {exp_phases} 个（含 APQP 对照）",
          st == 200 and len(phases["items"]) == exp_phases,
          f"count={len(phases['items'])}")

    exp_roles = expect("roles", 6)
    st, roles = call("GET", "/api/v1/project/roles", token=token)
    check(f"核心角色 {exp_roles} 个", st == 200 and len(roles["items"]) == exp_roles)

    exp_members = expect("team_members", 16)
    st, members = call("GET", "/api/v1/project/members", token=token)
    check(f"团队成员 {exp_members} 人", st == 200 and len(members["items"]) == exp_members,
          f"count={len(members['items'])}")

    exp_ms = expect("commercial_milestones", 5)
    st, ms = call("GET", "/api/v1/project/milestones", token=token)
    check(f"商务里程碑 {exp_ms} 项", st == 200 and len(ms["items"]) == exp_ms)

    # ---------------------------------------------------------- 4 任务
    section("4. 任务清单（46 项 · Excel 口径）")
    exp_tasks = expect("tasks", 46)
    st, tasks = call("GET", "/api/v1/tasks", token=token)
    check(f"任务总数 {exp_tasks}", st == 200 and tasks["total"] == exp_tasks,
          f"total={tasks['total']}")
    counts = tasks["status_counts"]
    check(f"状态统计含绿黄红合计 {exp_tasks}",
          sum([counts["绿"], counts["黄"], counts["红"]]) == exp_tasks,
          f"绿{counts['绿']}/黄{counts['黄']}/红{counts['红']}")

    st, rules = call("GET", "/api/v1/tasks/rules", token=token)
    check("状态判定规则可读", st == 200 and "Evidence" in rules["rule"])

    st, filtered = call("GET", "/api/v1/tasks?status=" + urllib.parse.quote("红"), token=token)
    check("按红色筛选生效", st == 200 and all(i["status"] == "红" for i in filtered["items"]),
          f"red={filtered['total']}")

    st, one = call("GET", "/api/v1/tasks/1", token=token)
    check("单任务详情含审计与证据字段", st == 200 and "history" in one and "evidences" in one)

    # 状态流转：红 -> 黄 -> 绿
    st, all_tasks = call("GET", "/api/v1/tasks?" + urllib.parse.urlencode({"status": "红"}), token=token)
    if all_tasks["items"]:
        target = all_tasks["items"][0]
        tid = target["id"]
        stamp = target["wbs_code"]

        st, r = call("POST", f"/api/v1/tasks/{tid}/status",
                     token=token, body={"evidence_uploaded": True})
        check(f"{stamp} 上传 Evidence 后转黄", st == 200 and r["status"] == "黄",
              f"status={r.get('status')}")

        st, r = call("POST", f"/api/v1/tasks/{tid}/status",
                     token=token, body={"approved": True})
        check(f"{stamp} 获批准后转绿", st == 200 and r["status"] == "绿",
              f"status={r.get('status')}")

        st, body = call("POST", f"/api/v1/tasks/{tid}/status",
                        token=token, body={"approved": False, "evidence_uploaded": False})
        check(f"{stamp} 回退后转红", st == 200 and body["status"] == "红")

        # 业务约束：无 Evidence 不能批准
        st, err = call("POST", f"/api/v1/tasks/{tid}/status",
                       token=token, body={"approved": True})
        check("无 Evidence 标记批准被拒（409）", st == 409,
              f"code={err.get('error', {}).get('code')}")

        st, upd = call("PATCH", f"/api/v1/tasks/{tid}",
                       token=token, body={"priority": "P0"})
        check("PATCH 允许字段成功", st == 200 and upd["priority"] == "P0")

        st, err = call("PATCH", f"/api/v1/tasks/{tid}",
                       token=token, body={"status": "绿"})
        check("PATCH 直写 status 被拒（白名单）", st == 422)

        # 职能越权：PDL 不能改 PML 负责的任务（此处任务属 PML/PM 等）
        st, pdl = call("POST", "/api/v1/auth/login",
                       body={"username": "li.wenbo", "password": "Faurecia@2026"})
        pdl_token = pdl["access_token"]
        st, own = call("GET", "/api/v1/tasks?owner_role=PM", token=token)
        if own["items"]:
            other_id = own["items"][0]["id"]
            st2, e = call("POST", f"/api/v1/tasks/{other_id}/status",
                          token=pdl_token, body={"deviation": True})
            check("PDL 修改他人口径任务被拒（403）", st2 == 403,
                  f"code={e.get('error', {}).get('code')}")
    else:
        check("存在红色任务用于流转验证", False, "无红色任务")

    exp_owners = distinct_owners(6)
    st, dispatch = call("GET", "/api/v1/tasks/dispatch", token=token)
    check(f"派工视图按责任人聚合 {exp_owners} 组",
          st == 200 and len(dispatch["groups"]) == exp_owners,
          f"owners={[g['owner_role'] for g in dispatch['groups']]}")

    st, gantt = call("GET", "/api/v1/tasks/gantt", token=token)
    check(f"项目甘特含 {exp_tasks} 条 bar", st == 200 and len(gantt["bars"]) == exp_tasks,
          f"weeks W{gantt['min_week']}-W{gantt['max_week']}")

    st, due = call("GET", "/api/v1/tasks/due", token=token)
    check("本周到期查询可用", st == 200 and isinstance(due["items"], list),
          f"count={len(due['items'])}")

    # ---------------------------------------------------------- 5 门评审
    section("5. 门评审 GR2A/GR2B/GR3/GR4")
    exp_gates = expect("gate_reviews", 4)
    st, gates = call("GET", "/api/v1/gates", token=token)
    check(f"门评审 {exp_gates} 个", st == 200 and len(gates["items"]) == exp_gates,
          f"codes={[g['code'] for g in gates['items']]}")

    exp_dec = gate_children("GR3", "gate_decisions", 6)
    exp_act = gate_children("GR3", "gate_actions", 5)
    st, gr3 = call("GET", "/api/v1/gates/GR3", token=token)
    check(f"GR3 含 {exp_dec} 位委员与 {exp_act} 项整改", st == 200
          and len(gr3["decisions"]) == exp_dec and len(gr3["actions"]) == exp_act,
          f"decisions={len(gr3['decisions'])} actions={len(gr3['actions'])}")

    # 未全部提交时不可汇总
    st, err = call("POST", f"/api/v1/gates/{gr3['id']}/finalize",
                   token=token, body={"summary": ""})
    check("委员未投完时汇总被拒（409）", st == 409,
          f"code={err.get('error', {}).get('code')}")

    # PMC 逐位提交
    submitted = 0
    for d in gr3["decisions"]:
        st, _ = call("POST", f"/api/v1/gates/{gr3['id']}/decisions",
                     token=pmc_token,
                     body={"member_code": d["member_code"],
                           "decision": "Go",
                           "comments": "端到端冒烟测试投票"})
        if st == 200:
            submitted += 1
    check(f"{exp_dec} 位委员决策全部提交", submitted == exp_dec, f"submitted={submitted}")

    # 存在未闭环阻塞项 -> Go 归档应被拒
    st, err = call("POST", f"/api/v1/gates/{gr3['id']}/finalize",
                   token=token, body={"summary": ""})
    check("存在阻塞项时 Go 归档被拒（409）", st == 409,
          f"code={err.get('error', {}).get('code')}")

    # 关闭阻塞项后再汇总
    for a in gr3["actions"]:
        if a["is_blocker"]:
            call("PATCH", f"/api/v1/gates/actions/{a['id']}",
                 token=token, body={"status": "闭环"})
    st, fin = call("POST", f"/api/v1/gates/{gr3['id']}/finalize",
                   token=token, body={"summary": "端到端冒烟测试：GR3 归档"})
    check("阻塞项清零后 GR3 归档成功", st == 200 and fin["outcome"] == "Go"
          and fin["status"] == "已关闭", f"outcome={fin.get('outcome')}")

    st, err = call("POST", f"/api/v1/gates/{gr3['id']}/decisions",
                   token=pmc_token,
                   body={"member_code": gr3["decisions"][0]["member_code"],
                         "decision": "No-Go", "comments": ""})
    check("已关闭门评审拒绝再投票（409）", st == 409)

    # ---------------------------------------------------------- 6 投产线
    section("6. 投产管理（28 项 · W1-W36）")
    exp_launch = expect("launch_tasks", 28)
    st, lt = call("GET", "/api/v1/launch/tasks", token=token)
    check(f"投产任务 {exp_launch} 项", st == 200 and lt["total"] == exp_launch,
          f"total={lt['total']}")
    lc = lt["status_counts"]
    check(f"投产状态含绿黄红合计 {exp_launch}",
          sum([lc["绿"], lc["黄"], lc["红"]]) == exp_launch,
          f"绿{lc['绿']}/黄{lc['黄']}/红{lc['红']}")

    st, ld = call("GET", "/api/v1/launch/dispatch", token=token)
    check("投产派工按责任人聚合（PM/PML/PQL/PPL）", st == 200 and len(ld["groups"]) >= 4,
          f"owners={[g['owner_role'] for g in ld['groups']]}")

    st, lg = call("GET", "/api/v1/launch/gantt", token=token)
    check("投产甘特 W1-W36", st == 200 and lg["min_week"] == 1 and lg["max_week"] == 36,
          f"W{lg['min_week']}-W{lg['max_week']}")

    st, dv = call("GET", "/api/v1/launch/deliverables?track=launch", token=token)
    check("投产交付物清单可取", st == 200 and len(dv["items"]) >= 14,
          f"count={len(dv['items'])}")

    if lt["items"]:
        lid = lt["items"][0]["id"]
        st, r = call("PATCH", f"/api/v1/launch/tasks/{lid}",
                     token=token, body={"status": "绿"})
        check("投产任务状态可更新", st == 200 and r["status"] == "绿")

    # ---------------------------------------------------------- 7 看板与 AI
    section("7. 状态看板 · AI 助手 · 会议邀请")
    st, dash = call("GET", "/api/v1/project/dashboard", token=token)
    check("看板聚合成功", st == 200 and "task_status" in dash and "alerts" in dash,
          f"due={len(dash.get('due_tasks', []))} alerts={len(dash.get('alerts', []))}")

    for q, keynote in [
        ("哪些任务红色预警？", "红色预警"),
        ("GR3 门评审还缺什么？", "GR3"),
        ("生成本周项目周报", "周报"),
        ("范舒玲负责哪些任务？", "范舒玲"),
        ("投产当前进度如何？", "投产"),
    ]:
        st, ans = call("POST", "/api/v1/assistant/ask", token=token, body={"question": q})
        check(f"AI 问答「{q}」", st == 200 and keynote in ans.get("answer", ""),
              f"intent={ans.get('intent')}")

    exp_meet = expect("meetings", 15)
    st, mt = call("GET", "/api/v1/meetings", token=token)
    check(f"会议列表可取（项目+投产）{exp_meet} 场",
          st == 200 and len(mt["items"]) == exp_meet,
          f"count={len(mt['items'])}")

    st, inv = call("POST", "/api/v1/meetings/invite", token=token,
                   body={"meeting_label": "GR3 门评审 · 冒烟测试",
                         "scope": "pmc", "names": []})
    check("会议邀请发送成功（含邮箱解析）", st == 200 and inv["recipient_count"] == 6,
          f"recipients={inv['recipient_count']}")

    st, hist = call("GET", "/api/v1/invitations", token=token)
    check("邀请记录已归档", st == 200 and len(hist["items"]) >= 1)

    # ---------------------------------------------------------- 8 SSE
    section("8. SSE 实时推送（双端同步）")
    received: list[dict] = []
    stop = threading.Event()

    def listen():
        url = f"{BASE}/api/v1/events/stream?token={token}"
        try:
            with urllib.request.urlopen(url, timeout=25) as resp:
                buf = ""
                while not stop.is_set():
                    chunk = resp.read(1)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", "ignore")
                    while "\n\n" in buf:
                        block, buf = buf.split("\n\n", 1)
                        for line in block.splitlines():
                            if line.startswith("data:"):
                                try:
                                    received.append(json.loads(line[5:].strip()))
                                except json.JSONDecodeError:
                                    pass
        except Exception:
            pass

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    time.sleep(2.0)

    st, st_body = call("GET", "/api/v1/events/status", token=token)
    check("SSE 订阅者已注册", st == 200 and st_body["subscribers"] >= 1,
          f"subscribers={st_body.get('subscribers')}")

    st, tasks2 = call("GET", "/api/v1/tasks", token=token)
    vid = tasks2["items"][-1]["id"]
    vwbs = tasks2["items"][-1]["wbs_code"]
    call("POST", f"/api/v1/tasks/{vid}/status", token=token, body={"deviation": True})
    time.sleep(1.5)
    stop.set()

    types = {e.get("type") for e in received}
    check("SSE 收到连接握手事件", "system.connected" in types, f"types={sorted(types)}")
    check("SSE 收到任务变更事件（实时推送生效）", "task.updated" in types,
          f"事件数={len(received)}")
    check("推送内容含任务 WBS", any(
        e.get("data", {}).get("wbs_code") == vwbs
        for e in received if e.get("type") == "task.updated"
    ), f"target={vwbs}")

    # ---------------------------------------------------------- 9 安全头
    section("9. 安全响应头与请求 ID")
    req = urllib.request.Request(f"{BASE}/health", method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        # HTTP 头大小写不敏感，统一转小写后比较
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
    check("X-Content-Type-Options: nosniff",
          hdrs.get("x-content-type-options") == "nosniff")
    check("X-Frame-Options: DENY", hdrs.get("x-frame-options") == "DENY")
    check("Referrer-Policy 已设置", bool(hdrs.get("referrer-policy")),
          f"value={hdrs.get('referrer-policy')}")
    check("响应携带 X-Request-ID", bool(hdrs.get("x-request-id")),
          f"rid={hdrs.get('x-request-id')}")

    # ---------------------------------------------------------- 汇总
    return RESULT.summary()


def main(argv: list[str] | None = None) -> int:
    global BASE
    parser = argparse.ArgumentParser(description="端到端冒烟测试")
    parser.add_argument("base_url", nargs="?", default=harness.DEFAULT_BASE,
                        help="被测服务地址，默认 http://127.0.0.1:8710")
    parser.add_argument("--base-url", dest="base_url_opt", default=None,
                        help="被测服务地址（与位置参数等价）")
    parser.add_argument("--auto", action="store_true",
                        help="用规范夹具自动拉起临时服务（推荐，可重复）")
    parser.add_argument("--allow-write", action="store_true",
                        help="显式允许写入非临时服务（默认拒绝，防污染演示库）")
    args = parser.parse_args(argv)

    target = args.base_url_opt or args.base_url
    allow_write = args.allow_write or os.environ.get("SMOKE_ALLOW_WRITE") == "1"

    if args.auto:
        fixture = harness.load_fixture() if harness.CANONICAL_FIXTURE.exists() else None
        src = harness.CANONICAL_FIXTURE if fixture else harness.DEMO_DB
        print(f"自动模式：夹具来源 {src}")
        with harness.TestServer(fixture=fixture) as srv:
            BASE = srv.base
            print(f"临时服务已就绪：{BASE}\n")
            return _run()

    BASE = target
    print(f"目标服务：{BASE}")
    # 本套件会真实写库（改任务状态、投 GR3 票并归档、发会议邀请…），因此只在目标
    # 自报 APP_ENV=test（即 harness.TestServer 起的临时服务）时才允许直接跑。
    if not harness.guard_write_target(BASE, allow_write=allow_write,
                                      script="smoke_test.py"):
        return 2
    return _run()


if __name__ == "__main__":
    sys.exit(main())
