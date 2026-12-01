"""批次服务：智能选批（WM-019）、效期分级与锁定（WM-022）、批次台账查询。

选批口径
--------
- ``FEFO``（先到期先出）：按 ``expire_at`` 升序，无保质期批次排最后；
- ``FIFO``（先进先出）：按 ``produced_at``（缺省退化为批次 ID）升序；
- ``NONE``：不做批次拆分，直接按整行数量出库（批次号留空）；
- ``AUTO``：有保质期（``Product.shelf_life_days > 0``）用 FEFO，否则 FIFO。
  策略优先级：请求参数 → 单据 ``pick_policy`` → 产品 ``pick_policy`` →
  ``settings.stock_default_pick_policy``（产品默认值 ``NONE`` 视为未配置）。

批次可用性
----------
已锁定（``lock_reason`` 非空）、已过期（无覆盖原因）、质检不合格的批次
一律不参与选批；质检待检批次是否放行由 ``settings.qc_gate_enabled`` 决定。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping

from sqlalchemy import select

from app.core.config import settings
from app.core.constants import label
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Product
from app.models.stock import Batch, StockBalance, StockOrder, StockOrderLine
from app.repositories.master_repo import ProductRepo
from app.repositories.stock_repo import (
    BatchRepo,
    StockBalanceRepo,
    StockOrderLineRepo,
    StockOrderRepo,
)
from app.schemas.serializer import fmt_decimal, page_payload, serialize_list
from app.services.base import BaseService, ZERO, as_id_list, as_int, dec, get, q2, q4, required

#: 选批策略字典（WM-019）
PICK_POLICIES = {"AUTO": "自动", "FEFO": "先到期先出", "FIFO": "先进先出", "NONE": "不按批次"}
POLICY_SOURCES = {"REQUEST": "请求指定", "ORDER": "单据策略", "PRODUCT": "产品策略",
                  "DEFAULT": "系统默认", "AUTO": "自动判定"}

#: 效期分级（WM-022）：已过期 / 7 天内 / 15 天内 / 临期预警 / 正常
TIER_ORDER = ("EXPIRED", "D7", "D15", "WARN", "FRESH")
TIER_LABELS = {
    "EXPIRED": "已过期",
    "D7": "7 天内到期",
    "D15": "15 天内到期",
    "WARN": "临期预警",
    "FRESH": "正常",
}
TIER_TONES = {"EXPIRED": "danger", "D7": "error", "D15": "warning", "WARN": "info",
              "FRESH": "success"}
#: 粗粒度状态（兼容 ``GET /stock/expiry`` 旧契约的 ``state`` 字段）
TIER_TO_STATE = {"EXPIRED": "EXPIRED", "D7": "NEAR", "D15": "NEAR", "WARN": "NEAR",
                 "FRESH": "FRESH"}
STATE_LABELS = {"EXPIRED": "已过期", "NEAR": "临期", "FRESH": "正常"}

QC_STATUS_LABELS = {"PENDING": "待检", "QUALIFIED": "合格", "UNQUALIFIED": "不合格",
                    "CONcession": "让步接收", "CONCESSION": "让步接收", "NA": "免检"}
LOCK_SOURCE_LABELS = {"EXPIRY": "效期自动锁定", "QC": "质检锁定", "CONCESSION": "让步接收锁定",
                      "MANUAL": "人工锁定"}
EXCLUDE_REASONS = {
    "LOCKED": "批次已锁定",
    "EXPIRED": "批次已过期",
    "QC_UNQUALIFIED": "质检不合格",
    "QC_PENDING": "质检待检",
    "NO_QTY": "无可用数量",
}


def _naive(value: dt.datetime | None) -> dt.datetime | None:
    """统一成 naive 本地时间：DB/接口可能返回带时区的值，直接相减会 TypeError。"""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.replace("/", "-").strip())
        except ValueError:
            return None
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def tier_of(
    expire_at: dt.datetime | None,
    warning_days: int,
    now: dt.datetime | None = None,
) -> tuple[str, int | None]:
    """到期日 →（效期分级, 剩余天数）；无到期日返回 ``("FRESH", None)``。"""
    expire_at = _naive(expire_at)
    if expire_at is None:
        return "FRESH", None
    now = _naive(now) or dt.datetime.now()
    days_left = (expire_at - now).days
    if expire_at <= now:
        return "EXPIRED", days_left
    d7 = max(int(settings.expiry_level_d7 or 7), 0)
    d15 = max(int(settings.expiry_level_d15 or 15), d7)
    warn = max(int(warning_days or 0), d15)
    if days_left <= d7:
        return "D7", days_left
    if days_left <= d15:
        return "D15", days_left
    if days_left <= warn:
        return "WARN", days_left
    return "FRESH", days_left


class BatchService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.batches = BatchRepo(session)
        self.balances = StockBalanceRepo(session)
        self.orders = StockOrderRepo(session)
        self.lines = StockOrderLineRepo(session)
        self.products = ProductRepo(session)

    # ================================================================ 批次台账
    async def batch_page(self, params: Mapping[str, Any]) -> dict:
        """批次台账：补充产品信息、效期分级、锁定与质检状态标签。"""
        result = await self.batches.paginate(params)
        items = serialize_list(result.items)
        product_ids = sorted({int(item["productId"]) for item in items if item.get("productId")})
        products: dict[int, Product] = {}
        if product_ids:
            rows = (
                await self.session.execute(
                    select(Product).where(
                        Product.tenant_id == self.tenant_id, Product.id.in_(product_ids)
                    )
                )
            ).scalars().all()
            products = {int(row.id): row for row in rows}
        now = dt.datetime.now()
        wanted_tier = str(get(params, "tier") or "").strip().upper()
        wanted_locked = str(get(params, "locked") or "").strip().lower()
        kept: list[dict] = []
        for item in items:
            product = products.get(int(item.get("productId") or 0))
            warn_days = int(getattr(product, "expiry_warning_days", 0) or 0)
            expire_at = self._parse_dt(item.get("expireAt"))
            tier, days_left = tier_of(expire_at, warn_days, now)
            locked = bool(item.get("lockReason"))
            item.update({
                "productCode": getattr(product, "code", None),
                "productName": getattr(product, "name", None),
                "productSpec": getattr(product, "spec", None),
                "unitName": getattr(product, "unitName", None)
                or getattr(product, "unit_name", None),
                "tier": tier,
                "tierLabel": TIER_LABELS[tier],
                "tierTone": TIER_TONES[tier],
                "daysLeft": days_left,
                "warningDays": warn_days,
                "locked": locked,
                "lockSourceLabel": LOCK_SOURCE_LABELS.get(
                    str(item.get("lockSource") or "").upper()
                ),
                "qcStatusLabel": QC_STATUS_LABELS.get(str(item.get("qcStatus") or "").upper()),
                "statusLabel": label("batch_status", item.get("status")),
            })
            if wanted_tier and tier != wanted_tier:
                continue
            if wanted_locked in ("1", "true", "yes") and not locked:
                continue
            if wanted_locked in ("0", "false", "no") and locked:
                continue
            kept.append(item)
        payload = page_payload(kept, result.total, result.page, result.page_size)
        payload["summary"] = await self._tier_summary(now)
        return payload

    # ================================================================ 效期分级
    async def expiry_page(self, params: Mapping[str, Any]) -> dict:
        """效期清单：5 级分级 + 兼容旧的 ``state``（已过期 / 临期 / 正常）。

        过滤参数：``state``（粗）、``tier``（细）、``productId``、``keyword``、
        ``locked``、``includeZeroQty``。
        """
        stmt = (
            select(Batch, Product)
            .join(Product, Product.id == Batch.product_id)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.expire_at.is_not(None),
                Batch.status != "CONSUMED",
            )
            .order_by(Batch.expire_at.asc())
            .limit(5000)
        )
        now = dt.datetime.now()
        wanted_state = str(get(params, "state") or "").strip().upper()
        wanted_tier = str(get(params, "tier") or "").strip().upper()
        wanted_product = get(params, "productId")
        wanted_locked = str(get(params, "locked") or "").strip().lower()
        keyword = str(get(params, "keyword") or "").strip().lower()
        include_zero = str(get(params, "includeZeroQty") or "").strip().lower() in (
            "1", "true", "yes"
        )

        items: list[dict] = []
        summary = {state: 0 for state in STATE_LABELS}
        tiers = {tier: {"count": 0, "qty": 0.0} for tier in TIER_ORDER}
        for batch, product in (await self.session.execute(stmt)).all():
            qty = dec(batch.qty)
            if qty <= ZERO and not include_zero:
                continue
            warn_days = int(getattr(product, "expiry_warning_days", 0) or 0)
            tier, days_left = tier_of(batch.expire_at, warn_days, now)
            state = TIER_TO_STATE[tier]
            tiers[tier]["count"] += 1
            tiers[tier]["qty"] = round(tiers[tier]["qty"] + float(qty), 4)
            summary[state] += 1

            if wanted_tier and tier != wanted_tier:
                continue
            if wanted_state and state != wanted_state:
                continue
            if wanted_product and int(batch.product_id) != int(wanted_product):
                continue
            locked = bool(getattr(batch, "lock_reason", None))
            if wanted_locked in ("1", "true", "yes") and not locked:
                continue
            if wanted_locked in ("0", "false", "no") and locked:
                continue
            if keyword:
                haystack = " ".join(
                    str(value or "").lower()
                    for value in (batch.batch_no, product.code, product.name, product.spec)
                )
                if keyword not in haystack:
                    continue
            items.append({
                "batchId": batch.id,
                "batchNo": batch.batch_no,
                "productId": batch.product_id,
                "productCode": product.code,
                "productName": product.name,
                "spec": product.spec,
                "unitName": getattr(product, "unit_name", None),
                "qty": fmt_decimal(qty, 4),
                "producedAt": self._fmt_dt(batch.produced_at),
                "expireAt": batch.expire_at.strftime("%Y-%m-%d"),
                "daysLeft": days_left,
                "warningDays": warn_days,
                "tier": tier,
                "tierLabel": TIER_LABELS[tier],
                "tierTone": TIER_TONES[tier],
                "state": state,
                "stateLabel": STATE_LABELS[state],
                "locked": locked,
                "lockReason": batch.lock_reason,
                "lockSource": batch.lock_source,
                "lockSourceLabel": LOCK_SOURCE_LABELS.get(
                    str(batch.lock_source or "").upper()
                ),
                "lockedAt": self._fmt_dt(batch.locked_at, with_time=True),
                "qcStatus": batch.qc_status,
                "qcStatusLabel": QC_STATUS_LABELS.get(str(batch.qc_status or "").upper()),
                "status": batch.status,
                "statusLabel": label("batch_status", batch.status),
            })
        items.sort(key=lambda row: (TIER_ORDER.index(row["tier"]), row["expireAt"]))
        payload = page_payload(items, len(items), 1, len(items) or 1)
        payload["summary"] = summary
        payload["tiers"] = [
            {
                "tier": tier,
                "label": TIER_LABELS[tier],
                "tone": TIER_TONES[tier],
                **tiers[tier],
            }
            for tier in TIER_ORDER
        ]
        payload["settings"] = {
            "d7": int(settings.expiry_level_d7 or 7),
            "d15": int(settings.expiry_level_d15 or 15),
            "autoLock": bool(settings.expiry_auto_lock),
        }
        return payload

    @transactional
    async def lock(self, payload: Mapping[str, Any]) -> dict:
        """锁定批次（WM-022）：锁定后不可出库，需先解锁。锁定原因必填。"""
        reason = str(get(payload, "reason") or "").strip()
        if not reason:
            raise AppError(
                ErrorCode.MISSING_PARAM, "请填写锁定原因",
                detail={"field": "reason"},
            )
        source = str(get(payload, "source") or "MANUAL").strip().upper()
        if source not in LOCK_SOURCE_LABELS:
            source = "MANUAL"
        rows = await self._resolve_batches(payload)
        locked: list[dict] = []
        skipped: list[dict] = []
        now = dt.datetime.now()
        for batch in rows:
            if batch.lock_reason:
                skipped.append({"batchNo": batch.batch_no, "reason": "批次已锁定"})
                continue
            batch.lock_reason = reason
            batch.locked_at = now
            batch.locked_by = self.user_id
            batch.lock_source = source
            locked.append({"batchNo": batch.batch_no, "productId": batch.product_id,
                           "reason": reason, "lockSource": source})
        await self.session.flush()
        return {"locked": locked, "skipped": skipped, "count": len(locked),
                "lockSourceLabel": LOCK_SOURCE_LABELS.get(source)}

    @transactional
    async def unlock(self, payload: Mapping[str, Any]) -> dict:
        """解锁批次：清空锁定原因/时间/来源，恢复可出库。"""
        rows = await self._resolve_batches(payload)
        unlocked: list[dict] = []
        skipped: list[dict] = []
        for batch in rows:
            if not batch.lock_reason:
                skipped.append({"batchNo": batch.batch_no, "reason": "批次未锁定"})
                continue
            previous = batch.lock_reason
            batch.lock_reason = None
            batch.locked_at = None
            batch.locked_by = None
            batch.lock_source = None
            unlocked.append({"batchNo": batch.batch_no, "productId": batch.product_id,
                             "previousReason": previous})
        await self.session.flush()
        return {"unlocked": unlocked, "skipped": skipped, "count": len(unlocked)}

    @transactional
    async def expiry_scan(self, payload: Mapping[str, Any]) -> dict:
        """效期扫描：命中的批次按 ``settings.expiry_auto_lock`` 自动锁定。"""
        tiers = get(payload, "tiers") or ["EXPIRED", "D7"]
        if isinstance(tiers, str):
            tiers = [tiers]
        wanted = {str(item).strip().upper() for item in tiers if str(item).strip()}
        unknown = wanted - set(TIER_ORDER)
        if unknown:
            raise AppError(
                ErrorCode.VALIDATION, f"未知的效期分级：{'、'.join(sorted(unknown))}",
                detail={"field": "tiers", "allowed": list(TIER_ORDER)},
            )
        dry_run = str(get(payload, "dryRun") or "").strip().lower() in ("1", "true", "yes")
        auto_lock = settings.expiry_auto_lock
        if get(payload, "autoLock") is not None:
            auto_lock = str(get(payload, "autoLock")).strip().lower() in ("1", "true", "yes")

        stmt = (
            select(Batch, Product)
            .join(Product, Product.id == Batch.product_id)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.expire_at.is_not(None),
                Batch.status != "CONSUMED",
            )
            .order_by(Batch.expire_at.asc())
        )
        now = dt.datetime.now()
        items: list[dict] = []
        locked_count = 0
        matched_count = 0
        scanned = 0
        by_tier = {tier: 0 for tier in TIER_ORDER}
        for batch, product in (await self.session.execute(stmt)).all():
            scanned += 1
            qty = dec(batch.qty)
            if qty <= ZERO:
                continue
            warn_days = int(getattr(product, "expiry_warning_days", 0) or 0)
            tier, days_left = tier_of(batch.expire_at, warn_days, now)
            by_tier[tier] += 1
            if tier not in wanted:
                continue
            matched_count += 1
            already_locked = bool(batch.lock_reason)
            did_lock = False
            if auto_lock and not dry_run and not already_locked:
                batch.lock_reason = f"效期扫描自动锁定：{TIER_LABELS[tier]}"
                batch.locked_at = now
                batch.locked_by = self.user_id
                batch.lock_source = "EXPIRY"
                locked_count += 1
                did_lock = True
            items.append({
                "batchId": batch.id,
                "batchNo": batch.batch_no,
                "productId": batch.product_id,
                "productCode": product.code,
                "productName": product.name,
                "qty": fmt_decimal(qty, 4),
                "expireAt": batch.expire_at.strftime("%Y-%m-%d"),
                "daysLeft": days_left,
                "tier": tier,
                "tierLabel": TIER_LABELS[tier],
                "alreadyLocked": already_locked,
                "locked": already_locked or did_lock,
            })
        await self.session.flush()
        return {
            "scanned": scanned,
            "matched": matched_count,
            "locked": locked_count,
            "dryRun": dry_run,
            "autoLock": auto_lock,
            "tiers": sorted(wanted),
            "byTier": by_tier,
            "items": items,
        }

    # ================================================================ 智能选批
    async def recommend(self, payload: Mapping[str, Any]) -> dict:
        """试算选批结果（不落库）：按策略拆分批次并给出短缺提示。"""
        order = None
        order_id = get(payload, "orderId")
        if order_id:
            order = await self.orders.require(int(order_id), message="库存单据不存在")
        result = await self._recommend(
            product_id=as_int(required(payload, "productId", "物料"), "productId"),
            warehouse_id=as_int(required(payload, "warehouseId", "仓库"), "warehouseId"),
            qty=q4(dec(required(payload, "qty", "数量"))),
            policy=get(payload, "policy"),
            order=order,
            allow_expired=str(get(payload, "allowExpired") or "").strip().lower()
            in ("1", "true", "yes"),
            override_reason=str(
                get(payload, "expiryOverrideReason")
                or getattr(order, "expiry_override_reason", None)
                or ""
            ).strip(),
            location_id=get(payload, "locationId"),
        )
        return result

    @transactional
    async def auto_pick(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        """为草稿单据自动选批：单批次直接回填，多批次按批次拆分明细行。

        结果快照写入 ``StockOrder.pick_result``，策略写入 ``StockOrder.pick_policy``，
        便于事后追溯「为什么这样选批」。
        """
        order = await self.orders.require(order_id, message="库存单据不存在")
        if order.status != "DRAFT":
            raise AppError(
                ErrorCode.INVALID_STATE, f"单据当前状态 {order.status} 不可选批",
                detail={"current": order.status},
            )
        rows = await self.orders.lines(order.id)
        if not rows:
            raise AppError(ErrorCode.RULE_VIOLATION, "单据没有明细，不能选批")
        force = str(get(payload, "force") or "").strip().lower() in ("1", "true", "yes")
        policy = get(payload, "policy")
        warehouse_id = as_int(
            get(payload, "warehouseId") or order.warehouse_id, "warehouseId"
        )

        snapshots: list[dict] = []
        used_policy: str | None = None
        policy_source: str | None = None
        split_count = 0
        for row in rows:
            if row.batch_no and not force:
                snapshots.append({
                    "lineId": row.id,
                    "productId": row.product_id,
                    "skipped": True,
                    "reason": "明细已指定批次",
                    "batchNo": row.batch_no,
                })
                continue
            rec = await self._recommend(
                product_id=row.product_id,
                warehouse_id=int(warehouse_id or 0),
                qty=q4(dec(row.qty)),
                policy=policy,
                order=order,
                allow_expired=str(get(payload, "allowExpired") or "").strip().lower()
                in ("1", "true", "yes"),
                override_reason=str(
                    get(payload, "expiryOverrideReason")
                    or getattr(order, "expiry_override_reason", None)
                    or ""
                ).strip(),
                location_id=row.location_id,
            )
            used_policy = used_policy or rec["policy"]
            policy_source = policy_source or rec["policySource"]
            picks = [item for item in rec["picks"] if item["qty"] > 0]
            if not picks:
                snapshots.append({
                    "lineId": row.id,
                    "productId": row.product_id,
                    "skipped": True,
                    "reason": "无可用批次",
                    "policy": rec["policy"],
                })
                continue
            if any(pick.get("batchNo") for pick in picks):
                from app.services import feature_gate

                await feature_gate.require(self.session, "BATCH")
            self._apply_picks(row, picks)
            if len(picks) > 1:
                split_count += 1
            snapshots.append({
                "lineId": row.id,
                "productId": row.product_id,
                "policy": rec["policy"],
                "pickedQty": rec["pickedQty"],
                "shortQty": rec["shortQty"],
                "picks": picks,
            })

        await self.session.flush()
        # 明细行重新编号，保证拆分后的顺序稳定可读
        merged = await self.orders.lines(order.id)
        for index, line in enumerate(merged, start=1):
            line.seq = index
        order.total_qty = q4(sum((dec(line.qty) for line in merged), ZERO))
        order.total_amount = q2(sum((dec(line.amount) for line in merged), ZERO))
        if used_policy:
            order.pick_policy = used_policy
        order.pick_result = {
            "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "policy": used_policy,
            "policyLabel": PICK_POLICIES.get(str(used_policy or ""), used_policy),
            "policySource": policy_source,
            "splitLines": split_count,
            "lines": snapshots,
        }
        await self.session.flush()
        return {
            "orderId": order.id,
            "orderNo": order.order_no,
            "policy": used_policy,
            "policyLabel": PICK_POLICIES.get(str(used_policy or ""), used_policy),
            "policySource": policy_source,
            "splitLines": split_count,
            "lineCount": len(merged),
            "lines": snapshots,
            "pickResult": order.pick_result,
        }

    # ---------------------------------------------------------------- 内部实现
    async def _recommend(
        self,
        *,
        product_id: int,
        warehouse_id: int,
        qty: Decimal,
        policy: Any,
        order: StockOrder | None,
        allow_expired: bool = False,
        override_reason: str = "",
        location_id: Any = None,
    ) -> dict:
        if qty <= ZERO:
            raise AppError(
                ErrorCode.QTY_RULE, "数量必须大于 0", detail={"field": "qty"}
            )
        if warehouse_id <= 0:
            raise AppError(
                ErrorCode.MISSING_PARAM, "仓库未指定", detail={"field": "warehouseId"}
            )
        product = await self.products.get_by_id(product_id)
        if product is None:
            raise AppError(ErrorCode.NOT_FOUND, "物料不存在",
                           detail={"productId": product_id})
        resolved, source = self._resolve_policy(policy, product, order)
        allow_expired = allow_expired or bool(override_reason)

        candidates, excluded = await self._candidates(
            product_id, warehouse_id, product, allow_expired=allow_expired,
            location_id=location_id,
        )
        ordered = self._sort_candidates(candidates, resolved)

        picks: list[dict] = []
        remain = qty
        for candidate in ordered:
            if remain <= ZERO:
                break
            take = candidate["available"] if candidate["available"] <= remain else remain
            take = q4(take)
            if take <= ZERO:
                continue
            picks.append({
                "batchNo": candidate["batch_no"] or None,
                "qty": float(take),
                "available": candidate["available"],
                "expireAt": candidate["expire_at"].strftime("%Y-%m-%d")
                if candidate["expire_at"] else None,
                "producedAt": self._fmt_dt(candidate["produced_at"]),
                "daysLeft": candidate["days_left"],
                "tier": candidate["tier"],
                "tierLabel": TIER_LABELS[candidate["tier"]],
                "unitCost": candidate["unit_cost"],
                "locationId": candidate["location_id"],
                "warehouseId": warehouse_id,
                "locked": candidate["locked"],
                "qcStatus": candidate["qc_status"],
            })
            remain = q4(remain - take)

        picked_qty = q4(qty - remain)
        warnings: list[str] = []
        if remain > ZERO:
            warnings.append(
                f"可用批次不足，仍缺 {fmt_decimal(remain, 4)}"
            )
        if excluded:
            warnings.append(f"已排除 {len(excluded)} 个不可用批次")
        if resolved == "NONE" and not picks:
            warnings.append("该物料未启用批次管理，可直接整行出库")

        return {
            "productId": product_id,
            "productCode": product.code,
            "productName": product.name,
            "warehouseId": warehouse_id,
            "policy": resolved,
            "policyLabel": PICK_POLICIES.get(resolved, resolved),
            "policySource": source,
            "policySourceLabel": POLICY_SOURCES.get(source, source),
            "requiredQty": float(qty),
            "pickedQty": float(picked_qty),
            "shortQty": float(remain),
            "complete": remain <= ZERO,
            "picks": picks,
            "excluded": excluded,
            "warnings": warnings,
        }

    async def _candidates(
        self,
        product_id: int,
        warehouse_id: int,
        product: Product,
        *,
        allow_expired: bool,
        location_id: Any = None,
    ) -> tuple[list[dict], list[dict]]:
        stmt = select(StockBalance).where(
            StockBalance.tenant_id == self.tenant_id,
            StockBalance.product_id == product_id,
            StockBalance.warehouse_id == warehouse_id,
            StockBalance.qty > 0,
        )
        if location_id not in (None, "", 0, "0"):
            stmt = stmt.where(StockBalance.location_id == int(location_id))
        balances = list((await self.session.execute(stmt)).scalars().all())
        batch_nos = [item.batch_no for item in balances if item.batch_no]
        batches: dict[str, Batch] = {}
        if batch_nos:
            found = (
                await self.session.execute(
                    select(Batch).where(
                        Batch.tenant_id == self.tenant_id,
                        Batch.product_id == product_id,
                        Batch.batch_no.in_(batch_nos),
                    )
                )
            ).scalars().all()
            batches = {str(row.batch_no): row for row in found}

        warn_days = int(getattr(product, "expiry_warning_days", 0) or 0)
        now = dt.datetime.now()
        candidates: list[dict] = []
        excluded: list[dict] = []
        for balance in balances:
            available = q4(dec(balance.qty) - dec(balance.locked_qty))
            if available <= ZERO:
                excluded.append({"batchNo": balance.batch_no or None,
                                 "reason": "NO_QTY", "reasonLabel": EXCLUDE_REASONS["NO_QTY"]})
                continue
            batch = batches.get(str(balance.batch_no)) if balance.batch_no else None
            tier, days_left = tier_of(
                getattr(batch, "expire_at", None) if batch else None, warn_days, now
            )
            locked = bool(getattr(batch, "lock_reason", None))
            if locked:
                excluded.append({
                    "batchNo": balance.batch_no,
                    "reason": "LOCKED",
                    "reasonLabel": EXCLUDE_REASONS["LOCKED"],
                    "lockReason": batch.lock_reason,
                })
                continue
            if tier == "EXPIRED" and not allow_expired:
                excluded.append({
                    "batchNo": balance.batch_no,
                    "reason": "EXPIRED",
                    "reasonLabel": EXCLUDE_REASONS["EXPIRED"],
                    "expireAt": batch.expire_at.strftime("%Y-%m-%d") if batch else None,
                })
                continue
            qc_status = str(getattr(batch, "qc_status", None) or "NA").upper()
            if qc_status == "UNQUALIFIED":
                excluded.append({"batchNo": balance.batch_no, "reason": "QC_UNQUALIFIED",
                                 "reasonLabel": EXCLUDE_REASONS["QC_UNQUALIFIED"]})
                continue
            if qc_status == "PENDING" and settings.qc_gate_enabled:
                excluded.append({"batchNo": balance.batch_no, "reason": "QC_PENDING",
                                 "reasonLabel": EXCLUDE_REASONS["QC_PENDING"]})
                continue
            if getattr(batch, "status", None) == "LOCKED":
                excluded.append({"batchNo": balance.batch_no, "reason": "LOCKED",
                                 "reasonLabel": EXCLUDE_REASONS["LOCKED"]})
                continue
            candidates.append({
                "batch_no": balance.batch_no or "",
                "available": float(available),
                "expire_at": getattr(batch, "expire_at", None) if batch else None,
                "produced_at": getattr(batch, "produced_at", None) if batch else None,
                "batch_id": getattr(batch, "id", None),
                "days_left": days_left,
                "tier": tier,
                "unit_cost": float(dec(balance.avg_cost)),
                "location_id": balance.location_id,
                "locked": locked,
                "qc_status": qc_status,
            })
        return candidates, excluded

    @staticmethod
    def _sort_candidates(candidates: list[dict], policy: str) -> list[dict]:
        far_future = dt.datetime.max
        if policy == "NONE":
            return sorted(candidates, key=lambda item: (item["batch_no"] != "", item["batch_no"]))
        if policy == "FEFO":
            return sorted(
                candidates,
                key=lambda item: (
                    item["expire_at"] is None,
                    item["expire_at"] or far_future,
                    item["produced_at"] or far_future,
                    item["batch_no"],
                ),
            )
        return sorted(
            candidates,
            key=lambda item: (
                item["produced_at"] is None,
                item["produced_at"] or far_future,
                item["batch_id"] or 0,
                item["batch_no"],
            ),
        )

    def _resolve_policy(
        self, requested: Any, product: Product, order: StockOrder | None
    ) -> tuple[str, str]:
        wanted = str(requested or "").strip().upper()
        if wanted in PICK_POLICIES and wanted != "AUTO":
            return wanted, "REQUEST"
        order_policy = str(getattr(order, "pick_policy", None) or "").strip().upper()
        if order_policy in PICK_POLICIES and order_policy != "AUTO":
            return order_policy, "ORDER"
        product_policy = str(getattr(product, "pick_policy", None) or "").strip().upper()
        if product_policy in ("FEFO", "FIFO"):
            return product_policy, "PRODUCT"
        default = str(settings.stock_default_pick_policy or "AUTO").strip().upper()
        if default in ("FEFO", "FIFO", "NONE"):
            return default, "DEFAULT"
        # AUTO：有保质期走 FEFO，否则 FIFO
        shelf_life = int(getattr(product, "shelf_life_days", 0) or 0)
        return ("FEFO" if shelf_life > 0 else "FIFO"), "AUTO"

    def _apply_picks(self, row: StockOrderLine, picks: Iterable[dict]) -> None:
        """把选批结果回填到明细行；多批次时克隆明细行（``src_line_id`` 留痕）。"""
        items = list(picks)
        first = items[0]
        self._assign_batch(row, first)
        extra = items[1:]
        if not extra:
            return
        rate = dec(getattr(row, "unit_rate_snapshot", None) or 1) or Decimal("1")
        for pick in extra:
            piece = q4(Decimal(str(pick["qty"])))
            clone = StockOrderLine(
                tenant_id=self.tenant_id,
                order_id=row.order_id,
                seq=row.seq,
                product_id=row.product_id,
                product_code=row.product_code,
                product_name=row.product_name,
                unit_id=row.unit_id,
                unit_name=row.unit_name,
                qty=piece,
                input_qty=q4(piece / rate) if rate else piece,
                input_unit_id=row.input_unit_id,
                input_unit_name=row.input_unit_name,
                unit_rate_snapshot=row.unit_rate_snapshot,
                price=row.price,
                amount=q2(piece * dec(row.price)),
                warehouse_id=row.warehouse_id,
                to_warehouse_id=row.to_warehouse_id,
                location_id=row.location_id,
                to_location_id=row.to_location_id,
                batch_no=pick["batchNo"],
                serial_nos=None,
                src_line_id=row.src_line_id or row.id,
                expire_at=self._as_datetime(pick.get("expireAt")),
            )
            self.session.add(clone)

    def _assign_batch(self, row: StockOrderLine, pick: Mapping[str, Any]) -> None:
        row.batch_no = pick["batchNo"]
        row.qty = q4(Decimal(str(pick["qty"])))
        rate = dec(getattr(row, "unit_rate_snapshot", None) or 1) or Decimal("1")
        row.input_qty = q4(row.qty / rate) if rate else row.qty
        row.amount = q2(row.qty * dec(row.price))
        expire_at = self._as_datetime(pick.get("expireAt"))
        if expire_at is not None:
            row.expire_at = expire_at

    async def _resolve_batches(self, payload: Mapping[str, Any]) -> list[Batch]:
        ids = as_id_list(get(payload, "ids") or get(payload, "batchIds"))
        batch_nos = [str(item) for item in (get(payload, "batchNos") or []) if str(item).strip()]
        if not ids and not batch_nos:
            raise AppError(
                ErrorCode.MISSING_PARAM, "请选择需要操作的批次",
                detail={"field": "ids"},
            )
        rows: list[Batch] = []
        if ids:
            found = (
                await self.session.execute(
                    select(Batch).where(
                        Batch.tenant_id == self.tenant_id,
                        Batch.id.in_(ids),
                    )
                )
            ).scalars().all()
            rows.extend(found)
            missing = set(ids) - {int(item.id) for item in found}
            if missing:
                raise AppError(
                    ErrorCode.NOT_FOUND, "批次不存在",
                    detail={"ids": sorted(missing)},
                )
        if batch_nos:
            found = (
                await self.session.execute(
                    select(Batch).where(
                        Batch.tenant_id == self.tenant_id,
                        Batch.batch_no.in_(batch_nos),
                    )
                )
            ).scalars().all()
            rows.extend(found)
            missing = set(batch_nos) - {str(item.batch_no) for item in found}
            if missing:
                raise AppError(
                    ErrorCode.NOT_FOUND, "批次不存在",
                    detail={"batchNos": sorted(missing)},
                )
        deduped: dict[int, Batch] = {int(item.id): item for item in rows}
        return list(deduped.values())

    async def _tier_summary(self, now: dt.datetime) -> dict:
        """批次台账的分级汇总（数量维度，用于页面 KPI）。"""
        rows = (
            await self.session.execute(
                select(Batch, Product.expiry_warning_days)
                .join(Product, Product.id == Batch.product_id)
                .where(
                    Batch.tenant_id == self.tenant_id,
                    Batch.status != "CONSUMED",
                    Batch.qty > 0,
                )
            )
        ).all()
        tiers = {tier: {"count": 0, "qty": 0.0, "locked": 0} for tier in TIER_ORDER}
        locked_total = 0
        for batch, warn_days in rows:
            tier, _days = tier_of(batch.expire_at, int(warn_days or 0), now)
            tiers[tier]["count"] += 1
            tiers[tier]["qty"] = round(tiers[tier]["qty"] + float(dec(batch.qty)), 4)
            if batch.lock_reason:
                tiers[tier]["locked"] += 1
                locked_total += 1
        return {
            "tiers": [
                {"tier": tier, "label": TIER_LABELS[tier], "tone": TIER_TONES[tier],
                 **tiers[tier]}
                for tier in TIER_ORDER
            ],
            "lockedCount": locked_total,
            "batchCount": sum(item["count"] for item in tiers.values()),
        }

    @staticmethod
    def _parse_dt(value: Any) -> dt.datetime | None:
        if not value:
            return None
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, dt.date):
            return dt.datetime.combine(value, dt.time())
        text = str(value).strip().replace("/", "-")
        if not text:
            return None
        try:
            if len(text) <= 10:
                return dt.datetime.combine(dt.date.fromisoformat(text), dt.time())
            return dt.datetime.fromisoformat(text)
        except ValueError:
            return None

    @classmethod
    def _as_datetime(cls, value: Any) -> dt.datetime | None:
        return cls._parse_dt(value)

    @classmethod
    def _fmt_dt(cls, value: Any, *, with_time: bool = False) -> str | None:
        moment = cls._parse_dt(value)
        if moment is None:
            return None
        return moment.strftime("%Y-%m-%d %H:%M:%S" if with_time else "%Y-%m-%d")


__all__ = [
    "BatchService",
    "PICK_POLICIES",
    "TIER_LABELS",
    "TIER_ORDER",
    "TIER_TONES",
    "TIER_TO_STATE",
    "LOCK_SOURCE_LABELS",
    "QC_STATUS_LABELS",
    "tier_of",
]
