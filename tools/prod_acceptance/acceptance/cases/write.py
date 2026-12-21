# -*- coding: utf-8 -*-
"""WRITE-001/002：仅在 GaussDB 预生产目标执行的写入链路。

这些用例会改变业务状态。运行器在配置和档位上双重禁止指向生产。
"""
from __future__ import annotations

from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..models import CaseSpec, Outcome
from .common import as_int, envelope_ok, error_shape, verified_user

_WRITE_ROLES = {"admin", "quality", "process", "engineer"}


def _write_actor(ctx: CaseContext) -> tuple[str, dict[str, Any]]:
    role_label, token = ctx.write_token()
    user = verified_user(ctx, role_label, token)
    role = str(user.get("role") or "").strip().lower()
    if role not in _WRITE_ROLES:
        raise Blocked(f"Token 实际角色为 {role or '未知'}，不具备写入权限")
    return token, user


def run_rectify(ctx: CaseContext) -> Outcome:
    token, user = _write_actor(ctx)
    marker = f"[验收]{ctx.run_id}"
    create = ctx.http.request(
        "POST", "/api/v1/rectify",
        json_body={
            "source": "缺陷",
            "problem_desc": marker + " 整改状态机验证",
            "resp_dept": "质量部",
            "operator": str(user.get("username") or "acceptance"),
        },
        token=token,
    )
    if not envelope_ok(ctx, create, "创建整改工单"):
        return ctx.outcome
    data = ctx.data_dict(create)
    rw = str(data.get("rw") or data.get("rwNo") or data.get("rw_no") or "")
    ctx.check("返回新工单号", bool(rw), expected="非空 rw", actual=rw or "缺失", severity=2)
    if not rw:
        return ctx.outcome
    ctx.outcome.evidence["rw"] = rw
    ctx.check("新建后状态为待处理", data.get("status") == "待处理",
              expected="待处理", actual=str(data.get("status")), severity=2)

    path = f"/api/v1/rectify/{rw}"
    assign = ctx.http.request(
        "PATCH", path,
        json_body={"resp_person": "验收测试员", "operator": str(user.get("username") or "acceptance")},
        token=token,
    )
    if envelope_ok(ctx, assign, "分派整改责任人"):
        ctx.check("分派后进入进行中", ctx.data_dict(assign).get("status") == "进行中",
                  expected="进行中", actual=str(ctx.data_dict(assign).get("status")), severity=2)

    feedback = ctx.http.request(
        "POST", path + "/feedback",
        json_body={"measure": "预生产验收测试措施，不对应真实生产整改", "note": ctx.run_id},
        token=token,
    )
    if envelope_ok(ctx, feedback, "提交整改反馈"):
        ctx.check("反馈后保持进行中", ctx.data_dict(feedback).get("status") == "进行中",
                  expected="进行中", actual=str(ctx.data_dict(feedback).get("status")), severity=2)

    verify = ctx.http.request(
        "POST", path + "/verify",
        json_body={"result": "通过", "metric": "acceptance.cpk", "before": 1.0, "after": 1.5,
                   "verify_result": "预生产验收验证通过"},
        token=token,
    )
    if envelope_ok(ctx, verify, "提交效果验证"):
        ctx.check("验证不自动闭环", ctx.data_dict(verify).get("status") == "进行中",
                  expected="仍为进行中", actual=str(ctx.data_dict(verify).get("status")), severity=2)

    close = ctx.http.request(
        "POST", path + "/close",
        json_body={"feedback_kb": "否", "verify_result": "预生产验收关闭"},
        token=token,
    )
    if envelope_ok(ctx, close, "关闭整改工单"):
        ctx.check("关闭后状态为已闭环", ctx.data_dict(close).get("status") == "已闭环",
                  expected="已闭环", actual=str(ctx.data_dict(close).get("status")), severity=2)

    reject = ctx.http.request(
        "PATCH", path, json_body={"status": "待处理", "note": "非法回退验证"}, token=token
    )
    error_shape(ctx, reject, "已闭环禁止回退", http=409, code=40901, severity=2)

    detail = ctx.http.request("GET", path, token=token)
    if envelope_ok(ctx, detail, "回退失败后读取详情"):
        ctx.check("非法回退未改变状态", ctx.data_dict(detail).get("status") == "已闭环",
                  expected="已闭环", actual=str(ctx.data_dict(detail).get("status")), severity=2)

    ctx.outcome.notes.append(
        "整改工单无删除接口；本轮记录已闭环，仅存在于预生产，需按测试数据策略保留或随快照回收"
    )
    ctx.outcome.evidence.update({"actorRole": user.get("role"), "marker": ctx.run_id})
    return ctx.outcome


