"""L0 开户链：从「一个陌生工厂名」到「能登录、能写数据」。

这是全链路测试的**第 0 段**。在自助开户落地之前，测试环境里所有租户都是
``app.cli seed`` 造出来的，等于把"注册"这一段业务整个跳过了；于是
"账号是谁建的、角色为什么是 R3、试用期怎么算" 从来没有被验证过。

本文件覆盖：
1. ``POST /tenants/register`` —— 一次事务建出 租户 + 部门树 + 六角色 + 管理员
   + 试用订阅 + 功能开关 + 通知规则 + 通道 + IP 规则 + 异常分派规则 + 基础主数据；
2. ``POST /auth/register`` —— 既有租户内自助加入（只给 R3）；
3. 注册模式闸门（``APP_REGISTER_MODE``）在**控制器层**生效，服务函数仍可被特权脚本调用；
4. 新租户的数据隔离：只看得到自己的一亩三分地。

断言一律"接口回吐 + 库内事实"双端交叉，避免接口自证清白。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.tenant_specs import FEATURE_SPECS, NOTIFY_SPECS
from tests.conftest import api_of, make_client, run, tdb

FAIL = "/api/v1"


# --------------------------------------------------------------------------- 工具
def _uniq(prefix: str) -> str:
    """生成跨用例唯一的账号/编码，避免用例互相影响。"""
    import uuid

    return f"{prefix}{uuid.uuid4().hex[:8]}"


async def _register_tenant(api, **overrides) -> dict:
    account = overrides.pop("account", None) or _uniq("boss")
    payload = {
        "tenantName": overrides.pop("tenantName", None) or f"测试工厂{account}",
        "account": account,
        "password": overrides.pop("password", None) or "Aa123456",
        "industry": "金属加工",
    }
    payload.update(overrides)
    return await api.ok("POST", f"{FAIL}/tenants/register", json=payload)


def _tenant_row(code: str) -> dict | None:
    return tdb.fetch_one("SELECT * FROM tenant WHERE code = ?", (code,))


# --------------------------------------------------------------------- 开户主链
def test_register_tenant_creates_fully_usable_factory():
    """开户一次成功：令牌可用、组织齐备、主数据就位、库内无一遗漏。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            data = await _register_tenant(anonymous, tenantCode=_uniq("Z"))

            # ① 令牌即刻可用，且与 /auth/login 同构
            assert data["accessToken"] and data["refreshToken"]
            assert data["user"]["account"] == data["registered"]["admin"]["account"]
            tenant = data["tenant"]
            assert tenant["status"] == "ACTIVE"
            assert tenant["trialDays"] >= 1
            assert tenant["expireAt"]

            # ② 用新令牌访问「需要登录」的接口
            fresh = anonymous.with_token(data["accessToken"])
            me = await fresh.ok("GET", f"{FAIL}/auth/me")
            assert me["account"] == data["registered"]["admin"]["account"]

            # ③ 组织：4 个部门、6 个角色、1 个班组
            tid = tenant["id"]
            assert tdb.count("dept", "tenant_id = ? AND is_deleted = 0", (tid,)) == 4
            assert tdb.count("role", "tenant_id = ?", (tid,)) == 6
            assert tdb.count("team", "tenant_id = ?", (tid,)) == 1
            # 管理员只挂 R1，不多授
            roles = tdb.fetch_all(
                "SELECT r.code FROM user_role ur JOIN role r ON r.id = ur.role_id "
                "WHERE ur.tenant_id = ? AND ur.user_id = ?", (tid, data["user"]["id"]))
            assert [row["code"] for row in roles] == ["R1"]

            # ④ 订阅是试用期，且到期时间与账号到期时间同口径
            sub = tdb.fetch_one(
                "SELECT * FROM subscription WHERE tenant_id = ?", (tid,))
            assert sub is not None and sub["plan_code"] == "TRIAL"
            assert sub["end_date"] >= sub["start_date"]

            # ⑤ 功能/通知/通道/风控/异常分派 都补齐了
            assert tdb.count("tenant_feature", "tenant_id = ?", (tid,)) == len(FEATURE_SPECS)
            assert tdb.count("notification_rule", "tenant_id = ?", (tid,)) \
                == len(NOTIFY_SPECS) * 4
            assert tdb.count("notification_channel", "tenant_id = ?", (tid,)) == 4
            assert tdb.count("ip_rule", "tenant_id = ?", (tid,)) >= 1
            assert tdb.count("anomaly_assign_rule", "tenant_id = ?", (tid,)) >= 1

            # ⑥ 基础主数据：3 单位 / 2 仓库 / 1 客户 / 1 供应商
            assert tdb.count("unit", "tenant_id = ?", (tid,)) == 3
            assert tdb.count("warehouse", "tenant_id = ?", (tid,)) == 2
            assert tdb.count("customer", "tenant_id = ?", (tid,)) == 1
            assert tdb.count("supplier", "tenant_id = ?", (tid,)) == 1

            # ⑦ 权限真的落到了库里，不是只写在返回体里
            granted = tdb.count("role_permission", "tenant_id = ?", (tid,))
            assert granted > 0

            # ⑧ 能立刻开始干活：建一条产品（写权限生效）
            unit_id = tdb.scalar(
                "SELECT id FROM unit WHERE tenant_id = ? AND code = 'PCS'", (tid,))
            product = await fresh.ok("POST", f"{FAIL}/products", json={
                "code": _uniq("P"), "name": "开户首件", "unitId": int(unit_id),
                "category": "FINISHED",
            })
            assert product["id"] > 0

    run(_case())


