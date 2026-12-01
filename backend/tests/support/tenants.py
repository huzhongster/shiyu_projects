"""多租户测试底座（MT harness）：一次开户，之后所有断言都带 ``tenant_id``。

为什么必须单独一套底座
----------------------

``tests/factories.py`` 与 ``tests/support/chain.py`` 里的辅助函数大量使用
``seed_id("product", "P001")`` / ``seed_id("warehouse", "WH01")`` ——
它们**只按业务编码在全库取第一条**，不带 ``tenant_id`` 过滤。
单租户会话里这是对的；一旦会话里并存 5 个租户，它们就会悄悄取到别的租户
的 id，把「隔离验证」变成「串租验证」，而且不会报错。

本模块的四条纪律：

1. **开户走真实接口**：``provision()`` 调 ``POST /api/v1/tenants/register``，
   拿到的是真实的令牌、真实的组织/能力/仓库/单位种子，而不是手工塞库；
2. **id 一律按「本租户 + 编码」解析**：``id_of()`` / ``Tenant.warehouse()``
   等只用当前租户的 API 查，绝不跨租户取第一条；
3. **数量断言一律带 ``tenant_id``**：``balance_of()`` / ``ledger_of()`` /
   ``batch_qty()`` 的 ``WHERE`` 同时限定 ``tenant_id`` 与 ``product_id``；
4. **不改业务代码**：这里只造数据与读事实，能力开关也走
   ``PUT /tenant/features/{code}`` 这个真实入口。

典型用法
--------

::

    async def test_flow() -> None:
        async with make_client() as client:
            t = await provision(client, industry=INDUSTRY_METAL,
                                tenant_code=f.uniq("MT"))
            product = await make_product(t, category="FINISHED")
            route = await make_route(t, product["id"], names=("下料", "机加"))
            wo = await make_work_order(t, product["id"], route_id=route["id"])
            ...
            assert_conserved(t.id, product["id"])
"""

from __future__ import annotations

import contextlib
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable, Iterator, Mapping, Sequence
from unittest.mock import patch

import httpx

import tests.factories as f
from app.core.config import settings
from tests.conftest import tdb
from tests.support.api import Api, assert_envelope

ZERO = Decimal("0")

# ---------------------------------------------------------------- 行业口径
#: 与 ``app.cli.INDUSTRY_MATRIX`` 的行业名称一致（开户接口存的是名称不是编码）
INDUSTRY_METAL = "五金机加工"
INDUSTRY_PLASTIC = "注塑"
INDUSTRY_GARMENT = "服装纺织"
INDUSTRY_ELECTRON = "电子装配"
INDUSTRY_CHEMICAL = "化工"

#: 开户默认口令（满足 ``check_password_strength``）
DEFAULT_ADMIN = "mtadmin"
DEFAULT_PASSWORD = "Aa123456"

# ---------------------------------------------------------------- 业务错误码
MISSING_PARAM = 40002
FORBIDDEN_PERMISSION = 40302
FEATURE_DISABLED = 40307
NOT_FOUND = 40401


def d(value: Any) -> Decimal:
    """宽松转 Decimal（``None`` / 空串 → 0）。"""
    if value in (None, ""):
        return ZERO
    return Decimal(str(value))


# ================================================================ 租户对象
@dataclass
class Tenant:
    """一个已开户租户的句柄：令牌 + 解析好的 id 缓存。"""

    code: str
    id: int
    industry: str
    account: str
    password: str
    name: str
    token: str
    api: Api
    _cache: dict[str, int] = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------ id 解析
    async def id_of(self, resource: str, code: str, *,
                    field_name: str = "code") -> int:
        return await id_of(self.api, resource, code, field_name=field_name)

    async def unit(self, code: str = "PCS") -> int:
        return await self._cached(f"unit:{code}", "units", code)

    async def warehouse(self, code: str = "WH01") -> int:
        return await self._cached(f"wh:{code}", "warehouses", code)

    async def customer(self, code: str = "C001") -> int:
        return await self._cached(f"cu:{code}", "customers", code)

    async def supplier(self, code: str = "S001") -> int:
        return await self._cached(f"su:{code}", "suppliers", code)

    async def _cached(self, key: str, resource: str, code: str) -> int:
        if key not in self._cache:
            self._cache[key] = await self.id_of(resource, code)
        return self._cache[key]

    def forget(self) -> None:
        """清空 id 缓存（新建了同名基础资料之后调用）。"""
        self._cache.clear()


