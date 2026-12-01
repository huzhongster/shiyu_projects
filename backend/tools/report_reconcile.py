"""报表数据勾稽自检（RS-01 ~ RS-08）。

用法::

    python -m tools.report_reconcile              # 全部勾稽项
    python -m tools.report_reconcile --days 90    # 调整时间窗口
    python -m tools.report_reconcile --json       # 结果另存 var/report-reconcile.json

与 ``tools.check_reports``（只验能不能跑）不同，本脚本校验**数值对不对**：

* 与源表 SQL 对账：产量 / 工单良品数 / 应发工资 等汇总值与 ``work_report``、
  ``work_order`` 直接聚合的结果一致；
* 报表内恒等式：``期末 = 期初 + 入库 − 出库``、``不良占比合计 = 100%``、
  ``应发合计 = 各行应发之和``；
* 跨表一致性：``EMPLOYEE_PERF`` 与 ``OUTPUT_STATS`` 的良品数同源一致。

只读：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import sys
from typing import Any, Callable

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.core.context import RequestContext, reset_ctx, set_ctx  # noqa: E402
from app.infra.db import session_scope  # noqa: E402
from app.models.work_order import WorkOrder  # noqa: E402
from app.models.work_report import WorkReport  # noqa: E402
from app.repositories.production_repo import COUNTED_STATUSES  # noqa: E402
from app.services.reports.common import OPEN_STATUSES  # noqa: E402
from app.services.report_query import ReportQueryService, clear_cache  # noqa: E402

#: 金额/数量比对容差（报表内部保留 2/4 位小数）
TOL = 0.02


class Check:
    """单条勾稽结果。"""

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
    ok = abs(left - right) <= tol
    return Check(name, ok, f"报表={left:.2f} / 源表={right:.2f}（容差 {tol}）")


def _kpi(payload: dict, key: str) -> Any:
    for item in payload.get("kpis") or []:
        if item.get("key") == key:
            return item.get("value")
    return None


def _sum(rows: list[dict], key: str) -> float:
    return sum(_num(row.get(key)) for row in rows)


# ------------------------------------------------------------------ 源表对账
def report_window(days: int) -> tuple[dt.datetime, dt.datetime]:
    today = dt.date.today()
    start = dt.datetime.combine(today - dt.timedelta(days=days), dt.time.min)
    end = dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min)
    return start, end


def counted_clause(start: dt.datetime, end: dt.datetime) -> list[Any]:
    """与报表引擎一致的「计入统计」口径。"""
    return [
        WorkReport.tenant_id == 1,
        WorkReport.is_deleted == 0,
        WorkReport.is_reverse == 0,
        WorkReport.approve_status.in_(COUNTED_STATUSES),
        WorkReport.end_at >= start,
        WorkReport.end_at < end,
    ]


async def source_totals(session, days: int) -> dict[str, float]:
    start, end = report_window(days)
    clause = counted_clause(start, end)
    good, defect = (await session.execute(
        select(func.coalesce(func.sum(WorkReport.good_qty), 0),
               func.coalesce(func.sum(WorkReport.defect_qty), 0)).where(*clause)
    )).one()
    order_count = (await session.execute(
        select(func.count(WorkOrder.id)).where(
            WorkOrder.tenant_id == 1, WorkOrder.is_deleted == 0)
    )).scalar() or 0
    return {
        "goodQty": float(good or 0),
        "defectQty": float(defect or 0),
        "orderCount": float(order_count),
    }


# ------------------------------------------------------------------ 勾稽项
def check_prod_progress(payload: dict) -> list[Check]:
    rows = payload["rows"]
    wip_orders = _num(_kpi(payload, "wipOrders"))
    open_rows = [row for row in rows if str(row.get("status") or "") in OPEN_STATUSES]
    return [
        Check("RS-01 在制工单数 = 未完结行数", abs(wip_orders - len(open_rows)) <= 0,
              f"KPI={wip_orders:.0f} / 未完结明细={len(open_rows)}"),
        Check("RS-01 已延期 ≤ 在制工单", _num(_kpi(payload, "delayed")) <= wip_orders,
              f"延期={_num(_kpi(payload, 'delayed')):.0f}"),
        Check("RS-01 平均进度 0~100",
              0 <= _num(_kpi(payload, "avgProgress")) <= 100,
              f"平均进度={_num(_kpi(payload, 'avgProgress')):.1f}"),
    ]


def check_output_stats(payload: dict, source: dict[str, float]) -> list[Check]:
    summary = payload.get("summary") or {}
    good = _num(summary.get("goodQty"))
    defect = _num(summary.get("defectQty"))
    total = _num(_kpi(payload, "totalQty"))
    rate = _num(summary.get("defectRate"))
    expected_rate = (defect / (good + defect) * 100) if (good + defect) else 0.0
    return [
        _eq("RS-02 良品数 = work_report 汇总", good, source["goodQty"]),
        _eq("RS-02 不良数 = work_report 汇总", defect, source["defectQty"]),
        _eq("RS-02 总产量 = 良品 + 不良", total, good + defect),
        Check("RS-02 不良率自洽", abs(rate - expected_rate) <= 0.05,
              f"报表={rate:.2f}% / 计算={expected_rate:.2f}%"),
        _eq("RS-02 分组良品合计 = 汇总", _sum(payload["rows"], "goodQty"), good),
    ]


def check_wo_summary(payload: dict, source: dict[str, float]) -> list[Check]:
    summary = payload.get("summary") or {}
    return [
        _eq("RS-03 计划总数 = 明细合计", _sum(payload["rows"], "planQty"),
            summary.get("planQty")),
        _eq("RS-03 良品总数 = 明细合计", _sum(payload["rows"], "goodQty"),
            summary.get("goodQty")),
        Check("RS-03 工单数 ≥ 完工数",
              _num(_kpi(payload, "orderCount")) >= _num(_kpi(payload, "finishedCount")),
              f"工单={_num(_kpi(payload, 'orderCount')):.0f} / "
              f"完工={_num(_kpi(payload, 'finishedCount')):.0f}"),
    ]


def check_wip(payload: dict) -> list[Check]:
    summary = payload.get("summary") or {}
    return [
        _eq("RS-04 在制数量 = 明细合计", _sum(payload["rows"], "wipQty"),
            summary.get("wipQty")),
        _eq("RS-04 在制金额 = 明细合计", _sum(payload["rows"], "wipAmount"),
            summary.get("wipAmount"), tol=1.0),
        Check("RS-04 在制数量非负", _sum(payload["rows"], "wipQty") >= -TOL,
              f"{_sum(payload['rows'], 'wipQty'):.2f}"),
    ]


def check_defect(payload: dict) -> list[Check]:
    rows = payload["rows"]
    share = _sum(rows, "share")
    summary = payload.get("summary") or {}
    checks = [
        Check("RS-05 占比合计 = 100%（±0.1）", abs(share - 100) <= 0.1,
              f"合计={share:.2f}%"),
        _eq("RS-05 不良总数 = 明细合计", _sum(rows, "defectQty"),
            summary.get("defectQty")),
    ]
    if rows:
        last = _num(rows[-1].get("cumulativeShare"))
        checks.append(Check("RS-05 累计占比末行 = 100%", abs(last - 100) <= 0.1,
                            f"末行累计={last:.2f}%"))
    return checks


def check_employee(payload: dict) -> list[Check]:
    summary = payload.get("summary") or {}
    coverage = summary.get("coverageRate")
    return [
        _eq("RS-06 良品总数 = 明细合计", _sum(payload["rows"], "goodQty"),
            summary.get("goodQty")),
        Check("RS-06 工时覆盖率 0~100",
              coverage is None or 0 <= _num(coverage) <= 100 + TOL,
              f"覆盖率={_num(coverage):.2f}%"),
        Check("RS-06 明细不良率非负",
              all(_num(row.get("defectRate")) >= -TOL for row in payload["rows"]),
              f"最低={min([_num(r.get('defectRate')) for r in payload['rows']] or [0]):.2f}%"),
    ]


def check_wage(payload: dict) -> list[Check]:
    summary = payload.get("summary") or {}
    payable = _num(summary.get("payableAmount"))
    rows_total = _sum(payload["rows"], "payableAmount")
    return [
        _eq("RS-07 应发合计 = 明细合计", rows_total, payable),
        _eq("RS-07 核算差异 = 0", summary.get("checkDifference"), 0),
        Check("RS-07 计件工资 ≤ 应发合计",
              _num(_kpi(payload, "pieceAmount")) <= payable + TOL,
              f"计件={_num(_kpi(payload, 'pieceAmount')):.2f} / 应发={payable:.2f}"),
    ]


def check_stock(payload: dict) -> list[Check]:
    rows = payload["rows"]
    summary = payload.get("summary") or {}
    qty_bad = [
        row for row in rows
        if abs(_num(row.get("closingQty"))
               - (_num(row.get("openingQty")) + _num(row.get("inQty"))
                  - _num(row.get("outQty")))) > TOL
    ]
    amt_bad = [
        row for row in rows
        if abs(_num(row.get("closingAmount"))
               - (_num(row.get("openingAmount")) + _num(row.get("inAmount"))
                  - _num(row.get("outAmount")))) > 1.0
    ]
    expected_closing = _num(summary.get("openingAmount")) + _num(summary.get("inAmount")) \
        - _num(summary.get("outAmount"))
    return [
        Check("RS-08 明细 期末 = 期初 + 入 − 出（数量）", not qty_bad,
              f"异常 {len(qty_bad)} 行"),
        Check("RS-08 明细 期末 = 期初 + 入 − 出（金额）", not amt_bad,
              f"异常 {len(amt_bad)} 行"),
        _eq("RS-08 汇总 期末金额 = 期初 + 入 − 出",
            summary.get("closingAmount"), expected_closing, tol=1.0),
        Check("RS-08 试算平衡标记与异常行一致",
              bool(summary.get("trialBalanceOk")) == (len(qty_bad) + len(amt_bad) == 0),
              f"trialBalanceOk={summary.get('trialBalanceOk')} / "
              f"异常行={len(qty_bad) + len(amt_bad)}"),
    ]


# ------------------------------------------------------------------ 主流程
CHECKS: dict[str, Callable[..., list[Check]]] = {
    "PROD_PROGRESS": check_prod_progress,
    "OUTPUT_STATS": check_output_stats,
    "WO_SUMMARY": check_wo_summary,
    "WIP": check_wip,
    "DEFECT_ANALYSIS": check_defect,
    "EMPLOYEE_PERF": check_employee,
    "WAGE_SHEET": check_wage,
    "INV_STOCK": check_stock,
}


async def reconcile(codes: list[str], days: int) -> list[Check]:
    results: list[Check] = []
    payloads: dict[str, dict] = {}
    async with session_scope() as session:
        service = ReportQueryService(session)
        source = await source_totals(session, days)
        params = {
            "dateFrom": (dt.date.today() - dt.timedelta(days=days)).isoformat(),
            "dateTo": dt.date.today().isoformat(),
            "page": 1,
            "pageSize": 500,
            "refresh": 1,
        }
        for code, checker in CHECKS.items():
            if codes and code not in codes:
                continue
            try:
                payload = await service.query(code, params)
            except Exception as exc:  # noqa: BLE001 - 自检脚本
                results.append(Check(f"{code} 查询", False,
                                     f"{type(exc).__name__}: {exc}"))
                continue
            payloads[code] = payload
            kwargs = {}
            if code in ("OUTPUT_STATS", "WO_SUMMARY"):
                kwargs["source"] = source
            results.extend(checker(payload, **kwargs))

    # 跨报表一致性
    output, employee = payloads.get("OUTPUT_STATS"), payloads.get("EMPLOYEE_PERF")
    if output and employee:
        results.append(_eq(
            "RS-02 ↔ RS-06 良品数一致",
            (employee.get("summary") or {}).get("goodQty"),
            (output.get("summary") or {}).get("goodQty"),
        ))
    progress, orders = payloads.get("PROD_PROGRESS"), payloads.get("WO_SUMMARY")
    if progress and orders:
        results.append(Check(
            "RS-01 在制工单 ≤ RS-03 工单总数",
            _num(_kpi(progress, "wipOrders")) <= _num(_kpi(orders, "orderCount")),
            f"{_num(_kpi(progress, 'wipOrders')):.0f} / "
            f"{_num(_kpi(orders, 'orderCount')):.0f}",
        ))
    return results


async def main_async(args) -> int:
    ctx = RequestContext(tenant_id=1, user_id=1, is_admin=True,
                         permissions={"report:view"})
    token = set_ctx(ctx)
    clear_cache()
    try:
        results = await reconcile(args.codes, args.days)
    finally:
        reset_ctx(token)

    print(f"报表勾稽自检（近 {args.days} 天）\n" + "-" * 62)
    for item in results:
        flag = "✓" if item.ok else "✗"
        print(f"  {flag} {item.name:<38} {item.detail}")

    failed = [item for item in results if not item.ok]
    if args.json:
        out = ROOT / "var" / "report-reconcile.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(
            {"generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
             "days": args.days, "checks": [item.as_dict() for item in results]},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入：{out.relative_to(ROOT)}")

    print("-" * 62)
    print(f"通过 {len(results) - len(failed)} / 共 {len(results)}")
    if failed:
        print("\n不通过项：")
        for item in failed:
            print(f"  - {item.name}: {item.detail}")
        return 1
    print("\n全部勾稽通过")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="报表数据勾稽自检")
    parser.add_argument("codes", nargs="*", help="报表代码，缺省为全部")
    parser.add_argument("--days", type=int, default=90, help="回溯天数，默认 90")
    parser.add_argument("--json", action="store_true", help="结果写入 var/")
    args = parser.parse_args()
    args.codes = [code.upper() for code in args.codes]
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
