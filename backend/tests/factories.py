"""字段驱动的 mock 数据工厂（供边界测试使用）。

原则
----
* 只显式提供「业务关键列」，其余 NOT NULL 无默认列由 ``harness.mock_insert``
  依据 ``PRAGMA table_info`` 自动补齐 —— 不再手工维护列清单。
* 不依赖 Excel 工作簿，也不依赖演示库；可在任意空库上生成最小可用数据集。
* 生成的数据用于**边界/校验**测试，因此刻意保持精简、可控。

用法::

    from tests import harness, factories
    with harness.new_mock_db(path) as ...  # 见 harness.new_mock_db
    con = harness.connect(path)
    factories.seed_minimal(con)
"""
from __future__ import annotations

import sqlite3

from tests.harness import mock_insert

DEMO_PASSWORD = "Mock@2026"


def _hash(password: str) -> str:
    # 复用应用的口令哈希，保证与登录校验完全一致
    from app.services.security import hash_password

    return hash_password(password)


# ------------------------------------------------------------ 基础资料
def make_project(con: sqlite3.Connection, *, code: str = "PRJ-MOCK-001", **kw) -> int:
    base = dict(
        project_code=code,
        name=kw.pop("name", "Mock 项目"),
        customer_name="Mock 客户",
        plant="Mock 工厂",
        award_date="2026-01-05",
        sop_date="2026-12-01",
        ramp_full_date="2027-03-01",
        current_phase="APQP-3",
        gate_status="GR3",
    )
    base.update(kw)
    return mock_insert(con, "projects", **base)


def make_phase(con: sqlite3.Connection, *, code: str = "P1", **kw) -> int:
    base = dict(
        phase_code=code,
        phase_name=kw.pop("name", f"阶段{code}"),
        phase_scope="范围",
        apqp_phase="APQP-1",
        apqp_phase_name="策划",
        apqp_tools="工具",
        gate_review="GR2A",
        commercial_milestone="S1",
    )
    base.update(kw)
    return mock_insert(con, "pms_phases", **base)


def make_role(con: sqlite3.Connection, *, code: str = "PM", **kw) -> int:
    base = dict(
        role_code=code,
        role_name=code,
        full_name=f"{code} 全称",
        responsibility="职责",
        key_nodes="节点",
    )
    base.update(kw)
    return mock_insert(con, "roles", **base)


def make_member(con: sqlite3.Connection, *, code: str = "M001", role_code: str = "PM",
                **kw) -> int:
    base = dict(
        member_code=code,
        name=kw.pop("name", f"成员{code}"),
        role_code=role_code,
        title="职务",
        duty="职责",
        email=kw.pop("email", f"{code.lower()}@mock.local"),
    )
    base.update(kw)
    return mock_insert(con, "team_members", **base)


def make_user(con: sqlite3.Connection, *, username: str = "pm.mock",
              password: str = DEMO_PASSWORD, role_code: str = "PM", **kw) -> int:
    base = dict(
        username=username,
        display_name=kw.pop("display_name", username),
        password_hash=_hash(password),
        role_code=role_code,
        is_active=kw.pop("is_active", 1),
    )
    base.update(kw)
    return mock_insert(con, "users", **base)


def make_milestone(con: sqlite3.Connection, *, project_id: int, code: str = "S1", **kw) -> int:
    base = dict(project_id=project_id, code=code, name=f"里程碑{code}", owner_role="PM")
    base.update(kw)
    return mock_insert(con, "commercial_milestones", **base)


# ------------------------------------------------------------ 任务
def make_task(con: sqlite3.Connection, *, project_id: int, wbs: str = "1.1",
              phase_code: str = "P1", owner_role: str = "PM", **kw) -> int:
    base = dict(
        project_id=project_id,
        seq_no=kw.pop("seq_no", 1),
        wbs_code=wbs,
        phase_code=phase_code,
        task_name=kw.pop("task_name", f"任务{wbs}"),
        owner_role=owner_role,
        task_nature=kw.pop("task_nature", "普通项"),
        priority=kw.pop("priority", "P2"),
        status=kw.pop("status", "红"),
    )
    base.update(kw)
    return mock_insert(con, "tasks", **base)


def make_schedule(con: sqlite3.Connection, *, task_id: int, start_week: int = 1,
                  end_week: int = 2, **kw) -> int:
    base = dict(task_id=task_id, start_week=start_week, end_week=end_week,
                duration_weeks=max(0, end_week - start_week + 1))
    base.update(kw)
    return mock_insert(con, "task_schedules", **base)


# ------------------------------------------------------------ 交付物 / 门评审
def make_deliverable(con: sqlite3.Connection, *, project_id: int, name: str = "交付物",
                     owner_role: str = "PM", **kw) -> int:
    base = dict(project_id=project_id, name=name, owner_role=owner_role)
    base.update(kw)
    return mock_insert(con, "deliverables", **base)


def make_gate(con: sqlite3.Connection, *, project_id: int, code: str = "GR3",
              name: str = "门评审", **kw) -> int:
    base = dict(project_id=project_id, code=code, name=name)
    base.update(kw)
    return mock_insert(con, "gate_reviews", **base)


def make_decision(con: sqlite3.Connection, *, gate_id: int, member_code: str = "PMC1",
                  decision: str = "待决策", **kw) -> int:
    base = dict(
        gate_id=gate_id,
        member_code=member_code,
        member_name=kw.pop("member_name", f"委员{member_code}"),
        member_title="委员",
        decision=decision,
    )
    base.update(kw)
    return mock_insert(con, "gate_decisions", **base)