# ================================================================ 开户 / 登录
async def provision(client: httpx.AsyncClient, *, industry: str,
                    tenant_code: str,
                    account: str = DEFAULT_ADMIN,
                    password: str = DEFAULT_PASSWORD,
                    tenant_name: str | None = None,
                    admin_name: str = "多租户管理员") -> Tenant:
    """走真实接口开出一个租户，并返回可直接使用的 :class:`Tenant`。

    选 ``POST /tenants/register`` 而不是「手工建租户」，是因为这条路径顺带
    覆盖了组织/角色/能力/仓库/单位/编号规则的初始化，且**绕开登录限流**：
    开户接口在返回前就签发好令牌（内部走一次 ``AuthService.login``）。
    """
    payload = {
        "tenantName": tenant_name or f"多租户验证-{industry}-{tenant_code}",
        "tenantCode": tenant_code,
        "account": account,
        "password": password,
        "industry": industry,
        "adminName": admin_name,
        "contactPhone": "13800000000",
    }
    resp = await client.post("/api/v1/tenants/register", json=payload)
    body = assert_envelope(resp)
    assert body["code"] == 0, (
        f"开户失败 tenantCode={tenant_code}: {body['code']} / {body['message']}"
    )
    data = body["data"]
    tenant = data["tenant"]
    token = data["accessToken"]
    assert token, f"开户未返回 accessToken: {str(data)[:300]}"
    return Tenant(
        code=str(tenant["code"]),
        id=int(tenant["id"]),
        industry=str(tenant.get("industry") or industry),
        account=account,
        password=password,
        name=str(tenant.get("name") or ""),
        token=token,
        api=Api(client, token),
    )


#: 进程内已开户缓存：``{tenant_code: {id, industry, name, token}}``。
#: 测试库是会话级共享的，重复开户只会白白多写两百多行，用例之间复用即可；
#: 令牌在这里不过期（JWT 密钥固定），``refresh=True`` 可强制重开/重登。
_PROVISIONED: dict[str, dict[str, Any]] = {}


async def scene(client: httpx.AsyncClient, *, industry: str, tenant_code: str,
                account: str = DEFAULT_ADMIN, password: str = DEFAULT_PASSWORD,
                tenant_name: str | None = None,
                refresh: bool = False) -> Tenant:
    """取（必要时先开）一个租户，模块内可反复调用。

    与 :func:`provision` 的区别只有一条：本进程里已经开过就直接复用
    令牌与主键，**不重复写库**。``refresh=True`` 时重新登录一次，
    用于验证「同名账号可以在多个租户下登录」这类需要两张令牌的用例。
    """
    cached = _PROVISIONED.get(tenant_code)
    exists = tdb.scalar("SELECT id FROM tenant WHERE code = ?", (tenant_code,))
    if cached is not None and exists is not None and not refresh:
        return Tenant(
            code=tenant_code,
            id=int(cached["id"]),
            industry=str(cached["industry"]),
            account=account,
            password=password,
            name=str(cached.get("name") or ""),
            token=str(cached["token"]),
            api=Api(client, str(cached["token"])),
        )
    if cached is not None and exists is not None and refresh:
        token = (await login_into(client, tenant_code, account=account,
                                  password=password)).token
        cached["token"] = token
        return Tenant(code=tenant_code, id=int(cached["id"]),
                      industry=str(cached["industry"]), account=account,
                      password=password, name=str(cached.get("name") or ""),
                      token=str(token), api=Api(client, token))

    tenant = await provision(
        client, industry=industry, tenant_code=tenant_code, account=account,
        password=password, tenant_name=tenant_name)
    _PROVISIONED[tenant_code] = {
        "id": tenant.id,
        "industry": tenant.industry,
        "name": tenant.name,
        "token": tenant.token,
    }
    return tenant


def forget_scene(tenant_code: str | None = None) -> None:
    """清空开户缓存（清理/换库之后调用）。"""
    if tenant_code is None:
        _PROVISIONED.clear()
    else:
        _PROVISIONED.pop(tenant_code, None)


