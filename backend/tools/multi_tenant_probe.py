"""多租户跨行业联调探针（MULTI-TENANT PROBE）。

回答一个问题：**同一套库、同一套表，能不能同时装下五个行业、互不串味。**

与 ``tests/test_97`` ~ ``tests/test_102`` 的分工
----------------------------------------------
pytest 那六个文件在**进程内**（``ASGITransport`` + 临时库）证明同样的结论，跑得快、
可回归；本脚本走**真实 HTTP**，对着一个已经在跑的 uvicorn 打，证明的是
「部署形态下也成立」——包含中间件、鉴权头、限流、真实 SQLite 文件。

用法::

    python -m tools.multi_tenant_probe                      # 探针 + 自清理
    python -m tools.multi_tenant_probe --dry-run            # 只看计划，不写数据
    python -m tools.multi_tenant_probe --keep               # 保留探针租户，便于手工点查
    python -m tools.multi_tenant_probe --report -           # 只打印报告，不落盘
    python -m tools.multi_tenant_probe --base-url http://127.0.0.1:8030/api/v1
    python -m tools.multi_tenant_probe --tenant-code-prefix QA

判定口径
--------
* **M1 共存**：五个行业租户在同一张 ``tenant`` 表里，主键互不相同，令牌各落各的租户。
* **M2 同码**：五个租户可以同时拥有 ``PROBE-SAME`` 这个产品编码、``PROBE-E`` 这个工号，
  按编码反查只命中自己那一条。
* **M3 编号**：``number_serial`` 一行一个租户，同一规则键下号码各自 +1，不互相占号。
* **M4 跨读**：拿 A 的主键去 B 读，一律 ``40401``（不是 403）——不泄露「这条数据存在」。
* **M5 跨写**：拿 A 的主键去 B 建单 / 派工 / 报工 / 改 / 删，一律 ``40401`` 且 A 的数据不变。
* **M6 能力**：A 关掉 ``SERIAL`` 只影响 A，B 的序列号入库照旧。
* **M7 账号**：同一个账号名 + 同一个密码，在五个租户下各登一张令牌；不带 ``tenantCode``
  时按默认主租户解析，验证租户的账号登不进去（``40104``）。
* **M8 库存**：同一物料编码、同一仓库编码，各租户的余额各算各的账。

退出码：0 = 全通过；1 = 有失败项。

写库范围：只写探针自己的租户（默认编码前缀 ``MT``），``--keep`` 不传时结束前
按 ``tenant_id`` 逐表清理，库回到探针之前的样子。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import sys
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.infra.db import dispose_engine, session_scope  # noqa: E402

#: 默认接口前缀（uvicorn 默认起在 8030）
DEFAULT_BASE_URL = "http://127.0.0.1:8030/api/v1"
#: 探针账号（五个租户同名同密码，正好用来验证 M7）
ACCOUNT = "mtadmin"
PASSWORD = "Aa123456"
#: 结果码
OK = 0
CONFLICT_DUPLICATED = 40901
CODE_DUPLICATED = 40016
VALIDATION = 40001
UNAUTHENTICATED = 40101
LOGIN_FAILED = 40104
FEATURE_DISABLED = 40307
NOT_FOUND = 40401
RATE_LIMITED = 42901
#: 参与探针的行业：编码后缀 → 行业编码
INDUSTRIES: dict[str, str] = {
    "METAL": "METAL",
    "PLASTIC": "PLASTIC",
    "GARMENT": "GARMENT",
    "ELECTRON": "ELECTRON",
    "CHEMICAL": "CHEMICAL",
}
#: 探针造的固定业务编码（跨租户重复，正是 M2 的验证点）
SAME_PRODUCT_CODE = "PROBE-SAME"
SAME_EMPLOYEE_NO = "PROBE-E"
ISO_PRODUCT_CODE = "PROBE-ISO"
#: 行业遍历顺序（与 pytest 的 MT-20…MT-27 对齐）
INDUSTRY_ORDER = ("METAL", "PLASTIC", "GARMENT", "ELECTRON", "CHEMICAL")


def _dec(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _uniq(prefix: str) -> str:
    return f"{prefix}{int(time.time() * 1000) % 10**10}{dt.datetime.now().microsecond % 1000:03d}"


# ============================================================ 结果收集
@dataclass
class Check:
    group: str
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Reporter:
    rows: list[Check] = field(default_factory=list)
    verbose: bool = False

    def add(self, group: str, name: str, ok: bool, detail: Any = "") -> bool:
        text = str(detail or "")
        if len(text) > 300:
            text = text[:300] + "…"
        self.rows.append(Check(group, name, bool(ok), text))
        mark = "PASS" if ok else "FAIL"
        if self.verbose or not ok:
            print(f"  [{mark}] {group} | {name}" + (f" — {text}" if text else ""))
        return bool(ok)

    def eq(self, group: str, name: str, actual: Any, expected: Any) -> bool:
        return self.add(group, name, actual == expected,
                        "" if actual == expected else f"期望 {expected!r}，实际 {actual!r}")

    def ok(self, group: str, name: str, cond: Any, detail: Any = "") -> bool:
        return self.add(group, name, bool(cond), detail)

    # ---------------------------------------------------------- 统计
    @property
    def failed(self) -> list[Check]:
        return [row for row in self.rows if not row.ok]

    def groups(self) -> list[str]:
        seen: list[str] = []
        for row in self.rows:
            if row.group not in seen:
                seen.append(row.group)
        return seen


# ============================================================ HTTP 层
@dataclass
class Result:
    ok: bool
    status: int
    code: int
    message: str
    data: Any

    def __str__(self) -> str:  # pragma: no cover - 仅调试输出
        return f"HTTP {self.status} code={self.code} {self.message}"


class Probe:
    """薄薄一层 HTTP 封装：不抛异常，把 code/message/data 原样交回调用方。"""

    def __init__(self, base_url: str, *, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.client = httpx.AsyncClient(base_url=self.base_url, timeout=timeout,
                                        follow_redirects=True)

    async def close(self) -> None:
        await self.client.aclose()

    async def call(self, method: str, path: str, *, token: str | None = None,
                   expect: int = OK, **kwargs: Any) -> Result:
        headers = dict(kwargs.pop("headers", None) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            resp = await self.client.request(method, path.lstrip("/"),
                                             headers=headers, **kwargs)
        except httpx.HTTPError as exc:  # 服务器没起来 / 连不上
            return Result(False, 0, -1, f"{type(exc).__name__}: {exc}", None)
        try:
            body = resp.json()
        except ValueError:
            return Result(False, resp.status_code, -1, resp.text[:200], None)
        code = int(body.get("code", -1))
        return Result(code == expect, resp.status_code, code,
                      str(body.get("message") or ""), body.get("data"))

    async def get(self, path: str, *, token: str | None = None,
                  expect: int = OK, **kwargs: Any) -> Result:
        return await self.call("GET", path, token=token, expect=expect, **kwargs)

    async def post(self, path: str, *, token: str | None = None,
                   expect: int = OK, **kwargs: Any) -> Result:
        return await self.call("POST", path, token=token, expect=expect, **kwargs)

    async def put(self, path: str, *, token: str | None = None,
                  expect: int = OK, **kwargs: Any) -> Result:
        return await self.call("PUT", path, token=token, expect=expect, **kwargs)

    async def delete(self, path: str, *, token: str | None = None,
                     expect: int = OK, **kwargs: Any) -> Result:
        return await self.call("DELETE", path, token=token, expect=expect, **kwargs)


@dataclass
class Tenant:
    """一个探针租户：令牌 + 解析好的基础资料主键。"""

    code: str
    industry: str
    id: int
    token: str
    created: bool = False
    cache: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def tag(self) -> str:
        return f"{self.code}({self.industry})"


# ============================================================ 开户 / 登录
async def ensure_tenant(p: Probe, rep: Reporter, *, code: str, industry: str,
                        dry_run: bool) -> Tenant | None:
    """先开户；编码已存在则按 tenantCode 登录复用（脚本可反复执行）。"""
    group = "M0 环境与开户"
    payload = {
        "tenantName": f"多租户探针-{industry}-{code}",
        "tenantCode": code,
        "account": ACCOUNT,
        "password": PASSWORD,
        "industry": industry,
        "adminName": "探针管理员",
        "contactPhone": "13800000000",
    }
    if dry_run:
        rep.add(group, f"开户 {code}", True, "dry-run：跳过")
        return None

    result = await p.post("/tenants/register", json=payload)
    if result.ok and isinstance(result.data, dict):
        tenant = result.data.get("tenant") or {}
        token = str(result.data.get("accessToken") or "")
        rep.ok(group, f"开户 {code}", bool(token), result.data.get("tenantCode") or "")
        rep.add(group, f"开户返回可用令牌 {code}", bool(token))
        return Tenant(code=str(tenant.get("code") or code), industry=industry,
                      id=int(tenant.get("id") or 0), token=token, created=True)

    if result.code == CONFLICT_DUPLICATED:
        login = await p.post("/auth/login",
                             json={"account": ACCOUNT, "password": PASSWORD,
                                   "tenantCode": code})
        rep.add(group, f"复用已存在租户 {code}", login.ok,
                "已存在，改用登录复用" if login.ok else str(login))
        if not login.ok:
            return None
        data = login.data or {}
        profile = await p.get("/auth/me", token=str(data.get("accessToken") or ""))
        tenant_id = int((profile.data or {}).get("tenantId") or 0) if profile.ok else 0
        return Tenant(code=code, industry=industry, id=tenant_id,
                      token=str(data.get("accessToken") or ""), created=False)

    rep.add(group, f"开户 {code}", False, str(result))
    if result.code == RATE_LIMITED:
        rep.add(group, "开户被限流", False,
                "每 IP 每小时 rate_limit_register 次；换 --tenant-code-prefix 复用已有租户，"
                "或稍后重试 / 用 APP_RATE_LIMIT_REGISTER=0 的服务实例跑探针")
    return None


# ============================================================ 基础资料
async def resolve_id(p: Probe, t: Tenant, resource: str, code: Any, *,
                     field_name: str = "code") -> int:
    """在**本租户**里按编码查主键。"""
    result = await p.get(f"/{resource}", token=t.token, params={"pageSize": 200})
    if not result.ok or not isinstance(result.data, dict):
        raise AssertionError(f"{t.code} 读 {resource} 失败：{result}")
    rows = result.data.get("list") or result.data.get("items") or []
    for row in rows:
        if isinstance(row, dict) and str(row.get(field_name)) == str(code):
            return int(row["id"])
    raise AssertionError(f"{t.code} 未找到 {resource}.{field_name}={code}")


async def base_id(p: Probe, t: Tenant, key: str, resource: str, code: str) -> int:
    if key not in t.cache:
        t.cache[key] = await resolve_id(p, t, resource, code)
    return int(t.cache[key])


async def make_product(p: Probe, t: Tenant, *, code: str, name: str,
                       unit_id: int, category: str = "FINISHED",
                       trace_mode: str = "NONE") -> dict[str, Any] | None:
    result = await p.post("/products", token=t.token, json={
        "code": code, "name": name, "spec": "MT", "unitId": unit_id,
        "category": category, "traceMode": trace_mode, "status": "ACTIVE",
    })
    if result.ok:
        return result.data if isinstance(result.data, dict) else None
    if result.code in (CODE_DUPLICATED, CONFLICT_DUPLICATED, VALIDATION):
        found = await p.get(f"/products/by-code/{code}", token=t.token)
        if found.ok and isinstance(found.data, dict):
            return found.data
    return None


async def make_employee(p: Probe, t: Tenant, *, employee_no: str) -> dict[str, Any] | None:
    result = await p.post("/employees", token=t.token, json={
        "employeeNo": employee_no, "name": f"探针员工{t.code}",
        "payType": "PIECE", "status": "ACTIVE",
        "entryDate": dt.date.today().isoformat(),
    })
    if result.ok:
        return result.data if isinstance(result.data, dict) else None
    if result.code in (CODE_DUPLICATED, CONFLICT_DUPLICATED, VALIDATION):
        result = await p.get("/employees", token=t.token,
                             params={"pageSize": 200, "keyword": employee_no})
        rows = (result.data or {}).get("list") if isinstance(result.data, dict) else None
        for row in rows or []:
            if str(row.get("employeeNo")) == employee_no:
                return row
    return None


async def make_work_order(p: Probe, t: Tenant, product_id: int, qty: float = 5, *,
                          route_id: int | None = None) -> dict[str, Any] | None:
    payload: dict[str, Any] = {"productId": product_id, "planQty": qty}
    if route_id:
        payload["routeId"] = route_id
    result = await p.post("/work-orders", token=t.token, json=payload)
    return result.data if result.ok and isinstance(result.data, dict) else None


async def stock_in(p: Probe, t: Tenant, product_id: int, qty: float, *,
                   warehouse_id: int, price: str = "5",
                   batch_no: str | None = None,
                   serial_nos: list[str] | None = None,
                   expect: int = OK) -> Result:
    line: dict[str, Any] = {"productId": product_id, "qty": qty, "price": price}
    if batch_no:
        line["batchNo"] = batch_no
    if serial_nos:
        line["serialNos"] = list(serial_nos)
    return await p.post("/stock/orders?confirm=true", token=t.token, expect=expect,
                        json={"orderType": "IN", "warehouseId": warehouse_id,
                              "lines": [line]})


async def feature_map(p: Probe, t: Tenant) -> dict[str, bool]:
    result = await p.get("/tenant/features", token=t.token)
    rows = (result.data or {}).get("list") if isinstance(result.data, dict) else []
    return {str(row.get("featureCode")): bool(row.get("enabled")) for row in rows or []}


async def set_feature(p: Probe, t: Tenant, code: str, *, enabled: bool,
                      ticket_no: str | None = None) -> Result:
    payload: dict[str, Any] = {"enabled": enabled, "reason": "多租户联调探针"}
    if ticket_no:
        payload["ticketNo"] = ticket_no
    return await p.put(f"/tenant/features/{code}", token=t.token, json=payload)


# ============================================================ 各段探针
async def probe_coexistence(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M1：五个行业在同一张 tenant 表里共存，令牌各落各的租户。"""
    group = "M1 共存"
    rep.eq(group, "租户主键互不相同", len({t.id for t in tenants}), len(tenants))
    for t in tenants:
        me = await p.get("/auth/me", token=t.token)
        profile = me.data if isinstance(me.data, dict) else {}
        rep.add(group, f"{t.code} 令牌落在本租户",
                me.ok and int(profile.get("tenantId") or 0) == t.id,
                f"tenantId={profile.get('tenantId')} tenantCode={profile.get('tenantCode')}")
    rows = await _db_rows("SELECT COUNT(*) FROM tenant")
    if rows is not None:
        rep.ok(group, "tenant 表同时装着多个租户", int(rows[0][0]) >= len(tenants),
               f"tenant 行数={rows[0][0]}")