def run_fmea(ctx: CaseContext) -> Outcome:
    token, user = _write_actor(ctx)
    fm_id = "ACPT-" + ctx.run_id[-24:].replace(":", "").replace(".", "")
    fm_id = fm_id[:48]
    created = False

    def cleanup() -> None:
        if created:
            resp = ctx.http.request("DELETE", f"/api/v1/fmea/{fm_id}", token=token)
            if not resp.success and resp.status != 404:
                raise RuntimeError(f"清理 FMEA 失败：HTTP {resp.status}")

    ctx.add_cleanup("软删除验收 FMEA", cleanup)
    create = ctx.http.request(
        "POST", "/api/v1/fmea",
        json_body={
            "fm_id": fm_id,
            "failure_mode": "预生产验收失效模式",
            "failure_cause": "验收测试数据，非真实工艺结论",
            "process_name": "验收工序",
            "equipment_id": "ACPT",
            "severity_s": 7,
            "occurrence_o": 4,
            "detection_d": 3,
        },
        token=token,
    )
    if not envelope_ok(ctx, create, "创建 FMEA 记录"):
        return ctx.outcome
    created = True
    data = ctx.data_dict(create)
    version = as_int(data.get("version")) or 1
    ctx.check("服务端计算 RPN", data.get("rpn") == 84,
              expected="S×O×D=84", actual=str(data.get("rpn")), severity=2, category="calculation")
    ctx.check("新记录版本号为 1", version == 1, expected="1", actual=str(version), severity=2)

    updated = ctx.http.request(
        "PATCH", f"/api/v1/fmea/{fm_id}",
        json_body={"version": version, "severity_s": 8, "occurrence_o": 5, "detection_d": 2},
        token=token,
    )
    if envelope_ok(ctx, updated, "按当前版本更新 FMEA"):
        udata = ctx.data_dict(updated)
        new_version = as_int(udata.get("version")) or 0
        ctx.check("更新后 RPN 重算", udata.get("rpn") == 80,
                  expected="8×5×2=80", actual=str(udata.get("rpn")), severity=2, category="calculation")
        ctx.check("更新后版本递增", new_version == version + 1,
                  expected=str(version + 1), actual=str(new_version), severity=2)
        version = new_version

    stale = ctx.http.request(
        "PATCH", f"/api/v1/fmea/{fm_id}",
        json_body={"version": max(1, version - 1), "severity_s": 1},
        token=token,
    )
    error_shape(ctx, stale, "旧版本更新被拒绝", http=409, code=40901, severity=2)

    deleted = ctx.http.request("DELETE", f"/api/v1/fmea/{fm_id}", token=token)
    if envelope_ok(ctx, deleted, "软删除 FMEA"):
        ddata = ctx.data_dict(deleted)
        ctx.check("软删除后标记为已删除", bool(ddata.get("isDeleted")),
                  expected="isDeleted=true", actual=str(ddata.get("isDeleted")), severity=2)
    hidden = ctx.http.request("GET", f"/api/v1/fmea/{fm_id}", token=token)
    ctx.check("软删除后默认读取不可见", hidden.status == 404,
              expected="HTTP 404", actual=f"HTTP {hidden.status}", severity=2)

    restored = ctx.http.request("POST", f"/api/v1/fmea/{fm_id}/restore", token=token)
    if envelope_ok(ctx, restored, "恢复 FMEA"):
        rdata = ctx.data_dict(restored)
        ctx.check("恢复后不再标记删除", not bool(rdata.get("isDeleted")),
                  expected="isDeleted=false", actual=str(rdata.get("isDeleted")), severity=2)

    ctx.outcome.evidence.update({"fmId": fm_id, "actorRole": user.get("role")})
    ctx.outcome.notes.append("FMEA 无物理删除接口；清理阶段会再次软删除并保留审计记录")
    return ctx.outcome


WRITE_RECTIFY = CaseSpec(
    id="WRITE-001",
    name="整改工单状态流转与终态保护",
    module="整改闭环",
    l1="工单状态机",
    l2="创建、分派、反馈、验证、关闭",
    point="初始状态、分派推进、验证不自动关闭、闭环后禁止回退",
    test_content="在 GaussDB 预生产创建带标记工单并走完整流转，核对每一步状态与非法回退",
    section="4.1、6.1",
    profiles=("preprod-write",),
    endpoints=(
        "/api/v1/rectify",
        "/api/v1/rectify/{rw_no}",
        "/api/v1/rectify/{rw_no}/feedback",
        "/api/v1/rectify/{rw_no}/verify",
        "/api/v1/rectify/{rw_no}/close",
        "/api/v1/auth/me",
    ),
    read_only=False,
    max_requests=20,
    category="functional",
    t04_section="6.1",
    c02_item="2.2",
    standard_requirement="整改工单状态机完整且终态受保护",
    priority="高",
    run=run_rectify,
)

WRITE_FMEA = CaseSpec(
    id="WRITE-002",
    name="FMEA 写入、RPN 计算与乐观锁",
    module="PFMEA",
    l1="失效模式维护",
    l2="新增、更新、软删除、恢复",
    point="RPN 服务端计算、版本号递增、旧版本冲突、软删除与恢复",
    test_content="在 GaussDB 预生产执行完整 CRUD 链路，并验证并发更新保护",
    section="4.1、6.1",
    profiles=("preprod-write",),
    endpoints=(
        "/api/v1/fmea",
        "/api/v1/fmea/{fm_id}",
        "/api/v1/fmea/{fm_id}/restore",
        "/api/v1/auth/me",
    ),
    read_only=False,
    max_requests=20,
    category="functional",
    t04_section="6.1",
    c02_item="2.2",
    standard_requirement="FMEA CRUD、RPN 计算和乐观锁正确",
    priority="高",
    run=run_fmea,
)