async def login_into(client: httpx.AsyncClient, tenant: Tenant | str, *,
                     account: str | None = None,
                     password: str | None = None,
                     device: str = "WEB") -> Api:
    """用 ``tenantCode`` 重新登录某个租户（验证「同名账号多租户」时用）。"""
    code = tenant.code if isinstance(tenant, Tenant) else str(tenant)
    payload = {
        "account": account or (tenant.account if isinstance(tenant, Tenant) else DEFAULT_ADMIN),
        "password": password or (
            tenant.password if isinstance(tenant, Tenant) else DEFAULT_PASSWORD),
        "tenantCode": code,
    }
    data = await Api(client).ok("POST", "/api/v1/auth/login", json=payload)
    assert data.get("accessToken"), f"登录 {code} 未返回 accessToken: {str(data)[:300]}"
    token = str(data["accessToken"])
    # 登录会吊销该账号的旧会话（单点登录），因此缓存里的令牌必须跟着换新，
    # 否则后续 ``scene()`` 复用到的是已作废令牌（表现为 40108）。
    if code in _PROVISIONED:
        _PROVISIONED[code]["token"] = token
    return Api(client, token, device=device)


async def me(api: Api) -> dict[str, Any]:
    """当前令牌的画像（``/auth/me``），用于断言「令牌落在哪个租户上」。"""
    return await api.ok("GET", "/api/v1/auth/me")


def tenant_id(code: str) -> int:
    """按租户编码查主键（库内事实，不走接口）。"""
    value = tdb.scalar("SELECT id FROM tenant WHERE code = ?", (code,))
    assert value is not None, f"租户 {code} 不存在"
    return int(value)


def tenant_row(code: str) -> dict[str, Any]:
    row = tdb.fetch_one("SELECT * FROM tenant WHERE code = ?", (code,))
    assert row is not None, f"租户 {code} 不存在"
    return row


# ================================================================ 通用查 id
def rows_of(data: Any) -> list[dict[str, Any]]:
    """把分页信封里的行取出来（兼容 ``list`` / ``items`` / 裸数组）。"""
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if isinstance(data, dict):
        for key in ("list", "items", "rows"):
            value = data.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
    raise AssertionError(f"无法从分页响应中取出行: {str(data)[:300]}")


def find_row(data: Any, code: Any, *, field_name: str = "code") -> dict[str, Any]:
    for row in rows_of(data):
        if str(row.get(field_name)) == str(code):
            return row
    raise AssertionError(f"未找到 {field_name}={code} 的记录: {str(data)[:300]}")


async def id_of(api: Api, resource: str, code: Any, *,
                field_name: str = "code", page_size: int = 200) -> int:
    """在**当前租户**里按业务编码查主键（绝不跨租户取第一条）。"""
    data = await api.ok("GET", f"/api/v1/{resource}",
                        params={"pageSize": page_size})
    row = find_row(data, code, field_name=field_name)
    return int(row["id"])


async def find_optional(api: Api, resource: str, code: Any, *,
                        field_name: str = "code") -> dict[str, Any] | None:
    data = await api.ok("GET", f"/api/v1/{resource}", params={"pageSize": 200})
    for row in rows_of(data):
        if str(row.get(field_name)) == str(code):
            return row
    return None


# ================================================================ 能力开关
async def feature_map(api: Api) -> dict[str, bool]:
    """``GET /tenant/features`` → ``{code: enabled}``。"""
    data = await api.ok("GET", "/api/v1/tenant/features")
    return {str(row["featureCode"]): bool(row.get("enabled"))
            for row in rows_of(data)}


async def ensure_features(api: Api, *, ticket_no: str | None = None,
                          reason: str = "多租户跨行业流程验证",
                          **flags: bool) -> dict[str, bool]:
    """打开/关闭若干能力（``PUT /tenant/features/{code}``）。

    ``ticket_no`` 只在**关闭行业必选能力**时才需要（BR-PLT-103），
    用于正向验证「没有工单号应被 40002 拦住」的那类用例。
    """
    current = await feature_map(api)
    for code, enabled in flags.items():
        if current.get(code.upper()) is bool(enabled):
            continue
        payload: dict[str, Any] = {"enabled": bool(enabled), "reason": reason}
        if ticket_no:
            payload["ticketNo"] = ticket_no
        await api.ok("PUT", f"/api/v1/tenant/features/{code.upper()}", json=payload)
    return await feature_map(api)