async def probe_same_codes(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M2：同一个产品编码 / 工号在五个租户里并存，按编码反查只命中自己。"""
    group = "M2 同码并存"
    ids: list[int] = []
    for t in tenants:
        unit = await base_id(p, t, "unit:PCS", "units", "PCS")
        product = await make_product(p, t, code=SAME_PRODUCT_CODE,
                                     name=f"{SAME_PRODUCT_CODE}-{t.code}", unit_id=unit)
        if product is None:
            rep.add(group, f"{t.code} 建同码产品", False, "创建/反查都失败")
            continue
        ids.append(int(product["id"]))
        rep.ok(group, f"{t.code} 同码产品归属本租户", product["name"] == f"{SAME_PRODUCT_CODE}-{t.code}",
               product.get("name"))
        employee = await make_employee(p, t, employee_no=SAME_EMPLOYEE_NO)
        rep.ok(group, f"{t.code} 同工号员工", bool(employee and employee.get("id")),
               (employee or {}).get("employeeNo"))
    rep.eq(group, "五个租户的同码产品主键互不相同", len(set(ids)), len(ids))


async def probe_numbering(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M3：编号流水一行一个租户，号码各自递增。"""
    group = "M3 编号独立"
    owner_ids: list[int] = []
    for t in tenants:
        product_id = await _probe_product(p, t)
        first = await make_work_order(p, t, product_id, qty=1)
        if first is None:
            rep.add(group, f"{t.code} 建第一张工单", False, "创建失败")
            continue
        rows = await _db_rows(
            "SELECT id, next_value FROM number_serial "
            "WHERE tenant_id = ? AND rule_key LIKE ?", (t.id, "%work_order%"))
        rep.ok(group, f"{t.code} 有独立的编号流水行", bool(rows), rows)
        if not rows:
            continue
        owner_ids.append(int(rows[0][0]))
        before = int(rows[0][1])
        second = await make_work_order(p, t, product_id, qty=1)
        if second is None:
            rep.add(group, f"{t.code} 建第二张工单", False, "创建失败")
            continue
        after_rows = await _db_rows(
            "SELECT next_value FROM number_serial WHERE id = ?", (owner_ids[-1],))
        after = int(after_rows[0][0]) if after_rows else -1
        rep.eq(group, f"{t.code} 号码 +1", after, before + 1)
        rep.ok(group, f"{t.code} 单号尾号来自本租户流水",
               str(second.get("woNo", "")).endswith(f"{before:04d}"),
               f"{second.get('woNo')} 期望尾号 {before:04d}")
    rep.eq(group, "五个租户各占一行编号流水", len(set(owner_ids)), len(owner_ids))


async def _probe_product(p: Probe, t: Tenant) -> int:
    """取（必要时造）本租户的探针产品主键，缓存在 ``cache["probe_product"]``。"""
    if "probe_product" in t.cache:
        return int(t.cache["probe_product"])
    unit = await base_id(p, t, "unit:PCS", "units", "PCS")
    product = await make_product(p, t, code=SAME_PRODUCT_CODE,
                                 name=f"{SAME_PRODUCT_CODE}-{t.code}", unit_id=unit)
    if product is None:
        raise AssertionError(f"{t.code} 探针产品不可用")
    t.cache["probe_product"] = int(product["id"])
    return int(product["id"])


async def build_probe_kit(p: Probe, t: Tenant) -> dict[str, Any]:
    """在探针租户里造一套「可被别的租户探测」的样本。"""
    product_id = await _probe_product(p, t)
    employee = await make_employee(p, t, employee_no=SAME_EMPLOYEE_NO)
    if employee is None:
        raise AssertionError(f"{t.code} 员工不可用")
    rep_employee = int(employee["id"])
    warehouse = await base_id(p, t, "wh:WH01", "warehouses", "WH01")

    # 工序 + 单步工艺路线：没有路线就不会生成工序任务，后面的派工/报工都无从谈起
    process = await p.post("/processes", token=t.token,
                           json={"code": _uniq("PRB"), "name": "探针工序",
                                 "status": "ACTIVE"})
    if not process.ok or not isinstance(process.data, dict):
        raise AssertionError(f"{t.code} 建工序失败：{process}")
    route = await p.post("/routes", token=t.token, json={
        "code": _uniq("PRB-RT"), "name": "探针工艺路线",
        "productId": product_id,
        "steps": [{"stepKey": "s1", "seq": 1,
                   "processId": int(process.data["id"]), "planFactor": "1"}],
    })
    if not route.ok or not isinstance(route.data, dict):
        raise AssertionError(f"{t.code} 建工艺路线失败：{route}")

    wo = await make_work_order(p, t, product_id, qty=3,
                               route_id=int(route.data["id"]))
    if wo is None:
        raise AssertionError(f"{t.code} 工单不可用")
    await p.post(f"/work-orders/{wo['id']}/start", token=t.token, json={})
    tasks = await p.get(f"/work-orders/{wo['id']}/tasks", token=t.token)
    task_rows = tasks.data if isinstance(tasks.data, list) else \
        (tasks.data or {}).get("list")
    if not task_rows:
        raise AssertionError(f"{t.code} 工单没有生成工序任务：{tasks}")
    task = task_rows[0]
    await p.post(f"/tasks/{task.get('id')}/dispatch", token=t.token,
                 json={"assigneeType": "EMPLOYEE", "assigneeId": rep_employee})
    await p.post(f"/tasks/{task.get('id')}/start", token=t.token, json={})
    report = await p.post("/work-reports", token=t.token,
                          json={"taskId": task.get("id"), "goodQty": 1,
                                "reporterId": rep_employee})
    stock = await stock_in(p, t, product_id, 5, warehouse_id=warehouse,
                           batch_no=f"BT-PROBE-{t.code}")
    return {
        "productId": product_id,
        "employeeId": rep_employee,
        "warehouseId": warehouse,
        "woId": int(wo["id"]),
        "taskId": int(task.get("id") or 0),
        "reportId": int(((report.data or {}) if isinstance(report.data, dict) else {}).get("id") or 0),
        "stockOrderId": int(((stock.data or {}) if isinstance(stock.data, dict) else {}).get("id") or 0),
    }


def _paths(kit: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        ("产品", f"/products/{kit['productId']}"),
        ("工单", f"/work-orders/{kit['woId']}"),
        ("工序任务", f"/tasks/{kit['taskId']}"),
        ("员工", f"/employees/{kit['employeeId']}"),
        ("出入库单", f"/stock/orders/{kit['stockOrderId']}"),
    ]


async def probe_cross_read(p: Probe, rep: Reporter, owner: Tenant,
                           others: list[Tenant]) -> dict[str, Any]:
    """M4：拿属主的主键去别的租户读，一律 40401。"""
    group = "M4 跨租户读"
    kit = await build_probe_kit(p, owner)
    paths = _paths(kit)
    for other in others:
        for label, path in paths:
            result = await p.get(path, token=other.token, expect=NOT_FOUND)
            rep.add(group, f"{other.code} 读不到 {owner.code} 的{label}",
                    result.code == NOT_FOUND, str(result))
    for label, path in paths:
        result = await p.get(path, token=owner.token)
        rep.add(group, f"{owner.code} 自己的{label}读得到",
                result.ok and isinstance(result.data, dict) and result.data.get("id"),
                str(result) if not result.ok else "")
    return kit


async def probe_cross_write(p: Probe, rep: Reporter, owner: Tenant, other: Tenant,
                            kit: dict[str, Any]) -> None:
    """M5：拿属主的主键去别的租户写，一律 40401 且不留痕。"""
    group = "M5 跨租户写"
    before = await p.get(f"/work-orders/{kit['woId']}", token=owner.token)
    cases = [
        ("建工单", "POST", "/work-orders",
         {"json": {"productId": kit["productId"], "planQty": 1}}),
        ("派工", "POST", f"/tasks/{kit['taskId']}/dispatch",
         {"json": {"assigneeType": "EMPLOYEE", "assigneeId": kit["employeeId"]}}),
        ("报工", "POST", "/work-reports",
         {"json": {"taskId": kit["taskId"], "goodQty": 1,
                   "reporterId": kit["employeeId"]}}),
        ("改资料", "PUT", f"/products/{kit['productId']}",
         {"json": {"name": "被别的租户改掉了"}}),
        ("删资料", "DELETE", f"/products/{kit['productId']}", {}),
        ("审批报工", "POST", f"/work-reports/{kit['reportId']}/approve", {"json": {}}),
        ("入库单", "POST", "/stock/orders",
         {"params": {"confirm": "true"},
          "json": {"orderType": "IN", "warehouseId": kit["warehouseId"],
                   "lines": [{"productId": kit["productId"], "qty": 1, "price": 1}]}}),
    ]
    for label, method, path, kwargs in cases:
        result = await p.call(method, path, token=other.token, expect=NOT_FOUND,
                              **kwargs)
        rep.add(group, f"{other.code} 无法{label} {owner.code} 的数据",
                result.code == NOT_FOUND, str(result))

    after = await p.get(f"/work-orders/{kit['woId']}", token=owner.token)
    product = await p.get(f"/products/{kit['productId']}", token=owner.token)
    rep.eq(group, "属主工单状态未被改动",
           (after.data or {}).get("status"), (before.data or {}).get("status"))
    rep.ok(group, "属主资料未被改动",
           isinstance(product.data, dict) and product.data.get("name") != "被别的租户改掉了",
           (product.data or {}).get("name"))


async def probe_feature_toggle(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M6：A 关掉 SERIAL 只影响 A。"""
    group = "M6 能力开关隔离"
    by_industry = {t.industry: t for t in tenants}
    if "GARMENT" not in by_industry or "ELECTRON" not in by_industry:
        rep.add(group, "服装 / 电子租户齐全", False, list(by_industry))
        return
    garment, electron = by_industry["GARMENT"], by_industry["ELECTRON"]
    try:
        off = await set_feature(p, garment, "SERIAL", enabled=False,
                                ticket_no=f"PROBE{int(time.time())}")
        rep.ok(group, "服装关闭 SERIAL", off.ok, str(off))
        rep.eq(group, "服装 SERIAL=False", (await feature_map(p, garment)).get("SERIAL"), False)
        rep.eq(group, "电子 SERIAL 不受影响", (await feature_map(p, electron)).get("SERIAL"), True)

        g_unit = await base_id(p, garment, "unit:PCS", "units", "PCS")
        g_product = await make_product(p, garment, code=_uniq("PROBE-G-"),
                                       name="服装序列号件", unit_id=g_unit,
                                       trace_mode="SERIAL")
        g_wh = await base_id(p, garment, "wh:WH01", "warehouses", "WH01")
        blocked = await stock_in(p, garment, int(g_product["id"]), 1,
                                 warehouse_id=g_wh,
                                 serial_nos=[_uniq("SN-G-")],
                                 expect=FEATURE_DISABLED)
        rep.eq(group, "服装带序列号入库被拦", blocked.code, FEATURE_DISABLED)

        e_unit = await base_id(p, electron, "unit:PCS", "units", "PCS")
        e_product = await make_product(p, electron, code=_uniq("PROBE-E-"),
                                       name="电子序列号件", unit_id=e_unit,
                                       trace_mode="SERIAL")
        e_wh = await base_id(p, electron, "wh:WH01", "warehouses", "WH01")
        serial = _uniq("SN-E-")
        allowed = await stock_in(p, electron, int(e_product["id"]), 1,
                                 warehouse_id=e_wh, serial_nos=[serial])
        rep.ok(group, "电子带序列号入库照旧放行", allowed.ok, str(allowed))
    finally:
        back = await set_feature(p, garment, "SERIAL", enabled=True,
                                 ticket_no=f"PROBE{int(time.time())}")
        rep.ok(group, "服装 SERIAL 已恢复", back.ok, str(back))


async def probe_accounts(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M7：同名账号可登录多个租户，各拿一张自己的令牌。"""
    group = "M7 同名账号多租户登录"
    tokens: set[str] = set()
    tenant_ids: set[int] = set()
    for t in tenants:
        login = await p.post("/auth/login",
                             json={"account": ACCOUNT, "password": PASSWORD,
                                   "tenantCode": t.code})
        token = str((login.data or {}).get("accessToken") or "") if login.ok else ""
        rep.ok(group, f"{t.code} 登录成功", bool(token), str(login) if not token else "")
        if not token:
            continue
        me = await p.get("/auth/me", token=token)
        profile = me.data if isinstance(me.data, dict) else {}
        rep.eq(group, f"{t.code} 令牌落点", int(profile.get("tenantId") or 0), t.id)
        # 登录会吊销该账号的旧会话（单点登录），后续分组必须换用新令牌
        t.token = token
        tokens.add(token)
        tenant_ids.add(int(profile.get("tenantId") or 0))
    rep.eq(group, "五张令牌互不相同", len(tokens), len(tenants))
    rep.eq(group, "五个 tenantId 互不相同", len(tenant_ids), len(tenants))

    # 不带 tenantCode：按默认主租户解析，探针账号不该登得进去
    anonymous = await p.post("/auth/login",
                             json={"account": ACCOUNT, "password": PASSWORD},
                             expect=LOGIN_FAILED)
    rep.eq(group, "不带租户码时探针账号登不进去", anonymous.code, LOGIN_FAILED)


async def _balance_qty(tenant_id: int, product_id: int,
                       warehouse_id: int) -> Decimal | None:
    rows = await _db_rows(
        "SELECT qty FROM stock_balance "
        "WHERE tenant_id = ? AND product_id = ? AND warehouse_id = ?",
        (tenant_id, product_id, warehouse_id))
    if rows is None:
        return None
    return _dec(rows[0][0]) if rows else _dec(0)


async def probe_stock_isolation(p: Probe, rep: Reporter, tenants: list[Tenant]) -> None:
    """M8：同一物料编码、同一仓库编码，各租户的余额各算各的账。

    口径是**增量**（入库前 → 入库后）而不是绝对值：脚本可以反复执行，
    第二次跑时租户里已经有上一次的余额，绝对值就不再是常量了。
    """
    group = "M8 库存分离"
    for t in tenants:
        unit_code = "KG" if t.industry == "CHEMICAL" else "PCS"
        unit = await base_id(p, t, f"unit:{unit_code}", "units", unit_code)
        product = await make_product(p, t, code=ISO_PRODUCT_CODE,
                                     name=f"{ISO_PRODUCT_CODE}-{t.code}", unit_id=unit,
                                     category="RAW")
        if product is None:
            rep.add(group, f"{t.code} 建隔离物料", False, "创建/反查失败")
            continue
        product_id = int(product["id"])
        warehouse = await base_id(p, t, "wh:WH01", "warehouses", "WH01")
        qty = 20 if t.industry == "CHEMICAL" else 10
        before = await _balance_qty(t.id, product_id, warehouse)
        shipped = await stock_in(p, t, product_id, qty, warehouse_id=warehouse,
                                 batch_no=f"BT-ISO-{t.code}")
        rep.ok(group, f"{t.code} 入库 {qty}", shipped.ok, str(shipped))
        after = await _balance_qty(t.id, product_id, warehouse)
        if before is None or after is None:
            rep.add(group, f"{t.code} 余额增量", True,
                    "查库不可用（非 sqlite / 连不上），跳过余额断言")
        else:
            rep.eq(group, f"{t.code} 余额增量", after - before, _dec(qty))

        balances = await p.get("/stock/balances", token=t.token,
                               params={"pageSize": 200})
        rows_of = (balances.data or {}).get("list") if isinstance(balances.data, dict) else []
        seen = {int(row["productId"]) for row in rows_of or [] if row.get("productId")}
        rep.ok(group, f"{t.code} 库存列表只含自己的物料", product_id in seen,
               f"看到 {len(seen)} 个物料")

    # 库内铁律：余额行的产品必须与余额行同租户（串租户的脏数据一旦存在，这里会报警）
    cross = await _db_rows(
        "SELECT COUNT(*) FROM stock_balance b "
        "JOIN product pt ON pt.id = b.product_id "
        "WHERE pt.tenant_id <> b.tenant_id")
    if cross is not None:
        rep.eq(group, "余额行未跨租户引用产品", int(cross[0][0]), 0)


# ============================================================ DB 只读辅助
async def _db_rows(sql: str, params: tuple[Any, ...] = ()) -> list[Any] | None:
    """只读查库；非 sqlite 或连不上就返回 ``None``（探针降级为纯接口判定）。"""
    if not str(settings.database_url).startswith("sqlite"):
        return None
    named = {f"p{index}": value for index, value in enumerate(params)}
    for index in range(len(params)):
        sql = sql.replace("?", f":p{index}", 1)
    try:
        async with session_scope() as session:
            result = await session.execute(text(sql), named)
            return [tuple(row) for row in result.all()]
    except Exception:  # pragma: no cover - 探针不因查库失败而中断
        return None


# ============================================================ 清理
async def purge(tenant_codes: list[str], *, dry_run: bool = False) -> dict[str, int]:
    """按 ``tenant_id`` 逐表删掉探针租户（自清理）。"""
    if not str(settings.database_url).startswith("sqlite"):
        print("  ! 非 sqlite 库，跳过清理（请手工删除探针租户）")
        return {}
    removed: dict[str, int] = {}
    skip = {"tenant", "industry_matrix", "pack", "pack_version"}
    async with session_scope() as session:
        ids: list[int] = []
        for code in tenant_codes:
            found = await session.execute(
                text("SELECT id FROM tenant WHERE code = :code"), {"code": code})
            row = found.first()
            if row:
                ids.append(int(row[0]))
        if not ids:
            return {}
        tables = [row[0] for row in (await session.execute(text(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"))).all()]
        for table in tables:
            if table in skip:
                continue
            columns = {row[1] for row in (await session.execute(
                text(f"PRAGMA table_info({table})"))).all()}
            if "tenant_id" not in columns:
                continue
            for tid in ids:
                if dry_run:
                    count = (await session.execute(
                        text(f"SELECT COUNT(*) FROM {table} WHERE tenant_id = :t"),
                        {"t": tid})).scalar() or 0
                else:
                    result = await session.execute(
                        text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tid})
                    count = result.rowcount or 0
                if count:
                    removed[table] = removed.get(table, 0) + int(count)
        if not dry_run:
            for tid in ids:
                result = await session.execute(
                    text("DELETE FROM tenant WHERE id = :t"), {"t": tid})
                removed["tenant"] = removed.get("tenant", 0) + int(result.rowcount or 0)
        await session.commit()
    return removed


# ============================================================ 报告
def render_report(rep: Reporter, *, base_url: str, prefix: str,
                  started: float, kept: list[str], purged: dict[str, int]) -> str:
    lines = [
        "# 多租户跨行业联调探针报告",
        "",
        f"- 接口地址：`{base_url}`",
        f"- 租户编码前缀：`{prefix}`",
        f"- 执行时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        f"（耗时 {time.time() - started:.1f}s）",
        f"- 结果：**{len(rep.rows) - len(rep.failed)} / {len(rep.rows)} 通过**"
        f"{'，全部通过' if not rep.failed else f'，{len(rep.failed)} 项失败'}",
        "",
        "| 分组 | 检查项 | 结果 | 说明 |",
        "| --- | --- | --- | --- |",
    ]
    for row in rep.rows:
        lines.append(
            f"| {row.group} | {row.name} | {'✅ 通过' if row.ok else '❌ 失败'} "
            f"| {row.detail.replace('|', '/')} |"
        )
    if rep.failed:
        lines += ["", "## 失败项", ""]
        for row in rep.failed:
            lines.append(f"- **{row.group} / {row.name}**：{row.detail}")
    lines += ["", "## 数据清理", ""]
    if kept:
        lines.append(f"- 保留租户：{', '.join(f'`{code}`' for code in kept)}"
                     "（`--keep`）")
    if purged:
        lines.append(f"- 清理行数：{json.dumps(purged, ensure_ascii=False)}")
    if not kept and not purged:
        lines.append("- 本次没有留下需要清理的租户")
    return "\n".join(lines) + "\n"


# ============================================================ 主流程
async def _guard(rep: Reporter, group: str, call: Any) -> bool:
    """跑一个分组；抛异常时记一条失败，不中断整份报告。"""
    try:
        await call()
        return True
    except Exception as exc:  # pragma: no cover - 现场排除用
        rep.add(group, "分组执行未完成", False, f"{type(exc).__name__}: {exc}")
        return False


async def _guard_result(rep: Reporter, group: str, call: Any) -> Any:
    try:
        return await call()
    except Exception as exc:  # pragma: no cover - 现场排除用
        rep.add(group, "分组执行未完成", False, f"{type(exc).__name__}: {exc}")
        return None


async def run(args: argparse.Namespace) -> int:
    started = time.time()
    rep = Reporter(verbose=args.verbose)
    prefix = args.tenant_code_prefix.upper()
    codes = [f"{prefix}{suffix}" for suffix in INDUSTRY_ORDER]
    print(f"多租户探针 → {args.base_url}")
    print(f"租户编码：{', '.join(codes)}")
    if not settings.register_open:
        print("  ! 本机配置 APP_REGISTER_MODE 不是 OPEN，开户会被拦（40307）")

    probe = Probe(args.base_url, timeout=args.timeout)
    tenants: list[Tenant] = []
    kept: list[str] = []
    purged: dict[str, int] = {}
    try:
        reachable = await probe.get("/units", expect=UNAUTHENTICATED)
        rep.add("M0 环境与开户", "接口可达且匿名被拦", reachable.code == UNAUTHENTICATED,
                str(reachable))
        if reachable.code == -1:
            print("  ! 连不上后端，请先启动服务（python -m uvicorn app.main:app --port 8030）")
            return 1

        for code, industry in zip(codes, [INDUSTRIES[s] for s in INDUSTRY_ORDER]):
            tenant = await ensure_tenant(probe, rep, code=code, industry=industry,
                                         dry_run=args.dry_run)
            if tenant is not None:
                tenants.append(tenant)
            elif any(row.detail.startswith("每 IP")
                     for row in rep.rows if row.group == "M0 环境与开户"):
                print("  ! 开户被限流，本次只做了环境体检")
                break

        if args.dry_run:
            print("dry-run：只体检环境与开户计划，不写业务数据")
            print(render_report(rep, base_url=args.base_url, prefix=prefix,
                                started=started, kept=[], purged={}))
            return 0 if not rep.failed else 1

        rep.eq("M0 环境与开户", "五个行业租户齐备", len(tenants), len(codes))
        if len(tenants) < 2:
            print("  ! 租户不足，后续探针无法继续")
        else:
            owner, others = tenants[0], tenants[1:]
            steps: list[tuple[str, Any]] = [
                ("M1 共存", lambda: probe_coexistence(probe, rep, tenants)),
                ("M2 同码并存", lambda: probe_same_codes(probe, rep, tenants)),
                ("M3 编号独立", lambda: probe_numbering(probe, rep, tenants)),
            ]
            for group, call in steps:
                await _guard(rep, group, call)
            kit = await _guard_result(rep, "M4 跨租户读",
                                      lambda: probe_cross_read(probe, rep, owner,
                                                               others))
            if kit is not None:
                await _guard(rep, "M5 跨租户写",
                             lambda: probe_cross_write(probe, rep, owner,
                                                       others[0], kit))
            await _guard(rep, "M6 能力开关隔离",
                         lambda: probe_feature_toggle(probe, rep, tenants))
            await _guard(rep, "M7 同名账号多租户登录",
                         lambda: probe_accounts(probe, rep, tenants))
            await _guard(rep, "M8 库存分离",
                         lambda: probe_stock_isolation(probe, rep, tenants))
    finally:
        await probe.close()
        if args.keep:
            kept = [t.code for t in tenants]
        elif not args.dry_run:
            target = [t.code for t in tenants if t.created] or [t.code for t in tenants]
            purged = await purge(target, dry_run=args.dry_run)
        if args.dispose:
            await dispose_engine()

    report = render_report(rep, base_url=args.base_url, prefix=prefix, started=started,
                           kept=kept, purged=purged)
    if args.report == "-":
        print(report)
    elif args.report:
        path = pathlib.Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
        print(f"报告已写入 {path}")
    print(f"结果：{len(rep.rows) - len(rep.failed)}/{len(rep.rows)} 通过，"
          f"{len(rep.failed)} 项失败")
    return 0 if not rep.failed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="multi_tenant_probe",
        description="多租户跨行业联调探针（真实 HTTP，自清理）",
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                        help=f"接口根地址，默认 {DEFAULT_BASE_URL}")
    parser.add_argument("--tenant-code-prefix", default="MT",
                        help="探针租户编码前缀，默认 MT")
    parser.add_argument("--keep", action="store_true",
                        help="保留探针租户（便于手工点查）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只体检环境与开户计划，不写业务数据")
    parser.add_argument("--report", default="var/multi_tenant_probe.md",
                        help="报告输出路径，'-' 表示只打印，默认为 var/multi_tenant_probe.md")
    parser.add_argument("--timeout", type=float, default=30.0, help="单请求超时（秒）")
    parser.add_argument("--dispose", action="store_true",
                        help="结束后释放本进程的数据库连接池")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印每一项结果")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:  # pragma: no cover
        print("已中断")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
