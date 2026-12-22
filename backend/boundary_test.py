"""后端边界测试：不依赖演示库/Excel，全部基于字段驱动的 mock 数据。

覆盖维度
--------
* 认证边界：空参、未知用户、错口令、停用账号、坏令牌、刷新令牌轮换与复用。
* RBAC 边界：越权（缺权限 403）、职能 Leader 跨口径（403）。
* 入参边界：必填缺失、格式非法、枚举非法、唯一冲突、区间倒置（422 / 409）。
* 业务边界：无证据批准（409）、已关闭门评审再投票（409）、阻塞项未闭环归档（409）、
  软删除二次删除（409）、不存在的资源（404）。
* 证据上传边界：非法扩展名（422）、正常上传（200）与回退。

用法::

    cd backend && python boundary_test.py
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from tests import factories, harness

RESULT = harness.Result("后端边界测试")


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="pms-boundary-"))
    db_path = tmpdir / "mock.db"
    harness.new_mock_db(db_path)
    con = harness.connect(db_path)
    handles = factories.seed_minimal(con)
    con.close()

    print(f"mock 库：{db_path}")
    print(f"账号：{handles['pm']} / {handles['pmc']} / {handles['pdl']}（口令 {handles['password']}）")

    try:
        with harness.TestServer(db_path=db_path) as srv:
            return _run(srv.base, handles)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _expect(name: str, got: int, want: int | tuple, extra: str = "") -> bool:
    if isinstance(want, tuple):
        ok = got in want
        want_s = " / ".join(str(w) for w in want)
    else:
        ok = got == want
        want_s = str(want)
    return RESULT.check(name, ok, extra or f"期望 {want_s}，实得 {got}")


def _run(base: str, h: dict) -> int:
    pw = h["password"]
    pm = harness.login(base, h["pm"], pw)
    pmc = harness.login(base, h["pmc"], pw)
    pdl = harness.login(base, h["pdl"], pw)
    admin = harness.login(base, h["admin"], pw)

    # ================================================ 1 认证边界
    RESULT.section("1. 认证边界")
    st, _ = harness.http(base, "POST", "/api/v1/auth/login", body={})
    _expect("登录缺参返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/auth/login",
                         body={"username": "ghost", "password": pw})
    _expect("未知用户返回 401", st, 401)

    st, _ = harness.http(base, "POST", "/api/v1/auth/login",
                         body={"username": h["pm"], "password": "nope"})
    _expect("错误口令返回 401", st, 401)

    st, _ = harness.http(base, "POST", "/api/v1/auth/login",
                         body={"username": h["inactive"], "password": pw})
    _expect("停用账号登录返回 401", st, 401)

    st, _ = harness.http(base, "GET", "/api/v1/auth/me", token="not-a-jwt")
    _expect("非法令牌返回 401", st, 401)

    st, _ = harness.http(base, "GET", "/api/v1/auth/me", token="")
    _expect("空令牌返回 401", st, 401)

    st, _ = harness.http(base, "POST", "/api/v1/auth/refresh",
                         body={"refresh_token": "x" * 8})
    _expect("刷新令牌过短返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/auth/refresh",
                         body={"refresh_token": "bogus" + "0" * 40})
    _expect("伪造（格式合法）刷新令牌返回 401", st, 401)

    st, lg = harness.http(base, "POST", "/api/v1/auth/login",
                          body={"username": h["pm"], "password": pw})
    rt = lg["refresh_token"]
    st, _ = harness.http(base, "POST", "/api/v1/auth/refresh", body={"refresh_token": rt})
    _expect("刷新令牌首次可用 200", st, 200)
    st, _ = harness.http(base, "POST", "/api/v1/auth/refresh", body={"refresh_token": rt})
    _expect("刷新令牌复用被拒 401（轮换生效）", st, 401)

    # ================================================ 2 RBAC 边界
    RESULT.section("2. RBAC 边界")
    st, _ = harness.http(base, "GET", "/api/v1/tasks")
    _expect("无令牌访问受保护端点 401", st, 401)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pmc, body={
        "wbs_code": "9.9", "phase_code": "P1", "task_name": "x",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("PMC 无 task:create 返回 403", st, 403)

    st, _ = harness.http(base, "PUT", "/api/v1/project", token=pmc, body={"name": "x"})
    _expect("PMC 无 project:write 返回 403", st, 403)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{h['gate_id']}/finalize",
                         token=pmc, body={"summary": ""})
    _expect("PMC 无 gate:finalize 返回 403", st, 403)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{h['gate_id']}/decisions",
                         token=pdl, body={"member_code": "PMC-A", "decision": "Go"})
    _expect("PDL 无 gate:decision 返回 403", st, 403)

    # 职能越权：PDL 试图修改 PML 口径任务
    tasks = _tasks_by_wbs(base, pm)
    pml_task = tasks[h["task_pml_wbs"]]
    st, _ = harness.http(base, "PATCH", f"/api/v1/tasks/{pml_task['id']}",
                         token=pdl, body={"priority": "P0"})
    _expect("PDL 修改他人（PML）口径任务返回 403", st, 403)

    # ================================================ 3 任务创建边界
    RESULT.section("3. 任务创建边界（POST /tasks）")
    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={})
    _expect("缺必填字段返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "1", "phase_code": "P1", "task_name": "x",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("WBS 过短（<2）返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "@@bad", "phase_code": "P1", "task_name": "x",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("WBS 格式非法返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": h["task_pm_wbs"], "phase_code": "P1", "task_name": "dup",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("WBS 重复返回 409", st, 409)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "8.1", "phase_code": "ZZ", "task_name": "x",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("阶段不存在返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "8.1", "phase_code": "P1", "task_name": "x",
        "owner_role": "PM", "task_nature": "随便", "priority": "P2"})
    _expect("任务性质非法返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "8.1", "phase_code": "P1", "task_name": "x",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P9"})
    _expect("优先级非法返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "8.1", "phase_code": "P1", "task_name": "排期倒置",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2",
        "schedule": {"start_week": 5, "end_week": 2}})
    _expect("排期结束周早于开始周返回 422", st, 422)

    st, created = harness.http(base, "POST", "/api/v1/tasks", token=pm, body={
        "wbs_code": "8.1", "phase_code": "P1", "task_name": "边界新任务",
        "owner_role": "PM", "task_nature": "普通项", "priority": "P2"})
    _expect("合法创建返回 201", st, 201)
    if st == 201:
        RESULT.check("新任务初始状态为红灯", created.get("status") == "红",
                     f"status={created.get('status')}")

    # ================================================ 4 任务修改/状态边界
    RESULT.section("4. 任务修改与状态流转边界")
    t = tasks[h["task_pm_wbs"]]
    tid = t["id"]

    st, _ = harness.http(base, "PATCH", f"/api/v1/tasks/{tid}", token=pm, body={})
    _expect("PATCH 空对象返回 422", st, 422)

    st, _ = harness.http(base, "PATCH", f"/api/v1/tasks/{tid}", token=pm,
                         body={"nonexistent_field": "x"})
    _expect("PATCH 未知字段（无有效字段）返回 422", st, 422)

    st, _ = harness.http(base, "POST", f"/api/v1/tasks/{tid}/status", token=pm, body={})
    _expect("状态更新空对象返回 422", st, 422)

    st, _ = harness.http(base, "POST", f"/api/v1/tasks/{tid}/status", token=pm,
                         body={"approved": True})
    _expect("无 Evidence 直接批准返回 409", st, 409)

    st, r = harness.http(base, "POST", f"/api/v1/tasks/{tid}/status", token=pm,
                         body={"evidence_uploaded": True})
    _expect("上传证据标记后转黄 200", st, 200)
    RESULT.check("状态为黄", (r or {}).get("status") == "黄", f"status={(r or {}).get('status')}")

    st, r = harness.http(base, "POST", f"/api/v1/tasks/{tid}/status", token=pm,
                         body={"approved": True})
    _expect("批准后转绿 200", st, 200)
    RESULT.check("状态为绿", (r or {}).get("status") == "绿", f"status={(r or {}).get('status')}")

    # 现状记录：PATCH 仅做字段白名单校验，不做枚举校验；非法优先级被直接放行（潜在缺口）。
    st, _ = harness.http(base, "PATCH", f"/api/v1/tasks/{tid}", token=pm,
                         body={"priority": "P9"})
    _expect("PATCH 优先级非法当前未拦截（现状 200，潜在缺口）", st, 200)

    st, _ = harness.http(base, "POST", "/api/v1/tasks/999999/status", token=pm,
                         body={"deviation": True})
    _expect("不存在任务更新状态返回 404", st, 404)

    st, _ = harness.http(base, "GET", "/api/v1/tasks/999999", token=pm)
    _expect("不存在任务详情返回 404", st, 404)

    st, _ = harness.http(base, "POST", f"/api/v1/tasks/{tid}/status", token=pdl,
                         body={"deviation": True})
    _expect("PDL 改 PM 口径任务状态返回 403", st, 403)

    # ================================================ 5 证据上传边界
    RESULT.section("5. 证据上传边界")
    st, _ = harness.http_upload(base, f"/api/v1/tasks/{tid}/evidence", token=pm,
                                filename="malware.exe", content=b"x")
    _expect("非法扩展名上传返回 422", st, 422)

    st, _ = harness.http_upload(base, f"/api/v1/tasks/{tid}/evidence", token=pm,
                                filename="report.pdf", content=b"%PDF-1.4 mock")
    _expect("合法 pdf 上传返回 200", st, 200)

    st, one = harness.http(base, "GET", f"/api/v1/tasks/{tid}", token=pm)
    evs = (one or {}).get("evidences") or []
    RESULT.check("证据已入库", len(evs) >= 1, f"count={len(evs)}")
    if evs:
        st, _ = harness.http(base, "DELETE", f"/api/v1/tasks/evidence/{evs[0]['id']}", token=pm)
        _expect("删除证据文件返回 200", st, 200)

    st, _ = harness.http(base, "DELETE", "/api/v1/tasks/evidence/999999", token=pm)
    _expect("删除不存在证据返回 404", st, 404)

    # ================================================ 6 门评审边界
    RESULT.section("6. 门评审边界")
    gid = h["gate_id"]
    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/decisions", token=pmc,
                         body={"member_code": "PMC-A", "decision": "Maybe"})
    _expect("非法决策选项返回 422", st, 422)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/decisions", token=pmc,
                         body={"member_code": "GHOST", "decision": "Go"})
    _expect("非委员提交返回 404", st, 404)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/finalize", token=pm,
                         body={"summary": ""})
    _expect("存在未决策委员时归档返回 409", st, 409)

    # 未全部提交不可归档 -> 全部提交
    for mc in ("PMC-A", "PMC-B"):
        st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/decisions", token=pmc,
                             body={"member_code": mc, "decision": "Go"})
        _expect(f"委员 {mc} 提交 Go 成功", st, 200)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/finalize", token=pm,
                         body={"summary": "边界测试"})
    _expect("阻塞项未闭环时 Go 归档返回 409", st, 409)

    # 关闭阻塞项后再归档
    st, gate = harness.http(base, "GET", "/api/v1/gates/GR3", token=pm)
    for a in (gate or {}).get("actions", []):
        if a.get("is_blocker"):
            harness.http(base, "PATCH", f"/api/v1/gates/actions/{a['id']}", token=pm,
                         body={"status": "闭环"})
    st, fin = harness.http(base, "POST", f"/api/v1/gates/{gid}/finalize", token=pm,
                           body={"summary": "边界测试归档"})
    _expect("阻塞清零后归档成功 200", st, 200)
    RESULT.check("归档结果为 Go", (fin or {}).get("outcome") == "Go",
                 f"outcome={(fin or {}).get('outcome')}")

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/decisions", token=pmc,
                         body={"member_code": "PMC-A", "decision": "No-Go"})
    _expect("已关闭门评审再投票返回 409", st, 409)

    # 零决策门评审不可归档
    st, gates = harness.http(base, "GET", "/api/v1/gates", token=pm)
    gr4 = next((g for g in (gates or {}).get("items", []) if g["code"] == "GR4"), None)
    if gr4:
        st, _ = harness.http(base, "POST", f"/api/v1/gates/{gr4['id']}/finalize",
                             token=pm, body={"summary": ""})
        _expect("零决策门评审归档返回 409", st, 409)

    st, _ = harness.http(base, "POST", f"/api/v1/gates/{gid}/actions", token=pm,
                         body={"content": "", "owner_role": "PM"})
    _expect("整改内容为空返回 422", st, 422)

    st, _ = harness.http(base, "PATCH", "/api/v1/gates/actions/999999", token=pm,
                         body={"status": "闭环"})
    _expect("更新不存在整改返回 404", st, 404)

    st, act = harness.http(base, "POST", f"/api/v1/gates/{gid}/actions", token=pm,
                           body={"content": "边界整改", "owner_role": "PM"})
    if st == 200:
        st, _ = harness.http(base, "PATCH", f"/api/v1/gates/actions/{act['id']}", token=pm,
                             body={"status": "无法识别"})
        _expect("非法整改状态返回 422", st, 422)
        st, _ = harness.http(base, "DELETE", f"/api/v1/gates/actions/{act['id']}", token=pm)
        _expect("删除整改返回 200", st, 200)
    st, _ = harness.http(base, "DELETE", "/api/v1/gates/actions/999999", token=pm)
    _expect("删除不存在整改返回 404", st, 404)

    # ================================================ 7 投产边界
    RESULT.section("7. 投产任务边界")
    st, _ = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "", "owner_role": "PML"})
    _expect("任务名为空返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "x", "owner_role": "PML",
        "start_week": 0, "end_week": 3})
    _expect("起始周 < 1 返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "x", "owner_role": "PML",
        "start_week": 5, "end_week": 3})
    _expect("结束周早于起始周返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "x", "owner_role": "PML", "status": "蓝"})
    _expect("非法状态返回 422", st, 422)

    st, lt = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "投产边界", "owner_role": "PML"})
    _expect("合法投产创建返回 201", st, 201)

    st, _ = harness.http(base, "POST", "/api/v1/launch/tasks", token=pm, body={
        "wbs_code": "L9", "task_name": "dup", "owner_role": "PML"})
    _expect("投产 WBS 重复返回 409", st, 409)

    if st in (201, 409) and isinstance(lt, dict) and lt.get("id"):
        lid = lt["id"]
        st, _ = harness.http(base, "PATCH", f"/api/v1/launch/tasks/{lid}", token=pm, body={})
        _expect("投产 PATCH 空对象返回 422", st, 422)
        st, _ = harness.http(base, "DELETE", f"/api/v1/launch/tasks/{lid}", token=pm)
        _expect("删除投产返回 200", st, 200)
        st, _ = harness.http(base, "DELETE", f"/api/v1/launch/tasks/{lid}", token=pm)
        _expect("重复删除投产返回 409", st, 409)

    st, _ = harness.http(base, "DELETE", "/api/v1/launch/tasks/999999", token=pm)
    _expect("删除不存在投产返回 404", st, 404)

    # ================================================ 8 项目 / 会议 / 查询边界
    RESULT.section("8. 项目 · 会议 · 查询参数边界")
    st, _ = harness.http(base, "PUT", "/api/v1/project", token=pm, body={"name": ""})
    _expect("项目名称为空返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/meetings", token=pm, body={"title": ""})
    _expect("会议主题为空返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/meetings", token=pm,
                         body={"title": "x", "track": "wrong"})
    _expect("会议轨道非法返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/meetings/invite", token=pm,
                         body={"meeting_label": "x", "scope": "ghost", "names": []})
    _expect("邀请范围未知返回 422", st, 422)

    st, _ = harness.http(base, "POST", "/api/v1/meetings/invite", token=pm,
                         body={"meeting_label": "x", "scope": "custom", "names": []})
    _expect("自定义邀请对象为空返回 422", st, 422)

    st, _ = harness.http(base, "GET", "/api/v1/tasks?status=" + harness.q("蓝"), token=pm)
    _expect("非法状态筛选返回 422", st, 422)

    st, _ = harness.http(base, "GET", "/api/v1/tasks?limit=0", token=pm)
    _expect("limit=0 返回 422", st, 422)

    st, _ = harness.http(base, "GET", "/api/v1/tasks?limit=201", token=pm)
    _expect("limit=201 返回 422", st, 422)

    st, _ = harness.http(base, "GET", "/api/v1/gates/NOPE", token=pm)
    _expect("不存在门评审返回 404", st, 404)

    # 现状记录：main.py 注册了 SPA 兜底路由（frontend/dist 存在时），任何未匹配路径
    # 都会返回 index.html（200 HTML），而非 404。
    st, body = harness.http(base, "GET", "/api/v1/nope/nope", token=pm)
    _expect("未匹配路径落入 SPA 兜底返回 200（现状）", st, 200)
    RESULT.check("SPA 兜底返回 HTML", isinstance(body, str) and "<" in body,
                 f"type={type(body).__name__}")

    del admin  # 保留变量语义，ADMIN 全权限不参与本次边界
    return RESULT.summary()


def _tasks_by_wbs(base: str, token: str) -> dict:
    st, body = harness.http(base, "GET", "/api/v1/tasks?limit=200", token=token)
    return {t["wbs_code"]: t for t in (body or {}).get("items", [])}


if __name__ == "__main__":
    raise SystemExit(main())
