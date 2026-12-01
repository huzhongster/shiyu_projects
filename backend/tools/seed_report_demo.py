"""报表演示数据生成器（RS-01 ~ RS-08 用）。

dev.db 里的事务数据极少（2 张工单、1 条报工），报表页面看不到真实分布。
本脚本生成一套「60~90 天、几十张工单、近千条报工」的演示数据，
让生产进度 / 产量统计 / 在制品 / 不良分析 / 员工绩效 / 工资 / 进销存都有内容。

特性
----
* 自带前缀 ``DEMO-``（工单号 ``DEMO-YYYYMMDD-XXX``），默认**先清理上次生成的
  数据再重建**，可反复执行；加 ``--keep`` 保留历史。
* 只写演示数据，不改动既有主数据与真实单据。
* ``--dry-run`` 只统计将要写入的行数。

用法::

    python -m tools.seed_report_demo              # 清理旧演示数据并重建
    python -m tools.seed_report_demo --keep       # 追加新一批
    python -m tools.seed_report_demo --clear-only # 仅清理
    python -m tools.seed_report_demo --days 90 --orders 36
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import random
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select

from app.infra.db import session_scope
from app.models.master import DefectItem, Employee, Process, Product, Warehouse
from app.models.stock import StockBalance, StockTxn
from app.models.wage import WageDetail, WagePeriod
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import ReportDefect, WorkReport

TAG = "DEMO-"
TENANT_ID = 1
D = Decimal


def _q(value: float) -> Decimal:
    return D(str(round(value, 4)))


def _money(value: float) -> Decimal:
    return D(str(round(value, 2)))


# --------------------------------------------------------------------- 清理
async def clear(session) -> dict[str, int]:
    """删除上次生成的演示数据（只删带 DEMO- 标记的行）。"""
    wo_ids = [
        row[0]
        for row in (
            await session.execute(
                select(WorkOrder.id).where(WorkOrder.wo_no.like(f"{TAG}%"))
            )
        ).all()
    ]
    report_ids = [
        row[0]
        for row in (
            await session.execute(
                select(WorkReport.id).where(WorkReport.wo_no.like(f"{TAG}%"))
            )
        ).all()
    ]
    counts: dict[str, int] = {}
    if report_ids:
        result = await session.execute(
            delete(ReportDefect).where(ReportDefect.report_id.in_(report_ids))
        )
        counts["report_defect"] = result.rowcount or 0
    if wo_ids:
        result = await session.execute(
            delete(WorkOrderTask).where(WorkOrderTask.wo_id.in_(wo_ids))
        )
        counts["work_order_task"] = result.rowcount or 0
    result = await session.execute(
        delete(WorkReport).where(WorkReport.wo_no.like(f"{TAG}%"))
    )
    counts["work_report"] = result.rowcount or 0
    if wo_ids:
        result = await session.execute(delete(WorkOrder).where(WorkOrder.id.in_(wo_ids)))
        counts["work_order"] = result.rowcount or 0
    result = await session.execute(
        delete(StockTxn).where(StockTxn.biz_no.like(f"{TAG}%"))
    )
    counts["stock_txn"] = result.rowcount or 0
    result = await session.execute(
        delete(WageDetail).where(WageDetail.remark.like(f"{TAG}%"))
    )
    counts["wage_detail"] = result.rowcount or 0
    result = await session.execute(
        delete(WagePeriod).where(WagePeriod.period_month.like("1900-%"))
    )
    counts["wage_period"] = result.rowcount or 0
    await session.flush()
    await rebuild_balances(session)
    return counts


async def rebuild_balances(session) -> None:
    """按流水汇总重建库存余额（幂等）。"""
    rows = (
        await session.execute(
            select(
                StockTxn.product_id,
                StockTxn.warehouse_id,
                StockTxn.direction,
                StockTxn.qty,
                StockTxn.unit_cost,
            ).where(StockTxn.tenant_id == TENANT_ID, StockTxn.biz_no.like(f"{TAG}%"))
        )
    ).all()
    totals: dict[tuple[int, int], dict[str, float]] = {}
    for product_id, warehouse_id, direction, qty, unit_cost in rows:
        slot = totals.setdefault((product_id, warehouse_id), {"qty": 0.0, "amount": 0.0})
        signed = float(qty or 0) * (1 if int(direction or 1) > 0 else -1)
        slot["qty"] += signed
        slot["amount"] += abs(float(qty or 0) * float(unit_cost or 0))
    for (product_id, warehouse_id), slot in totals.items():
        balance = (
            await session.execute(
                select(StockBalance).where(
                    StockBalance.tenant_id == TENANT_ID,
                    StockBalance.product_id == product_id,
                    StockBalance.warehouse_id == warehouse_id,
                )
            )
        ).scalars().first()
        avg_cost = (slot["amount"] / slot["qty"]) if slot["qty"] else 0.0
        if balance is None:
            session.add(StockBalance(
                tenant_id=TENANT_ID, product_id=product_id, warehouse_id=warehouse_id,
                qty=_q(slot["qty"]), avg_cost=_q(avg_cost),
            ))
        else:
            balance.qty = _q(slot["qty"])
            balance.avg_cost = _q(avg_cost or float(balance.avg_cost or 0))
    await session.flush()


# --------------------------------------------------------------------- 生成
async def seed(session, *, days: int, order_count: int, seed_value: int) -> dict[str, int]:
    rng = random.Random(seed_value)
    today = dt.date.today()
    now = dt.datetime.now().replace(microsecond=0)

    products = list((await session.execute(select(Product))).scalars().all())
    processes = list(
        (await session.execute(select(Process).order_by(Process.id))).scalars().all()
    )
    employees = list((await session.execute(select(Employee))).scalars().all())
    warehouses = {w.code: w for w in (await session.execute(select(Warehouse))).scalars()}
    defect_items = list((await session.execute(select(DefectItem))).scalars().all())
    finished = [p for p in products if p.code.startswith("P")] or products
    material = next((p for p in products if p.code.startswith("M")), products[0])

    counts = {"work_order": 0, "work_order_task": 0, "work_report": 0,
              "report_defect": 0, "stock_txn": 0, "wage_detail": 0}
    if not processes or not employees:
        raise SystemExit("缺少工序或员工主数据，请先执行 python -m app.cli seed --demo")

    worker_user = next((e.user_id for e in employees if e.user_id), None) or 3
    wage_bucket: dict[tuple[int, str], dict[str, Any]] = {}

    day_span = max(order_count, days)
    for index in range(order_count):
        # 起始日期均匀铺在窗口内，越靠近今天越可能还在制
        offset = int(day_span * (index / max(1, order_count - 1)))
        start_date = today - dt.timedelta(days=min(days - 1, offset + rng.randint(0, 2)))
        product = finished[index % len(finished)]
        plan_qty = float(rng.choice([100, 150, 200, 240, 300, 400, 500]))
        cycle_days = rng.choice([3, 5, 7, 10])
        plan_start = dt.datetime.combine(start_date, dt.time(8, 0))
        plan_end = plan_start + dt.timedelta(days=cycle_days)

        ratio = (today - start_date).days / max(1, cycle_days)
        if ratio < 0.25:
            status = "DRAFT" if rng.random() < 0.5 else "PENDING"
        elif ratio < 0.9:
            status = "RUNNING"
        elif ratio < 1.0:
            status = "RUNNING"
        elif rng.random() < 0.12:
            status = "RUNNING"          # 故意延期
        else:
            status = "FINISHED"

        wo_no = f"{TAG}{start_date:%Y%m%d}-{index + 1:03d}"
        order = WorkOrder(
            wo_no=wo_no,
            product_id=product.id,
            product_code=product.code,
            product_name=product.name,
            product_spec=product.spec,
            plan_qty=_q(plan_qty),
            unit_name=product.unit_name,
            status=status,
            priority=rng.choice(["NORMAL", "NORMAL", "HIGH", "URGENT"]),
            source="MANUAL",
            plan_start_at=plan_start,
            plan_end_at=plan_end,
            dept_id=employees[index % len(employees)].dept_id,
            remark=f"{TAG}演示数据",
            tenant_id=TENANT_ID,
        )
        if status in ("RUNNING", "FINISHED"):
            order.actual_start_at = plan_start + dt.timedelta(hours=rng.randint(0, 5))
        if status == "FINISHED":
            order.actual_end_at = min(now, plan_end + dt.timedelta(days=rng.randint(-1, 2)))
            order.finished_at = order.actual_end_at
            order.is_delayed = 1 if order.actual_end_at > plan_end else 0
        elif status == "RUNNING" and now > plan_end:
            order.is_delayed = 1
        session.add(order)
        await session.flush()
        counts["work_order"] += 1

        total_good = 0.0
        final_good = 0.0
        final_defect = 0.0
        report_count = 0
        task_plan = plan_qty
        done_tasks = 0
        for seq, process in enumerate(processes, start=1):
            is_last = seq == len(processes)
            # 进度：按工单整体推进比例决定每个工序完成度
            progress = min(1.0, max(0.0, ratio)) if status != "FINISHED" else 1.0
            if status in ("DRAFT", "PENDING"):
                progress = 0.0
            stage_progress = min(1.0, max(0.0, progress * len(processes) - (seq - 1)))
            good = round(task_plan * stage_progress, 4) if stage_progress > 0 else 0.0
            defect = round(good * rng.uniform(0.0, 0.03), 4) if good else 0.0

            if good <= 0:
                task_status = "PENDING" if status in ("DRAFT", "PENDING") else "READY"
            elif stage_progress >= 1 and (is_last or status == "FINISHED"):
                task_status = "DONE"
            elif stage_progress >= 1:
                task_status = "DONE"
            else:
                task_status = "RUNNING" if seq <= len(processes) else "DISPATCHED"
            if status == "DRAFT":
                task_status = "PENDING"
            if good > 0 and task_status == "PENDING":
                task_status = "DISPATCHED"
            if task_status == "DONE":
                done_tasks += 1

            employee = employees[index % len(employees)] if good <= 0 else employees[
                (index + seq) % len(employees)]
            task = WorkOrderTask(
                wo_id=order.id,
                seq=seq,
                process_id=process.id,
                process_name_snapshot=process.name,
                process_code_snapshot=process.code,
                status=task_status,
                plan_qty=_q(task_plan),
                good_qty=_q(good),
                defect_qty=_q(defect),
                dispatched_qty=_q(task_plan) if task_status not in ("PENDING", "READY") else _q(0),
                assignee_type="EMPLOYEE" if task_status not in ("PENDING", "READY") else None,
                assignee_id=employee.id if task_status not in ("PENDING", "READY") else None,
                assignee_name=employee.name if task_status not in ("PENDING", "READY") else None,
                assigned_at=plan_start if task_status not in ("PENDING", "READY") else None,
                plan_start_at=plan_start + dt.timedelta(days=seq - 1),
                plan_end_at=plan_start + dt.timedelta(days=seq),
                actual_start_at=plan_start + dt.timedelta(days=seq - 1, hours=1) if good else None,
                actual_end_at=plan_start + dt.timedelta(days=seq) if task_status == "DONE" else None,
                is_last=1 if is_last else 0,
                is_key=1 if seq == 1 else 0,
                tenant_id=TENANT_ID,
            )
            session.add(task)
            await session.flush()
            counts["work_order_task"] += 1
            if is_last:
                final_good = good
                final_defect = defect

            # ---- 报工（按工序把 good 拆成多条）
            if good > 0:
                batches = rng.randint(1, 4)
                remain_good = good
                remain_defect = defect
                span_days = max(1, min(cycle_days, (today - start_date).days or 1))
                for batch in range(batches):
                    share = 1.0 if batch == batches - 1 else rng.uniform(0.1, 0.5)
                    b_good = round(remain_good * share, 4)
                    b_defect = round(remain_defect * share, 4)
                    if b_good <= 0:
                        continue
                    remain_good = round(remain_good - b_good, 4)
                    remain_defect = round(remain_defect - b_defect, 4)
                    day = start_date + dt.timedelta(
                        days=min(span_days, int(span_days * batch / batches) + seq - 1))
                    if day > today:
                        day = today
                    end_at = dt.datetime.combine(day, dt.time(rng.randint(9, 18), rng.randint(0, 59)))
                    if end_at > now:
                        end_at = now
                    std_minutes = float(process.standard_minutes or 30)
                    duration = round(std_minutes * b_good / max(1, tasks_per_day_factor(rng)), 2)
                    duration = max(15.0, duration)
                    start_at = end_at - dt.timedelta(minutes=duration)
                    unit_price = D("1.50") if process.pricing_type == "PIECE" else D("0")
                    wage = _money(float(b_good) * float(unit_price))
                    report = WorkReport(
                        report_no=f"WR{end_at:%Y%m%d%H%M%S}{index:02d}{seq}{batch}",
                        wo_id=order.id,
                        wo_no=wo_no,
                        task_id=task.id,
                        process_id=process.id,
                        product_id=product.id,
                        reporter_id=employee.id,
                        reporter_name=employee.name,
                        reporter_user_id=employee.user_id or worker_user,
                        report_qty=_q(b_good + b_defect),
                        good_qty=_q(b_good),
                        defect_qty=_q(b_defect),
                        start_at=start_at,
                        end_at=end_at,
                        duration_min=_q(duration),
                        pricing_type=process.pricing_type,
                        unit_price=unit_price,
                        wage_amount=wage,
                        approve_status="APPROVED" if rng.random() < 0.9 else "NONE",
                        is_counted=1 if rng.random() < 0.95 else 0,
                        source="SEED",
                        is_reverse=0,
                        tenant_id=TENANT_ID,
                    )
                    session.add(report)
                    await session.flush()
                    counts["work_report"] += 1
                    total_good += b_good
                    report_count += 1

                    # 不良明细
                    if b_defect > 0 and defect_items:
                        pieces = max(1, min(len(defect_items), rng.randint(1, 2)))
                        remain = b_defect
                        for i in range(pieces):
                            item = defect_items[(index + i) % len(defect_items)]
                            part = round(remain if i == pieces - 1 else remain * rng.uniform(0.3, 0.7), 4)
                            remain = round(remain - part, 4)
                            if part <= 0:
                                continue
                            session.add(ReportDefect(
                                report_id=report.id,
                                defect_item_id=item.id,
                                defect_item_name=item.name,
                                qty=_q(part),
                                responsibility=item.responsibility or "WORKER",
                                tenant_id=TENANT_ID,
                            ))
                            counts["report_defect"] += 1

                    month = f"{day:%Y-%m}"
                    bucket_key = (employee.id, month)
                    bucket = wage_bucket.setdefault(bucket_key, {
                        "employee_no": employee.employee_no,
                        "employee_name": employee.name,
                        "work_date": day,
                        "piece_qty": 0.0, "piece_amount": 0.0,
                        "time_minutes": 0.0, "time_amount": 0.0,
                        "report_count": 0,
                    })
                    bucket["piece_qty"] += b_good
                    bucket["piece_amount"] += float(wage)
                    bucket["time_minutes"] += duration
                    bucket["report_count"] += 1
                    bucket["work_date"] = max(bucket["work_date"], day)

        order.good_qty_total = _q(final_good)
        order.defect_qty_total = _q(final_defect)
        order.report_count = report_count
        await session.flush()

        # ---- 库存流水：生产入库（完工全额，在制末期部分入库）+ 销售出库
        inbound_qty = 0.0
        if status == "FINISHED":
            inbound_qty = final_good
        elif status == "RUNNING" and ratio >= 0.9:
            inbound_qty = round(final_good * 0.6, 4)
        if inbound_qty > 0:
            inbound_day = min(today, (order.actual_end_at or now).date())
            session.add(StockTxn(
                txn_no=f"ST{inbound_day:%Y%m%d}{index:04d}IN",
                product_id=product.id,
                product_code=product.code,
                product_name=product.name,
                warehouse_id=warehouses["WH02"].id if "WH02" in warehouses else 1,
                direction=1,
                qty=_q(inbound_qty),
                unit_cost=_q(12.5 + index % 5),
                amount=_money(inbound_qty * (12.5 + index % 5)),
                biz_type="PROD_IN",
                biz_no=wo_no,
                biz_id=order.id,
                operator_id=worker_user,
                occurred_at=dt.datetime.combine(inbound_day, dt.time(17, 30)),
                tenant_id=TENANT_ID,
            ))
            counts["stock_txn"] += 1
        if status == "FINISHED" and rng.random() < 0.6:
            out_day = min(today, (order.actual_end_at or now).date())
            out_qty = round(final_good * rng.uniform(0.4, 0.9), 4)
            session.add(StockTxn(
                txn_no=f"ST{out_day:%Y%m%d}{index:04d}OUT",
                product_id=product.id,
                product_code=product.code,
                product_name=product.name,
                warehouse_id=warehouses["WH02"].id if "WH02" in warehouses else 1,
                direction=-1,
                qty=_q(out_qty),
                unit_cost=_q(12.5 + index % 5),
                amount=_money(out_qty * (12.5 + index % 5)),
                biz_type="SALES_OUT",
                biz_no=f"{TAG}SO-{index + 1:03d}",
                operator_id=worker_user,
                occurred_at=dt.datetime.combine(out_day, dt.time(18, 0)),
                tenant_id=TENANT_ID,
            ))
            counts["stock_txn"] += 1

    # ---- 期初原材料入库
    if material:
        session.add(StockTxn(
            txn_no=f"ST{today:%Y%m%d}0000PUR",
            product_id=material.id,
            product_code=material.code,
            product_name=material.name,
            warehouse_id=warehouses["WH01"].id if "WH01" in warehouses else 1,
            direction=1,
            qty=_q(12000),
            unit_cost=_q(6.2),
            amount=_money(12000 * 6.2),
            biz_type="PUR_IN",
            biz_no=f"{TAG}PO-OPEN",
            operator_id=worker_user,
            occurred_at=dt.datetime.combine(today - dt.timedelta(days=days), dt.time(9, 0)),
            tenant_id=TENANT_ID,
        ))
        counts["stock_txn"] += 1

    # ---- 工资明细（按员工 × 月份）
    for (employee_id, month), bucket in wage_bucket.items():
        total = bucket["piece_amount"] + round(bucket["time_minutes"] / 60 * 25, 2)
        session.add(WageDetail(
            employee_id=employee_id,
            employee_no=bucket["employee_no"],
            employee_name=bucket["employee_name"],
            work_date=bucket["work_date"],
            period_month=month,
            piece_qty=_q(bucket["piece_qty"]),
            piece_amount=_money(bucket["piece_amount"]),
            time_minutes=_q(bucket["time_minutes"]),
            time_amount=_money(bucket["time_minutes"] / 60 * 25),
            total_amount=_money(total),
            report_count=bucket["report_count"],
            locked=0,
            tenant_id=TENANT_ID,
            remark=f"{TAG}演示数据",
        ))
        counts["wage_detail"] += 1

    # ---- 工资期间（当前月未锁、上月已锁）
    for delta in (1, 0):
        month = f"{(today.replace(day=1) - dt.timedelta(days=delta * 28)):%Y-%m}"
        existing = (
            await session.execute(
                select(WagePeriod).where(WagePeriod.tenant_id == TENANT_ID,
                                         WagePeriod.period_month == month)
            )
        ).scalars().first()
        if existing is None:
            session.add(WagePeriod(
                tenant_id=TENANT_ID, period_month=month,
                status="LOCKED" if delta == 1 else "OPEN",
                locked_at=dt.datetime.now() if delta == 1 else None,
            ))

    await session.flush()
    await rebuild_balances(session)
    return counts


def tasks_per_day_factor(rng: random.Random) -> float:
    """把标准工时换算成「实际耗时」的粗糙扰动系数（1.0~2.2 倍）。"""
    return rng.uniform(1.0, 2.2)


async def main_async(args) -> int:
    async with session_scope() as session:
        removed = await clear(session) if not args.keep else {}
        if args.clear_only:
            await session.commit()
            print(f"清理完成：{removed}")
            return 0
        if args.dry_run:
            await session.rollback()
            print(f"将清理：{removed}")
            print(f"将生成：{args.orders} 张工单 / {args.days} 天窗口")
            return 0
        counts = await seed(session, days=args.days, order_count=args.orders,
                            seed_value=args.seed)
        await session.commit()
        print(f"清理：{removed}")
        print(f"生成：{counts}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="报表演示数据生成器")
    parser.add_argument("--days", type=int, default=75, help="时间窗口天数，默认 75")
    parser.add_argument("--orders", type=int, default=36, help="工单数量，默认 36")
    parser.add_argument("--seed", type=int, default=20261030, help="随机种子")
    parser.add_argument("--keep", action="store_true", help="保留上次生成的演示数据")
    parser.add_argument("--clear-only", action="store_true", help="只清理不生成")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    args = parser.parse_args()
    if args.keep:
        args.orders = max(1, args.orders)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
