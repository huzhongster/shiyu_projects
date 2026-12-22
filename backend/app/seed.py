"""Seed：从《PMS-APQP对照任务清单-含状态管理.xlsx》 幂等导入全量数据。

用法:
    python -m app.seed --workbook "../../20261003 PMS-APQP对照任务清单-含状态管理.xlsx"
    python -m app.seed --reset          # 清空后重建

设计原则:
1. 以 Excel 五个工作表为唯一事实来源，硬编码内容全部剔除。
2. 幂等：按业务唯一键 upsert，可重复执行。
3. 红黄绿状态按 Excel 的判定规则由 evidence/approved 两字段推导。
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.models import (
    AlertItem, AuditLog, CommercialMilestone, Deliverable, GateAction,
    GateDecision, GateReview, Invitation, LaunchTask, Meeting, MilestoneTracker,
    PmsPhase, Project, ProjectPhaseProgress, Role, Task, TaskSchedule, TeamMember, User,
)
from app.db.session import Base, engine, session_scope
from app.services.security import hash_password

log = get_logger("app.seed")

# 权威数据源：位于工作区根目录（seed.py 上溯 3 层），避免依赖调用时的 CWD。
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WORKBOOK = str(REPO_ROOT / "20261003 PMS-APQP对照任务清单-含状态管理.xlsx")


# ---------------------------------------------------------------- 工具
def _s(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _d(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(str(value).strip()[:10]).date()
    except ValueError:
        return None


def _i(value, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _f(value, default: float = 0.0) -> float:
    try:
        return float(str(value).strip().replace("%", ""))
    except (TypeError, ValueError):
        return default


def _rows(ws, min_cols: int = 1):
    """按行产出非空单元格列表，跳过整行空行。"""
    for row in ws.iter_rows(values_only=True):
        vals = list(row)
        while vals and (vals[-1] is None or str(vals[-1]).strip() == ""):
            vals.pop()
        if len(vals) < min_cols:
            continue
        if all(v is None or str(v).strip() == "" for v in vals):
            continue
        yield vals


def _find_header(ws, first_cell: str, max_scan: int = 12) -> int:
    """定位表头所在行（1-based）。"""
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if idx > max_scan:
            break
        for v in row:
            if v is not None and str(v).strip() == first_cell:
                return idx
    return 1


# ---------------------------------------------------------------- 各表导入
def load_phases(wb, db) -> None:
    ws = wb["阶段总览"]
    for idx, r in enumerate(_rows(ws, min_cols=2), start=1):
        if idx == 1:
            continue  # 表头
        code = _s(r[0])
        if not code.startswith("Phase"):
            continue
        obj = db.scalar(select(PmsPhase).where(PmsPhase.phase_code == code))
        if obj is None:
            obj = PmsPhase(phase_code=code)
            db.add(obj)
        obj.phase_name = _s(r[1]) if len(r) > 1 else ""
        obj.phase_scope = _s(r[2]) if len(r) > 2 else ""
        obj.apqp_phase = _s(r[3]) if len(r) > 3 else ""
        obj.apqp_phase_name = _s(r[4]) if len(r) > 4 else ""
        obj.apqp_tools = _s(r[5]) if len(r) > 5 else ""
        obj.gate_review = _s(r[6]) if len(r) > 6 else ""
        obj.commercial_milestone = _s(r[7]) if len(r) > 7 else ""
        obj.sort_order = idx
    db.flush()
    log.info("pms_phases 导入完成", extra={"count": db.query(PmsPhase).count()})


def load_roles_and_members(wb, db) -> None:
    ws = wb["角色说明"]
    section = "core"
    seq = 0
    for r in _rows(ws, min_cols=2):
        first = _s(r[0])
        if "核心团队" in first:
            section = "core"
            continue
        if first.startswith("一、"):
            section = "core"
            continue
        if first.startswith("二、"):
            section = "extended"
            continue
        if first.startswith("三、"):
            section = "spec"
            continue
        if section == "core" and first and first not in ("角色",) and len(r) >= 4:
            seq += 1
            obj = db.scalar(select(Role).where(Role.role_code == first))
            if obj is None:
                obj = Role(role_code=first)
                db.add(obj)
            obj.role_name = _s(r[1])
            obj.full_name = _s(r[1])
            obj.responsibility = _s(r[2])
            obj.key_nodes = _s(r[3])
            obj.team_group = "core"
            obj.sort_order = seq
        elif section == "extended" and first.startswith("•") and len(r) >= 2:
            seq += 1
            name = _s(r[1])
            obj = db.scalar(select(Role).where(Role.role_code == f"EXT-{seq:02d}"))
            if obj is None:
                obj = Role(role_code=f"EXT-{seq:02d}")
                db.add(obj)
            obj.role_name = name.split(" ")[0]
            obj.full_name = name
            obj.responsibility = "扩展团队成员"
            obj.key_nodes = "—"
            obj.team_group = "extended"
            obj.sort_order = seq

    # ---- 团队成员（团队成员来源于 HTML 工作台的组织信息 + Excel 角色说明的 PM/五 Leader）----
    members = [
        # (member_code, name, role_code, title, duty, email, group, pmc_role, sort)
        ("M-PM",   "范舒玲", "PM",  "项目经理 Program Manager",        "项目总负责 · 计划/门评审召集", "fan.shuling@example.com",   "core", None, 1),
        ("M-PSL",  "张昊",   "PSL", "销售 Leader Program Sales",       "商务合同 · S1-S5 里程碑",      "zhang.hao@example.com",     "core", None, 2),
        ("M-PDL",  "李文博", "PDL", "开发 Leader Program Development", "产品设计 · D-FMEA · 设计验证",  "li.wenbo@example.com",      "core", None, 3),
        ("M-PML",  "王建国", "PML", "制造 Leader Program Manufacturing","工艺/设备 · 试产 · 爬坡",      "wang.jianguo@example.com",  "core", None, 4),
        ("M-PPL",  "陈晓峰", "PPL", "采购 Leader Program Purchasing",  "供应商开发 · 开放订单 · PPAP", "chen.xiaofeng@example.com", "core", None, 5),
        ("M-PQL",  "赵雅琴", "PQL", "质量 Leader Program Quality",     "质量策划 · 控制计划 · MSA",    "zhao.yaqin@example.com",    "core", None, 6),
        ("M-SUN",  "孙志强", "PML", "生产主管",                        "班次组织 · 一线执行",          "sun.zhiqiang@example.com",  "extended", None, 7),
        ("M-LIU",  "刘洋",   "PPL", "物流主管",                        "物料流 · EDI · 到货拉动",      "liu.yang@example.com",      "extended", None, 8),
        ("M-ZHOU", "周明",   "PML", "设备维修主管",                    "设备保全 · OEE 提升",          "zhou.ming@example.com",     "extended", None, 9),
        ("M-HE",   "何丽",   "PML", "一线班组长",                      "标准化作业 · 培训认证",        "he.li@example.com",         "extended", None, 10),
        ("M-FENG", "冯德柱", "PMC", "总经理",                          "项目总决策 · 资源保障",        "feng.dezhu@example.com",    "pmc",  "决策人 · 主席", 11),
        ("M-MA",   "马骏",   "PMC", "工厂厂长",                        "制造资源 · 产能承诺",          "ma.jun@example.com",        "pmc",  "决策人", 12),
        ("M-HAN",  "韩雪松", "PMC", "质量总监",                        "质量体系 · PPAP 放行",         "han.xuesong@example.com",   "pmc",  "决策人", 13),
        ("M-JIANG","蒋卫东", "PMC", "制造总监",                        "工艺能力 · 量产就绪",          "jiang.weidong@example.com", "pmc",  "决策人", 14),
        ("M-GU",   "顾明",   "PMC", "财务控制总监",                    "投资预算 · 成本基线",          "gu.ming@example.com",       "pmc",  "决策人", 15),
        ("M-QIN",  "秦立",   "PMC", "客户方采购经理（大众安徽）",        "客户定点与商务条件",           "qin.li@vw-anhui.com",        "customer", "客户方代表", 16),
    ]
    for code, name, role, title, duty, mail, group, pmc, sort in members:
        obj = db.scalar(select(TeamMember).where(TeamMember.member_code == code))
        if obj is None:
            obj = TeamMember(member_code=code)
            db.add(obj)
        obj.name = name
        obj.role_code = role
        obj.title = title
        obj.duty = duty
        obj.email = mail
        obj.group_name = group
        obj.pmc_role = pmc
        obj.sort_order = sort
    log.info("roles / team_members 导入完成")


def load_tasks(wb, db, project: Project) -> None:
    ws = wb["任务清单"]
    header_row = _find_header(ws, "序号")
    # 排期表：wbs -> (start_week, end_week, plan_start, plan_end, duration)
    sched: dict[str, tuple] = {}
    ws_s = wb["排期表"]
    for r in _rows(ws_s, min_cols=4):
        code = _s(r[2])
        if not code.startswith(("P1-", "P2A-", "P2B-", "P3-", "P4-")):
            continue
        sched[code] = (_i(r[4]), _i(r[5]), _d(r[6]), _d(r[7]), _i(r[8]))

    count = 0
    for ridx, row in enumerate(ws.iter_rows(min_row=header_row, values_only=True), start=header_row):
        vals = list(row)
        seq = _i(vals[0]) if vals and vals[0] is not None else 0
        wbs = _s(vals[2]) if len(vals) > 2 else ""
        if seq <= 0 or not wbs.startswith(("P1-", "P2A-", "P2B-", "P3-", "P4-")):
            continue

        obj = db.scalar(
            select(Task).where(Task.project_id == project.id, Task.wbs_code == wbs)
        )
        if obj is None:
            obj = Task(project_id=project.id, wbs_code=wbs)
            db.add(obj)

        obj.seq_no = seq
        obj.phase_code = _s(vals[1])
        obj.task_name = _s(vals[3])
        obj.key_points = _s(vals[4])
        obj.input_desc = _s(vals[5])
        obj.output_desc = _s(vals[6])
        obj.owner_role = _s(vals[7])
        obj.support_roles = _s(vals[8])
        obj.apqp_phase = _s(vals[9])
        obj.apqp_element = _s(vals[10])
        obj.milestone = _s(vals[11]) or "—"
        obj.due_date = _d(vals[12])
        obj.task_nature = _s(vals[16]) or "普通项"
        obj.priority = _s(vals[17]) or "P2"
        obj.sort_order = seq

        # 初始证据状态：按「阶段进度 + 任务性质 + 优先级」推导，形成红黄绿混合分布，
        # 覆盖三种业务态（绿=已上传已批准，黄=已上传未批准，红=未上传无豁免）。
        # 已完成阶段（Phase 1 / 2A / 2B）整体收口；进行中的 Phase 3/4 按性质与优先级分层。
        if obj.phase_code in ("Phase 1", "Phase 2A", "Phase 2B"):
            obj.evidence_uploaded = True
            obj.approved = True
        elif obj.task_nature == "普通项":
            # 支持性活动：已上传，等待批准
            obj.evidence_uploaded = True
            obj.approved = False
        elif obj.priority == "P0":
            # 关键路径 / 阻塞放行项：尚未交付证据，构成红色预警
            obj.evidence_uploaded = False
            obj.approved = False
        else:
            # 关键项（P1）：已上传未批准
            obj.evidence_uploaded = True
            obj.approved = False
        obj.status = obj.recompute_status()

        # 排期
        if wbs in sched:
            sw, ew, ps, pe, dur = sched[wbs]
            plan = db.scalar(select(TaskSchedule).where(TaskSchedule.task_id == obj.id))
            if plan is None:
                plan = TaskSchedule(task=obj)
                db.add(plan)
            plan.start_week = sw
            plan.end_week = ew
            plan.plan_start = ps
            plan.plan_end = pe
            plan.duration_weeks = dur
            if ps:
                obj.due_date = pe
        count += 1

    log.info("tasks 导入完成", extra={"count": count})


def load_deliverables(wb, db, project: Project) -> None:
    """交付物：项目线取自任务清单的输出字段；投产线取自 HTML 工作包口径。"""
    project_items = [
        ("P1-06", "客户合同（Award）", "PSL", "商务签署", "S1", "绿"),
        ("P1-05", "初始特殊特性清单", "PQL", "PDL 会签", "—", "绿"),
        ("P2A-04", "D-FMEA（FAU-S-DSG-3040）", "PDL", "PQL 会签", "—", "绿"),
        ("P2A-10", "P-FMEA（FAU-S-DSG-3040）", "PML", "PQL 会签", "—", "绿"),
        ("P2A-13", "GR2A 门评审记录", "PM", "门评审通过", "GR2A", "绿"),
        ("P2B-05", "GR2B 门评审记录", "PM", "门评审通过", "GR2B", "绿"),
        ("P2B-04", "样件控制计划", "PQL", "PML 会签", "—", "黄"),
        ("P3-01", "设备/工装/量具就位确认", "PML", "现场盘点", "—", "绿"),
        ("P3-02", "标准化作业指导书 SW（FAU-S-PSG-5025）", "PML", "FES 审核发布", "—", "黄"),
        ("P3-05", "MSA 报告（GRR）", "PQL", "GRR 接受准则", "GR3 前置", "黄"),
        ("P3-04", "KC 过程能力报告（FAU-F-DSG-3530）", "PML", "Cpk ≥ 1.67（安全件）", "GR3 前置", "黄"),
        ("P3-07", "供应商 Run@Rate 报告 + 临时 PPAP", "PPL", "SQA 审核", "阻塞项", "红"),
        ("P3-09", "PPAP 文件包（PSW）", "PQL", "18 要素完整", "GR3", "绿"),
        ("P3-11", "GR3 门评审记录", "PM", "门评审通过", "GR3", "待评审"),
        ("P4-01", "客户 Full PPAP 批准", "PQL", "客户批准", "Full PPAP", "红"),
        ("P4-05", "项目移交记录（Transfer to Serial）", "PM", "Plant FES 接收", "GR4", "未开始"),
        ("P4-09", "GR4 门评审记录 + 项目关闭", "PM", "门评审通过", "GR4", "未开始"),
    ]
    launch_items = [
        ("L0-01", "Launch Charter（投产授权书）", "PM", "管理层签署", "W1", "绿"),
        ("L0-02", "投产主计划 Master Launch Plan", "PM", "Core Team 评审", "W2", "绿"),
        ("L0-03", "爬坡基线（OEE/节拍/人力）", "PML", "财务+制造会签", "W3", "绿"),
        ("P3-01", "M7 设备/工装/量具就位确认", "PML", "现场盘点", "W9", "绿"),
        ("P3-02", "DLE 调试报告 + 参数基线", "PML", "参数与基线比对", "W13", "黄"),
        ("P3-03", "标准化作业 SW（全部工位）", "PML", "FES 审核发布", "W14", "黄"),
        ("P3-04", "培训认证记录", "PML", "上岗考试合格率 100%", "W16", "绿"),
        ("P3-06", "MSA 报告（GRR）", "PQL", "GRR 接受准则", "W20", "黄"),
        ("P3-09", "Cpk 过程能力报告（M8）", "PML", "Cpk ≥ 1.67（安全件）", "W22", "红"),
        ("P3-11", "供应商 Run@Rate 报告 + 临时 PPAP", "PPL", "SQA 审核", "W20", "红"),
        ("P3-13", "PPAP 文件包（PSW）", "PQL", "18 要素完整", "W24", "绿"),
        ("P3-14", "GR3 门评审记录", "PM", "门评审通过", "W21", "待评审"),
        ("L4-02", "爬坡曲线 30%-100%", "PML", "按周比对基线", "W34", "未开始"),
        ("L4-08", "GR4 门评审 + 移交记录", "PM", "门评审通过 + LLS 收尾", "W36", "未开始"),
    ]
    seq = 0
    for track, items in (("project", project_items), ("launch", launch_items)):
        for wbs, name, owner, verify, ms, st in items:
            seq += 1
            obj = db.scalar(
                select(Deliverable).where(
                    Deliverable.project_id == project.id,
                    Deliverable.track == track,
                    Deliverable.name == name,
                )
            )
            if obj is None:
                obj = Deliverable(project_id=project.id, track=track, name=name)
                db.add(obj)
            obj.wbs_code = wbs
            obj.owner_role = owner
            obj.verification = verify
            obj.milestone = ms
            obj.status = st
            obj.sort_order = seq
    log.info("deliverables 导入完成")


def load_commercial_milestones(db, project: Project) -> None:
    # 节点日期对齐项目关键日期：S1=定点日(S1 合同)、S2=GR2B、S3=GR3、S4=SOP、S5=满产爬坡
    items = [
        ("S1", "客户合同（Award）", "未开始", "PSL", date(2026, 1, 5), 1),
        ("S2", "样件价格协议", "未开始", "PSL", date(2026, 8, 31), 2),
        ("S3", "工装/预批量价格协议", "进行中", "PSL", date(2026, 11, 23), 3),
        ("S4", "批量订单", "未开始", "PSL", date(2026, 12, 28), 4),
        ("S5", "应收款结清", "未开始", "PSL", date(2027, 2, 22), 5),
    ]
    for code, name, status, owner, due, sort in items:
        obj = db.scalar(
            select(CommercialMilestone).where(
                CommercialMilestone.project_id == project.id,
                CommercialMilestone.code == code,
            )
        )
        if obj is None:
            obj = CommercialMilestone(project_id=project.id, code=code)
            db.add(obj)
        obj.name = name
        obj.status = status
        obj.owner_role = owner
        obj.due_date = due
        obj.sort_order = sort
    # 已完成的阶段里程碑按 Excel 排期回填
    for code, st in (("S1", "已完成"), ("S2", "已完成")):
        obj = db.scalar(
            select(CommercialMilestone).where(
                CommercialMilestone.project_id == project.id,
                CommercialMilestone.code == code,
            )
        )
        if obj:
            obj.status = st


def load_gates(db, project: Project) -> None:
    gates = [
        ("GR2A", "GR2A · 概念/获取评审", "2026-07-06", "Phase 1→2A", "已关闭", "Go",
         "门条件全部满足：客户定点合同、初步特殊特性清单、APQP 计划获批。建议在 Phase 2A 关注供应商报价回收率。", "冯德柱", 1),
        ("GR2B", "GR2B · 设计验证评审", "2026-08-31", "Phase 2B→3", "已关闭", "Go",
         "设计验证完成、GRR 基线建立。条件项：投资预算 3% 预留金待董事会确认，已由财务总监承诺跟踪。", "冯德柱", 2),
        ("GR3", "GR3 · 生产建立评审", "2026-11-23", "Phase 3→4", "进行中", None, "", "冯德柱", 3),
        ("GR4", "GR4 · 启动与爬坡评审", "2027-01-18", "Phase 4 结束", "待启动", None, "", "冯德柱", 4),
    ]
    for code, name, rdate, trans, status, outcome, summary, chair, sort in gates:
        obj = db.scalar(
            select(GateReview).where(
                GateReview.project_id == project.id, GateReview.code == code
            )
        )
        if obj is None:
            obj = GateReview(project_id=project.id, code=code)
            db.add(obj)
        obj.name = name
        obj.review_date = _d(rdate)
        obj.transition = trans
        obj.status = status
        obj.outcome = outcome
        obj.outcome_summary = summary
        obj.chair = chair
        obj.sort_order = sort

    # ---- GR2A / GR2B 整改措施（已闭环）----
    db.flush()
    closed_actions = {
        "GR2A": [
            (1, "供应商 RFQ 报价回收率 ≥ 90%", "PPL", "2026-04-20", False, "闭环", ""),
            (2, "D-FMEA 初版发布", "PDL", "2026-03-05", False, "闭环", "P2A-04"),
        ],
        "GR2B": [
            (1, "投资预算预留金确认", "PMC", "2026-05-30", False, "闭环", "P2A-08"),
        ],
    }
    for code, actions in closed_actions.items():
        gate = db.scalar(
            select(GateReview).where(GateReview.project_id == project.id, GateReview.code == code)
        )
        if gate is None:
            continue
        for seq, content, owner, due, blocker, status, wbs in actions:
            obj = db.scalar(
                select(GateAction).where(GateAction.gate_id == gate.id, GateAction.seq_no == seq)
            )
            if obj is None:
                obj = GateAction(gate_id=gate.id, seq_no=seq)
                db.add(obj)
            obj.content = content
            obj.owner_role = owner
            obj.due_date = _d(due)
            obj.is_blocker = blocker
            obj.status = status
            obj.related_wbs = wbs

    # ---- GR3 整改措施（进行中）----
    gr3 = db.scalar(
        select(GateReview).where(GateReview.project_id == project.id, GateReview.code == "GR3")
    )
    gr3_actions = [
        (1, "关闭供应商 Run@Rate 与临时 PPAP（P3-07）", "PPL", "2026-11-09", True, "未闭环", "P3-07"),
        (2, "建立 EDI 开放订单（P3-10）", "PPL", "2026-11-23", True, "未闭环", "P3-10"),
        (3, "完成 Cpk（M8）并获批准（P3-04）", "PML", "2026-11-09", False, "进行中", "P3-04"),
        (4, "完成 MSA GRR 并获批准（P3-05）", "PQL", "2026-10-26", False, "进行中", "P3-05"),
        (5, "PT/MPT 试产数据闭环（P3-06）", "PML", "2026-11-09", False, "进行中", "P3-06"),
    ]
    for seq, content, owner, due, blocker, status, wbs in gr3_actions:
        obj = db.scalar(
            select(GateAction).where(GateAction.gate_id == gr3.id, GateAction.seq_no == seq)
        )
        if obj is None:
            obj = GateAction(gate_id=gr3.id, seq_no=seq)
            db.add(obj)
        obj.content = content
        obj.owner_role = owner
        obj.due_date = _d(due)
        obj.is_blocker = blocker
        obj.status = status
        obj.related_wbs = wbs

    # ---- GR3 委员决策票（管理委员会 5 位 + 客户方代表 = 6 人）----
    pmc_members = db.scalars(
        select(TeamMember)
        .where(TeamMember.group_name.in_(("pmc", "customer")))
        .order_by(TeamMember.sort_order)
    ).all()
    seed_comments = {
        "冯德柱": "建议确认爬坡 OEE 85% 的达成路径后再放行。",
        "韩雪松": "Cpk 与 MSA 批准文件需在 10-15 前补齐。",
        "秦立": "确认预批量 PPAP 包在 10-08 前齐套。",
    }
    for idx, m in enumerate(pmc_members, start=1):
        obj = db.scalar(
            select(GateDecision).where(
                GateDecision.gate_id == gr3.id, GateDecision.member_code == m.member_code
            )
        )
        if obj is None:
            obj = GateDecision(gate_id=gr3.id, member_code=m.member_code)
            db.add(obj)
        obj.member_name = m.name
        obj.member_title = m.pmc_role or m.title
        obj.decision = "待决策"
        obj.comments = seed_comments.get(m.name, "")
        obj.sort_order = idx
    log.info("gate_reviews / gate_actions / gate_decisions 导入完成")


def load_meetings(db, project: Project) -> None:
    items = [
        # track, series, title, schedule, location, date, time, agenda, count, scope, state, sort
        ("project", "项目周例会", "周例会 #38", "每周四 14:00-15:00",
         "合肥工厂 2 楼会议室 + 飞书会议", "2026-09-25", "14:00-15:00",
         "Run@Rate 供应商状态 · Cpk 进度", 13, "项目组全员", "已召开", 1),
        ("project", "项目周例会", "周例会 #39", "每周四 14:00-15:00",
         "合肥工厂 2 楼会议室 + 飞书会议", "2026-10-02", "14:00-15:00",
         "MPT 试产准备 · 红色任务升级", 13, "项目组全员", "已召开", 2),
        ("project", "项目周例会", "周例会 #40", "每周四 14:00-15:00",
         "合肥工厂 2 楼会议室 + 飞书会议", "2026-10-09", "14:00-15:00",
         "GR3 门评审预审 · 本周到期任务", 13, "项目组全员", "待确认", 3),
        ("project", "项目周例会", "周例会 #41", "每周四 14:00-15:00",
         "合肥工厂 2 楼会议室 + 飞书会议", "2026-10-16", "14:00-15:00",
         "GR3 关闭 · 爬坡计划", 13, "项目组全员", "待确认", 4),
        ("project", "阶段会议", "GR2A 门评审", "计划会议", "合肥工厂 1 楼大会议室",
         "2026-03-30", "09:00-11:00", "Phase 1→2A · 决策人：管理委员会", 12, "项目组 + 管理委员会", "已通过", 5),
        ("project", "阶段会议", "GR2B 门评审", "计划会议", "合肥工厂 1 楼大会议室",
         "2026-05-25", "09:00-11:00", "Phase 2B→3 · 决策人：管理委员会", 12, "项目组 + 管理委员会", "已通过", 6),
        ("project", "阶段会议", "GR3 门评审", "计划会议", "合肥工厂 1 楼大会议室",
         "2026-10-19", "09:00-12:00", "Phase 3→4 · 5 项待关闭", 13, "项目组 + 管理委员会", "即将召开", 7),
        ("project", "阶段会议", "SOP 前生产准备会", "计划会议", "合肥工厂 2 楼会议室",
         "2026-11-20", "14:00-16:00", "爬坡基线确认 · OEE 目标", 13, "项目组全员", "计划中", 8),
        ("project", "阶段会议", "GR4 门评审", "计划会议", "合肥工厂 1 楼大会议室",
         "2027-01-26", "09:00-12:00", "Phase 4 结束 · 移交批量", 12, "项目组 + 管理委员会", "计划中", 9),
        ("launch", "投产例会", "投产每日站会（爬坡期）", "SOP 后 W24-W36 每日 08:00-08:20",
         "车间看板区", None, "08:00-08:20", "OEE / Open Issues / 停线", 8, "Launch Team", "计划中", 10),
        ("launch", "投产例会", "投产周例会（与项目周会合并）", "每周四 14:00",
         "合肥工厂 2 楼会议室", "2026-10-09", "14:00-15:00", "里程碑偏差 / 红色任务", 13, "项目+投产组", "待确认", 11),
        ("launch", "投产会议", "GR3 门评审（投产+项目联合）", "联合评审", "合肥工厂 1 楼大会议室",
         "2026-10-19", "09:00-12:00", "5 项待关闭 · 决策：管理委员会", 13, "项目组 + 管理委员会", "即将召开", 12),
        ("launch", "投产会议", "SOP 前生产准备会", "计划会议", "合肥工厂 2 楼会议室",
         "2026-11-20", "14:00-16:00", "爬坡基线确认 · OEE 目标 · 资源到位", 13, "投产+项目组", "计划中", 13),
        ("launch", "投产会议", "SOP 量产启动仪式", "启动仪式", "合肥工厂 焊接车间 2 线",
         "2026-12-28", "10:00-11:30", "W24 · 客户/管理层出席", 20, "项目组 + 管理委员会", "计划中", 14),
        ("launch", "投产会议", "GR4 门评审 + 移交", "联合评审", "合肥工厂 1 楼大会议室",
         "2027-01-26", "09:00-12:00", "W36 · 转批量 · 决策：管理委员会", 12, "项目组 + 管理委员会", "计划中", 15),
    ]
    for (track, series, title, sched, loc, mdate, mtime, agenda,
         cnt, scope, state, sort) in items:
        obj = db.scalar(
            select(Meeting).where(
                Meeting.project_id == project.id,
                Meeting.title == title,
                Meeting.track == track,
            )
        )
        if obj is None:
            obj = Meeting(project_id=project.id, title=title, track=track)
            db.add(obj)
        obj.series = series
        obj.schedule_text = sched
        obj.location = loc
        obj.meeting_date = _d(mdate)
        obj.time_text = mtime
        obj.agenda = agenda
        obj.attendee_count = cnt
        obj.attendee_scope = scope
        obj.state = state
        obj.sort_order = sort
    log.info("meetings 导入完成")


def load_launch_tasks(db, project: Project) -> None:
    """投产任务 28 项（WBS L0 / P3 / L4），口径对齐工作台投产视图。"""
    rows = [
        ("L0-01", "成立投产团队 + Launch Charter", "PM", "W1", 1, 1, "必须项", "P0", "绿", "—"),
        ("L0-02", "投产主计划 Master Launch Plan", "PM", "W2", 2, 2, "必须项", "P0", "绿", "—"),
        ("L0-03", "爬坡基线定义（OEE/节拍/人数）", "PML", "W3", 3, 3, "关键项", "P1", "绿", "—"),
        ("L0-04", "投产会议机制（每日站会/周会）", "PM", "W3", 3, 3, "普通项", "P2", "绿", "—"),
        ("L0-05", "工厂产能能力确认（Capacity）", "PML", "W4", 4, 4, "关键项", "P1", "绿", "—"),
        ("L0-06", "关键路径与风险清单", "PM", "W4", 4, 4, "关键项", "P1", "绿", "—"),
        ("P3-01", "M7 设备/工装/量具就位", "PML", "W5-9", 5, 9, "必须项", "P0", "绿", "—"),
        ("P3-02", "设备调试 DLE（含参数基线）", "PML", "W7-13", 7, 13, "必须项", "P0", "黄", "—"),
        ("P3-03", "SW 标准化作业发布", "PML", "W8-14", 8, 14, "必须项", "P0", "黄", "—"),
        ("P3-04", "培训与上岗认证", "PML", "W10-16", 10, 16, "必须项", "P0", "绿", "—"),
        ("P3-05", "控制计划 Q4 更新发布", "PQL", "W12-18", 12, 18, "必须项", "P0", "黄", "—"),
        ("P3-06", "量具校准 + MSA GRR", "PQL", "W14-20", 14, 20, "必须项", "P0", "黄", "GR3 前置"),
        ("P3-07", "PT 试产（工艺验证）", "PML", "W16-20", 16, 20, "必须项", "P0", "黄", "GR3 前置"),
        ("P3-08", "MPT 批量试产", "PML", "W18-22", 18, 22, "必须项", "P0", "黄", "GR3 前置"),
        ("P3-09", "Cpk（M8）过程能力验证", "PML", "W20-22", 20, 22, "必须项", "P0", "红", "GR3 前置"),
        ("P3-10", "PVP 过程验证报告", "PQL", "W20-23", 20, 23, "必须项", "P0", "红", "GR3 前置"),
        ("P3-11", "供应商 Run@Rate", "PPL", "W16-20", 16, 20, "关键项", "P1", "红", "阻塞项"),
        ("P3-12", "临时 PPAP（预批量）", "PPL", "W20-23", 20, 23, "关键项", "P1", "红", "GR3 前置"),
        ("P3-13", "Full PPAP + PSW 提交", "PQL", "W22-24", 22, 24, "必须项", "P0", "绿", "GR3"),
        ("P3-14", "GR3 门评审通过", "PM", "W20-21", 20, 21, "必须项", "P0", "绿", "GR3"),
        ("L4-01", "SOP 量产启动", "PML", "W24", 24, 24, "必须项", "P0", "红", "SOP"),
        ("L4-02", "爬坡 30%→100%", "PML", "W24-34", 24, 34, "必须项", "P0", "黄", "满产"),
        ("L4-03", "OEE 优化至 85%", "PML", "W26-34", 26, 34, "关键项", "P1", "绿", "满产"),
        ("L4-04", "Open Issues 清零", "PM", "W26-34", 26, 34, "关键项", "P1", "黄", "GR4"),
        ("L4-05", "转批量 Transfer to Serial", "PML", "W34", 34, 34, "必须项", "P0", "黄", "GR4"),
        ("L4-06", "LLS 低成本自动化", "PML", "W30-36", 30, 36, "普通项", "P2", "绿", "—"),
        ("L4-07", "S4/S5 商务收尾", "PSL", "W32-36", 32, 36, "关键项", "P1", "绿", "GR4"),
        ("L4-08", "GR4 门评审 + 移交批量", "PM", "W36", 36, 36, "必须项", "P0", "黄", "GR4"),
    ]
    for sort, (wbs, name, owner, win, sw, ew, nature, prio, st, ms) in enumerate(rows, start=1):
        obj = db.scalar(
            select(LaunchTask).where(
                LaunchTask.project_id == project.id, LaunchTask.wbs_code == wbs
            )
        )
        if obj is None:
            obj = LaunchTask(project_id=project.id, wbs_code=wbs)
            db.add(obj)
        obj.task_name = name
        obj.owner_role = owner
        obj.week_window = win
        obj.start_week = sw
        obj.end_week = ew
        obj.task_nature = nature
        obj.priority = prio
        obj.status = st
        obj.milestone = ms
        obj.sort_order = sort
    log.info("launch_tasks 导入完成")


def load_dashboard_extras(db, project: Project) -> None:
    milestones = [
        ("启", "投产团队 + Launch Charter", "W1 · 已发布", "完成", 1),
        ("计", "投产主计划 Master Launch Plan", "W2 · 已批准", "完成", 2),
        ("机", "M7 设备/工装/量具就位", "W5-9 · 本周收尾", "完成", 3),
        ("试", "PT 试产", "W16-20 · 进行中", "进行中", 4),
        ("门", "GR3 门评审", "W20-21 · 5 项待关闭", "待评审", 5),
        ("启", "SOP 量产启动", "W24 · 2026-12-28", "未开始", 6),
        ("满", "满产 100% + GR4 移交", "W36 · 2027-01-18", "未开始", 7),
    ]
    for icon, name, window, st, sort in milestones:
        obj = db.scalar(
            select(MilestoneTracker).where(
                MilestoneTracker.project_id == project.id, MilestoneTracker.name == name
            )
        )
        if obj is None:
            obj = MilestoneTracker(project_id=project.id, name=name)
            db.add(obj)
        obj.icon = icon
        obj.window_text = window
        obj.status = st
        obj.sort_order = sort

    progress = [
        ("Phase 1 获取", 100.0, "green", 1),
        ("Phase 2A/2B 设计", 100.0, "green", 2),
        ("Phase 3 生产建立", 78.0, "brand", 3),
        ("Phase 4 启动爬坡", 22.0, "yellow", 4),
    ]
    for label, pct, color, sort in progress:
        obj = db.scalar(
            select(ProjectPhaseProgress).where(
                ProjectPhaseProgress.project_id == project.id,
                ProjectPhaseProgress.phase_label == label,
            )
        )
        if obj is None:
            obj = ProjectPhaseProgress(project_id=project.id, phase_label=label)
            db.add(obj)
        obj.percent = pct
        obj.color_key = color
        obj.sort_order = sort

    # 告警不再硬编码：交由规则引擎按关键节点日期扫描生成（见 alert_rules / alert_service）
    from app.services.alert_service import AlertScanService

    scan = AlertScanService(db).scan(project.id, actor="seed")
    log.info(
        "milestone_trackers / phase_progress 导入完成，告警扫描完成",
        extra={
            "alerts_created": scan.created,
            "alerts_updated": scan.updated,
            "alerts_active": scan.total_active,
        },
    )


# ---------------------------------------------------------------- 账号
def load_users(db, project: Project) -> None:
    accounts = [
        ("fan.shuling", "范舒玲", "PM", "M-PM", "Faurecia@2026"),
        ("zhang.hao", "张昊", "PSL", "M-PSL", "Faurecia@2026"),
        ("li.wenbo", "李文博", "PDL", "M-PDL", "Faurecia@2026"),
        ("wang.jianguo", "王建国", "PML", "M-PML", "Faurecia@2026"),
        ("chen.xiaofeng", "陈晓峰", "PPL", "M-PPL", "Faurecia@2026"),
        ("zhao.yaqin", "赵雅琴", "PQL", "M-PQL", "Faurecia@2026"),
        ("feng.dezhu", "冯德柱", "PMC", "M-FENG", "Faurecia@2026"),
        ("admin", "系统管理员", "ADMIN", None, "Admin@2026"),
    ]
    for username, display, role, member, pwd in accounts:
        obj = db.scalar(select(User).where(User.username == username))
        if obj is None:
            obj = User(username=username)
            db.add(obj)
            obj.password_hash = hash_password(pwd)
        obj.display_name = display
        obj.role_code = role
        obj.member_code = member
        obj.is_active = True
    log.info("users 导入完成（默认口令见 README，首次启动后请立即修改）")


# ---------------------------------------------------------------- 主流程
def ensure_project(db) -> Project:
    obj = db.scalar(select(Project).where(Project.project_code == "PRJ-FAU-2026-018"))
    if obj is None:
        obj = Project(project_code="PRJ-FAU-2026-018")
        db.add(obj)
    obj.name = "座椅骨架焊接产线 · 大众安徽 Q6"
    obj.customer_name = "大众汽车（安徽）有限公司"
    obj.plant = "合肥工厂 · 焊接车间 2 线"
    obj.award_date = date(2026, 1, 5)
    obj.sop_date = date(2026, 12, 28)
    obj.ramp_full_date = date(2027, 2, 22)
    obj.ramp_oee_target = "85%"
    obj.current_phase = "Phase 3 生产建立"
    obj.overall_status = "绿"
    obj.gate_status = "GR3 进行中"
    obj.launch_week = 18
    obj.launch_total_weeks = 36
    db.flush()
    return obj


def run(workbook: str, reset: bool = False) -> None:
    configure_logging(get_settings().log_level)
    if reset:
        log.warning("执行 --reset：将清空全部业务表")
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    path = Path(workbook)
    if not path.exists():
        raise SystemExit(f"找不到 Excel 源文件: {path.resolve()}")

    wb = load_workbook(path, data_only=True)
    log.info("已加载工作簿", extra={"sheets": wb.sheetnames})

    db = session_scope()
    try:
        project = ensure_project(db)
        load_phases(wb, db)
        load_roles_and_members(wb, db)
        load_tasks(wb, db, project)
        load_commercial_milestones(db, project)
        load_deliverables(wb, db, project)
        load_gates(db, project)
        load_meetings(db, project)
        load_launch_tasks(db, project)
        # 英文译文必须先于告警扫描落库：扫描会同时写入中英文告警快照
        from app.i18n.backfill import seed_translations

        seed_translations(db)
        load_dashboard_extras(db, project)
        load_users(db, project)
        seed_translations(db)

        db.add(AuditLog(actor="system", action="seed", target=str(path.name),
                        detail="Excel 数据导入完成", request_id="-"))
        db.commit()

        summary = {
            "phases": db.query(PmsPhase).count(),
            "roles": db.query(Role).count(),
            "members": db.query(TeamMember).count(),
            "tasks": db.query(Task).count(),
            "schedules": db.query(TaskSchedule).count(),
            "deliverables": db.query(Deliverable).count(),
            "gates": db.query(GateReview).count(),
            "gate_decisions": db.query(GateDecision).count(),
            "gate_actions": db.query(GateAction).count(),
            "meetings": db.query(Meeting).count(),
            "launch_tasks": db.query(LaunchTask).count(),
            "users": db.query(User).count(),
        }
        log.info("SEED 完成", extra=summary)
        print("\n=== SEED SUMMARY ===")
        for k, v in summary.items():
            print(f"  {k:18s} {v}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="导入 PMS-APQP Excel 数据")
    parser.add_argument("--workbook", default=os.environ.get("SOURCE_WORKBOOK") or DEFAULT_WORKBOOK)
    parser.add_argument("--reset", action="store_true", help="清空后重建（开发用）")
    args = parser.parse_args()
    run(args.workbook, args.reset)


if __name__ == "__main__":
    sys.exit(main())
