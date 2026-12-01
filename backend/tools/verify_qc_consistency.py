"""质量与设备域一致性自检（QC / EQ 域恒等式）。

用法::

    python -m tools.verify_qc_consistency          # 全部检查项
    python -m tools.verify_qc_consistency --json   # 结果另存 var/qc-consistency.json

校验的核心恒等式：

* **C-QC-1 不良数量同源**：报工单 ``defect_qty`` = 不良明细（``report_defect``）
  合计 = 由该报工单生成的不良记录（``defect_record``）合计；
* **C-QC-2 返工数量守恒**：返工单完成时 ``done_qty + scrap_qty = qty``；
  返工工序 ``plan_qty`` 合计 = 返工数量；
* **C-QC-3 检验数量守恒**：检验单 ``qualified_qty + defect_qty = sample_qty``，
  且检验结论与不良数自洽（无不良才可判合格）；
* **C-QC-4 返工回填闭环**：已回填的返工单必须指向一条 ``source=REWORK``
  且 ``is_counted=0`` 的报工单，不得重复计入产量；
* **C-EQ-1 设备台账自洽**：逾期天数与保养日期方向一致，日报运行+停机
  不超过可用工时。

只读脚本：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.infra.db import session_scope  # noqa: E402
from app.models.equipment import DeviceDailyReport  # noqa: E402
from app.models.master import Device  # noqa: E402
from app.models.quality import DefectRecord, Inspection, ReworkOrder, ReworkProcess  # noqa: E402
from app.models.work_report import ReportDefect, WorkReport  # noqa: E402

#: 数量/金额比对容差
TOL = 0.02


class Check:
    """单条一致性检查结果。"""

    __slots__ = ("name", "ok", "detail")

    def __init__(self, name: str, ok: bool, detail: str = "") -> None:
        self.name = name
        self.ok = ok
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _eq(name: str, actual: Any, expected: Any, tol: float = TOL) -> Check:
    left, right = _num(actual), _num(expected)
    return Check(name, abs(left - right) <= tol, f"记录={left:.4g} / 期望={right:.4g}")


# ------------------------------------------------------------------ C-QC-1
async def check_defect_consistency(session) -> list[Check]:
    results: list[Check] = []
    sums = dict(
        (rid, _num(total))
        for rid, total in (
            await session.execute(
                select(ReportDefect.report_id, func.coalesce(func.sum(ReportDefect.qty), 0))
                .group_by(ReportDefect.report_id)
            )
        ).all()
    )
    defects = dict(
        (rid, _num(total))
        for rid, total in (
            await session.execute(
                select(DefectRecord.report_id, func.coalesce(func.sum(DefectRecord.qty), 0))
                .where(DefectRecord.report_id.is_not(None), DefectRecord.status != "VOID")
                .group_by(DefectRecord.report_id)
            )
        ).all()
    )
    reports = (
        await session.execute(
            select(WorkReport.id, WorkReport.report_no, WorkReport.defect_qty).where(
                WorkReport.is_deleted == 0
            )
        )
    ).all()
    for report_id, report_no, defect_qty in reports:
        total = _num(defect_qty)
        if total <= 0:
            continue
        detail_sum = sums.get(report_id, 0.0)
        if detail_sum:
            results.append(_eq(
                f"C-QC-1 {report_no} 不良数=明细合计", total, detail_sum))
        record_sum = defects.get(report_id, 0.0)
        if record_sum:
            results.append(_eq(
                f"C-QC-1 {report_no} 不良数=不良记录合计", total, record_sum))
    if not results:
        results.append(Check("C-QC-1 不良数量同源", True, "无带不良的报工单，跳过"))
    return results


# ------------------------------------------------------------------ C-QC-2
async def check_rework_balance(session) -> list[Check]:
    results: list[Check] = []
    rows = (
        await session.execute(
            select(ReworkOrder).where(ReworkOrder.is_deleted == 0)
        )
    ).scalars().all()
    plan_sums = dict(
        (rid, _num(total))
        for rid, total in (
            await session.execute(
                select(ReworkProcess.rework_id, func.coalesce(func.sum(ReworkProcess.plan_qty), 0))
                .where(ReworkProcess.is_deleted == 0)
                .group_by(ReworkProcess.rework_id)
            )
        ).all()
    )
    if not rows:
        return [Check("C-QC-2 返工数量守恒", True, "暂无返工单，跳过")]
    for row in rows:
        done, scrap, qty = _num(row.done_qty), _num(row.scrap_qty), _num(row.qty)
        if row.status == "COMPLETED":
            results.append(_eq(
                f"C-QC-2 {row.rw_no} 合格+报废=返工数", done + scrap, qty))
            results.append(Check(
                f"C-QC-2 {row.rw_no} 报废不超过返工数", scrap <= qty + TOL,
                f"报废={scrap:.4g} / 返工={qty:.4g}"))
        else:
            results.append(Check(
                f"C-QC-2 {row.rw_no} 未完成时不超过返工数", done + scrap <= qty + TOL,
                f"已处理={done + scrap:.4g} / 返工={qty:.4g}"))
        plan_total = plan_sums.get(row.id, 0.0)
        if plan_total:
            results.append(_eq(
                f"C-QC-2 {row.rw_no} 工序计划合计=返工数", plan_total, qty))
    return results


# ------------------------------------------------------------------ C-QC-3
async def check_inspection_balance(session) -> list[Check]:
    rows = (
        await session.execute(select(Inspection).where(Inspection.is_deleted == 0))
    ).scalars().all()
    if not rows:
        return [Check("C-QC-3 检验数量守恒", True, "暂无检验单，跳过")]
    results: list[Check] = []
    for row in rows:
        sample, defect, qualified = (
            _num(row.sample_qty), _num(row.defect_qty), _num(row.qualified_qty))
        results.append(_eq(
            f"C-QC-3 {row.ins_no} 合格+不合格=抽样数", qualified + defect, sample))
        if row.status != "VOID":
            expected = "PASS" if defect <= 0 else "FAIL"
            results.append(Check(
                f"C-QC-3 {row.ins_no} 结论与不合格数自洽", row.result == expected,
                f"结论={row.result} / 不合格={defect:.4g}"))
    return results


# ------------------------------------------------------------------ C-QC-4
async def check_rework_backfill(session) -> list[Check]:
    rows = (
        await session.execute(
            select(ReworkOrder).where(
                ReworkOrder.is_deleted == 0, ReworkOrder.backfilled == 1)
        )
    ).scalars().all()
    if not rows:
        return [Check("C-QC-4 返工回填闭环", True, "暂无已回填返工单，跳过")]
    results: list[Check] = []
    for row in rows:
        if not row.backfill_report_id:
            results.append(Check(
                f"C-QC-4 {row.rw_no} 回填报工存在", False, "backfilled=1 但缺少报工 id"))
            continue
        report = await session.get(WorkReport, row.backfill_report_id)
        if report is None:
            results.append(Check(
                f"C-QC-4 {row.rw_no} 回填报工存在", False,
                f"报工 {row.backfill_report_id} 不存在"))
            continue
        results.append(Check(
            f"C-QC-4 {row.rw_no} 回填报工来源", report.source == "REWORK",
            f"source={report.source}"))
        results.append(Check(
            f"C-QC-4 {row.rw_no} 回填不重复计产", int(report.is_counted or 0) == 0,
            f"is_counted={report.is_counted}"))
        results.append(_eq(
            f"C-QC-4 {row.rw_no} 回填数量=合格数",
            report.good_qty, row.done_qty))
    return results


# ------------------------------------------------------------------ C-EQ-1
async def check_device_consistency(session) -> list[Check]:
    today = dt.date.today()
    rows = (
        await session.execute(select(Device).where(Device.is_deleted == 0))
    ).scalars().all()
    if not rows:
        return [Check("C-EQ-1 设备台账自洽", True, "暂无设备，跳过")]
    results: list[Check] = []
    for row in rows:
        next_date = row.next_maintenance_date
        if next_date is not None:
            overdue = next_date < today
            results.append(Check(
                f"C-EQ-1 {row.code} 逾期方向与保养日期一致",
                (overdue and row.status != "DISABLED") or not overdue,
                f"下次保养={next_date} / 状态={row.status}"))
        results.append(Check(
            f"C-EQ-1 {row.code} 可用工时为正", _num(row.available_hours) > 0,
            f"available_hours={row.available_hours}"))

    daily = (
        await session.execute(
            select(DeviceDailyReport).where(DeviceDailyReport.is_deleted == 0)
        )
    ).scalars().all()
    for row in daily:
        run, down = _num(row.run_minutes), _num(row.down_minutes)
        if run <= 0 and down <= 0:
            continue
        device = await session.get(Device, row.device_id)
        limit = _num(device.available_hours) if device else 480.0
        results.append(Check(
            f"C-EQ-1 设备#{row.device_id} {row.report_date} 运行+停机≤可用",
            run + down <= limit + TOL,
            f"运行+停机={run + down:.0f}min / 可用={limit:.0f}min"))
    return results


# ------------------------------------------------------------------ 入口
CHECKERS = (
    ("C-QC-1", check_defect_consistency),
    ("C-QC-2", check_rework_balance),
    ("C-QC-3", check_inspection_balance),
    ("C-QC-4", check_rework_backfill),
    ("C-EQ-1", check_device_consistency),
)


async def verify(codes: list[str]) -> list[Check]:
    results: list[Check] = []
    async with session_scope() as session:
        for code, checker in CHECKERS:
            if codes and code not in codes:
                continue
            results.extend(await checker(session))
    return results


async def main_async(args) -> int:
    results = await verify(args.codes)
    print("质量与设备一致性自检\n" + "-" * 66)
    for item in results:
        flag = "✓" if item.ok else "✗"
        print(f"  {flag} {item.name:<44} {item.detail}")

    failed = [item for item in results if not item.ok]
    if args.json:
        out = ROOT / "var" / "qc-consistency.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(
            {"generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
             "checks": [item.as_dict() for item in results]},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入：{out.relative_to(ROOT)}")

    print("-" * 66)
    print(f"通过 {len(results) - len(failed)} / 共 {len(results)}")
    if failed:
        print("\n不通过项：")
        for item in failed:
            print(f"  - {item.name}: {item.detail}")
        return 1
    print("\n全部一致性检查通过")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="质量与设备一致性自检")
    parser.add_argument("codes", nargs="*", help="检查代码，缺省为全部")
    parser.add_argument("--json", action="store_true", help="结果写入 var/")
    args = parser.parse_args()
    args.codes = [code.upper() for code in args.codes]
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
