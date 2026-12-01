"""业务链路联调脚手架（L4 chain harness）。

本模块把「造数据 / 推流程 / 断言不变量」三件事从用例里抽出来，让
``test_86`` ~ ``test_91`` 六条链路用例只写业务结论。

三组能力
--------

1. **构造**（造出干净的、自己独占的单据）

   ``factory()`` 一次拿到「成品 + 原料 + BOM + 工艺路线 + 客户 + 供应商 + 仓库」；
   ``purchase_receipt()`` / ``stock_in()`` / ``inspection_from_receipt()`` 等
   按需补充上游单据。所有编码都带 :func:`uniq` 后缀，**绝不依赖播种数据的
   某个具体 id**，因此可以安全地在会话级共享库上反复执行。

2. **推进**（把单据从一个状态推到另一个状态）

   ``wo_to_running()`` / ``wo_to_finished()`` / ``receive_with_iqc()`` /
   ``concession_release()`` / ``rework_roundtrip()`` / ``outsource_roundtrip()`` /
   ``ecn_execute()`` / ``rma_return()``。

3. **断言**（只断言"两端对得上"，不断言"接口返回 200"）

   * :func:`assert_stock_conserved` —— 台账（``stock_txn``）与余额
     （``stock_balance``）恒等，这是库存模块唯一的不变量；
   * :func:`assert_ar` / :func:`assert_ap` —— 财务凭证金额与业务单据金额一致；
   * :func:`assert_no_write_leak` —— 跨租户写操作必须 404，且对方数据不能被改动；
   * :func:`assert_state` —— 状态机推进后的落库值。

上下文管理器
------------

``gate_on()`` / ``gate_off()`` 开关质检卡点；``webhook_on()`` /
``webhook_off()`` 开关事件推送；``fake_webhook()`` 替换 webhook 模块里的
``httpx`` 客户端，把回调请求记录下来而**不发真实网络请求**。

三条纪律（与 ``test_80`` / ``test_81`` 一致）
-------------------------------------------

1. **断言读两端**：接口回吐 + 库内事实，两边必须同时成立；
2. **业务结论优先**：不断言 HTTP 200，只断言数量、金额、状态衔接；
3. **不回滚断言**：批次放行、成本归集、凭证生成这类容易被悄悄跳过的副作用，
   全部写成硬断言。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import types
from decimal import Decimal
from typing import Any, Iterator, Mapping

import httpx
from unittest.mock import patch

import app.services.webhook_service as wh_mod
from app.core.config import settings
from tests import factories as f
from tests.conftest import (  # noqa: F401  （对用例转出）
    api_by_role,
    api_of,
    api_second_tenant,
    make_client,
    run,
    tdb,
)
from tests.test_67_uat_regression import (  # noqa: F401
    _product_with_bom,
    _qty_of,
    _run_through,
    _warehouse_with_stock,
    _wh,
    _work_order,
)

# ================================================================ 错误码口径
VALIDATION = 40001
MISSING_PARAM = 40002
ENUM_INVALID = 40007
INVALID_STATE = 40013
RULE_VIOLATION = 40014
QTY_RULE = 40018
FORBIDDEN_PERMISSION = 40302
FEATURE_DISABLED = 40307
NOT_FOUND = 40401
INSUFFICIENT_STOCK = 40904
REPORT_QTY_EXCEEDED = 40905
PERIOD_LOCKED = 40908

ZERO = Decimal("0")


# ================================================================ 基础工具
def d(value: Any) -> Decimal:
    """宽松转 Decimal（``None`` / 空串 → 0）。"""
    if value in (None, ""):
        return ZERO
    return Decimal(str(value))


def today() -> str:
    return dt.date.today().isoformat()


def month() -> str:
    return dt.date.today().strftime("%Y-%m")


def qty_of(product_id: int) -> Decimal:
    """某产品在全仓的结存合计（绝对口径，不依赖"哪个仓"）。"""
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance WHERE product_id = ?",
        (product_id,), 0))


def ledger_of(product_id: int) -> Decimal:
    """某产品的台账净额：``SUM(qty * direction)``。"""
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn WHERE product_id = ?",
        (product_id,), 0))


def warehouse_with_stock(product_id: int) -> int:
    return _warehouse_with_stock(product_id)


# ================================================================ 构造 · 基础数据
async def factory(
    api,
    *,
    need: float = 1,
    material_price: str = "5",
    stock: float = 500,
    steps: int = 2,
    customer: bool = True,
    supplier: bool = True,
) -> dict[str, Any]:
    """一条链路所需的全部基础数据（成品/原料/BOM/路线/客户/供应商/仓库）。

    ``stock=0`` 表示刻意留空原料库存（采购全链场景）。
    """
    ctx = await _product_with_bom(
        api, need=need, material_price=material_price, stock=stock, steps=steps)
    ctx["warehouseId"] = _wh("WH01")
    ctx["customer"] = (
        await f.make_customer(api, name=f"链路客户{f.uniq('C')}") if customer else None
    )
    ctx["supplier"] = (
        await f.make_supplier(api, name=f"链路供应商{f.uniq('S')}") if supplier else None
    )
    return ctx


async def stock_in(api, product_id: int, qty: float = 100, price: str = "5",
                   *, warehouse_id: int | None = None,
                   batch_no: str | None = None) -> dict[str, Any]:
    """直接入库（已确认），可选生成批次。"""
    line: dict[str, Any] = {"productId": product_id, "qty": qty, "price": price}
    if batch_no:
        line["batchNo"] = batch_no
    return await f.make_stock_order(
        api, order_type="IN", confirm=True,
        warehouse_id=warehouse_id or _wh("WH01"),
        lines=[line])


# ================================================================ 构造 · 采购
async def purchase_receipt(api, product_id: int, qty: float = 40, *,
                           price: float = 4.5,
                           batch_no: str | None = None,
                           warehouse_id: int | None = None,
                           supplier_id: int | None = None,
                           submit: bool = True) -> dict[str, Any]:
    """建采购单 → 提交 → 审核 → 开收货单**草稿**（未审核，未入账）。"""
    po_payload: dict[str, Any] = {
        "supplierId": supplier_id or f.seed_id("supplier", "S001"),
        "warehouseId": warehouse_id or _wh("WH01"),
        "lines": [{"productId": product_id, "qty": qty, "price": price}],
    }
    po = await f.make_purchase_order(api, **po_payload)
    if submit:
        await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
        po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
    line: dict[str, Any] = {
        "productId": product_id,
        "poLineId": po["lines"][0]["id"],
        "qty": qty,
        "price": price,
    }
    if batch_no:
        line["batchNo"] = batch_no
    return await api.ok("POST", "/api/v1/purchase/receipts", json={
        "poId": po["id"],
        "warehouseId": po["warehouseId"] if "warehouseId" in po else (
            warehouse_id or _wh("WH01")),
        "lines": [line],
    })


async def audit_receipt(api, receipt_id: int, **payload: Any) -> dict[str, Any]:
    return await api.ok("POST", f"/api/v1/purchase/receipts/{receipt_id}/audit",
                        json=payload or {})


# ================================================================ 构造 · 质检
async def inspection_from_receipt(api, receipt_id: int, **payload: Any) -> dict[str, Any]:
    """按收货单开 IQC 检验单（默认 create 即 ARCHIVED）。"""
    return await api.ok(
        "POST", f"/api/v1/quality/inspections/from-receipt/{receipt_id}",
        json=payload or {})


async def inspection_manual(api, *, product_id: int, batch_no: str | None = None,
                            type_: str = "IQC", **payload: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"type": type_, "productId": product_id,
                            "sampleQty": 20, "defectQty": 0, "ac": 1}
    if batch_no:
        body["batchNo"] = batch_no
    body.update(payload)
    return await api.ok("POST", "/api/v1/quality/inspections", json=body)


async def inspection_from_work_order(api, wo_id: int, **payload: Any) -> dict[str, Any]:
    return await api.ok(
        "POST", f"/api/v1/quality/inspections/from-work-order/{wo_id}",
        json=payload or {})


async def concession_for_inspection(api, inspection_id: int, qty: float,
                                    **payload: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "inspectionId": inspection_id,
        "qty": qty,
        "severity": "MINOR",
        "defectDesc": "外观轻微划伤，不影响装配",
    }
    body.update(payload)
    return await api.ok("POST", "/api/v1/quality/concessions", json=body)


async def concession_release(api, concession_id: int, *,
                             tech_comment: str = "尺寸在公差带内，可让步使用",
                             customer_comment: str = "客户邮件同意",
                             skip_customer: bool = False) -> dict[str, Any]:
    """让步接收两段审批：提交 → 技术通过 → 客户通过（或跳过）→ APPROVED。"""
    await api.ok("POST", f"/api/v1/quality/concessions/{concession_id}/submit",
                 json={})
    row = await api.ok(
        "POST", f"/api/v1/quality/concessions/{concession_id}/tech-approve",
        json={"comment": tech_comment})
    if skip_customer:
        return row
    if row["status"] == "PENDING_CUSTOMER":
        row = await api.ok(
            "POST", f"/api/v1/quality/concessions/{concession_id}/customer-approve",
            json={"comment": customer_comment, "customerContact": "王工"})
    return row


async def receive_with_iqc(api, qc, *, product_id: int, qty: float = 40,
                           price: float = 4.5, batch_no: str | None = None,
                           concession_qty: float | None = None,
                           severity: str = "MINOR") -> dict[str, Any]:
    """采购收货 → IQC 不合格 → 让步接收放行 → 审核入库。

    返回 ``{"receipt", "inspection", "concession", "audited"}``。
    """
    receipt = await purchase_receipt(api, product_id, qty, price=price,
                                     batch_no=batch_no)
    inspection = await inspection_from_receipt(
        qc, receipt["id"], defectQty=max(1, int(qty // 10)),
        sampleQty=min(int(qty), 20), ac=0)
    assert inspection["result"] == "FAIL"
    concession = await concession_for_inspection(
        qc, inspection["id"], concession_qty or qty, severity=severity)
    await concession_release(qc, concession["id"])
    audited = await audit_receipt(api, receipt["id"])
    return {"receipt": receipt, "inspection": inspection,
            "concession": concession, "audited": audited}


# ================================================================ 构造 · 生产
async def wo_to_running(api, product_id: int, qty: float = 10,
                        **extra: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """建工单 → 开工，返回 ``(工单, 任务列表)``。"""
    wo = await _work_order(api, product_id, qty=qty, **extra)
    await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
    return wo, await f.list_tasks(api, wo["id"])


async def wo_to_finished(api, wo: Mapping[str, Any], qty: float | None = None
                         ) -> dict[str, Any]:
    """按工序逐序报工并完工，返回完工明细。"""
    plan = qty if qty is not None else wo.get("planQty")
    await _run_through(api, int(wo["id"]), plan)
    return await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/finish", json={})


def prod_in_orders(wo_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE biz_type = 'PROD_IN' AND src_doc_id = ? "
        "AND is_deleted = 0 ORDER BY id", (wo_id,))


# ================================================================ 构造 · 返工
async def rework_order(api, *, wo: Mapping[str, Any] | None = None,
                       task_id: int | None = None,
                       process_id: int | None = None,
                       qty: float = 2, **payload: Any) -> dict[str, Any]:
    """直接建返工单（不经过不良记录，用于成本/回填链路）。"""
    body: dict[str, Any] = {
        "productId": f.seed_id("product", "P001"),
        "qty": qty,
        "defectItemName": "尺寸超差",
        "processName": "车削",
        "reason": "链路返工验证",
    }
    if wo is not None:
        body.update({"woId": wo["id"], "woNo": wo.get("woNo")})
    if task_id:
        body["taskId"] = task_id
    if process_id:
        body["processId"] = process_id
    body.update(payload)
    return await api.ok("POST", "/api/v1/quality/reworks", json=body)


async def rework_roundtrip(api, rework_id: int, *,
                           done_qty: float | None = None,
                           scrap_qty: float = 0,
                           hours: float = 2,
                           cost: float = 40) -> dict[str, Any]:
    """返工单 开工 → 完工（``done + scrap == qty``）→ 回填报工。"""
    row = await api.ok("GET", f"/api/v1/quality/reworks/{rework_id}")
    qty = d(row["qty"])
    done = d(done_qty) if done_qty is not None else qty - d(scrap_qty)
    await api.ok("POST", f"/api/v1/quality/reworks/{rework_id}/start", json={})
    finished = await api.ok(
        "POST", f"/api/v1/quality/reworks/{rework_id}/finish",
        json={"doneQty": float(done), "scrapQty": float(scrap_qty),
              "hours": hours, "cost": cost})
    backfill = await api.ok(
        "POST", f"/api/v1/quality/reworks/{rework_id}/backfill", json={})
    return {"finished": finished, "backfill": backfill}


# ================================================================ 构造 · 委外
async def outsource_order(api, *, task_id: int, qty: float = 5,
                          unit_price: float = 12,
                          supplier_id: int | None = None,
                          **payload: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "taskId": task_id,
        "supplierId": supplier_id or f.seed_id("supplier", "S001"),
        "qty": qty,
        "unitPrice": unit_price,
    }
    body.update(payload)
    return await api.ok("POST", "/api/v1/outsource-orders", json=body)


async def outsource_roundtrip(api, outsource_id: int, *,
                              qty: float | None = None,
                              defect_qty: float = 0,
                              unit_price: float = 0) -> dict[str, Any]:
    """委外单 发出 → 回厂（数量不足则部分回厂，正好等于则 FULL）。"""
    sent = await api.ok("POST", f"/api/v1/outsource-orders/{outsource_id}/send",
                        json={})
    body: dict[str, Any] = {}
    if qty is not None:
        body["qty"] = qty
    if defect_qty:
        body["defectQty"] = defect_qty
    received = await api.ok(
        "POST", f"/api/v1/outsource-orders/{outsource_id}/receive", json=body)
    return {"sent": sent, "received": received}


# ================================================================ 构造 · ECN
async def ecn_execute(api, *, product_id: int, bom_id: int | None = None,
                      route_id: int | None = None,
                      change_type: str = "BOM",
                      action: str = "UPDATE",
                      material_id: int | None = None,
                      old_qty: float | None = None,
                      new_qty: float | None = None,
                      effect_mode: str = "IMMEDIATE",
                      risk_level: str = "MID",
                      title: str | None = None,
                      **payload: Any) -> dict[str, Any]:
    """建变更单 → 录明细 → 提交 → 一次性通过全部节点 → 执行。"""
    body: dict[str, Any] = {
        "title": title or f"链路变更{f.uniq('ECN')}",
        "changeType": change_type,
        "riskLevel": risk_level,
        "effectMode": effect_mode,
        "productId": product_id,
        "reason": "链路验证",
    }
    if bom_id:
        body["bomId"] = bom_id
    if route_id:
        body["routeId"] = route_id
    body.update(payload)
    ecn = await api.ok("POST", "/api/v1/ecn", json=body)

    line: dict[str, Any] = {"action": action}
    if material_id:
        line["materialId"] = material_id
    if old_qty is not None:
        line["oldQty"] = old_qty
    if new_qty is not None:
        line["newQty"] = new_qty
    await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines", json=line)
    await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
    await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/approve", json={})
    executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute", json={})
    return executed


# ================================================================ 构造 · 售后
async def complaint(api, *, customer_id: int | None = None,
                    batch_no: str | None = None,
                    product_id: int | None = None,
                    **payload: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "source": "PHONE",
        "customerName": f"客诉客户{f.uniq('C')}",
        "contact": "李工",
        "contactPhone": "13800000000",
        "description": "尺寸超差 2 件",
        "severity": "L3",
    }
    if customer_id:
        body["customerId"] = customer_id
    if batch_no:
        body["batchNo"] = batch_no
    if product_id:
        body["productId"] = product_id
    body.update(payload)
    return await api.ok("POST", "/api/v1/after-sales/complaints", json=body)


async def after_sales_order(api, **payload: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "RETURN", "reason": "客户退货"}
    body.update(payload)
    return await api.ok("POST", "/api/v1/after-sales/orders", json=body)


async def rma_return(api, order_id: int, *, warehouse_id: int | None = None,
                     create_document: bool = True,
                     events: tuple[str, ...] = ("SUBMIT", "APPROVE", "START")
                     ) -> dict[str, Any]:
    """售后工单推进到 COMPLETE，并（可选）自动生成销退单草稿。"""
    row: dict[str, Any] = {}
    for event in events:
        row = await api.ok(
            "POST", f"/api/v1/after-sales/orders/{order_id}/{event}", json={})
    payload: dict[str, Any] = {"createDocument": bool(create_document)}
    if warehouse_id:
        payload["warehouseId"] = warehouse_id
    row = await api.ok("POST", f"/api/v1/after-sales/orders/{order_id}/COMPLETE",
                       json=payload)
    return row


# ================================================================ 断言
def assert_stock_conserved(product_id: int) -> None:
    """库存唯一不变量：台账净额 == 余额合计。"""
    ledger = ledger_of(product_id)
    balance = qty_of(product_id)
    assert ledger == balance, (
        f"产品 {product_id} 库存台账与余额不一致："
        f"台账 {ledger} / 余额 {balance}")


def assert_stock_order_balanced(order_id: int) -> None:
    """库存单据表头合计 == 明细合计（防止只写头不写行）。"""
    header = d(tdb.scalar("SELECT total_qty FROM stock_order WHERE id = ?",
                          (order_id,), 0))
    lines = d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_order_line WHERE order_id = ?",
        (order_id,), 0))
    assert header == lines, f"库存单 {order_id} 表头 {header} != 明细 {lines}"


def invoices(direction: str, source_type: str, source_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM finance_invoice WHERE direction = ? AND source_type = ? "
        "AND source_id = ? AND is_deleted = 0 ORDER BY id",
        (direction, source_type, source_id))


def assert_ar(source_id: int, expected: Any = None, *,
              source_type: str = "SHIPMENT") -> Decimal:
    """断言某来源单据生成的应收合计；``expected=None`` 时只返回合计。"""
    rows = invoices("AR", source_type, source_id)
    total = sum((d(row["amount"]) for row in rows), ZERO)
    if expected is not None:
        assert total == d(expected), (
            f"{source_type}#{source_id} 应收合计期望 {d(expected)}，实际 {total}")
    return total


def assert_ap(source_id: int, expected: Any = None, *,
              source_type: str = "PURCHASE_RECEIPT") -> Decimal:
    rows = invoices("AP", source_type, source_id)
    total = sum((d(row["amount"]) for row in rows), ZERO)
    if expected is not None:
        assert total == d(expected), (
            f"{source_type}#{source_id} 应付合计期望 {d(expected)}，实际 {total}")
    return total


async def assert_no_write_leak(foreign_api, method: str, path: str,
                               *, json: Mapping[str, Any] | None = None,
                               expected_code: int = NOT_FOUND,
                               recheck: tuple[Any, str, Mapping[str, Any],
                                              str, Any] | None = None) -> None:
    """跨租户写操作必须被 404 挡住，且对方数据不能被改动。

    ``recheck`` = ``(own_api, method, path, json, field, expected_before)``：
    用数据属主的身份回读，确认字段没有被越权请求改掉。
    """
    await foreign_api.fail(method, path, expected_code, json=dict(json or {}))
    if recheck is not None:
        own_api, r_method, r_path, r_json, field, before = recheck
        row = await own_api.ok(r_method, r_path, json=dict(r_json or {}))
        assert row[field] == before, (
            f"越权请求改动了 {r_path} 的 {field}：{before} → {row[field]}")


async def assert_state(api, path: str, field: str, expected: Any) -> dict[str, Any]:
    row = await api.ok("GET", path)
    assert row[field] == expected, f"{path} 的 {field} 期望 {expected}，实际 {row[field]}"
    return row


def db_state(table: str, row_id: int, column: str) -> Any:
    """直接读库内字段（绕过接口口径的状态断言）。"""
    return tdb.scalar(f"SELECT {column} FROM {table} WHERE id = ?", (row_id,))


# ================================================================ 开关上下文
@contextlib.contextmanager
def gate_on() -> Iterator[None]:
    with patch.object(settings, "qc_gate_enabled", True):
        yield


@contextlib.contextmanager
def gate_off() -> Iterator[None]:
    with patch.object(settings, "qc_gate_enabled", False):
        yield


@contextlib.contextmanager
def webhook_on() -> Iterator[None]:
    with patch.object(settings, "webhook_enabled", True):
        yield


@contextlib.contextmanager
def webhook_off() -> Iterator[None]:
    with patch.object(settings, "webhook_enabled", False):
        yield


class _Recorder:
    """记录 webhook 回调请求；``status`` 决定返回码（2xx 成功 / 其它失败）。"""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.calls: list[dict[str, Any]] = []

    def client_factory(self, **_: Any):
        return _FakeClient(self)


class _FakeClient:
    def __init__(self, owner: _Recorder) -> None:
        self.owner = owner

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def post(self, url: str, *, content: bytes | None = None,
                   headers: Mapping[str, str] | None = None, **_: Any):
        self.owner.calls.append({
            "url": url,
            "body": content or b"",
            "headers": dict(headers or {}),
        })
        return httpx.Response(
            self.owner.status, request=httpx.Request("POST", url))


@contextlib.contextmanager
def fake_webhook(status: int = 200) -> Iterator[_Recorder]:
    """替换 ``webhook_service.httpx``：回调被记录，不发真实网络请求。"""
    recorder = _Recorder(status)
    stub = types.SimpleNamespace(AsyncClient=recorder.client_factory)
    with patch.object(wh_mod, "httpx", stub):
        yield recorder


__all__ = [
    # 错误码
    "ENUM_INVALID", "FEATURE_DISABLED", "FORBIDDEN_PERMISSION",
    "INSUFFICIENT_STOCK", "INVALID_STATE", "MISSING_PARAM", "NOT_FOUND",
    "PERIOD_LOCKED", "QTY_RULE", "REPORT_QTY_EXCEEDED", "RULE_VIOLATION",
    "VALIDATION",
    # 基础
    "ZERO", "api_by_role", "api_of", "api_second_tenant", "d", "db_state",
    "f", "make_client", "month", "qty_of", "run", "settings", "tdb", "today",
    "warehouse_with_stock",
    # 构造
    "after_sales_order", "audit_receipt", "complaint", "concession_for_inspection",
    "concession_release", "ecn_execute", "factory", "inspection_from_receipt",
    "inspection_from_work_order", "inspection_manual", "outsource_order",
    "prod_in_orders", "purchase_receipt", "receive_with_iqc", "rework_order",
    "stock_in",
    # 推进
    "outsource_roundtrip", "rework_roundtrip", "rma_return", "wo_to_finished",
    "wo_to_running",
    # 断言
    "assert_ap", "assert_ar", "assert_no_write_leak", "assert_state",
    "assert_stock_conserved", "assert_stock_order_balanced", "invoices",
    "ledger_of",
    # 开关
    "fake_webhook", "gate_off", "gate_on", "webhook_off", "webhook_on",
]
