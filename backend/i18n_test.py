"""中英双语后端专项测试：语言中间件 / 内容译文 / 告警与助手 / 错误文案。

用法::

    cd backend && python i18n_test.py

全部基于临时库 + 临时服务，演示库只读。
"""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from tests import harness

RESULT = harness.Result("中英双语后端测试")
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")

EN = {"X-Locale": "en"}
ZH = {"X-Locale": "zh"}


def check(name: str, cond: bool, extra: str = "") -> bool:
    return RESULT.check(name, cond, extra)


def no_cjk(value) -> bool:
    if isinstance(value, str):
        return not CJK_RE.search(value)
    if isinstance(value, dict):
        return all(no_cjk(k) and no_cjk(v) for k, v in value.items())
    if isinstance(value, list):
        return all(no_cjk(v) for v in value)
    return True


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="pms-i18n-"))
    db_path = tmpdir / "i18n.db"
    try:
        fixture = harness.load_fixture() if harness.CANONICAL_FIXTURE.exists() else None
        harness.build_db(db_path, fixture)

        with harness.TestServer(db_path=db_path) as srv:
            base = srv.base
            _api(base)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return RESULT.summary()


def _api(base: str) -> None:
    st, _ = harness.http(base, "GET", "/health")
    check("临时服务健康", st == 200)

    token = harness.login(base, "fan.shuling", "Faurecia@2026")

    # ---------------- 登录与用户信息 ----------------
    RESULT.section("1. 认证与用户信息")
    st, me_en = harness.http(base, "GET", "/api/v1/auth/me", token=token, headers=EN)
    check("英文 /auth/me 返回 200", st == 200)
    check("英文 display_name 为英文", me_en.get("display_name") == "Shuling Fan",
          str(me_en.get("display_name")))
    st, me_zh = harness.http(base, "GET", "/api/v1/auth/me", token=token, headers=ZH)
    check("中文 display_name 为中文", me_zh.get("display_name") == "范舒玲",
          str(me_zh.get("display_name")))
    st, body = harness.http(base, "GET", "/api/v1/auth/me", token=token)
    check("无语言头默认中文", body.get("display_name") == "范舒玲",
          str(body.get("display_name")))

    # ---------------- 业务数据本地化 ----------------
    RESULT.section("2. 业务数据（X-Locale / Accept-Language）")
    st, proj_en = harness.http(base, "GET", "/api/v1/project", token=token, headers=EN)
    check("英文项目名", proj_en.get("name") == "Seat Frame Welding Line · Volkswagen Anhui Q6",
          str(proj_en.get("name")))
    check("英文客户名/工厂无中文",
          no_cjk([proj_en.get("customer_name"), proj_en.get("plant"),
                  proj_en.get("current_phase"), proj_en.get("gate_status")]),
          str(proj_en))
    st, proj_zh = harness.http(base, "GET", "/api/v1/project", token=token, headers=ZH)
    check("中文项目名保持中文", proj_zh.get("name") == "座椅骨架焊接产线 · 大众安徽 Q6",
          str(proj_zh.get("name")))

    # Accept-Language 同样生效
    st, phases_accept = harness.http(
        base, "GET", "/api/v1/project/phases", token=token,
        headers={"Accept-Language": "en-US,en;q=0.9"},
    )
    check("Accept-Language: en 生效",
          st == 200 and phases_accept["items"][0]["phase_name"] == "Acquisition",
          str(phases_accept["items"][0]["phase_name"]))

    st, phases_en = harness.http(base, "GET", "/api/v1/project/phases", token=token, headers=EN)
    check("阶段映射英文无中文",
          no_cjk([{k: v for k, v in p.items()} for p in phases_en["items"]]),
          str(phases_en["items"][0]))
    st, roles_en = harness.http(base, "GET", "/api/v1/project/roles", token=token, headers=EN)
    check("角色说明英文无中文", no_cjk(roles_en["items"]), str(roles_en["items"][0]))
    st, members_en = harness.http(base, "GET", "/api/v1/project/members", token=token, headers=EN)
    check("成员英文无中文", no_cjk(members_en["items"]), str(members_en["items"][0]))

    st, tasks_en = harness.http(base, "GET", "/api/v1/tasks?limit=5", token=token, headers=EN)
    check("任务列表 200", st == 200)
    first = tasks_en["items"][0]
    check("任务名英文化", first["task_name"] == "Bid and Nomination Decision",
          str(first["task_name"]))
    check("任务自由文本无中文",
          no_cjk([first.get(k) for k in
                  ("task_name", "key_points", "input_desc", "output_desc",
                   "support_roles", "apqp_phase", "apqp_element", "milestone")]),
          str(first))
    check("任务枚举线值仍为中文",
          first["status"] in ("绿", "黄", "红")
          and first["task_nature"] in ("必须项", "关键项", "普通项"),
          f"{first['status']} / {first['task_nature']}")

    st, tasks_zh = harness.http(base, "GET", "/api/v1/tasks?limit=5", token=token, headers=ZH)
    check("中文任务名保持中文", tasks_zh["items"][0]["task_name"] == "投标与定点决策",
          str(tasks_zh["items"][0]["task_name"]))

    # 英文关键词搜索
    st, search_en = harness.http(
        base, "GET", "/api/v1/tasks?keyword=Bid%20and%20Nomination", token=token, headers=EN
    )
    check("英文关键词可搜到任务",
          st == 200 and any(i["wbs_code"] == "P1-01" for i in search_en["items"]),
          str([i["wbs_code"] for i in search_en["items"]]))

    # 详情 / 派工 / 甘特
    tid = first["id"]
    st, detail_en = harness.http(base, "GET", f"/api/v1/tasks/{tid}", token=token, headers=EN)
    check("任务详情英文自由文本无中文",
          no_cjk([detail_en.get(k) for k in
                  ("task_name", "key_points", "input_desc", "output_desc",
                   "support_roles", "apqp_phase", "apqp_element", "milestone")]),
          str(detail_en)[:300])
    st, dispatch_en = harness.http(base, "GET", "/api/v1/tasks/dispatch", token=token, headers=EN)
    check("派工视图 owner_name 英文化",
          all(no_cjk(g["owner_name"]) and g["owner_name"] != "" for g in dispatch_en["groups"]),
          str(dispatch_en["groups"][:1]))
    st, gantt_en = harness.http(base, "GET", "/api/v1/tasks/gantt", token=token, headers=EN)
    check("甘特任务名/里程碑无中文",
          all(no_cjk(b["task_name"]) and no_cjk(b["milestone"]) for b in gantt_en["bars"]),
          str(gantt_en["bars"][:1]))

    st, gates_en = harness.http(base, "GET", "/api/v1/gates", token=token, headers=EN)
    check("门评审英文内容无中文",
          all(
              no_cjk([g["name"], g["transition"], g["outcome_summary"], g["chair"]])
              and all(no_cjk([d["member_name"], d["member_title"], d["comments"]])
                      for d in g["decisions"])
              and all(no_cjk(a["content"]) for a in g["actions"])
              for g in gates_en["items"]
          ), str(gates_en["items"][0])[:300])
    check("门评审枚举线值仍为中文",
          gates_en["items"][0]["status"] == "已关闭", str(gates_en["items"][0]["status"]))

    st, deliv_en = harness.http(
        base, "GET", "/api/v1/launch/deliverables", token=token, headers=EN
    )
    check("交付物英文无中文",
          all(no_cjk([d["name"], d["verification"], d["milestone"]])
              for d in deliv_en["items"]),
          str(deliv_en["items"][:1]))
    st, launch_en = harness.http(base, "GET", "/api/v1/launch/tasks", token=token, headers=EN)
    check("投产任务英文无中文",
          all(no_cjk([t["task_name"], t["milestone"]]) for t in launch_en["items"]),
          str(launch_en["items"][:1]))
    st, meetings_en = harness.http(base, "GET", "/api/v1/meetings", token=token, headers=EN)
    check("会议英文无中文",
          all(no_cjk([m["series"], m["title"], m["schedule_text"], m["location"],
                      m["agenda"], m["attendee_scope"]])
              for m in meetings_en["items"]),
          str(meetings_en["items"][:1]))

    # 看板
    st, dash_en = harness.http(base, "GET", "/api/v1/project/dashboard", token=token, headers=EN)
    check("看板项目/阶段/里程碑跟踪/门评审英文",
          no_cjk(dash_en["project"]["name"])
          and all(no_cjk(p["phase_label"]) for p in dash_en["phase_progress"])
          and all(no_cjk([m["name"], m["window_text"], m["icon"]])
                  for m in dash_en["milestones_tracker"])
          and all(no_cjk(m["name"]) for m in dash_en["gate_milestones"])
          and all(no_cjk(t["task_name"]) for t in dash_en["due_tasks"]),
          str(dash_en["milestones_tracker"][:1]))
    check("看板告警英文标题/详情无中文",
          all(no_cjk([a["title"], a["detail"]]) for a in dash_en["alerts"]),
          str(dash_en["alerts"][:1]))

    # ---------------- 告警 ----------------
    RESULT.section("3. 告警中心")
    st, alerts_en = harness.http(
        base, "GET", "/api/v1/alerts?include_resolved=true&limit=500", token=token, headers=EN
    )
    check("英文告警列表 200 且含数据", st == 200 and len(alerts_en["items"]) > 0)
    check("全部告警（含已解决）标题/详情均无中文",
          all(no_cjk([a["title"], a["detail"]]) for a in alerts_en["items"]),
          str([a for a in alerts_en["items"] if not no_cjk([a["title"], a["detail"]])][:1]))
    st, alerts_zh = harness.http(
        base, "GET", "/api/v1/alerts?include_resolved=true&limit=500", token=token, headers=ZH
    )
    check("中文告警标题保持中文",
          any(CJK_RE.search(a["title"]) for a in alerts_zh["items"]),
          str(alerts_zh["items"][:1]))
    st, rules_en = harness.http(base, "GET", "/api/v1/alerts/rules", token=token, headers=EN)
    check("英文告警规则目录无中文",
          no_cjk([r["category"] for r in rules_en["items"]])
          and no_cjk([r["label"] for r in rules_en["items"]])
          and no_cjk([r["description"] for r in rules_en["items"]]),
          str(rules_en["items"][:1]))
    st, rule_text_en = harness.http(base, "GET", "/api/v1/tasks/rules", headers=EN)
    check("英文任务状态规则说明无中文", no_cjk(rule_text_en.get("rule", "")),
          str(rule_text_en.get("rule"))[:80])

    # ---------------- 助手 ----------------
    RESULT.section("4. AI 助手")
    st, sug_en = harness.http(base, "GET", "/api/v1/assistant/suggestions", token=token, headers=EN)
    check("英文推荐问题无中文且非空",
          bool(sug_en["items"]) and no_cjk(sug_en["items"]), str(sug_en["items"][:2]))
    st, sug_zh = harness.http(base, "GET", "/api/v1/assistant/suggestions", token=token, headers=ZH)
    check("中文推荐问题含中文", any(CJK_RE.search(s) for s in sug_zh["items"]),
          str(sug_zh["items"][:1]))
    for q in sug_en["items"]:
        st, ans = harness.http(base, "POST", "/api/v1/assistant/ask",
                               token=token, body={"question": q}, headers=EN)
        check(f"英文提问「{q[:32]}」回答无中文",
              st == 200 and no_cjk(ans.get("answer", ""))
              and no_cjk(ans.get("suggestion", ""))
              and no_cjk(ans.get("items", [])),
              str(ans.get("answer"))[:100])
    st, ans_zh_q_en = harness.http(
        base, "POST", "/api/v1/assistant/ask", token=token,
        body={"question": "GR3 门评审还缺什么？"}, headers=EN,
    )
    check("英文界面问中文问题 → 意图命中且回答英文",
          ans_zh_q_en.get("intent") == "gate_gap"
          and no_cjk(ans_zh_q_en.get("answer", "")),
          str(ans_zh_q_en.get("answer"))[:100])
    st, ans_zh = harness.http(
        base, "POST", "/api/v1/assistant/ask", token=token,
        body={"question": "哪些任务红色预警？"}, headers=ZH,
    )
    check("中文界面回答中文", st == 200 and CJK_RE.search(ans_zh.get("answer", "")),
          str(ans_zh.get("answer"))[:80])

    # ---------------- 错误文案 ----------------
    RESULT.section("5. 错误文案")
    st, err_en = harness.http(base, "POST", "/api/v1/auth/login",
                              body={"username": "fan.shuling", "password": "wrong"}, headers=EN)
    check("英文登录失败 401 且 message 无中文",
          st == 401 and no_cjk(err_en.get("error", {}).get("message", "")),
          str(err_en))
    st, err_zh = harness.http(base, "POST", "/api/v1/auth/login",
                              body={"username": "fan.shuling", "password": "wrong"}, headers=ZH)
    check("中文登录失败 message 为中文",
          st == 401 and "用户名或口令错误" == err_zh.get("error", {}).get("message", ""),
          str(err_zh))
    st, err_404 = harness.http(base, "GET", "/api/v1/tasks/999999", token=token, headers=EN)
    check("英文 404 文案无中文",
          st == 404 and err_404.get("error", {}).get("message") == "Task not found",
          str(err_404))
    st, err_422 = harness.http(
        base, "POST", f"/api/v1/tasks/{tid}/status", token=token, body={}, headers=EN
    )
    check("英文 422 业务校验文案无中文",
          st == 422 and no_cjk(err_422.get("error", {}).get("message", "")),
          str(err_422))

    # ---------------- 编辑不串语言 ----------------
    RESULT.section("6. 英文态编辑不覆盖中文事实源")
    new_name = "Bid and Nomination Decision (EN edited)"
    st, patched = harness.http(
        base, "PATCH", f"/api/v1/tasks/{tid}", token=token,
        body={"task_name": new_name}, headers=EN,
    )
    check("英文态 PATCH 任务名成功并返回英文", st == 200 and patched["task_name"] == new_name,
          str(patched.get("task_name")))
    st, detail_zh = harness.http(base, "GET", f"/api/v1/tasks/{tid}", token=token, headers=ZH)
    check("中文原字段未被英文覆盖", detail_zh["task_name"] == "投标与定点决策",
          str(detail_zh.get("task_name")))
    st, detail_en2 = harness.http(base, "GET", f"/api/v1/tasks/{tid}", token=token, headers=EN)
    check("英文译文槽已更新", detail_en2["task_name"] == new_name,
          str(detail_en2.get("task_name")))


if __name__ == "__main__":
    raise SystemExit(main())
