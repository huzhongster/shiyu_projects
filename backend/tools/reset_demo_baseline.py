"""演示库库存基线治理（BASELINE-RESET）。

**只修库存恒等式，不动任何业务单据、不动余额数量。**

问题
----
历史演示数据（``DEMO-*``）直接写 ``stock_balance`` 而没有配套写 ``stock_txn``，
或者写了 ``stock_txn`` 却把 ``balance_after`` 留在 0。结果：

* ``stock_balance.qty`` ≠ Σ签名流水 —— ``audit_cross_module`` 的 I2-1 不通过；
* 37 条流水的 ``balance_after = 0``，逐笔结存不可信。

治理口径
--------
**余额是业务事实，流水是缺失的。** 因此不重算余额（那会把库存算成负数），
而是给每个「余额 ≠ Σ流水」的 ``(产品, 仓库)`` 补一条 **期初结转** 流水：

* ``biz_type = 'OPENING'``，``biz_no = 'BASE-OPEN-{产品}-{仓库}'``
* 数量 = ``余额 − Σ流水``（正数入、负数出），成本取余额均价
* 发生时间 = 该组最早流水的 1 秒之前（无流水则 2000-01-01）
* 补完之后按 ``(occurred_at, id)`` 顺序重放，刷新该组全部 ``balance_after``

于是恒等式成立、余额一分不变、历史流水一条不删。

用法::

    python -m tools.reset_demo_baseline                 # 预演（默认，不写库）
    python -m tools.reset_demo_baseline --apply         # 真正写库（自动备份）
    python -m tools.reset_demo_baseline --apply --no-backup
    python -m tools.reset_demo_baseline --product 1 --product 2   # 只治指定产品

幂等：重复执行不会重复插入期初流水，结果收敛。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import pathlib
import shutil
import sys
from collections import defaultdict
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select, update  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.infra.db import session_scope  # noqa: E402
from app.models.master import Product, ProductUnit  # noqa: E402
from app.models.purchase import PurchaseReceipt, PurchaseReceiptLine  # noqa: E402
from app.models.work_report import WorkReport  # noqa: E402
from app.repositories.production_repo import counted_flag  # noqa: E402
from app.models.stock import StockBalance, StockTxn  # noqa: E402

#: 恒等式容差
TOL = 0.0001
#: 期初流水标记
OPENING_BIZ = "OPENING"
#: 明细最多打印行数
DETAIL_LIMIT = 8
#: 无历史流水时的期初时间
FALLBACK_AT = dt.datetime(2000, 1, 1, 0, 0, 0)
#: 历史种子单据标记（与 tools/audit_cross_module.py 保持一致）
LEGACY_MARKS = ("DEMO", "SEED", "MOCK", "SAMPLE")


def _is_legacy(text: Any) -> bool:
    upper = str(text or "").upper()
    return any(mark in upper for mark in LEGACY_MARKS)


def _dec(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _q4(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"))


def _db_path() -> pathlib.Path | None:
    url = str(settings.database_url)
    if not url.startswith("sqlite"):
        return None
    tail = url.split(":///", 1)[-1].split("?", 1)[0]
    path = pathlib.Path(tail)
    return path if path.is_absolute() else (ROOT / path).resolve()


def _opening_no(product_id: int, warehouse_id: int) -> str:
    return f"BASE-OPEN-{product_id}-{warehouse_id}"


class Group:
    """一个 (产品, 仓库) 的恒等式状态。"""

    __slots__ = ("product_id", "warehouse_id", "product_name", "balance", "ledger",
                 "txn_count", "zero_rows")

    def __init__(self, product_id: int, warehouse_id: int, product_name: str) -> None:
        self.product_id = product_id
        self.warehouse_id = warehouse_id
        self.product_name = product_name
        self.balance = Decimal("0")
        self.ledger = Decimal("0")
        self.txn_count = 0
        self.zero_rows = 0

    @property
    def diff(self) -> Decimal:
        return _q4(self.balance - self.ledger)

    @property
    def label(self) -> str:
        return f"{self.product_name or self.product_id}@{self.warehouse_id}"


async def _load(session, tenant: int) -> dict[tuple[int, int], Group]:
    names = dict(
        (row[0], row[1]) for row in (
            await session.execute(
                select(Product.id, Product.name).where(Product.tenant_id == tenant)
            )
        ).all()
    )
    groups: dict[tuple[int, int], Group] = {}

    def group(product_id: int, warehouse_id: int) -> Group:
        key = (product_id, warehouse_id)
        if key not in groups:
            groups[key] = Group(product_id, warehouse_id, names.get(product_id, ""))
        return groups[key]

    for product_id, warehouse_id, qty in (
        await session.execute(
            select(StockBalance.product_id, StockBalance.warehouse_id, StockBalance.qty)
            .where(StockBalance.tenant_id == tenant)
        )
    ).all():
        group(product_id, warehouse_id).balance += _dec(qty)

    for product_id, warehouse_id, direction, qty, balance_after in (
        await session.execute(
            select(StockTxn.product_id, StockTxn.warehouse_id, StockTxn.direction,
                   StockTxn.qty, StockTxn.balance_after)
            .where(StockTxn.tenant_id == tenant)
        )
    ).all():
        item = group(product_id, warehouse_id)
        item.ledger += _dec(qty) * (1 if direction == 1 else -1)
        item.txn_count += 1
        if _dec(balance_after) == 0:
            item.zero_rows += 1
    return groups


async def _sync_orphan_receipts(session, tenant: int, apply: bool) -> list[str]:
    """已审核收货单缺少 PUR_IN 流水 → 按收货行补流水，并同步余额。

    这是 I1-3「收货审核必须入库」的逆向修复：只处理「已审核却没有任何流水」的单据，
    且同步给 `stock_balance` 加上等量，保证 I2-1 恒等式不被打破。
    """
    have = set((await session.execute(
        select(StockTxn.biz_no).where(StockTxn.tenant_id == tenant,
                                      StockTxn.biz_type == "PUR_IN")
    )).scalars().all())
    receipts = (await session.execute(
        select(PurchaseReceipt).where(PurchaseReceipt.tenant_id == tenant,
                                      PurchaseReceipt.status == "AUDITED",
                                      PurchaseReceipt.is_deleted == 0)
    )).scalars().all()
    # 历史种子单据不在治理范围：它们绕过服务层建单，余额通常已经单独写过，
    # 再补流水会重复计量库存；审计也把它们排除在判负之外。
    orphans = [
        row for row in receipts
        if row.receipt_no not in have and not _is_legacy(row.receipt_no)
    ]
    log: list[str] = []
    if not orphans:
        return log

    for receipt in orphans:
        lines = (await session.execute(
            select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.tenant_id == tenant,
                PurchaseReceiptLine.receipt_id == receipt.id,
                PurchaseReceiptLine.is_deleted == 0,
            )
        )).scalars().all()
        if not lines:
            log.append(f"{receipt.receipt_no}: 无收货行，跳过（请人工确认）")
            continue
        occurred_at = receipt.audited_at or dt.datetime.combine(
            receipt.receipt_date or FALLBACK_AT.date(), dt.time(0, 0))
        warehouse_id = receipt.warehouse_id or 0
        log.append(f"{receipt.receipt_no}: 已审核但缺入库流水 → 补 {len(lines)} 条 PUR_IN")
        if not apply:
            continue
        for index, line in enumerate(lines, start=1):
            qty = _dec(line.qty)
            if qty <= 0:
                continue
            price = _dec(line.price)
            session.add(StockTxn(
                tenant_id=tenant,
                txn_no=f"{receipt.receipt_no}-IN{index}",
                product_id=line.product_id,
                product_code=line.product_code,
                product_name=line.product_name,
                warehouse_id=warehouse_id,
                batch_no=line.batch_no,
                direction=1,
                qty=_q4(qty),
                unit_cost=price,
                amount=(qty * price).quantize(Decimal("0.01")),
                biz_type="PUR_IN",
                biz_id=receipt.id,
                biz_no=receipt.receipt_no,
                biz_line_id=line.id,
                balance_after=Decimal("0"),
                occurred_at=occurred_at,
                remark="基线治理：已审核收货单缺失的入库流水（reset_demo_baseline）",
            ))
            balance = (await session.execute(
                select(StockBalance).where(
                    StockBalance.tenant_id == tenant,
                    StockBalance.product_id == line.product_id,
                    StockBalance.warehouse_id == warehouse_id,
                ).limit(1)
            )).scalars().first()
            if balance is None:
                session.add(StockBalance(
                    tenant_id=tenant, product_id=line.product_id,
                    warehouse_id=warehouse_id, location_id=0, batch_no="",
                    qty=_q4(qty), avg_cost=price,
                ))
            else:
                balance.qty = _q4(_dec(balance.qty) + qty)
                if price > 0 and _dec(balance.avg_cost) <= 0:
                    balance.avg_cost = price
        await session.flush()
    return log


async def _sync_counted_flags(session, tenant: int, apply: bool) -> list[str]:
    """把冗余字段 ``is_counted`` 拉回唯一口径（I2-12）。

    口径来源：``app.repositories.production_repo.counted_report_clause()``。
    冗余标记一旦和 ``approve_status`` 漂移，前端筛选与产量口径就会各说各话。
    """
    rows = (await session.execute(
        select(WorkReport.id, WorkReport.report_no, WorkReport.approve_status,
               WorkReport.is_reverse, WorkReport.source, WorkReport.is_counted,
               WorkReport.is_deleted)
        .where(WorkReport.tenant_id == tenant)
    )).all()
    drift = []
    for rid, no, status, reverse, source, stored, deleted in rows:
        expected = 0 if deleted else counted_flag(status, reverse, source)
        if int(stored or 0) != expected:
            drift.append((rid, no, int(stored or 0), expected))
    if not drift:
        return []
    log = [f"报工 is_counted 漂移 {len(drift)} 行（口径：计数状态 + 非冲销 + 非返工回填）"]
    for _rid, no, stored, expected in drift[:DETAIL_LIMIT]:
        log.append(f"  {no}: {stored} → {expected}")
    if len(drift) > DETAIL_LIMIT:
        log.append(f"  … 另有 {len(drift) - DETAIL_LIMIT} 行")
    if apply:
        for rid, _no, _stored, expected in drift:
            await session.execute(
                update(WorkReport).where(WorkReport.id == rid)
                .values(is_counted=expected)
            )
        await session.flush()
    return log


async def _sync_product_units(session, tenant: int, apply: bool) -> list[str]:
    """把产品换算表拉回自洽口径（F-PLT-002）。

    口径：每个产品有且仅有一行基准行（``is_base=1``、``rate=1``、
    ``unit_id == Product.unit_id``），且至多一个「默认录入单位」。换算表是唯一
    真相源，一旦与 ``Product.unit_id`` 漂移，报工与单据的录入口径就会分叉。
    """
    products = list((await session.execute(
        select(Product).where(Product.tenant_id == tenant)
    )).scalars())
    rows = list((await session.execute(
        select(ProductUnit).where(ProductUnit.tenant_id == tenant)
    )).scalars())
    by_product: dict[int, list[ProductUnit]] = defaultdict(list)
    for row in rows:
        if int(getattr(row, "is_deleted", 0) or 0) == 0:
            by_product[row.product_id].append(row)

    drift: list[str] = []
    created: list[ProductUnit] = []
    patches: list[tuple[ProductUnit, dict[str, Any]]] = []
    product_patches: list[tuple[Product, int]] = []

    for product in products:
        items = sorted(
            [row for row in by_product.get(product.id, [])
             if (row.status or "ACTIVE") == "ACTIVE"],
            key=lambda row: (row.seq or 0, row.id),
        )
        bases = [row for row in items if int(row.is_base or 0) == 1]
        base_unit = product.unit_id or (bases[0].unit_id if bases else
                                        (items[0].unit_id if items else None))
        if base_unit is None:
            drift.append(f"产品 {product.code}: 主单位与换算表均为空，无法推断（已跳过）")
            continue
        if product.unit_id != base_unit:
            drift.append(f"产品 {product.code}: 主单位 {product.unit_id} → {base_unit}（按基准行回填）")
            product_patches.append((product, base_unit))

        matched = [row for row in items if row.unit_id == base_unit]
        if not matched:
            drift.append(f"产品 {product.code}: 换算表缺基准行（补 1 单位 = 1 主单位）")
            created.append(ProductUnit(
                tenant_id=tenant, product_id=product.id, unit_id=base_unit,
                rate=Decimal("1"), is_base=1,
                is_default_input=0 if items else 1, seq=0, status="ACTIVE",
            ))
            continue

        head = matched[0]
        if int(head.is_base or 0) != 1 or _dec(head.rate) != Decimal("1"):
            drift.append(
                f"产品 {product.code}: 基准行异常（is_base={head.is_base}, rate={head.rate}）"
            )
            patches.append((head, {"is_base": 1, "rate": Decimal("1")}))
        for other in items:
            if other is not head and int(other.is_base or 0) == 1:
                drift.append(f"产品 {product.code}: 基准行重复，保留 #{head.id}，清除 #{other.id}")
                patches.append((other, {"is_base": 0}))

        defaults = [row for row in items if int(row.is_default_input or 0) == 1]
        if not defaults:
            drift.append(f"产品 {product.code}: 无默认录入单位，设为基准行 #{head.id}")
            patches.append((head, {"is_default_input": 1}))
        elif len(defaults) > 1:
            drift.append(
                f"产品 {product.code}: 默认录入单位 {len(defaults)} 个，收敛为 1 个"
            )
            for extra in defaults[1:]:
                patches.append((extra, {"is_default_input": 0}))

    if not drift:
        return []
    log = [f"产品换算表漂移 {len(drift)} 处（基准行 / 默认录入单位口径）"]
    for line in drift[:DETAIL_LIMIT]:
        log.append(f"  {line}")
    if len(drift) > DETAIL_LIMIT:
        log.append(f"  … 另有 {len(drift) - DETAIL_LIMIT} 处")
    if apply:
        for product, unit_id in product_patches:
            product.unit_id = unit_id
        for row, values in patches:
            for key, value in values.items():
                setattr(row, key, value)
        session.add_all(created)
        await session.flush()
    return log


async def _apply_group(session, tenant: int, item: Group) -> list[str]:
    """补齐期初流水 + 重放 balance_after，返回操作日志。"""
    log: list[str] = []
    existed = (
        await session.execute(
            select(StockTxn.id).where(
                StockTxn.tenant_id == tenant, StockTxn.biz_type == OPENING_BIZ,
                StockTxn.biz_no == _opening_no(item.product_id, item.warehouse_id),
            )
        )
    ).scalar()

    diff = item.diff
    if abs(diff) > TOL and not existed:
        first_at = (
            await session.execute(
                select(StockTxn.occurred_at)
                .where(StockTxn.tenant_id == tenant,
                       StockTxn.product_id == item.product_id,
                       StockTxn.warehouse_id == item.warehouse_id)
                .order_by(StockTxn.occurred_at.asc(), StockTxn.id.asc())
                .limit(1)
            )
        ).scalar()
        occurred_at = (first_at or FALLBACK_AT) - dt.timedelta(seconds=1)

        avg_cost = _dec(
            (await session.execute(
                select(StockBalance.avg_cost)
                .where(StockBalance.tenant_id == tenant,
                       StockBalance.product_id == item.product_id,
                       StockBalance.warehouse_id == item.warehouse_id)
                .limit(1)
            )).scalar()
        )
        qty = abs(diff)
        cost = avg_cost if avg_cost > 0 else Decimal("0")
        session.add(StockTxn(
            tenant_id=tenant,
            txn_no=_opening_no(item.product_id, item.warehouse_id),
            product_id=item.product_id,
            warehouse_id=item.warehouse_id,
            direction=1 if diff > 0 else -1,
            qty=_q4(qty),
            unit_cost=cost,
            amount=(qty * cost).quantize(Decimal("0.01")),
            biz_type=OPENING_BIZ,
            biz_no=_opening_no(item.product_id, item.warehouse_id),
            balance_after=Decimal("0"),  # 稍后按时间顺序重放
            occurred_at=occurred_at,
            remark="基线治理：历史演示数据缺失的期初结转（reset_demo_baseline）",
        ))
        log.append(f"{item.label}: 补期初 {'+' if diff > 0 else '−'}{qty}")

    # 会话是 autoflush=False，必须先刷盘，否则下面的重放查不到刚插入的期初流水
    await session.flush()

    # 重放本组全部流水，刷新 balance_after
    rows = (
        await session.execute(
            select(StockTxn)
            .where(StockTxn.tenant_id == tenant,
                   StockTxn.product_id == item.product_id,
                   StockTxn.warehouse_id == item.warehouse_id)
            .order_by(StockTxn.occurred_at.asc(), StockTxn.id.asc())
        )
    ).scalars().all()
    running = Decimal("0")
    changed = 0
    for txn in rows:
        running += _dec(txn.qty) * (1 if txn.direction == 1 else -1)
        if _dec(txn.balance_after) != _q4(running):
            txn.balance_after = _q4(running)
            changed += 1
    if changed:
        log.append(f"{item.label}: 刷新 {changed} 条 balance_after → 期末 {_q4(running)}")

    if _q4(running) != _q4(item.balance):
        log.append(
            f"{item.label}: ⚠ 重放期末 {_q4(running)} ≠ 余额 {_q4(item.balance)}"
            "（可能存在跨仓位余额行，请人工复核）"
        )
    return log


async def run(args: argparse.Namespace) -> int:
    async with session_scope() as session:
        # 0) 换算表口径：基准行与默认录入单位（F-PLT-002）
        unit_preview = await _sync_product_units(session, args.tenant, apply=False)
        if unit_preview:
            print("产品换算表漂移\n" + "=" * 78)
            for line in unit_preview:
                print(f"  {line}")
            print()

        # 1) 冗余标记漂移：报工 is_counted 与审核状态口径（I2-12）
        flag_preview = await _sync_counted_flags(session, args.tenant, apply=False)
        if flag_preview:
            print("冗余标记漂移\n" + "=" * 78)
            for line in flag_preview:
                print(f"  {line}")
            print()

        # 1) 单据缺口：已审核收货单缺入库流水（I1-3）
        doc_preview = await _sync_orphan_receipts(session, args.tenant, apply=False)
        if doc_preview:
            print("单据缺口（已审核收货单缺 PUR_IN 流水）\n" + "=" * 78)
            for line in doc_preview:
                print(f"  {line}")
            print()

        groups = await _load(session, args.tenant)
        targets = [
            item for item in groups.values()
            if (not args.product or item.product_id in args.product)
            and (abs(item.diff) > TOL or item.zero_rows)
        ]
        targets.sort(key=lambda item: (item.product_id, item.warehouse_id))

        print("库存基线治理\n" + "=" * 78)
        print(f"租户 {args.tenant}：共 {len(groups)} 个（产品×仓库）分组，"
              f"需处理 {len(targets)} 个\n")
        for item in targets:
            flag = "补期初" if abs(item.diff) > TOL else "仅修结存"
            print(f"  {item.label:<28} 余额={_q4(item.balance):>12} "
                  f"流水={_q4(item.ledger):>12} 差额={_q4(item.diff):>10} "
                  f"（{item.txn_count} 条流水 / {item.zero_rows} 条 balance_after=0）→ {flag}")
        if not targets and not doc_preview and not flag_preview and not unit_preview:
            print("  无需处理，恒等式已成立。")
            return 0

        if not args.apply:
            print("\n预演结束（未写库）。加 --apply 执行。")
            return 0

        path = _db_path()
        if path and path.exists() and not args.no_backup:
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = path.with_suffix(path.suffix + f".bak-{stamp}")
            shutil.copy2(path, backup)
            print(f"\n已备份数据库 → {backup.name}")

        print()
        if unit_preview:
            for line in await _sync_product_units(session, args.tenant, apply=True):
                print(f"  {line}")
        if flag_preview:
            for line in await _sync_counted_flags(session, args.tenant, apply=True):
                print(f"  {line}")
        if doc_preview:
            for line in await _sync_orphan_receipts(session, args.tenant, apply=True):
                print(f"  {line}")
            # 补齐单据后余额与流水同量变化，重新取一次分组快照
            groups = await _load(session, args.tenant)
            targets = sorted(
                [item for item in groups.values()
                 if (not args.product or item.product_id in args.product)
                 and (abs(item.diff) > TOL or item.zero_rows)],
                key=lambda item: (item.product_id, item.warehouse_id),
            )
        for item in targets:
            for line in await _apply_group(session, args.tenant, item):
                print(f"  {line}")
        await session.commit()

        after = await _load(session, args.tenant)
        bad = [item for item in after.values() if abs(item.diff) > TOL]
        print(f"\n治理完成：{len(after) - len(bad)}/{len(after)} 组恒等式成立"
              + ("" if not bad else f"，仍有 {len(bad)} 组不成立"))
        for item in bad:
            print(f"  ⚠ {item.label} 差额={_q4(item.diff)}")
        return 0 if not bad else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="演示库库存基线治理（默认预演）")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只预演）")
    parser.add_argument("--no-backup", action="store_true", help="写库前不备份 SQLite 文件")
    parser.add_argument("--tenant", type=int, default=1, help="租户 ID，默认 1")
    parser.add_argument("--product", type=int, action="append", default=[],
                        help="只处理指定产品 ID，可重复")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