def test_register_tenant_auto_codes_are_unique():
    """不传 ``tenantCode`` 时由服务端发号，两次开户不得同码。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            first = await _register_tenant(anonymous)
            second = await _register_tenant(anonymous)
            codes = {first["tenant"]["code"], second["tenant"]["code"]}
            assert len(codes) == 2, f"开户编码重复: {codes}"
            for code in codes:
                assert _tenant_row(code) is not None

    run(_case())


def test_register_tenant_rejects_taken_code():
    """显式指定已被占用的编码 → 40901，且不得留下半成品租户。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            before = tdb.count("tenant")
            body = await anonymous.fail(
                "POST", f"{FAIL}/tenants/register", code=40901,
                json={"tenantName": "撞码工厂", "account": _uniq("dup"),
                      "password": "Aa123456", "tenantCode": "F001"},
            )
            assert "F001" in str(body), "冲突响应应指明撞了哪个编码"
            assert tdb.count("tenant") == before, "开户失败必须整段回滚"

    run(_case())


@pytest.mark.parametrize("payload, field", [
    ({"tenantName": "弱口令工厂", "account": "weakboss", "password": "123"}, "password"),
    ({"tenantName": "短账号工厂", "account": "a", "password": "Aa123456"}, "account"),
    ({"tenantName": "坏账号工厂", "account": "有汉字", "password": "Aa123456"}, "account"),
    ({"account": "noname", "password": "Aa123456"}, "tenantName"),
    ({"tenantName": "无账号工厂", "password": "Aa123456"}, "account"),
])
def test_register_tenant_validates_input(payload: dict, field: str):
    """入参校验：缺字段/弱口令/非法账号都必须 400 级拒绝，不能建出脏租户。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            before = tdb.count("tenant")
            await anonymous.fail("POST", f"{FAIL}/tenants/register",
                                 code=40001, json=payload)
            assert tdb.count("tenant") == before

    run(_case())


def test_register_tenant_persists_admin_name():
    """开户表单里填的管理员姓名必须**真的落库**。

    回归用例。曾经的缺陷：服务读 `adminName`、前端发 `name`，两边键名不一致，
    于是用户填的「张厂长」被静默丢弃，落库成默认的「系统管理员」——接口 200、
    数据也不为空，只有盯着 `sys_user.name` 才能发现。运维联系客户时找不到人。
    """

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            account = _uniq("named")
            real_name = "李建国"

            # ① 规范键 `adminName`
            data = await _register_tenant(
                anonymous, account=account, adminName=real_name, contactName=real_name,
            )
            tid = data["tenant"]["id"]
            row = tdb.fetch_one(
                "SELECT name FROM sys_user WHERE tenant_id = ? AND account = ?", (tid, account)
            )
            assert row and row["name"] == real_name, "adminName 没写进 sys_user.name"
            tenant_row = _tenant_row(data["tenant"]["code"])
            assert tenant_row and tenant_row["contact_name"] == real_name

            # ② 前端简写键 `name` 也必须被接受（否则表单等于没填）
            account2 = _uniq("named")
            data2 = await _register_tenant(anonymous, account=account2, name="王秀兰")
            tid2 = data2["tenant"]["id"]
            row2 = tdb.fetch_one(
                "SELECT name FROM sys_user WHERE tenant_id = ? AND account = ?", (tid2, account2)
            )
            assert row2 and row2["name"] == "王秀兰", "name 简写键没被接受"
            assert (await anonymous.with_token(data2["accessToken"]).ok(
                "GET", f"{FAIL}/auth/me"))["name"] == "王秀兰"

            # ③ 两者都没传时回落到默认值，不能是空串
            account3 = _uniq("named")
            data3 = await _register_tenant(anonymous, account=account3)
            tid3 = data3["tenant"]["id"]
            row3 = tdb.fetch_one(
                "SELECT name FROM sys_user WHERE tenant_id = ? AND account = ?", (tid3, account3)
            )
            assert row3 and row3["name"], "缺省管理员姓名不能为空"

    run(_case())


def test_register_tenant_probe_reports_mode():
    """注册页靠 probe 判断环境是否开放，不能靠猜。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            data = await anonymous.ok("GET", f"{FAIL}/tenants/probe")
            assert data["registerMode"] == settings.register_mode
            assert data["open"] is True
            assert data["trialDays"] == settings.register_trial_days

    run(_case())