async def require_feature(api: Api, code: str) -> None:
    """确保某能力已开启（幂等）。"""
    await ensure_features(api, **{code: True})


# ================================================================ 基础数据
async def make_employee(api: Api, *, employee_no: str | None = None,
                        name: str | None = None,
                        pay_scheme_id: int | None = None,
                        **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "employeeNo": employee_no or f.uniq("E"),
        "name": name or f"多租户员工{f.uniq('N')}",
        "payType": "PIECE",
        "status": "ACTIVE",
        "entryDate": dt.date.today().isoformat(),
    }
    if pay_scheme_id:
        payload["paySchemeId"] = pay_scheme_id
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/employees", json=payload)


async def make_product(api: Api, *, unit_id: int, **overrides: Any) -> dict[str, Any]:
    """建产品；``unit_id`` 必须显式传（是本租户的主单位）。"""
    payload = {
        "code": f.uniq("PT"),
        "name": "多租户产品",
        "spec": "MT",
        "unitId": unit_id,
        "category": "FINISHED",
        "status": "ACTIVE",
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/products", json=payload)


async def make_process(api: Api, *, name: str, **overrides: Any) -> dict[str, Any]:
    payload = {"code": f.uniq("PRC"), "name": name}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/processes", json=payload)


async def make_route(api: Api, product_id: int, *,
                     names: Sequence[str] = ("下料", "机加", "装配"),
                     process_ids: Sequence[int] | None = None,
                     pre_keys: Mapping[str, Iterable[str]] | None = None,
                     rel_types: Mapping[str, str] | None = None,
                     rework_to: Mapping[str, str] | None = None,
                     main_last_key: str | None = None,
                     set_default: bool = False,
                     tenant_id_for_default: int | None = None,
                     **overrides: Any) -> dict[str, Any]:
    """给产品配工艺路线，支持并行分支与返工边。

    ``pre_keys``：``{"s3": ("s1", "s2")}`` 表示 s3 汇合 s1/s2；
    未出现的工序按 ``seq`` 串行（``preKeys=[s{i-1}]``）。
    ``rel_types``：``{"s2": "PARALLEL"}`` 声明分支边（默认 ``NORMAL``）。
    ``set_default``：置为产品默认路线。产品接口不暴露该字段，
    因此只能走测试夹具直写库（会带 ``tenant_id`` 约束）。
    """
    keys = [f"s{index}" for index in range(1, len(names) + 1)]
    ids = list(process_ids) if process_ids else [
        (await make_process(api, name=name))["id"] for name in names
    ]
    assert len(ids) == len(keys), "工序数量与 stepKey 数量不一致"

    steps: list[dict[str, Any]] = []
    for index, (key, process_id) in enumerate(zip(keys, ids), start=1):
        item: dict[str, Any] = {
            "stepKey": key,
            "seq": index,
            "processId": process_id,
            "planFactor": "1",
        }
        if pre_keys and key in pre_keys:
            item["preKeys"] = list(pre_keys[key])
        elif not pre_keys and index > 1:
            item["preKeys"] = [keys[index - 2]]
        if rel_types and key in rel_types:
            item["relType"] = rel_types[key]
        if rework_to and key in rework_to:
            item["relType"] = "REWORK"
            item["reworkTo"] = rework_to[key]
        steps.append(item)

    payload: dict[str, Any] = {
        "code": f.uniq("RT"),
        "name": "多租户工艺路线",
        "productId": product_id,
        "steps": steps,
    }
    if main_last_key:
        payload["mainLastKey"] = main_last_key
    payload.update(overrides)
    route = await api.ok("POST", "/api/v1/routes", json=payload)
    if set_default:
        assert tenant_id_for_default, "set_default=True 必须提供 tenant_id_for_default"
        tdb.fixture_write(
            "UPDATE product SET default_route_id = ? "
            "WHERE id = ? AND tenant_id = ?",
            (route["id"], product_id, tenant_id_for_default),
        )
    return route


async def make_bom(api: Api, product_id: int, lines: Sequence[Mapping[str, Any]],
                   *, base_qty: float = 1, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": f.uniq("BOM"),
        "productId": product_id,
        "baseQty": base_qty,
        "isDefault": 1,
        "status": "ACTIVE",
        "lines": [dict(line) for line in lines],
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/boms", json=payload)


async def make_pay_scheme(api: Api, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": f.uniq("PS"),
        "name": "多租户计件方案",
        "template": "PIECE",
        "metric": "QTY",
        "unitPrice": "1.5000",
        "status": "ACTIVE",
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/pay-schemes", json=payload)


# ================================================================ 库存 / 生产
async def stock_in(api: Api, product_id: int, qty: float = 100,
                   *, warehouse_id: int, price: str = "5",
                   batch_no: str | None = None,
                   serial_nos: Sequence[str] | None = None,
                   expire_at: str | None = None,
                   confirm: bool = True) -> dict[str, Any]:
    """已确认的直接入库；支持批次号 / 序列号 / 到期日三种追溯口径。"""
    line: dict[str, Any] = {"productId": product_id, "qty": qty, "price": price}
    if batch_no:
        line["batchNo"] = batch_no
    if serial_nos:
        line["serialNos"] = list(serial_nos)
    if expire_at:
        line["expireAt"] = expire_at
    return await api.ok(
        "POST", f"/api/v1/stock/orders{'?confirm=true' if confirm else ''}",
        json={"orderType": "IN", "warehouseId": warehouse_id, "lines": [line]},
    )


async def make_work_order(api: Api, product_id: int, qty: float = 10,
                          *, route_id: int | None = None,
                          **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"productId": product_id, "planQty": qty}
    if route_id:
        payload["routeId"] = route_id
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/work-orders", json=payload)


async def run_through(api: Api, wo_id: int, qty: float, *,
                      assignee_id: int, defect_qty: float = 0,
                      max_rounds: int = 16) -> list[dict[str, Any]]:
    """按工序顺序「派工 → 开工 → 足量报工」，把整条路线跑完。

    与 ``test_67._run_through`` 的差别只有一处：派工对象由调用方给
    （新租户没有 ``E001`` 播种员工）。
    """
    tasks: list[dict[str, Any]] = []
    for _ in range(max_rounds):
        tasks = await f.list_tasks(api, wo_id)
        todo = [t for t in tasks if t["status"] not in ("DONE", "SKIPPED")]
        if not todo:
            return tasks
        task = todo[0]
        if task["status"] == "PENDING":
            if not any(t["status"] in ("READY", "DISPATCHED", "RUNNING")
                       for t in tasks):
                break
            continue
        if task["status"] != "DISPATCHED":
            task = await api.ok(
                "POST", f"/api/v1/tasks/{task['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": assignee_id},
            )
        if task["status"] != "RUNNING":
            task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
        await f.make_approved_report(api, task["id"], goodQty=qty,
                                     defectQty=defect_qty,
                                     reporterId=assignee_id)
    return tasks


# ================================================================ 库内事实（带租户）
def balance_of(tenant_id_value: int, product_id: int) -> Decimal:
    """本租户某产品的结存合计（**必须**带 ``tenant_id``，否则会串租）。"""
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE tenant_id = ? AND product_id = ?",
        (tenant_id_value, product_id), 0))


