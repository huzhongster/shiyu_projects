"""库存分析服务：库龄分解（WM-034）与呆滞判定（WM-031）。

口径说明
--------
- **库龄** 采用「FIFO 队列分解」：按时间顺序把每次入库视为一个批次层
  （lot），出库按先进先出冲销最早的在库层；剩余层位即当前库存的构成，
  层位年龄 = ``as_of - 该层入库时间``。库存流水没有独立的入库日期列，
  因此以 :class:`StockTxn.occurred_at` 作为层位时间；调拨入库会重置库龄
  （业务上等同于新库位重新计时）。
- **对账** 分解结果与 :class:`StockBalance` 合计数量可能因期初导入/盘盈亏
  差异而不一致：多出的数量按 ``as_of`` 补一个 0 天层位，缺少的数量从最老
  层位扣减，保证「库龄数量合计 = 结存数量」恒等。
- **呆滞** 口径 ``daysNoOut >= settings.slow_moving_days`` 且结存数量大于
  ``settings.slow_moving_min_qty``；从未出库的物料以首次入库日期计算在库天数。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.config import settings
from app.models.master import Product
from app.models.stock import StockBalance, StockTxn
from app.repositories.master_repo import ProductRepo
from app.services.base import BaseService, ZERO, dec, get, q2, q4
from app.schemas.serializer import fmt_decimal, page_payload

#: 未指定库龄分桶时的兜底边界（与 ``settings.inv_aging_buckets`` 默认值一致）
DEFAULT_BUCKETS = "0,30,60,90,180"


def _bucket_labels(bounds: list[int]) -> list[dict]:
    """把边界序列 ``[0,30,60,...]`` 展开为桶定义：``0-30`` / ``30-60`` / ``180+``。"""
    edges = [int(value) for value in bounds]
    if not edges or edges[0] != 0:
        edges = [0, *[value for value in edges if value > 0]]
    items: list[dict] = []
    for index, lower in enumerate(edges):
        upper = edges[index + 1] if index + 1 < len(edges) else None
        if upper is None:
            key = f"b{lower}plus"
            label = f"{lower} 天以上"
        else:
            key = f"b{lower}"
            label = f"{lower}-{upper} 天"
        items.append({"key": key, "label": label, "lower": lower, "upper": upper})
    return items


def parse_aging_buckets(text: Any = None) -> list[dict]:
    """解析库龄分桶配置，返回 ``[{key,label,lower,upper}]``（按天数升序）。"""
    raw = str(text or settings.inv_aging_buckets or DEFAULT_BUCKETS)
    bounds: list[int] = []
    for piece in raw.replace("，", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            value = int(float(piece))
        except ValueError:
            continue
        if value >= 0 and value not in bounds:
            bounds.append(value)
    if not bounds:
        bounds = [0]
    return _bucket_labels(sorted(bounds))


def bucket_key_of(age_days: int, buckets: list[dict]) -> str:
    """年龄（天）→ 所属桶 key；超出最大边界落入最后一桶。"""
    for bucket in buckets:
        upper = bucket["upper"]
        if upper is None or age_days < upper:
            return bucket["key"]
    return buckets[-1]["key"]


def _naive_dt(value: Any) -> dt.datetime | None:
    """统一成 naive 本地时间（DB 聚合结果可能带时区或是字符串）。"""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.replace("/", "-").strip())
        except ValueError:
            return None
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return dt.datetime.combine(value, dt.time())
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


async def fifo_lots(
    session,
    tenant_id: int,
    *,
    as_of: dt.datetime,
    product_ids: list[int] | None = None,
    warehouse_ids: list[int] | None = None,
) -> dict[int, list[dict]]:
    """按 FIFO 分解当前在库层位，返回 ``{product_id: [lot, ...]}``。

    ``lot = {qty, unit_cost, amount, occurred_at, batch_no, warehouse_id}``，
    同一物料跨仓库合并（库龄与仓库无关）。
    """
    stmt = (
        select(
            StockTxn.product_id,
            StockTxn.warehouse_id,
            StockTxn.batch_no,
            StockTxn.direction,
            StockTxn.qty,
            StockTxn.unit_cost,
            StockTxn.occurred_at,
        )
        .where(StockTxn.tenant_id == tenant_id, StockTxn.occurred_at < as_of)
        .order_by(StockTxn.product_id, StockTxn.warehouse_id,
                  StockTxn.occurred_at, StockTxn.id)
    )
    if product_ids:
        stmt = stmt.where(StockTxn.product_id.in_(product_ids))
    if warehouse_ids:
        stmt = stmt.where(StockTxn.warehouse_id.in_(warehouse_ids))

    queues: dict[tuple[int, int], list[dict]] = {}
    for product_id, warehouse_id, batch_no, direction, qty, unit_cost, occurred_at in (
        await session.execute(stmt)
    ).all():
        key = (int(product_id), int(warehouse_id or 0))
        queue = queues.setdefault(key, [])
        delta = q4(dec(qty))
        if direction > 0:
            if delta > ZERO:
                queue.append({
                    "qty": delta,
                    "unit_cost": dec(unit_cost),
                    "occurred_at": occurred_at or as_of,
                    "batch_no": batch_no,
                    "warehouse_id": key[1],
                })
            continue
        remain = delta
        while remain > ZERO and queue:
            head = queue[0]
            take = head["qty"] if head["qty"] <= remain else remain
            head["qty"] = q4(head["qty"] - take)
            remain = q4(remain - take)
            if head["qty"] <= ZERO:
                queue.pop(0)

    merged: dict[int, list[dict]] = {}
    for (product_id, _warehouse_id), queue in queues.items():
        merged.setdefault(product_id, []).extend(item for item in queue if item["qty"] > ZERO)

    # ---- 与结存对账：保证「库龄数量合计 = 结存数量」
    balance_stmt = (
        select(StockBalance.product_id,
               func.coalesce(func.sum(StockBalance.qty), 0),
               func.coalesce(func.sum(StockBalance.qty * StockBalance.avg_cost), 0))
        .where(StockBalance.tenant_id == tenant_id)
        .group_by(StockBalance.product_id)
    )
    if product_ids:
        balance_stmt = balance_stmt.where(StockBalance.product_id.in_(product_ids))
    if warehouse_ids:
        balance_stmt = balance_stmt.where(StockBalance.warehouse_id.in_(warehouse_ids))

    balances: dict[int, tuple[float, float]] = {}
    for product_id, qty, amount in (await session.execute(balance_stmt)).all():
        balances[int(product_id)] = (float(dec(qty)), float(dec(amount)))

    for product_id, (bal_qty, bal_amount) in balances.items():
        lots = merged.setdefault(product_id, [])
        lot_qty = float(sum((item["qty"] for item in lots), ZERO))
        diff = round(bal_qty - lot_qty, 4)
        if diff > 0.0001:
            unit_cost = Decimal(str(bal_amount / bal_qty)) if bal_qty else ZERO
            lots.append({
                "qty": q4(Decimal(str(diff))),
                "unit_cost": unit_cost,
                "occurred_at": as_of,
                "batch_no": None,
                "warehouse_id": 0,
            })
        elif diff < -0.0001:
            remain = Decimal(str(-diff))
            while remain > ZERO and lots:
                head = min(lots, key=lambda item: item["occurred_at"])
                take = head["qty"] if head["qty"] <= remain else remain
                head["qty"] = q4(head["qty"] - take)
                remain = q4(remain - take)
                if head["qty"] <= ZERO:
                    lots.remove(head)
        merged[product_id] = sorted(
            (item for item in lots if item["qty"] > ZERO),
            key=lambda item: item["occurred_at"],
        )
    return merged


async def aging_rows(
    session,
    tenant_id: int,
    *,
    as_of: dt.datetime,
    buckets: list[dict],
    product_ids: list[int] | None = None,
    warehouse_ids: list[int] | None = None,
) -> list[dict]:
    """库龄明细行：按物料汇总各桶数量/金额（供页面与报表复用）。"""
    lots = await fifo_lots(
        session, tenant_id, as_of=as_of, product_ids=product_ids, warehouse_ids=warehouse_ids
    )
    products = {
        int(row[0]): row
        for row in (
            await session.execute(
                select(Product.id, Product.code, Product.name, Product.spec,
                       Product.unit_name, Product.safety_stock)
                .where(Product.tenant_id == tenant_id)
            )
        ).all()
    }
    unit_cost_map: dict[int, float] = {
        int(product_id): float(avg)
        for product_id, avg in (
            await session.execute(
                select(StockBalance.product_id,
                       func.coalesce(func.sum(StockBalance.qty * StockBalance.avg_cost), 0)
                       / func.nullif(func.sum(StockBalance.qty), 0))
                .where(StockBalance.tenant_id == tenant_id)
                .group_by(StockBalance.product_id)
            )
        ).all()
        if avg is not None
    }

    rows: list[dict] = []
    for product_id, items in lots.items():
        if not items:
            continue
        meta = products.get(product_id)
        qty_bucket = {bucket["key"]: ZERO for bucket in buckets}
        amt_bucket = {bucket["key"]: ZERO for bucket in buckets}
        total_qty = ZERO
        total_amt = ZERO
        weighted_age = Decimal("0")
        oldest = 0
        for lot in items:
            age = max((as_of.date() - lot["occurred_at"].date()).days, 0)
            key = bucket_key_of(age, buckets)
            amount = q2(lot["qty"] * lot["unit_cost"])
            qty_bucket[key] = q4(qty_bucket[key] + lot["qty"])
            amt_bucket[key] = q2(amt_bucket[key] + amount)
            total_qty = q4(total_qty + lot["qty"])
            total_amt = q2(total_amt + amount)
            weighted_age += lot["qty"] * Decimal(age)
            oldest = max(oldest, age)
        if total_qty <= ZERO:
            continue
        avg_age = float(weighted_age / total_qty) if total_qty else 0.0
        rows.append({
            "productId": product_id,
            "productCode": getattr(meta, "code", None) if meta is not None else None,
            "productName": getattr(meta, "name", None) if meta is not None else None,
            "productSpec": getattr(meta, "spec", None) if meta is not None else None,
            "unitName": getattr(meta, "unit_name", None) if meta is not None else None,
            "qty": fmt_decimal(total_qty, 4),
            "amount": fmt_decimal(total_amt, 2),
            "avgCost": fmt_decimal(unit_cost_map.get(product_id, 0.0), 4),
            "oldestDays": oldest,
            "avgAgeDays": round(avg_age, 1),
            "slowFlag": oldest >= int(settings.slow_moving_days or 90),
            "bucketQty": {key: fmt_decimal(value, 4) for key, value in qty_bucket.items()},
            "bucketAmount": {key: fmt_decimal(value, 2) for key, value in amt_bucket.items()},
            "lots": [
                {
                    "batchNo": lot["batch_no"],
                    "qty": fmt_decimal(lot["qty"], 4),
                    "unitCost": fmt_decimal(lot["unit_cost"], 4),
                    "amount": fmt_decimal(q2(lot["qty"] * lot["unit_cost"]), 2),
                    "occurredAt": lot["occurred_at"].strftime("%Y-%m-%d"),
                    "ageDays": max((as_of.date() - lot["occurred_at"].date()).days, 0),
                    "bucket": bucket_key_of(
                        max((as_of.date() - lot["occurred_at"].date()).days, 0), buckets
                    ),
                }
                for lot in items
            ],
        })
    rows.sort(key=lambda item: item["oldestDays"], reverse=True)
    return rows


class InventoryAnalysisService(BaseService):
    """库龄分析（WM-034）与呆滞库存（WM-031）。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.products = ProductRepo(session)

    # ------------------------------------------------------------------ 库龄
    async def aging(self, params: Mapping[str, Any]) -> dict:
        as_of = self._as_of(get(params, "asOf"))
        buckets = parse_aging_buckets(get(params, "buckets"))
        product_ids = self._ids(get(params, "productIds") or get(params, "productId"))
        warehouse_ids = self._ids(get(params, "warehouseIds") or get(params, "warehouseId"))
        rows = await aging_rows(
            self.session, self.tenant_id, as_of=as_of, buckets=buckets,
            product_ids=product_ids, warehouse_ids=warehouse_ids,
        )

        keyword = str(get(params, "keyword") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row.get("productCode") or "").lower()
                or keyword in str(row.get("productName") or "").lower()
                or keyword in str(row.get("productSpec") or "").lower()
            ]
        slow_only = str(get(params, "slowOnly") or "").strip().lower() in ("1", "true", "yes")
        if slow_only:
            rows = [row for row in rows if row["slowFlag"]]

        totals = {bucket["key"]: 0.0 for bucket in buckets}
        total_amt = {bucket["key"]: 0.0 for bucket in buckets}
        total_qty = 0.0
        total_amount = 0.0
        weighted_age = 0.0
        for row in rows:
            total_qty += float(row["qty"])
            total_amount += float(row["amount"])
            weighted_age += float(row["qty"]) * float(row["avgAgeDays"])
            for key in totals:
                totals[key] += float(row["bucketQty"].get(key) or 0)
                total_amt[key] += float(row["bucketAmount"].get(key) or 0)

        bucket_summary = []
        for bucket in buckets:
            qty = round(totals[bucket["key"]], 4)
            amount = round(total_amt[bucket["key"]], 2)
            bucket_summary.append({
                **bucket,
                "qty": qty,
                "amount": amount,
                "percent": round(qty / total_qty * 100, 2) if total_qty else 0.0,
                "amountPercent": round(amount / total_amount * 100, 2) if total_amount else 0.0,
            })

        summary = {
            "asOf": as_of.strftime("%Y-%m-%d"),
            "productCount": len(rows),
            "totalQty": round(total_qty, 4),
            "totalAmount": round(total_amount, 2),
            "avgAgeDays": round(weighted_age / total_qty, 1) if total_qty else 0.0,
            "maxAgeDays": max((int(row["oldestDays"]) for row in rows), default=0),
            "slowCount": sum(1 for row in rows if row["slowFlag"]),
            "buckets": bucket_summary,
        }
        chart = {
            "type": "bar",
            "categories": [bucket["label"] for bucket in bucket_summary],
            "series": [
                {"name": "库龄数量", "type": "bar", "data": [b["qty"] for b in bucket_summary],
                 "unit": "件", "axis": 0},
                {"name": "库龄金额", "type": "line", "data": [b["amount"] for b in bucket_summary],
                 "unit": "元", "axis": 1},
            ],
            "yAxis": [{"unit": "件"}, {"unit": "元"}],
        }
        page, page_size = self._paging(params)
        total = len(rows)
        if page_size:
            start = (page - 1) * page_size
            rows = rows[start:start + page_size]
        return page_payload(
            rows, total, page, page_size or total,
            extra={"buckets": bucket_summary, "chart": chart, "summary": summary},
        )

    # ------------------------------------------------------------------ 呆滞
    async def slow_moving(self, params: Mapping[str, Any]) -> dict:
        days = int(get(params, "days") or settings.slow_moving_days or 90)
        min_qty = float(get(params, "minQty") or settings.slow_moving_min_qty or 0)
        as_of = self._as_of(get(params, "asOf"))
        warehouse_ids = self._ids(get(params, "warehouseIds") or get(params, "warehouseId"))
        cutoff = as_of - dt.timedelta(days=days)

        bal_stmt = (
            select(StockBalance.product_id,
                   func.coalesce(func.sum(StockBalance.qty), 0),
                   func.coalesce(func.sum(StockBalance.qty * StockBalance.avg_cost), 0))
            .where(StockBalance.tenant_id == self.tenant_id)
            .group_by(StockBalance.product_id)
        )
        if warehouse_ids:
            bal_stmt = bal_stmt.where(StockBalance.warehouse_id.in_(warehouse_ids))
        balances = {
            int(product_id): (float(dec(qty)), float(dec(amount)))
            for product_id, qty, amount in (await self.session.execute(bal_stmt)).all()
        }

        out_stmt = (
            select(StockTxn.product_id, func.max(StockTxn.occurred_at))
            .where(StockTxn.tenant_id == self.tenant_id, StockTxn.direction < 0)
            .group_by(StockTxn.product_id)
        )
        first_in_stmt = (
            select(StockTxn.product_id, func.min(StockTxn.occurred_at))
            .where(StockTxn.tenant_id == self.tenant_id, StockTxn.direction > 0)
            .group_by(StockTxn.product_id)
        )
        last_out = {int(pid): _naive_dt(moment)
                    for pid, moment in (await self.session.execute(out_stmt)).all()}
        first_in = {int(pid): _naive_dt(moment) for pid, moment in
                    (await self.session.execute(first_in_stmt)).all()}

        rows: list[dict] = []
        for product_id, (qty, amount) in balances.items():
            if qty <= min_qty:
                continue
            out_at = last_out.get(product_id)
            if out_at is not None and out_at >= cutoff:
                continue
            base = out_at or first_in.get(product_id) or as_of
            idle_days = max((as_of - base).days, 0)
            if idle_days < days:
                continue
            product = await self.products.get_by_id(product_id)
            rows.append({
                "productId": product_id,
                "productCode": getattr(product, "code", None),
                "productName": getattr(product, "name", None),
                "productSpec": getattr(product, "spec", None),
                "unitName": getattr(product, "unit_name", None),
                "qty": round(qty, 4),
                "amount": round(amount, 2),
                "avgCost": round(amount / qty, 4) if qty else 0.0,
                "safetyStock": float(dec(getattr(product, "safety_stock", 0))),
                "lastOutAt": out_at.strftime("%Y-%m-%d") if out_at else None,
                "firstInAt": first_in.get(product_id).strftime("%Y-%m-%d")
                if first_in.get(product_id) else None,
                "daysNoOut": idle_days,
                "neverOut": out_at is None,
                "suggestAction": (
                    "建议促销/改用途" if idle_days >= days * 2
                    else "关注，暂停补货" if idle_days >= days * 3 / 2
                    else "观察"
                ),
            })
        rows.sort(key=lambda item: (item["daysNoOut"], item["amount"]), reverse=True)

        keyword = str(get(params, "keyword") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row.get("productCode") or "").lower()
                or keyword in str(row.get("productName") or "").lower()
            ]

        summary = {
            "days": days,
            "minQty": min_qty,
            "asOf": as_of.strftime("%Y-%m-%d"),
            "count": len(rows),
            "neverOutCount": sum(1 for row in rows if row["neverOut"]),
            "totalQty": round(sum(row["qty"] for row in rows), 4),
            "totalAmount": round(sum(row["amount"] for row in rows), 2),
            "maxDaysNoOut": max((row["daysNoOut"] for row in rows), default=0),
        }
        chart = {
            "type": "bar",
            "categories": [row["productName"] or row["productCode"] for row in rows[:10]],
            "series": [
                {"name": "呆滞数量", "type": "bar",
                 "data": [row["qty"] for row in rows[:10]], "unit": "件", "axis": 0},
            ],
        }
        page, page_size = self._paging(params)
        total = len(rows)
        if page_size:
            start = (page - 1) * page_size
            rows = rows[start:start + page_size]
        return page_payload(
            rows, total, page, page_size or total,
            extra={"summary": summary, "chart": chart},
        )

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _as_of(value: Any) -> dt.datetime:
        from app.services.base import parse_date

        day = parse_date(value, "统计日期") if value else dt.date.today()
        # 取当日 23:59:59，保证「统计到今日」包含当天已发生的出入库
        return dt.datetime.combine(day, dt.time(23, 59, 59))

    @staticmethod
    def _ids(value: Any) -> list[int]:
        from app.services.base import as_id_list

        return as_id_list(value)

    @staticmethod
    def _paging(params: Mapping[str, Any]) -> tuple[int, int]:
        try:
            page = int(get(params, "page") or 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(get(params, "pageSize") or 0)
        except (TypeError, ValueError):
            page_size = 0
        return max(page, 1), max(page_size, 0)


__all__ = [
    "InventoryAnalysisService",
    "aging_rows",
    "bucket_key_of",
    "fifo_lots",
    "parse_aging_buckets",
]