def test_register_closed_mode_blocks_both_endpoints(monkeypatch):
    """``APP_REGISTER_MODE=CLOSED`` 时两个入口都要 40307，且一个租户都不许建出来。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            monkeypatch.setattr(settings, "register_mode", "CLOSED")
            try:
                before = tdb.count("tenant")
                await anonymous.fail(
                    "POST", f"{FAIL}/tenants/register", code=40307,
                    json={"tenantName": "关闭期工厂", "account": _uniq("closed"),
                          "password": "Aa123456"})
                await anonymous.fail(
                    "POST", f"{FAIL}/auth/register", code=40307,
                    json={"tenantCode": "F001", "account": _uniq("closed"),
                          "password": "Aa123456", "name": "关闭期员工"})
                assert tdb.count("tenant") == before
                probe = await anonymous.ok("GET", f"{FAIL}/tenants/probe")
                assert probe["open"] is False
            finally:
                monkeypatch.setattr(settings, "register_mode", "OPEN")

    run(_case())


# ------------------------------------------------------------------ 自助入职工厂
def test_register_user_joins_existing_tenant():
    """既有租户内自助注册：建号 → 立即可登录 → 角色是 R3（工人）→ 受数据范围约束。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            account = _uniq("staff")
            data = await anonymous.ok("POST", f"{FAIL}/auth/register", json={
                "tenantCode": "F001", "account": account,
                "password": "Aa123456", "name": "自助入职员工",
            })
            assert data["roleCode"] == "R3"
            assert data["tenantCode"] == "F001"
            assert data["expireAt"]

            user_id = data["user"]["id"]
            roles = tdb.fetch_all(
                "SELECT r.code FROM user_role ur JOIN role r ON r.id = ur.role_id "
                "WHERE ur.user_id = ?", (user_id,))
            assert [row["code"] for row in roles] == ["R3"]

            # 真的能登录（而不是只在库里有一行）
            fresh = await api_of(client, account, "Aa123456",
                                 cache_key=f"F001:{account}")
            me = await fresh.ok("GET", f"{FAIL}/auth/me")
            assert me["account"] == account

            # R3 没有主数据写权限 —— 自助注册不能顺带提权
            await fresh.fail("POST", f"{FAIL}/products", code=40302, json={
                "code": _uniq("X"), "name": "越权建品",
                "unitId": tdb.scalar(
                    "SELECT id FROM unit WHERE tenant_id = 1 AND code = 'PCS'"),
                "category": "FINISHED",
            })

    run(_case())


def test_register_user_duplicate_account_conflicts():
    """同租户内账号唯一：重复注册 → 40901。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            account = _uniq("twice")
            payload = {"tenantCode": "F001", "account": account,
                       "password": "Aa123456", "name": "重复注册"}
            await anonymous.ok("POST", f"{FAIL}/auth/register", json=payload)
            await anonymous.fail("POST", f"{FAIL}/auth/register",
                                 code=40901, json=payload)

    run(_case())


def test_register_user_unknown_tenant_not_found():
    """租户号写错 → 40401，且不能泄漏"该租户是否存在"以外的信息。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            await anonymous.fail("POST", f"{FAIL}/auth/register", code=40401, json={
                "tenantCode": "F999", "account": _uniq("ghost"),
                "password": "Aa123456", "name": "幽灵员工",
            })

    run(_case())


def test_register_user_trial_expiry_matches_config():
    """自助注册的账号到期时间 = 现在 + 试用天数，与开户保持一致的口径。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            data = await anonymous.ok("POST", f"{FAIL}/auth/register", json={
                "tenantCode": "F001", "account": _uniq("trial"),
                "password": "Aa123456", "name": "试用员工",
            })
            expire_at = tdb.scalar(
                "SELECT expire_at FROM sys_user WHERE id = ?", (data["user"]["id"],))
            assert expire_at is not None
            import datetime as dt

            parsed = dt.datetime.fromisoformat(str(expire_at).replace("T", " "))
            delta = parsed - dt.datetime.now()
            assert dt.timedelta(days=settings.register_trial_days - 1) < delta \
                <= dt.timedelta(days=settings.register_trial_days + 1)

    run(_case())


# -------------------------------------------------------------------- 数据隔离
def test_new_tenant_cannot_see_other_tenants():
    """新开的工厂只看得到自己的数据（开户最容易被忽略的越权面）。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = (await api_of(client)).with_token(None)
            data = await _register_tenant(anonymous)
            fresh = anonymous.with_token(data["accessToken"])

            units = await fresh.ok("GET", f"{FAIL}/units", params={"pageSize": 100})
            codes = {row["code"] for row in units["list"]}
            assert codes == {"PCS", "KG", "M"}, f"新租户单位异常: {codes}"

            products = await fresh.ok("GET", f"{FAIL}/products",
                                      params={"pageSize": 100})
            assert products["total"] == 0, "新租户不该看到别人的产品"

            # 拿演示租户的主键直接摸进来必须落空
            other_product = tdb.scalar(
                "SELECT id FROM product WHERE tenant_id = 1 AND is_deleted = 0")
            if other_product:
                await fresh.fail_any("GET", f"{FAIL}/products/{other_product}",
                                     40401, 40301)

    run(_case())
