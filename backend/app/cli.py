"""命令行工具：初始化数据库、写入基础数据与演示数据。

用法::

    python -m app.cli init-db          # 建表（开发/测试，生产用 alembic）
    python -m app.cli seed             # 写入租户、角色、账号与基础资料
    python -m app.cli seed --demo      # 额外写入演示工单与报工
    python -m app.cli reset --yes      # 删除所有表后重建（危险）

设计：CLI 只做"编排"，能复用 service 的一律复用，保证与线上一致；
仅账号口令（鉴权相关）为方便初始化而直接落库。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
from typing import Any

from sqlalchemy import func, select

import app.models  # noqa: F401  注册全部表
from app.core.config import settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import dispose_engine, get_engine, get_session_factory
from app.models.base import Base
from app.models.master import (
    Bom,
    BomLine,
    Customer,
    DefectItem,
    Employee,
    Location,
    PayScheme,
    Process,
    Product,
    Route,
    RouteStep,
    Supplier,
    Unit,
    Warehouse,
)
from app.models.org import Role, Team
from app.services.onboarding_service import (
    ensure_anomaly_rules,
    ensure_dept,
    ensure_features,
    ensure_ip_rules,
    ensure_notification_channels,
    ensure_notification_rules,
    ensure_role,
    ensure_subscription,
    ensure_tenant,
    ensure_user,
    grant,
)
from app.services.system_service import PERMISSION_CATALOG
# 以下五个名字是为兼容旧引用（``from app.cli import ROLE_SPECS`` 等）而保留的再导出：
# 真正的事实源在 ``app.services.tenant_specs``。
from app.services.tenant_specs import (  # noqa: F401
    FEATURE_SPECS,
    NOTIFY_SPECS,
    ROLE_PERMISSIONS,
    ROLE_SPECS,
    TENANT_PROFILE,
)

TENANT_CODE = "F001"
ADMIN_ACCOUNT = "admin"
ADMIN_PASSWORD = "Admin@123"

#: 角色规格与权限矩阵统一来自 ``app.services.tenant_specs``：
#: CLI 播种与自助开户写出的角色/权限必须完全一致，所以这里不再保留第二份副本。
#: （``ROLE_SPECS`` / ``ROLE_PERMISSIONS`` 由文件头的 import 提供）

UNIT_SPECS = [
    ("PCS", "件", "COUNT", 1, 0),
    ("KG", "千克", "WEIGHT", 1, 3),
    ("M", "米", "LENGTH", 1, 2),
]

PROCESS_SPECS = [
    ("OP10", "下料", "CUT", 30, "PIECE"),
    ("OP20", "焊接", "WELD", 45, "PIECE"),
    ("OP30", "打磨", "POLISH", 20, "PIECE"),
]

PRODUCT_SPECS = [
    ("P001", "金属外壳", "T2.0×200", "PCS", "FINISHED", 20),
    ("P002", "密封圈", "Φ50", "PCS", "FINISHED", 100),
    ("M001", "冷轧钢板", "T2.0", "KG", "MATERIAL", 500),
]
PYD = dt.datetime


def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


async def _scalar(session, stmt) -> Any:
    return (await session.execute(stmt.limit(1))).scalars().first()


# ---- 幂等写入器：实现在 ``app.services.onboarding_service`` ----
# CLI 播种与自助开户必须写出一模一样的东西，因此两者共用同一份实现；
# 这里保留旧名字作为别名，``cmd_seed`` 的内容不需要改动。
_ensure_tenant = ensure_tenant
_ensure_dept = ensure_dept
_ensure_role = ensure_role
_grant = grant
_ensure_user = ensure_user


async def _ensure_unit(session, tenant_id: int, code: str, name: str, dim: str,
                       places: int) -> Unit:
    unit = await _scalar(session, select(Unit).where(Unit.tenant_id == tenant_id,
                                                     Unit.code == code))
    if unit is None:
        unit = Unit(tenant_id=tenant_id, code=code, name=name, dimension=dim,
                    decimal_places=places, is_base=1, status="ACTIVE")
        session.add(unit)
        await session.flush()
    return unit


async def _ensure_warehouse(session, tenant_id: int, code: str, name: str,
                            wtype: str, dept_id: int | None) -> Warehouse:
    wh = await _scalar(session, select(Warehouse).where(
        Warehouse.tenant_id == tenant_id, Warehouse.code == code))
    if wh is None:
        wh = Warehouse(tenant_id=tenant_id, code=code, name=name, type=wtype,
                       dept_id=dept_id, status="ACTIVE")
        session.add(wh)
        await session.flush()
    return wh


async def _ensure_location(session, tenant_id: int, warehouse_id: int, code: str,
                           name: str) -> Location:
    loc = await _scalar(session, select(Location).where(
        Location.tenant_id == tenant_id, Location.warehouse_id == warehouse_id,
        Location.code == code))
    if loc is None:
        loc = Location(tenant_id=tenant_id, warehouse_id=warehouse_id, code=code,
                       name=name, status="ACTIVE")
        session.add(loc)
        await session.flush()
    return loc


async def _ensure_process(session, tenant_id: int, code: str, name: str,
                          category: str, minutes: int, pricing: str) -> Process:
    proc = await _scalar(session, select(Process).where(
        Process.tenant_id == tenant_id, Process.code == code))
    if proc is None:
        proc = Process(tenant_id=tenant_id, code=code, name=name, category=category,
                       pricing_type=pricing, standard_minutes=minutes,
                       require_approve=0, allow_over_report=1, status="ACTIVE")
        session.add(proc)
        await session.flush()
    return proc


async def _ensure_product(session, tenant_id: int, code: str, name: str, spec: str,
                          unit: Unit, ptype: str, safety: int) -> Product:
    product = await _scalar(session, select(Product).where(
        Product.tenant_id == tenant_id, Product.code == code))
    if product is None:
        product = Product(tenant_id=tenant_id, code=code, name=name, spec=spec,
                          category=ptype, unit_id=unit.id, unit_name=unit.name,
                          product_type=ptype, trace_mode="BATCH",
                          safety_stock=safety, standard_cost=10, status="ACTIVE")
        session.add(product)
        await session.flush()
    return product


async def _ensure_partner(session, model, tenant_id: int, code: str, name: str,
                          **extra) -> Any:
    row = await _scalar(session, select(model).where(model.tenant_id == tenant_id,
                                                     model.code == code))
    if row is None:
        row = model(tenant_id=tenant_id, code=code, name=name, status="ACTIVE",
                    **extra)
        session.add(row)
        await session.flush()
    return row


async def _ensure_employee(session, tenant_id: int, employee_no: str, name: str,
                           dept_id: int, position: str) -> Employee:
    emp = await _scalar(session, select(Employee).where(
        Employee.tenant_id == tenant_id, Employee.employee_no == employee_no))
    if emp is None:
        emp = Employee(tenant_id=tenant_id, employee_no=employee_no, name=name,
                       dept_id=dept_id, position=position, pay_type="PIECE",
                       entry_date=_now().date(), status="ACTIVE")
        session.add(emp)
        await session.flush()
    return emp


async def cmd_init_db(*, drop: bool = False) -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        if drop:
            await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    print(f"[init-db] {len(Base.metadata.tables)} 张表就绪")


_ensure_subscription = ensure_subscription

#: 功能开关规格来自 ``app.services.tenant_specs.FEATURE_SPECS``（与自助开户同源）

#: 行业能力矩阵（行业编码 → 行业名 → [(功能编码, 默认开, 必选)]）
INDUSTRY_MATRIX: dict[str, tuple[str, tuple[tuple[str, int, int], ...]]] = {
    "METAL": ("五金机加工", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("QUALITY", 1, 0), ("REPORT", 1, 1), ("BATCH", 1, 0),
        ("MULTI_UNIT", 1, 0), ("REWORK", 1, 0), ("PARALLEL_ROUTE", 0, 0),
    )),
    "PLASTIC": ("注塑", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("QUALITY", 1, 1), ("REPORT", 1, 1), ("BATCH", 1, 1),
        ("MULTI_UNIT", 1, 0), ("FORMULA_BOM", 1, 0),
    )),
    "GARMENT": ("服装纺织", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("REPORT", 1, 1), ("SERIAL", 0, 0), ("PAY_DSL", 1, 0),
        ("PARALLEL_ROUTE", 1, 0),
    )),
    "ELECTRON": ("电子装配", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("QUALITY", 1, 1), ("REPORT", 1, 1), ("SERIAL", 1, 1),
        ("BATCH", 1, 1), ("EXPIRY", 1, 0),
    )),
    "FOOD": ("食品饮料", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("QUALITY", 1, 1), ("REPORT", 1, 1), ("BATCH", 1, 1),
        ("EXPIRY", 1, 1), ("MULTI_UNIT", 1, 0),
    )),
    "CHEMICAL": ("化工", (
        ("PRODUCTION", 1, 1), ("MASTER_DATA", 1, 1), ("STOCK", 1, 1),
        ("QUALITY", 1, 1), ("REPORT", 1, 1), ("BATCH", 1, 1),
        ("EXPIRY", 1, 0), ("FORMULA_BOM", 1, 1), ("MULTI_UNIT", 1, 1),
    )),
}

#: 通知场景规格来自 ``app.services.tenant_specs.NOTIFY_SPECS``（与自助开户同源）

_ensure_features = ensure_features


async def _ensure_industry_matrix(session) -> None:
    """行业能力矩阵全局种子（不区分租户）。"""

    from app.models.platform import IndustryMatrix

    existing = {
        (row.industry_code, row.feature_code)
        for row in (await session.execute(select(IndustryMatrix))).scalars().all()
    }
    for industry_code, (industry_name, features) in INDUSTRY_MATRIX.items():
        for sort_no, (feature_code, default_enabled, required) in enumerate(features, 1):
            if (industry_code, feature_code) in existing:
                continue
            session.add(IndustryMatrix(
                industry_code=industry_code, industry_name=industry_name,
                feature_code=feature_code, default_enabled=default_enabled,
                required=required, sort_no=sort_no,
            ))
    await session.flush()


_ensure_notification_rules = ensure_notification_rules
_ensure_anomaly_rules = ensure_anomaly_rules
_ensure_notification_channels = ensure_notification_channels
_ensure_ip_rules = ensure_ip_rules


async def cmd_seed(*, with_demo: bool = False, tenant_code: str = TENANT_CODE,
                   tenant_name: str | None = None) -> None:
    factory = get_session_factory()
    async with factory() as session:
        tenant = await _ensure_tenant(session, tenant_code, tenant_name)
        tid = tenant.id
        token = set_ctx(RequestContext(tenant_id=tid, user_id=None, device="CLI",
                                       trace_id="cli-seed", is_admin=True))
        try:
            plant = await _ensure_dept(session, tid, "D01", "工厂")
            prod_dept = await _ensure_dept(session, tid, "D0101", "生产部", plant.id)
            wh_dept = await _ensure_dept(session, tid, "D0102", "仓储部", plant.id)
            qc_dept = await _ensure_dept(session, tid, "D0103", "质检部", plant.id)
            team = await _scalar(session, select(Team).where(
                Team.tenant_id == tid, Team.code == "T01"))
            if team is None:
                team = Team(tenant_id=tid, code="T01", name="一号班组",
                            dept_id=prod_dept.id, status="ACTIVE")
                session.add(team)
                await session.flush()

            # ---- 角色与权限 ----
            roles: dict[str, Role] = {}
            for code, name, is_admin in ROLE_SPECS:
                role = await _ensure_role(session, tid, code, name, is_admin)
                roles[code] = role
            await _grant(session, tid, roles["R1"],
                         {m: v["actions"] for m, v in PERMISSION_CATALOG.items()})
            for code, spec in ROLE_PERMISSIONS.items():
                await _grant(session, tid, roles[code], spec)

            # ---- 基础资料 ----
            units = {u[0]: await _ensure_unit(session, tid, u[0], u[1], u[2], u[4])
                     for u in UNIT_SPECS}
            raw_wh = await _ensure_warehouse(session, tid, "WH01", "原料仓", "RAW",
                                             wh_dept.id)
            fin_wh = await _ensure_warehouse(session, tid, "WH02", "成品仓", "FINISHED",
                                             wh_dept.id)
            await _ensure_location(session, tid, raw_wh.id, "A-01", "A区01货位")
            await _ensure_location(session, tid, fin_wh.id, "B-01", "B区01货位")

            await _ensure_partner(session, Customer, tid, "C001", "华东机械",
                                  contact="刘经理", phone="13900000001")
            await _ensure_partner(session, Supplier, tid, "S001", "宝钢贸易",
                                  contact="陈经理", phone="13900000002")
            await _ensure_partner(session, DefectItem, tid, "D01", "尺寸超差",
                                  category="PROCESS", responsibility="WORKER",
                                  deduct="1.00")
            await _ensure_partner(session, DefectItem, tid, "D02", "外观划伤",
                                  category="PROCESS", responsibility="WORKER",
                                  deduct="0.50")

            processes = {}
            for code, name, cat, minutes, pricing in PROCESS_SPECS:
                processes[code] = await _ensure_process(session, tid, code, name, cat,
                                                        minutes, pricing)

            p1 = await _ensure_product(session, tid, "P001", "金属外壳", "T2.0×200",
                                       units["PCS"], "FINISHED", 20)
            p2 = await _ensure_product(session, tid, "P002", "密封圈", "Φ50",
                                       units["PCS"], "FINISHED", 100)
            m1 = await _ensure_product(session, tid, "M001", "冷轧钢板", "T2.0",
                                       units["KG"], "MATERIAL", 500)

            route = await _scalar(session, select(Route).where(
                Route.tenant_id == tid, Route.code == "RT-P001"))
            if route is None:
                route = Route(tenant_id=tid, code="RT-P001", name="金属外壳标准工艺",
                              product_id=p1.id, version_no="V1", is_default=1,
                              status="ACTIVE")
                session.add(route)
                await session.flush()
                for seq, code in enumerate(("OP10", "OP20", "OP30"), start=1):
                    session.add(RouteStep(tenant_id=tid, route_id=route.id, seq=seq,
                                          process_id=processes[code].id,
                                          process_name=processes[code].name,
                                          plan_factor=1, is_key=1 if seq == 2 else 0,
                                          is_last=1 if seq == 3 else 0))
                p1.default_route_id = route.id
                await session.flush()

            bom = await _scalar(session, select(Bom).where(
                Bom.tenant_id == tid, Bom.code == "BOM-P001"))
            if bom is None:
                bom = Bom(tenant_id=tid, code="BOM-P001", product_id=p1.id,
                          version_no="V1", base_qty=1, unit_id=units["PCS"].id,
                          is_default=1, status="ACTIVE")
                session.add(bom)
                await session.flush()
                session.add(BomLine(tenant_id=tid, bom_id=bom.id, seq=1,
                                    material_id=m1.id, qty=2.5,
                                    unit_id=units["KG"].id, loss_rate=0.02,
                                    warehouse_id=raw_wh.id))
                await session.flush()
                p1.default_warehouse_id = fin_wh.id

            scheme = await _scalar(session, select(PayScheme).where(
                PayScheme.tenant_id == tid, PayScheme.code == "PS-PIECE"))
            if scheme is None:
                session.add(PayScheme(tenant_id=tid, code="PS-PIECE", name="计件工资",
                                      template="PIECE", metric="QTY",
                                      unit_price=1.5, defect_pricing="DEDUCT",
                                      priority=10, status="ACTIVE"))
                await session.flush()

            # ---- 员工与账号 ----
            e1 = await _ensure_employee(session, tid, "E001", "张三", prod_dept.id, "操作工")
            e2 = await _ensure_employee(session, tid, "E002", "李四", prod_dept.id, "班组长")
            e3 = await _ensure_employee(session, tid, "E003", "王五", qc_dept.id, "质检员")

            await _ensure_user(session, tid, ADMIN_ACCOUNT, "系统管理员", roles["R1"],
                               identity="ADMIN", password=ADMIN_PASSWORD)
            await _ensure_user(session, tid, "planner", "李四", roles["R2"],
                               identity="MANAGER", password="Aa123456",
                               employee_no="E002", employee_id=e2.id,
                               dept_id=prod_dept.id, team_id=team.id)
            await _ensure_user(session, tid, "worker", "张三", roles["R3"],
                               password="Aa123456", employee_no="E001",
                               employee_id=e1.id, dept_id=prod_dept.id,
                               team_id=team.id)
            await _ensure_user(session, tid, "keeper", "赵六", roles["R4"],
                               password="Aa123456", dept_id=wh_dept.id)
            await _ensure_user(session, tid, "qc", "王五", roles["R5"],
                               password="Aa123456", employee_no="E003",
                               employee_id=e3.id, dept_id=qc_dept.id)
            await _ensure_user(session, tid, "finance", "孙七", roles["R6"],
                               password="Aa123456")

            # ---- 订阅、功能开关、通知规则、IP 规则 ----
            await _ensure_subscription(session, tid)
            await _ensure_features(session, tid)
            await _ensure_industry_matrix(session)
            await _ensure_notification_rules(session, tid)
            await _ensure_notification_channels(session, tid)
            await _ensure_ip_rules(session, tid)
            await _ensure_anomaly_rules(session, tid)

            if with_demo:
                await _seed_demo(session, tid, p1, p2, e1.id,
                                 raw_warehouse_id=raw_wh.id,
                                 finished_warehouse_id=fin_wh.id,
                                 qc_employee_id=e3.id, qc_employee_name=e3.name)
            await session.commit()
            print(f"[seed] 租户 {tenant.code}（{tenant.name}）基础数据就绪"
                  f"（账号 {ADMIN_ACCOUNT}/{ADMIN_PASSWORD}）")
        finally:
            reset_ctx(token)
    await dispose_engine()


async def _seed_demo(session, tenant_id: int, p1: Product, p2: Product,
                     employee_id: int, *, raw_warehouse_id: int | None = None,
                     finished_warehouse_id: int | None = None,
                     qc_employee_id: int | None = None,
                     qc_employee_name: str = "王五") -> None:
    """演示工单与报工（幂等：已存在则跳过）。"""
    from app.models.work_order import WorkOrder, WorkOrderTask
    from app.services.demo_qc import seed_quality_device
    from app.services.task_service import TaskService
    from app.services.work_order_service import WorkOrderService
    from app.services.work_report_service import WorkReportService

    async def _seed_qc() -> None:
        await seed_quality_device(
            session,
            tenant_id=tenant_id,
            raw_warehouse_id=raw_warehouse_id,
            finished_warehouse_id=finished_warehouse_id,
            qc_employee_id=qc_employee_id,
            qc_employee_name=qc_employee_name,
        )

    existing = await _scalar(session, select(func.count(WorkOrder.id)).where(
        WorkOrder.tenant_id == tenant_id))
    if existing:
        print("[seed] 已存在工单，跳过演示数据")
        await _seed_qc()
        return

    svc = WorkOrderService(session)
    wo = await svc.create({
        "productId": p1.id, "planQty": 100, "priority": "NORMAL",
        "planStartAt": _now().isoformat(sep=" "),
        "planEndAt": (_now() + dt.timedelta(days=2)).isoformat(sep=" "),
        "remark": "演示工单",
    })
    await svc.start(wo["id"], {})
    tasks = (await session.execute(select(WorkOrderTask).where(
        WorkOrderTask.tenant_id == tenant_id,
        WorkOrderTask.wo_id == wo["id"]).order_by(WorkOrderTask.seq))).scalars().all()
    if tasks:
        first = tasks[0]
        await TaskService(session).dispatch(first.id, {
            "assigneeType": "EMPLOYEE", "assigneeId": employee_id})
        await WorkReportService(session).create({
            "taskId": first.id, "reporterId": employee_id,
            "goodQty": 20, "defectQty": 0,
            "startAt": _now().isoformat(sep=" "),
            "endAt": (_now() + dt.timedelta(hours=1)).isoformat(sep=" "),
        })
    await svc.create({"productId": p2.id, "planQty": 200, "priority": "HIGH"})
    await _seed_qc()
    print("[seed] 演示工单与报工已写入")


async def cmd_reset(*, tenant_code: str = TENANT_CODE,
                    tenant_name: str | None = None) -> None:
    await cmd_init_db(drop=True)
    await cmd_seed(with_demo=True, tenant_code=tenant_code, tenant_name=tenant_name)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.cli", description=f"{settings.app_name} · 运维命令")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-db", help="建表")
    p_init.add_argument("--drop", action="store_true", help="先删除所有表")

    p_seed = sub.add_parser("seed", help="写入租户/角色/账号/基础资料")
    p_seed.add_argument("--demo", action="store_true", help="同时写入演示工单")
    p_seed.add_argument("--tenant-code", default=TENANT_CODE,
                        help=f"租户编码，默认 {TENANT_CODE}")
    p_seed.add_argument("--tenant-name", default=None,
                        help="租户名称，缺省取内置档案或「<编码>工厂」")

    p_reset = sub.add_parser("reset", help="删表重建并写入演示数据")
    p_reset.add_argument("--yes", action="store_true", help="确认执行")
    p_reset.add_argument("--tenant-code", default=TENANT_CODE,
                         help=f"租户编码，默认 {TENANT_CODE}")
    p_reset.add_argument("--tenant-name", default=None, help="租户名称")

    args = parser.parse_args(argv)
    if args.command == "init-db":
        asyncio.run(cmd_init_db(drop=args.drop))
        asyncio.run(dispose_engine())
    elif args.command == "seed":
        asyncio.run(cmd_seed(with_demo=args.demo, tenant_code=args.tenant_code,
                             tenant_name=args.tenant_name))
    elif args.command == "reset":
        if not args.yes:
            raise SystemExit("reset 会删除全部数据，请显式追加 --yes")
        asyncio.run(cmd_reset(tenant_code=args.tenant_code,
                              tenant_name=args.tenant_name))


if __name__ == "__main__":
    main()
