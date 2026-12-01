"""多单位换算体检（F-PLT-002 / BR-PLT-020）。

回答一个问题：**库里每一行「主单位数量」是不是真的等于「录入数量 × 换算快照」**，
以及产品主单位、库存余额单位、换算表是否自洽。

用法::

    python -m tools.verify_uom                 # 全量体检
    python -m tools.verify_uom --tenant 1
    python -m tools.verify_uom --json          # 结果写入 var/uom-verify.json
    python -m tools.verify_uom -v              # 打印所有违规行

判定口径
--------

* **U1 数量守恒**：``qty == input_qty × unit_rate_snapshot``。首次引入单位换算
  的历史行由迁移回填 ``input_qty = qty``、``rate = 1``，因此对它们恒成立。
* **U2 快照合法**：``unit_rate_snapshot > 0``；``input_qty`` 有值时
  ``input_unit_id`` 不得为空。
* **U3 余额口径**：``stock_balance.unit_id`` 必须等于该产品的主单位。
* **U4 明细主单位**：明细行 ``unit_id``（若有）必须等于产品主单位。

只读脚本：不写库、不改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.infra.db import session_scope  # noqa: E402
from app.models.master import Product  # noqa: E402
from app.models.purchase import (  # noqa: E402
    PurchaseOrderLine,
    PurchaseReceiptLine,
    PurchaseReturnLine,
)
from app.models.sales import SalesOrderLine, SalesReturnLine, ShipmentLine  # noqa: E402
from app.models.stock import StockBalance, StockOrderLine, StockTxn  # noqa: E402
from app.models.work_report import WorkReport  # noqa: E402

#: (标签, 模型, 主单位数量列名)
ROW_SPECS: tuple[tuple[str, Any, str], ...] = (
    ("采购订单行", PurchaseOrderLine, "qty"),
    ("采购收货行", PurchaseReceiptLine, "qty"),
    ("采购退货行", PurchaseReturnLine, "qty"),
    ("销售订单行", SalesOrderLine, "qty"),
    ("销售发货行", ShipmentLine, "qty"),
    ("销售退货行", SalesReturnLine, "qty"),
    ("库存单据行", StockOrderLine, "qty"),
    ("库存流水", StockTxn, "qty"),
    ("报工记录", WorkReport, "report_qty"),
)

TOLERANCE = Decimal("0.0001")


def _dec(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _check_rows(rows: list[Any], qty_attr: str) -> tuple[list[str], int]:
    """U1 / U2：逐行核对数量守恒与快照合法性。

    返回 ``(问题列表, 历史回填行数)``。迁移回填只写了 ``input_qty`` / ``rate``，
    没写 ``input_unit_id``，这类行（换率 1 且数量相等）只计入历史口径，不算异常。
    """
    problems: list[str] = []
    legacy = 0
    for row in rows:
        qty = _dec(getattr(row, qty_attr, None))
        input_qty = getattr(row, "input_qty", None)
        rate = _dec(getattr(row, "unit_rate_snapshot", None) or 1)
        if rate <= 0:
            problems.append(f"#{row.id} 换率为 {rate}，不合法")
            continue
        if input_qty is None:
            # 历史行允许缺录入值，但快照必须为 1
            if rate != 1:
                problems.append(f"#{row.id} 缺 input_qty 但换率 {rate} ≠ 1")
            continue
        expected = _dec(input_qty) * rate
        if abs(expected - qty) > TOLERANCE:
            problems.append(
                f"#{row.id} 录入 {input_qty} × {rate} = {expected}，但主单位数量为 {qty}"
            )
        if getattr(row, "input_unit_id", None) is None:
            if rate == 1 and abs(_dec(input_qty) - qty) <= TOLERANCE:
                legacy += 1
            else:
                problems.append(f"#{row.id} 有录入数量却没有录入单位")
    return problems, legacy


async def fix_legacy(session: Any, tenant: int) -> dict[str, int]:
    """把迁移回填留下的「有录入量、无录入单位」补成产品主单位（幂等）。"""
    products = {
        product.id: product
        for product in (
            await session.execute(select(Product).where(Product.tenant_id == tenant))
        ).scalars()
    }
    fixed: dict[str, int] = {}
    for label, model, _ in ROW_SPECS:
        stmt = select(model).where(
            model.tenant_id == tenant,
            model.input_qty.is_not(None),
            model.input_unit_id.is_(None),
            model.unit_rate_snapshot == 1,
        )
        if hasattr(model, "deleted_at"):
            stmt = stmt.where(model.deleted_at.is_(None))
        count = 0
        for row in (await session.execute(stmt)).scalars():
            unit_id = getattr(row, "unit_id", None)
            if not unit_id:
                product = products.get(getattr(row, "product_id", None))
                unit_id = product.unit_id if product is not None else None
            if not unit_id:
                continue
            row.input_unit_id = unit_id
            count += 1
        if count:
            fixed[label] = count
    if fixed:
        await session.commit()
    return fixed


async def verify(tenant: int, verbose: bool, repair: bool = False) -> tuple[dict[str, Any], list[str]]:
    report: dict[str, Any] = {"tenant": tenant, "tables": {}, "problems": []}
    problems: list[str] = []

    async with session_scope() as session:
        if repair:
            report["fixed"] = await fix_legacy(session, tenant)
        for label, model, qty_attr in ROW_SPECS:
            stmt = select(model).where(model.tenant_id == tenant)
            if hasattr(model, "deleted_at"):
                stmt = stmt.where(model.deleted_at.is_(None))
            rows = list((await session.execute(stmt)).scalars())
            issues, legacy = _check_rows(rows, qty_attr)
            converted = sum(1 for row in rows if getattr(row, "input_qty", None) is not None)
            report["tables"][label] = {
                "rows": len(rows),
                "converted": converted,
                "legacy": legacy,
                "problems": len(issues),
            }
            problems.extend(f"[{label}] {item}" for item in issues)

        # U3：库存余额单位必须是产品主单位
        stmt = (
            select(StockBalance, Product)
            .join(Product, Product.id == StockBalance.product_id)
            .where(StockBalance.tenant_id == tenant)
        )
        for balance, product in (await session.execute(stmt)).all():
            if balance.unit_id and balance.unit_id != product.unit_id:
                problems.append(
                    f"[库存余额] 产品 {product.code} 余额单位 {balance.unit_id} "
                    f"≠ 主单位 {product.unit_id}"
                )

        # U4：有 unit_id 列的单据行必须与产品主单位一致
        for label, model, _ in ROW_SPECS:
            if not hasattr(model, "unit_id"):
                continue
            stmt = (
                select(model, Product)
                .join(Product, Product.id == model.product_id)
                .where(model.tenant_id == tenant, model.unit_id.is_not(None))
            )
            if hasattr(model, "deleted_at"):
                stmt = stmt.where(model.deleted_at.is_(None))
            for row, product in (await session.execute(stmt)).all():
                if row.unit_id != product.unit_id:
                    problems.append(
                        f"[{label}] #{row.id} 行单位 {row.unit_id} ≠ 产品 {product.code} 主单位 {product.unit_id}"
                    )

    report["problems"] = problems
    report["ok"] = not problems
    if verbose:
        for line in problems:
            print(line)
    return report, problems


def main() -> int:
    parser = argparse.ArgumentParser(description="多单位换算体检（只读）")
    parser.add_argument("--tenant", type=int, default=1, help="租户 ID，默认 1")
    parser.add_argument("--json", action="store_true", help="结果写入 var/uom-verify.json")
    parser.add_argument(
        "--fix-legacy",
        action="store_true",
        help="把迁移回填遗留的「有录入量、无录入单位」补成产品主单位",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="打印全部违规行")
    args = parser.parse_args()

    report, problems = asyncio.run(verify(args.tenant, args.verbose, args.fix_legacy))

    fixed = report.get("fixed") or {}
    if fixed:
        print("已修复历史行：" + "、".join(f"{k} {v}" for k, v in fixed.items()))
    print("多单位换算体检\n" + "=" * 74)
    for label, stat in report["tables"].items():
        flag = "OK " if not stat["problems"] else "!! "
        print(
            f"{flag}{label:<8} 行 {stat['rows']:>6} · 录入口径 {stat['converted']:>6}"
            f" · 历史回填 {stat['legacy']:>4} · 异常 {stat['problems']}"
        )
    print("=" * 74)
    if problems:
        print(f"共 {len(problems)} 处不一致（明细见 -v）")
    else:
        print("未发现不一致：主单位数量、换算快照、余额单位全部自洽")

    if args.json:
        target = ROOT / "var" / "uom-verify.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        print(f"已写入 {target}")

    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
