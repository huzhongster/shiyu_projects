"""租户健康看板（只读）。

一眼看清这个租户「数据齐不齐、账实平不平、效期紧不紧、待办多不多」。

用法::

    python -m tools.tenant_health                 # 全量看板
    python -m tools.tenant_health --tenant 1
    python -m tools.tenant_health --json          # 写入 var/tenant-health.json
    python -m tools.tenant_health --strict        # 有严重项时退出码 1

四个板块
--------

1. **主数据**：产品 / 客户 / 供应商 / 仓库 / 员工 / 工艺路线 规模；
2. **单据漏斗**：采购、销售、生产、库存单据按状态分布；
3. **账实一致**：Σ结存数量 与 Σ流水签名数量 的差额（应为 0）；
4. **效期与待办**：过期 / 临期批次、长期草稿、失败导入任务。

只读脚本：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import sys
from collections import defaultdict
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.infra.db import session_scope  # noqa: E402
from app.models.system import ImportJob  # noqa: E402
from app.models.master import Customer, Employee, Product, Route, Supplier, Warehouse  # noqa: E402
from app.models.work_order import WorkOrder  # noqa: E402
from app.models.purchase import PurchaseOrder, PurchaseReceipt, PurchaseReturn  # noqa: E402
from app.models.sales import SalesOrder, SalesReturn, Shipment  # noqa: E402
from app.models.stock import Batch, StockBalance, StockOrder, StockTxn  # noqa: E402

MASTER_SPECS: tuple[tuple[str, Any], ...] = (
    ("产品", Product),
    ("客户", Customer),
    ("供应商", Supplier),
    ("仓库", Warehouse),
    ("员工", Employee),
    ("工艺路线", Route),
)

DOC_SPECS: tuple[tuple[str, Any], ...] = (
    ("采购订单", PurchaseOrder),
    ("采购收货", PurchaseReceipt),
    ("采购退货", PurchaseReturn),
    ("销售订单", SalesOrder),
    ("销售发货", Shipment),
    ("销售退货", SalesReturn),
    ("生产工单", WorkOrder),
    ("库存单据", StockOrder),
)

#: 长期未处理的草稿阈值（天）
STALE_DRAFT_DAYS = 7


def _live(model: Any) -> Any:
    """排除软删行（模型若没有软删列则不加条件）。"""
    column = getattr(model, "is_deleted", None)
    return column == 0 if column is not None else None


async def _scalar(session: Any, stmt: Any) -> Any:
    return (await session.execute(stmt)).scalar()


async def _count(session: Any, model: Any, tenant: int) -> int:
    stmt = select(func.count()).select_from(model).where(model.tenant_id == tenant)
    live = _live(model)
    if live is not None:
        stmt = stmt.where(live)
    return int(await _scalar(session, stmt) or 0)


async def _status_breakdown(session: Any, model: Any, tenant: int) -> dict[str, int]:
    column = getattr(model, "status", None) or getattr(model, "approve_status", None)
    if column is None:
        return {}
    stmt = (
        select(column, func.count())
        .where(model.tenant_id == tenant)
        .group_by(column)
    )
    live = _live(model)
    if live is not None:
        stmt = stmt.where(live)
    result: dict[str, int] = defaultdict(int)
    for status, count in (await session.execute(stmt)).all():
        result[str(status or "UNKNOWN")] += int(count)
    return dict(sorted(result.items()))


async def health(tenant: int) -> dict[str, Any]:
    report: dict[str, Any] = {"tenant": tenant, "master": {}, "docs": {}, "alerts": []}
    now = dt.datetime.now()

    async with session_scope() as session:
        # 1) 主数据
        report["master"] = {label: await _count(session, model, tenant)
                            for label, model in MASTER_SPECS}

        # 2) 单据漏斗
        report["docs"] = {label: await _status_breakdown(session, model, tenant)
                          for label, model in DOC_SPECS}

        # 3) 账实一致：Σ结存 vs Σ签名流水
        balance_total = Decimal(str(await _scalar(
            session,
            select(func.coalesce(func.sum(StockBalance.qty), 0))
            .where(StockBalance.tenant_id == tenant),
        ) or 0))
        txn_total = Decimal(str(await _scalar(
            session,
            select(func.coalesce(func.sum(StockTxn.direction * StockTxn.qty), 0))
            .where(StockTxn.tenant_id == tenant),
        ) or 0))
        diff = (balance_total - txn_total).quantize(Decimal("0.0001"))
        report["account"] = {
            "balanceQty": str(balance_total),
            "ledgerQty": str(txn_total),
            "diff": str(diff),
            "ok": diff == 0,
        }
        if diff != 0:
            report["alerts"].append({
                "level": "严重",
                "item": "账实不一致",
                "detail": f"结存合计 {balance_total} ≠ 流水合计 {txn_total}（差 {diff}）",
                "hint": "python -m tools.reset_demo_baseline 预演补期初",
            })

        # 4) 效期
        expired = int(await _scalar(
            session,
            select(func.count()).select_from(Batch).where(
                Batch.tenant_id == tenant,
                Batch.expire_at.is_not(None),
                Batch.expire_at <= now,
                Batch.qty > 0,
            ),
        ) or 0)
        near = int(await _scalar(
            session,
            select(func.count()).select_from(Batch).where(
                Batch.tenant_id == tenant,
                Batch.expire_at.is_not(None),
                Batch.expire_at > now,
                Batch.expire_at <= now + dt.timedelta(days=30),
                Batch.qty > 0,
            ),
        ) or 0)
        report["expiry"] = {"expired": expired, "near": near}
        if expired:
            report["alerts"].append({
                "level": "严重",
                "item": "已过期批次",
                "detail": f"{expired} 个批次已过到期日且仍有库存",
                "hint": "出库需填写覆盖原因；建议报废或退回",
            })
        elif near:
            report["alerts"].append({
                "level": "提示",
                "item": "临期批次",
                "detail": f"{near} 个批次 30 天内到期",
                "hint": "在库存流水页「批次台账」查看到期日",
            })

        # 5) 待办：长期草稿 + 失败导入
        stale_before = now - dt.timedelta(days=STALE_DRAFT_DAYS)
        stale = 0
        for _label, model in DOC_SPECS:
            column = getattr(model, "status", None)
            if column is None:
                continue
            stale += int(await _scalar(
                session,
                select(func.count()).select_from(model).where(
                    model.tenant_id == tenant,
                    column == "DRAFT",
                    model.created_at < stale_before,
                ),
            ) or 0)
        failed_jobs = int(await _scalar(
            session,
            select(func.count()).select_from(ImportJob).where(
                ImportJob.tenant_id == tenant,
                ImportJob.status.in_(("FAILED", "PARTIAL")),
            ),
        ) or 0)
        report["todo"] = {"staleDraft": stale, "failedImport": failed_jobs}
        if stale:
            report["alerts"].append({
                "level": "提示",
                "item": "长期草稿",
                "detail": f"{stale} 张单据草稿超过 {STALE_DRAFT_DAYS} 天未处理",
                "hint": "确认后推进，或作废清理",
            })
        if failed_jobs:
            report["alerts"].append({
                "level": "提示",
                "item": "导入任务异常",
                "detail": f"{failed_jobs} 个导入任务有失败行",
                "hint": "在数据导入中心下载错误清单",
            })

    report["ok"] = not any(item["level"] == "严重" for item in report["alerts"])
    return report


def _print(report: dict[str, Any]) -> None:
    print("租户健康看板\n" + "=" * 78)
    print(f"租户 {report['tenant']}\n")
    print("主数据：" + " · ".join(f"{k} {v}" for k, v in report["master"].items()))
    print()
    for label, stats in report["docs"].items():
        if not stats:
            continue
        total = sum(stats.values())
        detail = "，".join(f"{key} {value}" for key, value in stats.items())
        print(f"  {label:<8} {total:>4} 张（{detail}）")
    account = report["account"]
    print()
    print(f"账实一致：结存 {account['balanceQty']} / 流水 {account['ledgerQty']} "
          f"→ {'一致' if account['ok'] else '差 ' + account['diff']}")
    expiry = report["expiry"]
    print(f"效期管理：已过期 {expiry['expired']} · 临期 {expiry['near']}")
    todo = report["todo"]
    print(f"待办队列：长期草稿 {todo['staleDraft']} · 异常导入 {todo['failedImport']}")
    print("=" * 78)
    if report["alerts"]:
        for item in report["alerts"]:
            print(f"[{item['level']}] {item['item']}：{item['detail']}")
            print(f"        建议：{item['hint']}")
    else:
        print("未发现异常：主数据、单据、账实、效期、待办均正常")


def main() -> int:
    parser = argparse.ArgumentParser(description="租户健康看板（只读）")
    parser.add_argument("--tenant", type=int, default=1, help="租户 ID，默认 1")
    parser.add_argument("--json", action="store_true", help="写入 var/tenant-health.json")
    parser.add_argument("--strict", action="store_true", help="存在严重项时退出码 1")
    args = parser.parse_args()

    report = asyncio.run(health(args.tenant))
    _print(report)

    if args.json:
        target = ROOT / "var" / "tenant-health.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        print(f"已写入 {target}")

    return 0 if (report["ok"] or not args.strict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