def make_action(con: sqlite3.Connection, *, gate_id: int, content: str = "整改项",
                owner_role: str = "PM", **kw) -> int:
    base = dict(gate_id=gate_id, content=content, owner_role=owner_role)
    base.update(kw)
    return mock_insert(con, "gate_actions", **base)


# ------------------------------------------------------------ 会议 / 投产
def make_meeting(con: sqlite3.Connection, *, project_id: int, title: str = "周会", **kw) -> int:
    base = dict(project_id=project_id, title=title)
    base.update(kw)
    return mock_insert(con, "meetings", **base)


def make_launch_task(con: sqlite3.Connection, *, project_id: int, wbs: str = "L1",
                     owner_role: str = "PML", **kw) -> int:
    base = dict(
        project_id=project_id,
        wbs_code=wbs,
        task_name=kw.pop("task_name", f"投产{wbs}"),
        owner_role=owner_role,
        task_nature=kw.pop("task_nature", "普通项"),
        priority=kw.pop("priority", "P2"),
        start_week=kw.pop("start_week", 1),
        end_week=kw.pop("end_week", 2),
        status=kw.pop("status", "红"),
    )
    base.update(kw)
    return mock_insert(con, "launch_tasks", **base)


# ------------------------------------------------------------ 最小可用数据集
def seed_minimal(con: sqlite3.Connection, *, password: str = DEMO_PASSWORD) -> dict:
    """构建一个最小可用数据集，返回句柄字典（供边界测试引用）。

    覆盖：项目/阶段/角色/成员/用户（PM+PMC+ADMIN）/任务+排期/交付物/
    门评审（含 2 委员 1 阻塞整改）/会议/投产任务/商务里程碑。
    """
    project_id = make_project(con)
    for i, code in enumerate(("P1", "P2", "P3", "P4", "P5"), start=1):
        make_phase(con, code=code, sort_order=i)

    for i, code in enumerate(("PM", "PSL", "PDL", "PML", "PPL", "PQL"), start=1):
        make_role(con, code=code, sort_order=i)

    make_member(con, code="M-PM", role_code="PM", name="Mock PM")
    make_member(con, code="M-PMC", role_code="PMC", name="Mock PMC")
    make_member(con, code="M-PML", role_code="PML", name="Mock PML")

    make_user(con, username="pm.mock", password=password, role_code="PM",
              display_name="Mock PM", member_code="M-PM")
    make_user(con, username="pmc.mock", password=password, role_code="PMC",
              display_name="Mock PMC", member_code="M-PMC")
    make_user(con, username="pml.mock", password=password, role_code="PML",
              display_name="Mock PML", member_code="M-PML")
    # PDL 用于「职能 Leader 只能改自己口径」的越权用例
    make_user(con, username="pdl.mock", password=password, role_code="PDL",
              display_name="Mock PDL", member_code="M-PML")
    # 停用账号：验证登录被拒
    make_user(con, username="inactive.mock", password=password, role_code="PM",
              display_name="Mock 停用", is_active=0)
    make_user(con, username="admin.mock", password=password, role_code="ADMIN",
              display_name="Mock Admin")

    for i, wbs in enumerate(("1.1", "1.2", "2.1"), start=1):
        tid = make_task(con, project_id=project_id, wbs=wbs, phase_code="P1",
                        owner_role="PM", seq_no=i)
        make_schedule(con, task_id=tid, start_week=i, end_week=i + 2)
    # 属于 PML 口径的任务：供 PDL 越权测试
    make_task(con, project_id=project_id, wbs="3.1", phase_code="P1",
              owner_role="PML", seq_no=10)

    for i, code in enumerate(("S1", "S2", "S3", "S4", "S5"), start=1):
        make_milestone(con, project_id=project_id, code=code, sort_order=i)

    make_deliverable(con, project_id=project_id, name="Mock 交付物", wbs_code="1.1")

    gate_id = make_gate(con, project_id=project_id, code="GR3", name="Mock GR3",
                        status="进行中")
    make_decision(con, gate_id=gate_id, member_code="PMC-A", sort_order=1)
    make_decision(con, gate_id=gate_id, member_code="PMC-B", sort_order=2)
    make_action(con, gate_id=gate_id, content="阻塞整改项", owner_role="PM",
                is_blocker=1, status="未闭环", seq_no=1)
    make_action(con, gate_id=gate_id, content="一般整改项", owner_role="PM",
                is_blocker=0, status="未闭环", seq_no=2)

    # 零决策门评审：用于验证「无决策不可归档」
    make_gate(con, project_id=project_id, code="GR4", name="Mock GR4", status="待启动")

    make_meeting(con, project_id=project_id, title="Mock 周会", track="project")
    make_launch_task(con, project_id=project_id, wbs="L1", owner_role="PML")
    make_launch_task(con, project_id=project_id, wbs="L2", owner_role="PML")

    con.commit()
    return {
        "project_id": project_id,
        "gate_id": gate_id,
        "password": password,
        "pm": "pm.mock",
        "pmc": "pmc.mock",
        "pml": "pml.mock",
        "pdl": "pdl.mock",
        "inactive": "inactive.mock",
        "admin": "admin.mock",
        "task_pm_wbs": "1.1",
        "task_pml_wbs": "3.1",
    }