def ledger_of(tenant_id_value: int, product_id: int) -> Decimal:
    """本租户某产品的台账净额：``SUM(qty * direction)``。"""
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn "
        "WHERE tenant_id = ? AND product_id = ?",
        (tenant_id_value, product_id), 0))


def txn_count(tenant_id_value: int, product_id: int) -> int:
    return int(tdb.scalar(
        "SELECT COUNT(*) FROM stock_txn WHERE tenant_id = ? AND product_id = ?",
        (tenant_id_value, product_id), 0))


def batch_rows(tenant_id_value: int, product_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM batch WHERE tenant_id = ? AND product_id = ? ORDER BY id",
        (tenant_id_value, product_id))


def batch_qty(tenant_id_value: int, product_id: int,
              batch_no: str | None = None) -> Decimal:
    """批次记录数量合计（``batch_no`` 为空时取该产品全部批次）。"""
    if batch_no is None:
        return d(tdb.scalar(
            "SELECT COALESCE(SUM(qty), 0) FROM batch "
            "WHERE tenant_id = ? AND product_id = ?",
            (tenant_id_value, product_id), 0))
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM batch "
        "WHERE tenant_id = ? AND product_id = ? AND batch_no = ?",
        (tenant_id_value, product_id, batch_no), 0))


def batch_balance(tenant_id_value: int, product_id: int,
                  batch_no: str) -> Decimal:
    return d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE tenant_id = ? AND product_id = ? AND batch_no = ?",
        (tenant_id_value, product_id, batch_no), 0))


