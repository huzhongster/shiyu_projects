"""质量与设备模块的演示数据（``python -m app.cli seed --demo`` 时调用）。

幂等：以检验模板是否存在作为「已灌入」的标记，重复执行不会产生重复数据。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.models.equipment import DeviceDailyReport, DeviceMaintenancePlan, DeviceSpotCheck
from app.models.master import Device, Process, Product, SopDoc
from app.models.purchase import PurchaseReceipt, PurchaseReceiptLine
from app.models.quality import (
    DefectRecord,
    Inspection,
    InspectionTemplate,
    InspectionTemplateItem,
    ReworkOrder,
    TraceLink,
)
from app.models.stock import StockBalance, StockTxn
from app.models.work_order import WorkOrder
from app.models.work_report import WorkReport

BATCH_NO = "B2405-001"


def _d(value: Decimal | int | float) -> Decimal:
    return Decimal(str(value))


async def seed_quality_device(
    session,
    *,
    tenant_id: int,
    raw_warehouse_id: int | None = None,
    finished_warehouse_id: int | None = None,
    qc_employee_id: int | None = None,
    qc_employee_name: str = "王五",
) -> None:
    existing = await session.scalar(
        select(func.count(InspectionTemplate.id)).where(InspectionTemplate.tenant_id == tenant_id)
    )
    if existing:
        print("[seed] 已存在质量/设备演示数据，跳过")
        return

    processes = {
        row.code: row
        for row in (
            await session.execute(select(Process).where(Process.tenant_id == tenant_id))
        ).scalars().all()
    }
    products = {
        row.code: row
        for row in (
            await session.execute(select(Product).where(Product.tenant_id == tenant_id))
        ).scalars().all()
    }
    finished = products.get("P001")
    material = products.get("M001")

    today = dt.date.today()

    # ------------------------------------------------------------------ 检验模板
    templates: list[InspectionTemplate] = []
    for code, name, kind, items in (
        (
            "QC-T1",
            "外壳首件检验",
            "IPQC",
            [
                ("尺寸", "卡尺", "200±0.5mm", 199.5, 200.5, 1),
                ("外观", "目测", "无划伤、无变形", None, None, 1),
                ("涂层厚度", "测厚仪", "≥60μm", 60, None, 0),
            ],
        ),
        (
            "QC-T2",
            "来料抽检",
            "IQC",
            [
                ("材质证明", "查证", "齐全有效", None, None, 1),
                ("厚度", "千分尺", "2.0±0.05mm", 1.95, 2.05, 1),
            ],
        ),
    ):
        template = InspectionTemplate(
            tenant_id=tenant_id,
            code=code,
            name=name,
            type=kind,
            product_id=finished.id if finished else None,
            product_name=finished.name if finished else None,
            process_id=processes["OP10"].id if "OP10" in processes else None,
            process_name=processes["OP10"].name if "OP10" in processes else None,
            sample_rule="每批首件 3 件 + 巡检 5 件",
            status="ACTIVE",
            note="演示模板",
        )
        session.add(template)
        await session.flush()
        for seq, (item_name, method, standard, low, high, is_key) in enumerate(items, start=1):
            session.add(
                InspectionTemplateItem(
                    tenant_id=tenant_id,
                    template_id=template.id,
                    seq=seq,
                    item_name=item_name,
                    method=method,
                    standard=standard,
                    min_value=None if low is None else _d(low),
                    max_value=None if high is None else _d(high),
                    is_key=is_key,
                )
            )
        templates.append(template)
    await session.flush()

    # ------------------------------------------------------------------ 设备台账
    device_specs = [
        ("EQ001", "注塑机 A", "注塑机", "HTF-160", "RUNNING", 30, today + dt.timedelta(days=5),
         "MANUAL", 480),
        ("EQ002", "焊接机器人", "机器人", "KR-16", "RUNNING", 60, today + dt.timedelta(days=20),
         "REPORT_DERIVED", 480),
        ("EQ003", "空压机", "辅机", "GA-37", "REPAIR", 15, today - dt.timedelta(days=2),
         "MANUAL", 480),
        ("EQ004", "老化测试台", "测试设备", "AT-8", "IDLE", 90, today + dt.timedelta(days=25),
         "MANUAL", 720),
    ]
    devices: dict[str, Device] = {}
    for code, name, dtype, model, status, cycle, next_date, mode, avail in device_specs:
        device = Device(
            tenant_id=tenant_id,
            code=code,
            name=name,
            type=dtype,
            model=model,
            dept_id=None,
            dept_name="生产部",
            process_id=processes["OP10"].id if "OP10" in processes else None,
            process_name=processes["OP10"].name if "OP10" in processes else None,
            owner_name="张三",
            status=status,
            maintenance_cycle_days=cycle,
            next_maintenance_date=next_date,
            utilization_mode=mode,
            available_hours=_d(avail),
        )
        session.add(device)
        devices[code] = device
    await session.flush()

    # 保养计划：一条已完成、一条逾期未做
    session.add(
        DeviceMaintenancePlan(
            tenant_id=tenant_id,
            plan_no="MP00001",
            device_id=devices["EQ001"].id,
            device_code="EQ001",
            device_name="注塑机 A",
            kind="PREVENTIVE",
            cycle_days=30,
            plan_date=today - dt.timedelta(days=25),
            done_date=today - dt.timedelta(days=24),
            status="DONE",
            executor_name="张三",
            items=[{"name": "更换液压油", "result": "OK"}, {"name": "清洁滤网", "result": "OK"}],
            cost=_d(320),
            note="季度保养",
        )
    )
    session.add(
        DeviceMaintenancePlan(
            tenant_id=tenant_id,
            plan_no="MP00002",
            device_id=devices["EQ003"].id,
            device_code="EQ003",
            device_name="空压机",
            kind="PREVENTIVE",
            cycle_days=15,
            plan_date=today - dt.timedelta(days=2),
            status="PENDING",
            executor_name="李四",
            items=[{"name": "检查皮带", "result": None}],
            cost=Decimal("0"),
            note="已逾期，需尽快执行",
        )
    )

    # 点检记录（近 3 天）
    for offset in range(3):
        day = today - dt.timedelta(days=offset)
        for code in ("EQ001", "EQ002"):
            session.add(
                DeviceSpotCheck(
                    tenant_id=tenant_id,
                    device_id=devices[code].id,
                    device_code=code,
                    device_name=devices[code].name,
                    check_date=day,
                    shift="DAY",
                    result="OK",
                    items=[{"name": "油压", "result": "OK"}, {"name": "异响", "result": "OK"}],
                    checker_id=qc_employee_id,
                    checker_name=qc_employee_name,
                    photo_urls=[],
                )
            )
    session.add(
        DeviceSpotCheck(
            tenant_id=tenant_id,
            device_id=devices["EQ003"].id,
            device_code="EQ003",
            device_name="空压机",
            check_date=today - dt.timedelta(days=1),
            shift="DAY",
            result="NG",
            items=[{"name": "压力", "result": "NG"}],
            abnormal_desc="压力不足 0.4MPa，已报修",
            reported=1,
            checker_id=qc_employee_id,
            checker_name=qc_employee_name,
            photo_urls=[],
        )
    )

    # 设备日报（MANUAL 口径的 EQ001 / EQ003 / EQ004）
    for offset in range(7):
        day = today - dt.timedelta(days=offset)
        for code, run, down, output in (
            ("EQ001", 400 - offset * 12, 45 + offset * 3, 480 - offset * 20),
            ("EQ003", 380 - offset * 15, 60 + offset * 5, 120 - offset * 3),
            ("EQ004", 420 - offset * 20, 30, 60 - offset * 2),
        ):
            session.add(
                DeviceDailyReport(
                    tenant_id=tenant_id,
                    device_id=devices[code].id,
                    device_code=code,
                    device_name=devices[code].name,
                    report_date=day,
                    run_minutes=_d(max(run, 0)),
                    down_minutes=_d(down),
                    available_minutes=_d(480),
                    output_qty=_d(max(output, 0)),
                    down_reason="换模/待料" if down else None,
                    reporter_name="李四",
                    reported_at=dt.datetime.combine(day, dt.time(17, 30)),
                )
            )

    # ------------------------------------------------------------------ E-SOP
    op10 = processes.get("OP10")
    op30 = processes.get("OP30")
    if op10 is not None:
        v1 = SopDoc(
            tenant_id=tenant_id,
            code="SOP-OP10",
            name="下料作业指导书",
            process_id=op10.id,
            process_name=op10.name,
            version_no="V1",
            content="1. 核对材料牌号\n2. 按图纸设定下料尺寸\n3. 首件送检",
            status="ARCHIVED",
            target_type="PROCESS",
            doc_type="SOP",
            effective_date=today - dt.timedelta(days=90),
            expire_date=today - dt.timedelta(days=60),
            required_before_report=0,
            version_group="SOP-OP10",
            is_current=0,
            author_id=None,
        )
        session.add(v1)
        await session.flush()
        v2 = SopDoc(
            tenant_id=tenant_id,
            code="SOP-OP10",
            name="下料作业指导书",
            process_id=op10.id,
            process_name=op10.name,
            version_no="V2",
            content="1. 核对材料牌号与批次\n2. 按图纸设定下料尺寸（公差 ±0.5）\n3. 首件送检并记录",
            status="ACTIVE",
            target_type="PROCESS",
            doc_type="SOP",
            effective_date=today - dt.timedelta(days=60),
            expire_date=None,
            required_before_report=1,
            version_group="SOP-OP10",
            is_current=1,
            prev_version_id=v1.id,
        )
        session.add(v2)
        await session.flush()
        session.add(
            SopDoc(
                tenant_id=tenant_id,
                code="SOP-OP10",
                name="下料作业指导书",
                process_id=op10.id,
                process_name=op10.name,
                version_no="V3",
                content="1. 核对材料牌号与批次\n2. 按图纸设定下料尺寸（公差 ±0.3）\n"
                        "3. 首件送检并记录，扫码确认版本\n4. 每 50 件抽检一次",
                status="ACTIVE",
                target_type="PROCESS",
                doc_type="SOP",
                effective_date=today - dt.timedelta(days=10),
                expire_date=None,
                required_before_report=1,
                version_group="SOP-OP10",
                is_current=1,
                prev_version_id=v2.id,
            )
        )
        # 让版本链只有最新一版生效
        v2.is_current = 0
    if op30 is not None:
        session.add(
            SopDoc(
                tenant_id=tenant_id,
                code="SOP-OP30",
                name="打磨作业指导书",
                process_id=op30.id,
                process_name=op30.name,
                version_no="V1",
                content="1. 佩戴防护用品\n2. 打磨至无毛刺\n3. 首件送检",
                status="ACTIVE",
                target_type="PROCESS",
                doc_type="SOP",
                effective_date=today - dt.timedelta(days=30),
                required_before_report=1,
                version_group="SOP-OP30",
                is_current=1,
            )
        )
        op30.require_sop = 1
    await session.flush()

    # ------------------------------------------------------------------ 追溯链
    await _seed_trace_chain(
        session,
        tenant_id=tenant_id,
        finished=finished,
        material=material,
        templates=templates,
        raw_warehouse_id=raw_warehouse_id,
        finished_warehouse_id=finished_warehouse_id,
        qc_employee_id=qc_employee_id,
        qc_employee_name=qc_employee_name,
    )
    await session.flush()
    print("[seed] 质量与设备演示数据已写入（设备 4 台 / SOP 版本链 / 追溯批次 "
          f"{BATCH_NO}）")


async def _seed_trace_chain(
    session,
    *,
    tenant_id: int,
    finished,
    material,
    templates: list[InspectionTemplate],
    raw_warehouse_id: int | None,
    finished_warehouse_id: int | None,
    qc_employee_id: int | None,
    qc_employee_name: str,
) -> None:
    if finished is None or material is None:
        return
    today = dt.date.today()
    wo = (
        await session.execute(
            select(WorkOrder).where(WorkOrder.tenant_id == tenant_id).limit(1)
        )
    ).scalars().first()
    report = (
        await session.execute(
            select(WorkReport).where(WorkReport.tenant_id == tenant_id).limit(1)
        )
    ).scalars().first()
    warehouse = finished_warehouse_id or raw_warehouse_id

    receipt = PurchaseReceipt(
        tenant_id=tenant_id,
        receipt_no="PR20250001",
        po_no="PO20250001",
        supplier_name="宝钢贸易",
        status="AUDITED",
        warehouse_id=raw_warehouse_id,
        receipt_date=today - dt.timedelta(days=6),
        total_qty=_d(1000),
        total_amount=_d(4200),
        audited_at=dt.datetime.combine(today - dt.timedelta(days=6), dt.time(9, 30)),
    )
    session.add(receipt)
    await session.flush()
    line = PurchaseReceiptLine(
        tenant_id=tenant_id,
        receipt_id=receipt.id,
        product_id=material.id,
        product_code=material.code,
        product_name=material.name,
        qty=_d(1000),
        price=_d(4.2),
        amount=_d(4200),
        batch_no=BATCH_NO,
        qualified_qty=_d(995),
        defect_qty=_d(5),
    )
    session.add(line)
    await session.flush()

    # 演示数据也必须自洽：已审核收货单必须有配套 PUR_IN 流水，
    # 且余额要能由流水推导出来（否则审计会判成「审核未入库」）。
    stock_warehouse_id = raw_warehouse_id or 0
    in_qty, pick_qty = _d(1000), _d(400)
    session.add(StockTxn(
        tenant_id=tenant_id,
        txn_no="IN20250001",
        product_id=material.id,
        product_code=material.code,
        product_name=material.name,
        warehouse_id=stock_warehouse_id,
        batch_no=BATCH_NO,
        direction=1,
        qty=in_qty,
        unit_cost=_d(4.2),
        amount=_d(4200),
        biz_type="PUR_IN",
        biz_id=receipt.id,
        biz_no=receipt.receipt_no,
        biz_line_id=line.id,
        occurred_at=dt.datetime.combine(today - dt.timedelta(days=6), dt.time(9, 30)),
    ))

    pick = StockTxn(
        tenant_id=tenant_id,
        txn_no="ST20250001",
        product_id=material.id,
        product_code=material.code,
        product_name=material.name,
        warehouse_id=stock_warehouse_id,
        batch_no=BATCH_NO,
        direction=-1,
        qty=pick_qty,
        unit_cost=_d(4.2),
        amount=_d(1680),
        biz_type="PICK",
        occurred_at=dt.datetime.combine(today - dt.timedelta(days=5), dt.time(10, 0)),
    )
    session.add(pick)

    balance = (
        await session.execute(
            select(StockBalance).where(
                StockBalance.tenant_id == tenant_id,
                StockBalance.product_id == material.id,
                StockBalance.warehouse_id == stock_warehouse_id,
            ).limit(1)
        )
    ).scalars().first()
    if balance is None:
        session.add(StockBalance(
            tenant_id=tenant_id,
            product_id=material.id,
            warehouse_id=stock_warehouse_id,
            location_id=0,
            batch_no="",
            qty=in_qty - pick_qty,
            avg_cost=_d(4.2),
        ))
    else:
        balance.qty = _d(balance.qty) + in_qty - pick_qty
    await session.flush()

    inspection = Inspection(
        tenant_id=tenant_id,
        ins_no="QC20250001",
        type="IPQC",
        status="ARCHIVED",
        wo_id=wo.id if wo else None,
        wo_no=wo.wo_no if wo else None,
        task_id=report.task_id if report else None,
        process_id=report.process_id if report else None,
        process_name="下料",
        product_id=finished.id,
        product_name=finished.name,
        batch_no=BATCH_NO,
        sample_qty=_d(10),
        defect_qty=_d(2),
        qualified_qty=_d(8),
        result="FAIL",
        disposal="SORT",
        disposition_note="2 件尺寸超差，全批挑选",
        inspector_id=qc_employee_id,
        inspector_name=qc_employee_name,
        inspected_at=dt.datetime.combine(today - dt.timedelta(days=3), dt.time(14, 0)),
        items=[
            {"name": "尺寸", "standard": "200±0.5mm", "value": "200.8", "result": "NG"},
            {"name": "外观", "standard": "无划伤", "result": "OK"},
        ],
        attachment_urls=[],
        template_id=templates[0].id if templates else None,
    )
    session.add(inspection)
    await session.flush()

    defect = DefectRecord(
        tenant_id=tenant_id,
        product_id=finished.id,
        product_name=finished.name,
        process_id=report.process_id if report else None,
        process_name="下料",
        defect_item_name="尺寸超差",
        qty=_d(2),
        status="CLOSED",
        handling="REWORK",
        source="REPORT",
        finder_id=qc_employee_id,
        finder_name=qc_employee_name,
        occurred_at=dt.datetime.combine(today - dt.timedelta(days=3), dt.time(13, 40)),
        photo_urls=[],
        remark="追溯演示数据",
    )
    session.add(defect)
    await session.flush()

    rework = ReworkOrder(
        tenant_id=tenant_id,
        rw_no="RW20250001",
        wo_id=wo.id if wo else None,
        wo_no=wo.wo_no if wo else None,
        defect_record_id=defect.id,
        product_id=finished.id,
        product_name=finished.name,
        process_id=report.process_id if report else None,
        process_name="下料",
        defect_item_name="尺寸超差",
        qty=_d(2),
        done_qty=_d(1),
        scrap_qty=_d(1),
        status="COMPLETED",
        reason="尺寸超差返修",
        assignee_name="张三",
        hours=_d(1.5),
        cost=_d(35),
        scrap_reason="超差过多无法返修",
        started_at=dt.datetime.combine(today - dt.timedelta(days=2), dt.time(9, 0)),
        finished_at=dt.datetime.combine(today - dt.timedelta(days=2), dt.time(16, 0)),
    )
    session.add(rework)

    inbound = StockTxn(
        tenant_id=tenant_id,
        txn_no="ST20250002",
        product_id=finished.id,
        product_code=finished.code,
        product_name=finished.name,
        warehouse_id=warehouse or 0,
        batch_no=BATCH_NO,
        direction=1,
        qty=_d(19),
        amount=_d(3800),
        biz_type="WORK_ORDER_IN",
        occurred_at=dt.datetime.combine(today - dt.timedelta(days=1), dt.time(17, 0)),
    )
    session.add(inbound)
    await session.flush()

    links = [
        ("PURCHASE_RECEIPT", receipt.id, "STOCK_TXN", pick.id, 1, _d(1000)),
        ("STOCK_TXN", pick.id, "WORK_REPORT", report.id, 2, _d(400)),
        ("WORK_REPORT", report.id, "INSPECTION", inspection.id, 3, _d(20)),
        ("INSPECTION", inspection.id, "REWORK", rework.id, 4, _d(2)),
        ("INSPECTION", inspection.id, "INBOUND", inbound.id, 4, _d(19)),
    ]
    for src_type, src_id, dst_type, dst_id, level, qty in links:
        if src_id is None or dst_id is None:
            continue
        session.add(
            TraceLink(
                tenant_id=tenant_id,
                product_id=finished.id,
                batch_no=BATCH_NO,
                src_type=src_type,
                src_id=int(src_id),
                dst_type=dst_type,
                dst_id=int(dst_id),
                qty=qty,
                level=level,
                is_reverse=0,
            )
        )


__all__ = ["seed_quality_device", "BATCH_NO"]
