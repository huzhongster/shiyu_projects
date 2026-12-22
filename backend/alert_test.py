"""告警扫描引擎专项测试：规则单测 + 服务生命周期 + HTTP 接口。

覆盖维度
--------
* 规则引擎（纯函数）：14 条规则各自的命中/不命中、级别判定、宽限期、去重互斥、
  投产线「只认显式 ISO 日期、不做周号换算」等关键不变量。
* 扫描服务：幂等（重复扫描不重复建单）、生命周期（命中→已解决→重新命中→未处理）、
  人工忽略不被覆盖、dry_run 不落库、指纹唯一、与直接 SQL 交叉核对。
* HTTP 接口：鉴权、RBAC（PQL 无权扫描）、过滤参数、枚举校验、人工确认、看板联动。

用法::

    cd backend && python alert_test.py

说明
----
* 全部使用**临时库**；演示库 ``backend/data/faurecia_pms.db`` 全程只读。
* 规则单测直接把 ``today`` 注入 ``RuleContext``，不依赖系统时钟，可任意重跑。
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from tests import harness

RESULT = harness.Result("告警扫描引擎测试")

TODAY = date(2026, 10, 13)


def check(name: str, cond: bool, extra: str = "") -> bool:
    return RESULT.check(name, cond, extra)


def expect(name: str, got, want, extra: str = "") -> bool:
    return RESULT.check(name, got == want, extra or f"期望 {want!r}，实得 {got!r}")


# ============================================================
# 测试用轻量对象（规则只需要属性，不需要 ORM 实例）
# ============================================================
def member(role_code: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(role_code=role_code, name=name)


def task(wbs="1.1", name="任务A", status="红", due=None, priority="",
         owner="PDL", start=None, end=None):
    sch = None
    if start is not None or end is not None:
        sch = SimpleNamespace(plan_start=start, plan_end=end)
    return SimpleNamespace(
        wbs_code=wbs, task_name=name, status=status, due_date=due,
        priority=priority, owner_role=owner, schedule=sch,
    )


def gate(code="GR3", name="过程评审", status="进行中", review=None,
         chair="fan.shuling", decisions=None, actions=None):
    return SimpleNamespace(
        code=code, name=name, status=status, review_date=review, chair=chair,
        decisions=decisions or [], actions=actions or [],
    )


def decision(member_name="张三", value="待决策"):
    return SimpleNamespace(member_name=member_name, decision=value)


def action(content="补充DFMEA", status="未闭环", due=None, owner="PDL",
           blocker=False, seq=1):
    return SimpleNamespace(
        content=content, status=status, due_date=due, owner_role=owner,
        is_blocker=blocker, seq_no=seq,
    )


def milestone(code="S3", name="合同签订", status="未开始", due=None, owner="PMC"):
    return SimpleNamespace(code=code, name=name, status=status,
                           due_date=due, owner_role=owner)


def tracker(name="PVT 试生产", status="未开始", window="W24 · 2026-10-01", sort=24):
    return SimpleNamespace(name=name, status=status, window_text=window,
                           sort_order=sort)


def deliverable(name="控制计划", status="未完成", wbs="1.1", owner="PQL", track="project"):
    return SimpleNamespace(name=name, status=status, wbs_code=wbs,
                           owner_role=owner, track=track)


def project(code="FPM-2026", sop=None, ramp=None, overall="绿"):
    return SimpleNamespace(project_code=code, sop_date=sop, ramp_full_date=ramp,
                           overall_status=overall)


def ctx(**kw):
    from app.services.alert_rules import RuleContext

    kw.setdefault("today", TODAY)
    kw.setdefault("members", [member("PDL", "李文博"), member("PMC", "冯德柱")])
    return RuleContext(**kw)


def codes(cands) -> list[str]:
    return [c.rule_code for c in cands]


# ============================================================
# 1. 规则引擎单测
# ============================================================
def _rules_pure() -> None:
    import app.services.alert_rules as R

    RESULT.section("1. 规则引擎（纯函数 / 注入 today）")

    expect("规则引擎导出 RULES 元组", isinstance(R.RULES, tuple), True)
    expect("规则总数 = 14", len(R.RULES), 14)
    expect("规则目录数量与实现一致", len(R.RULE_CATALOG), 14)
    catalog_codes = {r["rule_code"] for r in R.RULE_CATALOG}
    expect("目录 rule_code 唯一", len(catalog_codes), 14)
    check("目录覆盖「未完成/已延期/未建立/待批准/即将到期」五类",
          {"未完成", "已延期", "未建立", "待批准", "即将到期"}
          <= {r["category"] for r in R.RULE_CATALOG})
    check("目录 track 仅含 project / launch",
          {r["track"] for r in R.RULE_CATALOG} <= {"project", "launch"})

    # ---------- 日期解析：只认显式 ISO，绝不换算周号 ----------
    expect("extract_iso_date 解析 'W24 · 2026-12-28'",
           R.extract_iso_date("W24 · 2026-12-28"), date(2026, 12, 28))
    expect("extract_iso_date 对纯周号 'W36' 返回 None（不做周号换算）",
           R.extract_iso_date("W36"), None)
    expect("extract_iso_date(None) 返回 None", R.extract_iso_date(None), None)
    expect("extract_iso_date 忽略非法月日 '2026-13-40'",
           R.extract_iso_date("2026-13-40"), None)

    # ---------- 指纹 ----------
    c = R.make_candidate(
        rule_code="TASK_OVERDUE", title="t", detail="d", severity="中",
        track="project", source_type="task", source_ref="M7.1",
        node_date=TODAY, days_delta=-5,
    )
    expect("指纹格式 rule_code:source_type:source_ref",
           c.fingerprint, "TASK_OVERDUE:task:M7.1")
    check("排序权重：高级别在前", R.sev_sort_order("高", -30) < R.sev_sort_order("中", -30))
    check("排序权重：同级别越超期越前", R.sev_sort_order("中", -30) < R.sev_sort_order("中", -1))
    check("排序权重：已超期排在未超期之前",
          R.sev_sort_order("中", -1) < R.sev_sort_order("中", 3))
    check("排序权重：级别区间不跨级串位",
          R.sev_sort_order("低", -365) > R.sev_sort_order("中", 365))

    # ---------- TASK_OVERDUE ----------
    from datetime import timedelta
    out = R.rule_task_overdue(ctx(tasks=[task(due=TODAY - timedelta(days=5))]))
    expect("TASK_OVERDUE 命中未完成且超期的任务", codes(out), ["TASK_OVERDUE"])
    expect("TASK_OVERDUE days_delta 为负（超期 5 天）", out[0].days_delta, -5)
    expect("TASK_OVERDUE 超期 5 天 → 中", out[0].severity, "中")
    expect("TASK_OVERDUE 节点日期取自任务截止日", out[0].node_date, TODAY - timedelta(days=5))

    out = R.rule_task_overdue(ctx(tasks=[task(due=TODAY - timedelta(days=30))]))
    expect("TASK_OVERDUE 超期 > 7 天 → 高", out[0].severity if out else None, "高")
    out = R.rule_task_overdue(ctx(tasks=[task(due=TODAY - timedelta(days=1), priority="P0")]))
    expect("TASK_OVERDUE P0 优先级 → 高", out[0].severity if out else None, "高")

    expect("TASK_OVERDUE 跳过已完成(绿)任务",
           R.rule_task_overdue(ctx(tasks=[task(status="绿", due=TODAY - timedelta(days=9))])), [])
    expect("TASK_OVERDUE 跳过无截止日期任务",
           R.rule_task_overdue(ctx(tasks=[task(due=None)])), [])
    expect("TASK_OVERDUE 未超期不报",
           R.rule_task_overdue(ctx(tasks=[task(due=TODAY + timedelta(days=3))])), [])
    expect("TASK_OVERDUE 正好今天是节点 → 不报（delta=0 未超期）",
           R.rule_task_overdue(ctx(tasks=[task(due=TODAY)])), [])
    expect("TASK_OVERDUE 宽限期 1 天可豁免超期 1 天",
           R.rule_task_overdue(ctx(grace_days=1,
                                   tasks=[task(due=TODAY - timedelta(days=1))])), [])
    expect("TASK_OVERDUE 宽限期 1 天仍报超期 2 天",
           len(R.rule_task_overdue(ctx(grace_days=1,
                                       tasks=[task(due=TODAY - timedelta(days=2))]))), 1)

    # ---------- TASK_DUE_SOON ----------
    out = R.rule_task_due_soon(ctx(due_soon_days=3, tasks=[task(due=TODAY + timedelta(days=3))]))
    expect("TASK_DUE_SOON 窗口内(剩 3 天)命中", len(out), 1)
    expect("TASK_DUE_SOON 剩 3 天 → 低", out[0].severity if out else None, "低")
    out = R.rule_task_due_soon(ctx(due_soon_days=3, tasks=[task(due=TODAY)]))
    expect("TASK_DUE_SOON 今日到期 → 中", out[0].severity if out else None, "中")
    expect("TASK_DUE_SOON 超出窗口(剩 4 天)不报",
           R.rule_task_due_soon(ctx(due_soon_days=3, tasks=[task(due=TODAY + timedelta(days=4))])), [])
    expect("TASK_DUE_SOON 已超期不报（归 TASK_OVERDUE）",
           R.rule_task_due_soon(ctx(tasks=[task(due=TODAY - timedelta(days=1))])), [])
    expect("TASK_DUE_SOON 跳过已完成任务",
           R.rule_task_due_soon(ctx(tasks=[task(status="绿", due=TODAY)])), [])

    # ---------- TASK_NO_SCHEDULE ----------
    out = R.rule_task_no_schedule(ctx(tasks=[task(start=None, end=None)]))
    expect("TASK_NO_SCHEDULE 缺排期命中", codes(out), ["TASK_NO_SCHEDULE"])
    expect("TASK_NO_SCHEDULE → 低", out[0].severity if out else None, "低")
    expect("TASK_NO_SCHEDULE 有排期不报",
           R.rule_task_no_schedule(ctx(tasks=[task(start="2026-10-01", end="2026-10-20")])), [])

    # ---------- DELIVERABLE_OVERDUE（与 TASK_OVERDUE 互斥） ----------
    overdue_task = task(wbs="1.1", status="红", due=TODAY - timedelta(days=4))
    expect("DELIVERABLE_OVERDUE 与 TASK_OVERDUE 互斥（任务未完成时不重复报）",
           R.rule_deliverable_overdue(ctx(tasks=[overdue_task],
                                          deliverables=[deliverable(wbs="1.1")])), [])
    done_task = task(wbs="1.1", status="绿", due=TODAY - timedelta(days=4))
    out = R.rule_deliverable_overdue(ctx(tasks=[done_task],
                                         deliverables=[deliverable(wbs="1.1")]))
    expect("DELIVERABLE_OVERDUE 任务已完成而交付物未完成 → 命中", codes(out),
           ["DELIVERABLE_OVERDUE"])
    expect("DELIVERABLE_OVERDUE → 中", out[0].severity if out else None, "中")
    expect("DELIVERABLE_OVERDUE 交付物已完成不报",
           R.rule_deliverable_overdue(ctx(
               tasks=[done_task], deliverables=[deliverable(wbs="1.1", status="已完成")])), [])

    # ---------- GATE_OVERDUE / GATE_DUE_SOON / GATE_PENDING_DECISION ----------
    out = R.rule_gate_overdue(ctx(gates=[gate(review=TODAY - timedelta(days=2))]))
    expect("GATE_OVERDUE 未关闭且评审日已过 → 命中", codes(out), ["GATE_OVERDUE"])
    expect("GATE_OVERDUE → 高", out[0].severity if out else None, "高")
    expect("GATE_OVERDUE 已关闭不报",
           R.rule_gate_overdue(ctx(gates=[gate(status="已关闭",
                                               review=TODAY - timedelta(days=2))])), [])
    out = R.rule_gate_due_soon(ctx(due_soon_days=3, gates=[gate(review=TODAY + timedelta(days=2))]))
    expect("GATE_DUE_SOON 评审日临近 → 命中", len(out), 1)
    expect("GATE_DUE_SOON → 中", out[0].severity if out else None, "中")
    out = R.rule_gate_pending_decision(ctx(gates=[
        gate(review=TODAY - timedelta(days=1), decisions=[decision(), decision()])]))
    expect("GATE_PENDING_DECISION 评审日已到仍有未投票 → 命中", codes(out),
           ["GATE_PENDING_DECISION"])
    expect("GATE_PENDING_DECISION → 中", out[0].severity if out else None, "中")
    expect("GATE_PENDING_DECISION 评审日未到不报",
           R.rule_gate_pending_decision(ctx(gates=[
               gate(review=TODAY + timedelta(days=5), decisions=[decision()])])), [])
    expect("GATE_PENDING_DECISION 全部已投票不报",
           R.rule_gate_pending_decision(ctx(gates=[
               gate(review=TODAY - timedelta(days=1),
                    decisions=[decision(value="同意")])])), [])

    # ---------- GATE_ACTION_OVERDUE ----------
    out = R.rule_gate_action_overdue(ctx(gates=[gate(actions=[
        action(due=TODAY - timedelta(days=3), blocker=True)])]))
    expect("GATE_ACTION_OVERDUE 阻断项超期 → 命中", codes(out), ["GATE_ACTION_OVERDUE"])
    expect("GATE_ACTION_OVERDUE 阻断项 → 高", out[0].severity if out else None, "高")
    out = R.rule_gate_action_overdue(ctx(gates=[gate(actions=[
        action(due=TODAY - timedelta(days=3), blocker=False)])]))
    expect("GATE_ACTION_OVERDUE 非阻断项 → 中", out[0].severity if out else None, "中")
    expect("GATE_ACTION_OVERDUE 已闭环不报",
           R.rule_gate_action_overdue(ctx(gates=[gate(actions=[
               action(status="闭环", due=TODAY - timedelta(days=3))])])), [])

    # ---------- 商务里程碑 ----------
    out = R.rule_milestone_overdue(ctx(milestones=[
        milestone(code="S1", status="未开始", due=TODAY - timedelta(days=9))]))
    expect("MILESTONE_OVERDUE 未达成且节点已过 → 命中", codes(out), ["MILESTONE_OVERDUE"])
    expect("MILESTONE_OVERDUE S1 → 高", out[0].severity if out else None, "高")
    out = R.rule_milestone_overdue(ctx(milestones=[
        milestone(code="S3", status="未开始", due=TODAY - timedelta(days=9))]))
    expect("MILESTONE_OVERDUE S3 → 中", out[0].severity if out else None, "中")
    expect("MILESTONE_OVERDUE 已完成不报",
           R.rule_milestone_overdue(ctx(milestones=[
               milestone(status="已完成", due=TODAY - timedelta(days=9))])), [])
    expect("MILESTONE_DUE_SOON 节点临近未达成 → 命中",
           len(R.rule_milestone_due_soon(ctx(due_soon_days=3, milestones=[
               milestone(due=TODAY + timedelta(days=2))]))), 1)

    out = R.rule_milestone_not_started(ctx(milestones=[milestone(status="未开始", due=None)]))
    expect("MILESTONE_NOT_STARTED 缺节点日期 → 命中", codes(out), ["MILESTONE_NOT_STARTED"])
    expect("MILESTONE_NOT_STARTED 缺日期 → 低", out[0].severity if out else None, "低")
    check("MILESTONE_NOT_STARTED 缺日期文案含「未建立」",
          "未建立" in (out[0].title if out else ""), out[0].title if out else "")
    expect("MILESTONE_NOT_STARTED 节点临近未启动 → 命中",
           len(R.rule_milestone_not_started(ctx(milestones=[
               milestone(status="未开始", due=TODAY + timedelta(days=10))]))), 1)
    expect("MILESTONE_NOT_STARTED 已超期不重复报（与 MILESTONE_OVERDUE 互斥）",
           R.rule_milestone_not_started(ctx(milestones=[
               milestone(status="未开始", due=TODAY - timedelta(days=3))])), [])

    # ---------- 投产线 ----------
    out = R.rule_launch_node_overdue(ctx(trackers=[tracker(window="W24 · 2026-10-01")]))
    expect("LAUNCH_NODE_OVERDUE 从 window_text 解析 ISO 日期并命中", codes(out),
           ["LAUNCH_NODE_OVERDUE"])
    expect("LAUNCH_NODE_OVERDUE → 高", out[0].severity if out else None, "高")
    expect("LAUNCH_NODE_OVERDUE 无 ISO 日期（仅周号）不报",
           R.rule_launch_node_overdue(ctx(trackers=[tracker(window="W36")])), [])
    expect("LAUNCH_NODE_OVERDUE 已完成不报",
           R.rule_launch_node_overdue(ctx(trackers=[
               tracker(status="已完成", window="W24 · 2026-10-01")])), [])
    expect("LAUNCH_NODE_DUE_SOON 节点临近 → 命中",
           len(R.rule_launch_node_due_soon(ctx(due_soon_days=3, trackers=[
               tracker(window="W25 · 2026-10-15")]))), 1)

    # ---------- 项目级关键节点 ----------
    expect("PROJECT_KEYNODE 绿色项目的 SOP 节点不报",
           R.rule_project_keynode(ctx(project=project(
               sop=TODAY - timedelta(days=30), overall="绿"))), [])
    out = R.rule_project_keynode(ctx(project=project(
        ramp=TODAY - timedelta(days=5), overall="绿")))
    expect("PROJECT_KEYNODE 满产爬坡节点超期 → 命中", codes(out), ["PROJECT_KEYNODE"])
    expect("PROJECT_KEYNODE 超期 → 高", out[0].severity if out else None, "高")
    out = R.rule_project_keynode(ctx(project=project(
        sop=TODAY - timedelta(days=3), overall="红")))
    expect("PROJECT_KEYNODE 非绿项目 SOP 超期 → 命中", len(out), 1)
    expect("PROJECT_KEYNODE 项目为空不报", R.rule_project_keynode(ctx()), [])

    # ---------- 空上下文 ----------
    empty = ctx()
    total = sum(len(fn(empty)) for fn in R.RULES)
    expect("空上下文下全部规则 0 命中", total, 0)


# ============================================================
# 2. 扫描服务（临时库）
# ============================================================
def _sql(path: Path, query: str, args: tuple = ()) -> list[sqlite3.Row]:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        return con.execute(query, args).fetchall()
    finally:
        con.close()


def _service(db_path: Path) -> int:
    import importlib

    # 不直接用 app.db.session.SessionLocal：那是模块级单例，绑定的是「首次 import 时」
    # 的 DATABASE_URL。在 run_all.py 里本套件排在冒烟/边界之后，此时该单例可能仍指向
    # 别的套件已删除的临时库，导致 sqlite3.OperationalError: unable to open database
    # file。这里为临时库单独建 engine，使本套件可以独立重跑、也可任意顺序执行。
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.db import models  # noqa: F401  注册模型
    from app.db.session import Base  # noqa: F401  确保元数据完整
    from app.services.alert_rules import is_overdue

    svc_mod = importlib.import_module("app.services.alert_service")
    AlertScanService = svc_mod.AlertScanService

    RESULT.section("2. 扫描服务：幂等 / 生命周期 / 人工介入优先")

    engine = create_engine(
        f"sqlite+pysqlite:///{Path(db_path).resolve()}",
        echo=False, future=True,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    db = Session()
    try:
        svc = AlertScanService(db)
        first = svc.scan(today=TODAY)
        expect("扫描覆盖默认项目", first.project_ids, [1])
        check("首次扫描建立告警", first.created > 0, f"created={first.created}")
        check("首次扫描无已解决项", first.resolved == 0, f"resolved={first.resolved}")
        expect("total_active 等于新建数量", first.total_active, first.created)
        check("by_severity 仅含 高/中/低",
              set(first.by_severity) <= {"高", "中", "低"}, str(first.by_severity))

        rows = _sql(db_path, "SELECT * FROM alert_items WHERE status != '已解决'")
        check("落库告警均带 rule_code", all(r["rule_code"] for r in rows))
        check("落库告警均带 fingerprint", all(r["fingerprint"] for r in rows))
        fps = [r["fingerprint"] for r in rows]
        expect("指纹在库内唯一", len(set(fps)), len(fps))
        check("legacy（无 rule_code）行已被清理",
              not _sql(db_path, "SELECT 1 FROM alert_items WHERE rule_code IS NULL"))
        check("级别取值已规范为 高/中/低",
              {r["severity"] for r in rows} <= {"高", "中", "低"},
              str({r["severity"] for r in rows}))

        # 排序权重与实际超期天数一致
        bad = [r["fingerprint"] for r in rows
               if r["days_delta"] is not None and r["rule_code"].endswith("_OVERDUE")
               and r["days_delta"] >= 0 and r["rule_code"] != "PROJECT_KEYNODE"]
        check("所有 *_OVERDUE 规则的 days_delta 为负", not bad, str(bad[:3]))

        # ---------- 幂等 ----------
        second = svc.scan(today=TODAY)
        expect("二次扫描不新建告警", second.created, 0)
        expect("二次扫描无新增已解决", second.resolved, 0)
        expect("二次扫描无重开", second.reopened, 0)
        expect("二次扫描 updated = 有效告警数", second.updated, second.total_active)
        expect("二次扫描 total_active 不变", second.total_active, first.total_active)

        # ---------- dry_run ----------
        before = _sql(db_path, "SELECT COUNT(*) AS n FROM alert_items")[0]["n"]
        dry = svc.scan(today=TODAY, dry_run=True)
        after = _sql(db_path, "SELECT COUNT(*) AS n FROM alert_items")[0]["n"]
        expect("dry_run 不落库", after, before)
        expect("dry_run 统计与实跑一致（created=0）", dry.created, 0)
        expect("dry_run 报告 total_active=0（未写库故不统计）", dry.total_active, 0)

        # ---------- 生命周期：命中 → 已解决 → 重新命中 ----------
        row = _sql(db_path,
                   "SELECT * FROM alert_items WHERE rule_code='TASK_OVERDUE' "
                   "AND status='未处理' ORDER BY id LIMIT 1")
        check("存在未处理的 TASK_OVERDUE 告警用于生命周期验证", bool(row))
        if row:
            alert = db.get(svc_mod.AlertItem, row[0]["id"])
            wbs = row[0]["source_ref"]
            from sqlalchemy import select as sa_select

            from app.db.models import Task

            tk = db.scalars(sa_select(Task).where(Task.wbs_code == wbs)).first()
            check("按 source_ref 能定位到任务", tk is not None, wbs)
            saved_status = tk.status
            tk.status = "绿"
            db.commit()

            s3 = svc.scan(today=TODAY)
            db.refresh(alert)
            check("任务完成后对应告警自动置为已解决",
                  alert.status == "已解决", f"status={alert.status}")
            check("已解决计数 > 0", s3.resolved > 0, f"resolved={s3.resolved}")
            check("已解决时间已记录", alert.resolved_at is not None)

            tk.status = saved_status
            db.commit()
            s4 = svc.scan(today=TODAY)
            db.refresh(alert)
            expect("任务恢复未完成后告警重新打开", alert.status, "未处理")
            check("重开计数 > 0", s4.reopened > 0, f"reopened={s4.reopened}")
            expect("重开后 resolved_at 清空", alert.resolved_at, None)

        # ---------- 人工忽略优先 ----------
        target = _sql(db_path,
                      "SELECT id FROM alert_items WHERE status='未处理' "
                      "AND rule_code IS NOT NULL ORDER BY id LIMIT 1")[0]["id"]
        acked = svc.acknowledge(target, status="已忽略", operator="alert_test")
        expect("acknowledge 设置为已忽略", acked.status, "已忽略")
        s5 = svc.scan(today=TODAY)
        again = db.get(svc_mod.AlertItem, target)
        expect("重新扫描不覆盖人工「已忽略」", again.status, "已忽略")
        check("被忽略的告警仍计入 updated（视作仍命中）", s5.updated > 0)
        summary = svc.summary(1)
        expect("summary 中 ignored = 1", summary["ignored"], 1)
        expect("summary 的 open + ignored + resolved = 总量",
              summary["open"] + summary["ignored"] + summary["resolved"],
              summary["active"] + summary["resolved"])

        # ---------- 边界 ----------
        from app.core.errors import NotFoundError, ValidationError

        try:
            svc.acknowledge(target, status="乱码", operator="alert_test")
            check("非法状态应抛 ValidationError", False, "未抛异常")
        except ValidationError:
            check("非法状态抛 ValidationError", True)
        try:
            svc.acknowledge(999999, status="已忽略", operator="alert_test")
            check("不存在告警应抛 NotFoundError", False, "未抛异常")
        except NotFoundError:
            check("不存在告警抛 NotFoundError", True)

        empty = svc.scan(project_id=999999, today=TODAY)
        expect("不存在的项目扫描返回空结果", empty.project_ids, [])

        # ---------- 与直接 SQL 交叉核对 ----------
        grace = svc.settings.alert_overdue_grace_days
        n_overdue = _sql(db_path,
                         "SELECT COUNT(*) AS n FROM alert_items "
                         "WHERE rule_code='TASK_OVERDUE' AND status != '已解决'")[0]["n"]
        raw = _sql(db_path, "SELECT status, due_date FROM tasks")
        cross_ctx = svc.build_context(svc.projects.get(1), TODAY)
        expected = sum(
            1 for r in raw
            if r["status"] != "绿" and r["due_date"] is not None
            and is_overdue(date.fromisoformat(str(r["due_date"])[:10]), cross_ctx) is not None
        )
        expect("TASK_OVERDUE 数量与直接 SQL 复核一致", n_overdue, expected)
        check("宽限期取自配置且为 0（测试环境）", grace == 0, f"grace={grace}")

        # ---------- 去重 ----------
        cands = svc.evaluate(cross_ctx)
        cfps = [c.fingerprint for c in cands]
        expect("evaluate 输出指纹唯一", len(set(cfps)), len(cfps))
        check("evaluate 结果按排序权重升序",
              all(cands[i].sort_order <= cands[i + 1].sort_order
                  for i in range(len(cands) - 1)))
        check("evaluate 命中数 ≥ 有效告警数",
              len(cands) >= len(_sql(db_path,
                                     "SELECT 1 FROM alert_items WHERE status != '已解决'")),
              f"candidates={len(cands)}")
    finally:
        db.close()
        engine.dispose()
    return 0


# ============================================================
# 3. HTTP 接口
# ============================================================
def _api(base: str) -> None:
    RESULT.section("3. 告警 HTTP 接口：鉴权 / RBAC / 过滤 / 人工确认")

    pm = harness.login(base, "fan.shuling", "Faurecia@2026")
    pql = harness.login(base, "zhao.yaqin", "Faurecia@2026")
    check("PM 登录成功", bool(pm))

    st, body = harness.http(base, "GET", "/api/v1/alerts")
    expect("未带令牌访问告警返回 401", st, 401)

    st, body = harness.http(base, "GET", "/api/v1/alerts", token=pm)
    expect("GET /alerts 返回 200", st, 200)
    check("响应含 items 与 total", "items" in body and "total" in body)
    check("默认过滤不含已解决项",
          all(i["status"] != "已解决" for i in body["items"]))
    total_default = body["total"]

    st, body = harness.http(base, "GET", "/api/v1/alerts?include_resolved=true", token=pm)
    expect("include_resolved=true 返回 200", st, 200)
    check("含已解决时总数不少于默认", body["total"] >= total_default,
          f"{body['total']} vs {total_default}")

    st, body = harness.http(base, "GET", f"/api/v1/alerts?severity={quote('高')}", token=pm)
    expect("按级别过滤返回 200", st, 200)
    check("过滤后全部为高", all(i["severity"] == "高" for i in body["items"]),
          str([i["severity"] for i in body["items"]][:5]))
    st, _ = harness.http(base, "GET", f"/api/v1/alerts?severity={quote('蓝')}", token=pm)
    expect("非法级别枚举返回 422", st, 422)

    st, body = harness.http(base, "GET", "/api/v1/alerts?track=launch", token=pm)
    expect("按线别过滤返回 200", st, 200)
    check("过滤后全部为投产线", all(i["track"] == "launch" for i in body["items"]))

    st, body = harness.http(base, "GET", "/api/v1/alerts?limit=3&offset=0", token=pm)
    expect("分页 limit=3 生效", len(body["items"]), min(3, total_default))
    if total_default > 3:
        st, body2 = harness.http(base, "GET", "/api/v1/alerts?limit=3&offset=3", token=pm)
        check("分页 offset 生效", body2["items"][0]["id"] != body["items"][0]["id"])
    st, _ = harness.http(base, "GET", "/api/v1/alerts?limit=0", token=pm)
    expect("limit 越界返回 422", st, 422)

    st, body = harness.http(base, "GET", "/api/v1/alerts/summary", token=pm)
    expect("GET /alerts/summary 返回 200", st, 200)
    check("summary 含 active/open/ignored/resolved",
          {"active", "open", "ignored", "resolved"} <= set(body))

    st, body = harness.http(base, "GET", "/api/v1/alerts/rules", token=pm)
    expect("GET /alerts/rules 返回 200", st, 200)
    expect("规则清单 14 条", len(body["items"]), 14)
    check("规则条目字段完整",
          all({"rule_code", "label", "category", "track", "description"} <= set(r)
              for r in body["items"]))

    # ---------- 手动扫描 ----------
    st, body = harness.http(base, "POST", "/api/v1/alerts/scan", token=pm, body={})
    expect("PM 手动扫描返回 200", st, 200)
    check("扫描结果字段完整",
          {"created", "updated", "resolved", "reopened", "total_active",
           "by_severity", "scanned_at", "project_ids"} <= set(body),
          str(sorted(body)))
    st, body2 = harness.http(base, "POST", "/api/v1/alerts/scan", token=pm, body={})
    expect("重复手动扫描不新建告警", body2["created"], 0)
    expect("重复手动扫描 total_active 稳定", body2["total_active"], body["total_active"])

    st, _ = harness.http(base, "POST", "/api/v1/alerts/scan", token=pql, body={})
    expect("PQL 无 alert:scan 权限返回 403", st, 403)

    # ---------- 人工确认 ----------
    st, listing = harness.http(base, "GET", "/api/v1/alerts", token=pm)
    aid = listing["items"][0]["id"]
    st, body = harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                            token=pm, body={"status": "已忽略"})
    expect("PM 可人工确认告警", st, 200)
    expect("确认后状态为已忽略", body["status"], "已忽略")
    st, body = harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                            token=pm, body={"status": "未处理"})
    expect("可恢复为未处理", body["status"] if st == 200 else st, "未处理")

    st, _ = harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                         token=pql, body={"status": "已忽略"})
    expect("PQL 有 alert:ack 权限返回 200", st, 200)
    harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                 token=pm, body={"status": "未处理"})

    # ---------- 已解决项的默认/显式可见性 ----------
    harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                 token=pm, body={"status": "已解决"})
    st, default_list = harness.http(base, "GET", "/api/v1/alerts", token=pm)
    expect("默认列表隐藏已解决项",
           any(i["id"] == aid for i in default_list["items"]), False)
    st, full_list = harness.http(base, "GET", "/api/v1/alerts?include_resolved=true", token=pm)
    check("include_resolved=true 时可见已解决项",
          any(i["id"] == aid and i["status"] == "已解决" for i in full_list["items"]))
    check("已解决项带 resolved_at 时间戳",
          all(i["resolved_at"] for i in full_list["items"] if i["status"] == "已解决"))
    harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                 token=pm, body={"status": "未处理"})

    st, _ = harness.http(base, "POST", f"/api/v1/alerts/{aid}/ack",
                         token=pm, body={"status": "乱码"})
    expect("非法状态返回 422", st, 422)
    st, _ = harness.http(base, "POST", "/api/v1/alerts/999999/ack",
                         token=pm, body={"status": "已忽略"})
    expect("不存在告警返回 404", st, 404)

    # ---------- 看板联动 ----------
    st, dash = harness.http(base, "GET", "/api/v1/project/dashboard", token=pm)
    expect("看板返回 200", st, 200)
    check("看板含 alerts 字段", isinstance(dash.get("alerts"), list))
    check("看板告警均非已解决",
          all(a.get("status") != "已解决" for a in dash.get("alerts", [])))
    check("看板告警带级别与节点信息",
          all({"severity", "level", "status", "rule_code"} <= set(a)
              for a in dash.get("alerts", [])),
          str(dash.get("alerts", [])[:1]))
    _, summ = harness.http(base, "GET", "/api/v1/alerts/summary", token=pm)
    check("看板告警数等于 summary.active",
          len(dash.get("alerts", [])) == summ["active"],
          f"{len(dash.get('alerts', []))} vs {summ['active']}")


# ============================================================
def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="pms-alert-"))
    db_path = tmpdir / "alert.db"
    try:
        fixture = harness.load_fixture() if harness.CANONICAL_FIXTURE.exists() else None
        harness.build_db(db_path, fixture)
        # 清空告警表，让扫描服务从「零告警」开始，便于验证新建/幂等/生命周期
        con = sqlite3.connect(str(db_path))
        con.execute("DELETE FROM alert_items")
        con.commit()
        con.close()
        print(f"临时库：{db_path}")

        _rules_pure()
        _service(db_path)

        with harness.TestServer(db_path=db_path) as srv:
            _api(srv.base)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return RESULT.summary()


if __name__ == "__main__":
    raise SystemExit(main())