def serial_rows(tenant_id_value: int, product_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM serial_no WHERE tenant_id = ? AND product_id = ? ORDER BY id",
        (tenant_id_value, product_id))


def serial_nos(tenant_id_value: int, product_id: int) -> list[str]:
    return [str(row["serial_no"])
            for row in serial_rows(tenant_id_value, product_id)]


def serial_row_of(tenant_id_value: int, serial_no: str) -> dict[str, Any] | None:
    return tdb.fetch_one(
        "SELECT * FROM serial_no WHERE tenant_id = ? AND serial_no = ?",
        (tenant_id_value, serial_no))


def balance_rows(tenant_id_value: int, product_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM stock_balance WHERE tenant_id = ? AND product_id = ? "
        "ORDER BY id", (tenant_id_value, product_id))


def number_serial_rows(tenant_id_value: int, rule_key: str) -> list[dict[str, Any]]:
    """租户级流水号记录（验证「每个租户的序号各自从 1 开始」）。"""
    return tdb.fetch_all(
        "SELECT * FROM number_serial WHERE tenant_id = ? AND rule_key = ? "
        "ORDER BY id", (tenant_id_value, rule_key))


def table_rows(table: str, tenant_id_value: int,
               where: str = "", params: tuple = ()) -> list[dict[str, Any]]:
    clause = f" AND ({where})" if where else ""
    return tdb.fetch_all(
        f"SELECT * FROM {table} WHERE tenant_id = ?{clause} ORDER BY id",
        (tenant_id_value, *params))


def count_of(table: str, tenant_id_value: int, where: str = "",
             params: tuple = ()) -> int:
    clause = f" WHERE tenant_id = ?{' AND (' + where + ')' if where else ''}"
    return int(tdb.scalar(f"SELECT COUNT(*) FROM {table}{clause}",
                          (tenant_id_value, *params), 0))


# ================================================================ 守恒断言
def assert_conserved(tenant_id_value: int, product_id: int, *,
                     expected: Any = None, label: str = "") -> dict[str, Decimal]:
    """库存唯一不变量：**本租户内**台账净额 == 余额合计 == 批次合计。

    三处都显式加了 ``tenant_id``，因此即使别的租户用了同一个 ``product_id``
    数字（不同租户的 id 理论上不会撞，但历史上手工造过数）也不会互相污染。
    """
    ledger = ledger_of(tenant_id_value, product_id)
    balance = balance_of(tenant_id_value, product_id)
    batches = batch_qty(tenant_id_value, product_id)
    tag = f"[{label}] " if label else ""
    assert ledger == balance, (
        f"{tag}租户 {tenant_id_value} 产品 {product_id} 台账 {ledger} != 余额 {balance}")
    if batches:
        assert batches == balance, (
            f"{tag}租户 {tenant_id_value} 产品 {product_id} 批次 {batches} != 余额 {balance}")
    if expected is not None:
        assert balance == d(expected), (
            f"{tag}租户 {tenant_id_value} 产品 {product_id} "
            f"结存期望 {d(expected)} 实际 {balance}")
    return {"ledger": ledger, "balance": balance, "batch": batches}


def assert_no_rows_anywhere(product_id: int) -> None:
    """反向断言：某 product_id 在任何租户下都没有残留（用于清理后再验证）。"""
    total = int(tdb.scalar(
        "SELECT COUNT(*) FROM stock_balance WHERE product_id = ?", (product_id,), 0))
    assert total == 0, f"产品 {product_id} 仍有 {total} 条余额残留"


# ================================================================ 全局开关
@contextlib.contextmanager
def over_report_block() -> Iterator[None]:
    """把超报策略临时切成 ``BLOCK``（默认 ``WARN``：允许落库但打标记）。

    超报是「租户级配置 + 全局策略」共同决定的，验证 40905 必须先切策略，
    否则默认 WARN 下超报是**合法**的 —— 这正是本函数存在的理由。
    """
    with patch.object(settings, "over_report_policy", "BLOCK"):
        yield


# ================================================================ 清理
_TENANT_SCOPED_SKIP = {
    # 这四张是全局表（无 tenant_id），由调用方单独处理
    "tenant",
    "industry_matrix",
    "pack",
    "pack_version",
}


def purge_tenant(tenant_code: str, *, dry_run: bool = False) -> dict[str, int]:
    """删掉一个租户的全部行（自清理）。

    先按 ``PRAGMA table_info`` 找出所有带 ``tenant_id`` 的业务表逐张删除，
    再删 ``tenant`` 行本身。返回 ``{表名: 删除行数}``，便于测试/巡检脚本
    打印「清理前后行数」。
    """
    tid = tenant_id(tenant_code)
    conn = tdb._connect()  # noqa: SLF001 - 清理必须能写
    removed: dict[str, int] = {}
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        for table in tables:
            if table in _TENANT_SCOPED_SKIP:
                continue
            columns = {row["name"] for row in conn.execute(
                f"PRAGMA table_info({table})").fetchall()}
            if "tenant_id" not in columns:
                continue
            if dry_run:
                rows = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE tenant_id = ?",
                    (tid,)).fetchone()[0]
            else:
                rows = conn.execute(
                    f"DELETE FROM {table} WHERE tenant_id = ?", (tid,)).rowcount
            if rows:
                removed[table] = int(rows)
        if not dry_run:
            removed["tenant"] = int(conn.execute(
                "DELETE FROM tenant WHERE id = ?", (tid,)).rowcount or 0)
        conn.commit()
    finally:
        conn.close()
    return removed


def release(*tenant_codes: str) -> dict[str, int]:
    """模块级 teardown：把这些租户的库内数据删干净，并清掉开户缓存。

    测试库是**会话级共享**的：``test_11_invariants`` / ``test_95_agents_patrol``
    这类用例会全库扫描，会把别人留下的数据当成脏数据。所以每个多租户用例文件
    跑完必须自清理——否则单跑是绿的、跑全量就红（真实踩过：8 条无关用例变红）。

    清理失败**不能吞掉**：``agent_patrol`` 是按 ``sys_user`` 里出现过的
    ``tenant_id`` 逐个巡检的，残留一个租户就会多写一条预警，
    表现为远处一条毫不相干的用例报「应写入 1 条预警，实际 9 条」。
    """
    removed: dict[str, int] = {}
    errors: list[str] = []
    for code in tenant_codes:
        try:
            partial = purge_tenant(code)
        except Exception as exc:  # noqa: BLE001 - 汇总后统一抛，避免静默漏清理
            errors.append(f"{code}: {exc}")
            partial = {}
        for table, rows in partial.items():
            removed[table] = removed.get(table, 0) + int(rows)
        forget_scene(code)
    if errors:
        raise RuntimeError("多租户用例自清理失败：" + "; ".join(errors))
    return removed


__all__ = [
    "DEFAULT_ADMIN",
    "DEFAULT_PASSWORD",
    "FEATURE_DISABLED",
    "FORBIDDEN_PERMISSION",
    "INDUSTRY_CHEMICAL",
    "INDUSTRY_ELECTRON",
    "INDUSTRY_GARMENT",
    "INDUSTRY_METAL",
    "INDUSTRY_PLASTIC",
    "MISSING_PARAM",
    "NOT_FOUND",
    "Tenant",
    "ZERO",
    "assert_conserved",
    "assert_no_rows_anywhere",
    "balance_of",
    "balance_rows",
    "batch_balance",
    "batch_qty",
    "batch_rows",
    "count_of",
    "d",
    "ensure_features",
    "feature_map",
    "find_optional",
    "find_row",
    "forget_scene",
    "id_of",
    "ledger_of",
    "login_into",
    "make_bom",
    "make_employee",
    "make_pay_scheme",
    "make_process",
    "make_product",
    "make_route",
    "make_work_order",
    "me",
    "number_serial_rows",
    "over_report_block",
    "provision",
    "purge_tenant",
    "release",
    "require_feature",
    "rows_of",
    "run_through",
    "scene",
    "serial_nos",
    "serial_row_of",
    "serial_rows",
    "stock_in",
    "table_rows",
    "tenant_id",
    "tenant_row",
    "txn_count",
]
