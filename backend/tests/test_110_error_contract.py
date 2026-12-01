"""第 110 组 · 错误信封契约与「没人触发过」的错误码。

这一组盯的是**异常到响应**的最后一段路：

* 未知路由 / 未捕获异常都必须回统一信封（``40401`` / ``50001``），不能漏出
  FastAPI 的默认 ``{"detail": ...}``；
* 四类只有特定条件才会出现的业务错误码各补一条触发用例：
  ``40017`` 超出报工可编辑窗口、``40305`` 开放平台 IP 白名单、``40903`` 幂等键
  并发、``40001`` 幂等键过长；
* ``ErrorCode`` 表本身做静态自检：每个成员都有默认文案，``RESERVED_UNIMPLEMENTED``
  只登记「故意没有枚举成员」的缺口；并扫描 ``app/`` 下所有 ``ErrorCode.XXX``
  引用，确认没有引用不存在的成员（D-14 正是这类错误）。
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re

import httpx
import pytest

from app.core.config import get_settings
from app.core.errors import DEFAULT_MESSAGES, RESERVED_UNIMPLEMENTED, ErrorCode
from app.main import app as fastapi_app
from tests.conftest import ADMIN_ACCOUNT, api_of, make_client, run
from tests.factories import make_report, make_running_task, uniq
from tests.support import db as tdb
from tests.support.api import assert_envelope
from tests.support.open_platform import create_app, delete_app, open_api

VALIDATION = 40001
FIELD_NOT_EDITABLE = 40017
IP_BLOCKED = 40305
NOT_FOUND = 40401
IDEMPOTENT_IN_PROGRESS = 40903
INTERNAL = 50001

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app"
_REF_RE = re.compile(r"ErrorCode\.([A-Z][A-Z0-9_]*)")


# =========================================================== 错误码表自检
_DEFINITION_FILE = pathlib.Path("core") / "errors.py"


def _error_refs() -> dict[str, set[str]]:
    """扫描 ``app/`` 里所有 ``ErrorCode.XXX`` 引用（跳过定义模块）。

    ``core/errors.py`` 自己会在 ``DEFAULT_MESSAGES`` 里逐个引用成员，
    算进去就没有“未使用”可言了。
    """

    refs: dict[str, set[str]] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        rel = path.relative_to(APP_ROOT)
        if rel == _DEFINITION_FILE:
            continue
        for name in _REF_RE.findall(path.read_text(encoding="utf-8")):
            refs.setdefault(name, set()).add(str(rel))
    return refs


@pytest.mark.contract
def test_error_code_table_is_self_consistent():
    """错误码表、默认文案、保留表、代码引用四者互相自洽。"""

    # ``OK`` 是成功码（code=0），不走错误文案表
    missing = sorted(member.name for member in ErrorCode
                     if member is not ErrorCode.OK
                     and member not in DEFAULT_MESSAGES)
    assert missing == [], f"这些错误码缺少默认文案：{missing}"

    assert len(list(ErrorCode)) == len({int(member) for member in ErrorCode})

    refs = _error_refs()

    # 保留表登记的是“枚举有、但全工程没有 raise 点”的缺口；
    # 一旦有人开始抛它，就应该从保留表里拿掉。
    known = set(ErrorCode.__members__)
    assert sorted(set(RESERVED_UNIMPLEMENTED) - known) == [], (
        "保留表里出现了不存在的枚举成员")
    fired = sorted(name for name in RESERVED_UNIMPLEMENTED if refs.get(name))
    assert fired == [], f"这些码已经有引用点，应从保留表移除：{fired}"

    # D-14：``billing_service.cancel`` 引用了不存在的 ``ErrorCode.FORBIDDEN``。
    # 修好 D-14 后这里应当是空字典，届时把断言改成 ``== {}``。
    assert {name: sorted(files) for name, files in refs.items()
            if name not in known} == {
        "FORBIDDEN": ["services/billing_service.py"],
    }, "出现新的未定义 ErrorCode 引用；修完 D-14 后应改为断言空集"


# =========================================================== 兜底信封
@pytest.mark.contract
def test_unknown_route_returns_envelope_404(seeded):
    """未匹配到路由也走统一信封（而非 FastAPI 的 ``{"detail": "Not Found"}``）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            body = await admin.fail("GET", "/api/v1/definitely-not-a-route",
                                    NOT_FOUND)
            assert body["message"]
            assert body["data"] is None

            # 未认证也一样：路由不存在优先于鉴权
            anon = admin.with_token(None)
            await anon.fail("GET", "/api/v1/definitely-not-a-route", NOT_FOUND)

    run(_case())


@pytest.mark.contract
def test_unhandled_exception_becomes_50001(seeded):
    """未捕获异常统一成 ``50001``，不把内部堆栈抛给客户端（D-11 的现场）。"""

    async def _case() -> None:
        transport = httpx.ASGITransport(app=fastapi_app,
                                       raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://testserver") as client:
            admin = await api_of(client)
            body = await admin.fail("POST", "/api/v1/sales/quotations", INTERNAL,
                                    json={"lines": "不是数组"})
            assert body["message"] == "服务暂时不可用，请稍后重试"
            assert body["data"] is None
            assert body["traceId"]

    run(_case())


@pytest.mark.xfail(strict=True, reason=(
    "D-11：报价单 lines 传字符串时 get() 对 str 调 .get() 抛 AttributeError，"
    "应当是 40001 参数校验而不是 500"))
@pytest.mark.contract
def test_quotation_lines_must_be_array(seeded):
    """D-11：明细行必须是对象数组，传字符串要回 40001。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            await admin.fail("POST", "/api/v1/sales/quotations", VALIDATION,
                             json={"lines": "不是数组"})

    run(_case())


# =========================================================== 40017 编辑窗口
@pytest.mark.contract
def test_field_not_editable_after_edit_window(seeded):
    """超过 ``edit_window_days`` 的报工单不可再改（40017）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            _order, task = await make_running_task(admin)
            report = await make_report(admin, task["id"])

            window = int(get_settings().edit_window_days or 7)
            old = dt.datetime.now() - dt.timedelta(days=window + 3)
            tdb.fixture_write(
                "UPDATE work_report SET created_at = ? WHERE id = ?",
                (old.strftime("%Y-%m-%d %H:%M:%S.%f"), report["id"]))

            body = await admin.fail("PUT",
                                    f"/api/v1/work-reports/{report['id']}",
                                    FIELD_NOT_EDITABLE,
                                    json={"goodQty": 6})
            assert "可编辑窗口" in body["message"]

    run(_case())


# =========================================================== 40903 幂等键
def _tenant_id() -> int:
    return int(tdb.scalar(
        "SELECT tenant_id FROM sys_user WHERE account = ?", (ADMIN_ACCOUNT,)) or 0)


def _seed_idempotency(key: str, scope: str, *, status: str,
                      expire_at: dt.datetime) -> None:
    moment = dt.datetime.now()
    tdb.fixture_write(
        "INSERT INTO idempotency_key "
        "(tenant_id, key, scope, status, expire_at, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_tenant_id(), key, scope, status,
         expire_at.strftime("%Y-%m-%d %H:%M:%S.%f"),
         moment.strftime("%Y-%m-%d %H:%M:%S.%f"),
         moment.strftime("%Y-%m-%d %H:%M:%S.%f")))


@pytest.mark.contract
def test_idempotency_key_in_progress_and_replay(seeded):
    """同 key 正在处理 → 40903；过期占用会被清理并重跑；成功后同 key 回放。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            key = uniq("idem_")
            scope = "POST:/api/v1/customers"
            code = uniq("IDC")
            payload = {"code": code, "name": "幂等客户"}

            # 1) 库里已有同 key 的 IN_PROGRESS 占位 → 直接拒绝
            _seed_idempotency(key, scope, status="IN_PROGRESS",
                              expire_at=dt.datetime.now() + dt.timedelta(hours=1))
            body = await admin.fail("POST", "/api/v1/customers",
                                    IDEMPOTENT_IN_PROGRESS,
                                    json=payload,
                                    headers={"Idempotency-Key": key})
            assert body["data"]["detail"]["key"] == key
            assert body["data"]["detail"]["scope"] == scope
            assert not tdb.count("customer", "code = ?", (code,))

            # 2) 占位已过期 → 清掉后正常执行
            tdb.fixture_write(
                "UPDATE idempotency_key SET expire_at = ? WHERE key = ?",
                ((dt.datetime.now() - dt.timedelta(minutes=1)).strftime(
                    "%Y-%m-%d %H:%M:%S.%f"), key))
            created = await admin.ok("POST", "/api/v1/customers",
                                     json=payload,
                                     headers={"Idempotency-Key": key})
            assert tdb.count("customer", "code = ?", (code,)) == 1

            # 3) 相同 key + 相同接口 → 回放首次响应，不会建第二个客户
            replay = await admin.ok("POST", "/api/v1/customers",
                                    json=payload,
                                    headers={"Idempotency-Key": key})
            assert replay["id"] == created["id"]
            assert tdb.count("customer", "code = ?", (code,)) == 1

            # 4) 读接口不看幂等键
            await admin.ok("GET", "/api/v1/customers",
                           headers={"Idempotency-Key": key})

            # 5) 超长 key 直接 40001，detail 带上限
            body = await admin.fail("POST", "/api/v1/customers", VALIDATION,
                                    json={"code": uniq("IDL"), "name": "超长键"},
                                    headers={"Idempotency-Key": "k" * 129})
            assert body["data"]["detail"]["maxLength"] == 128

    run(_case())


# =========================================================== 40305 IP 白名单
@pytest.mark.contract
def test_open_api_ip_whitelist_blocks_foreign_ip(seeded, monkeypatch):
    """白名单是**每次调用**都校验的来源 IP 判定：收紧后旧令牌立刻 40305。"""

    monkeypatch.setattr(get_settings(), "open_api_enabled", True)

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            app = await create_app(admin)
            admin_url = f"/api/v1/system/open-api/apps/{app['id']}"
            try:
                op = await open_api(client, app)      # 未配白名单：正常放行
                assert await op.ok("GET", "/open/v1/meta")

                # 收紧白名单后同一个令牌马上被拦（不是签发时判一次）
                await admin.ok("PUT", admin_url, json={"ipWhitelist": "10.9.9.9"})
                body = await op.fail("GET", "/open/v1/meta", IP_BLOCKED)
                assert "白名单" in body["message"]

                # 换令牌接口同样校验，判定依据是 payload 里声明的来源 IP
                minted = await client.post("/open/v1/auth/token", json={
                    "appKey": app["appKey"],
                    "appSecret": app["appSecret"],
                    "ip": "127.0.0.1",
                })
                assert assert_envelope(minted)["code"] == IP_BLOCKED

                # 白名单改成请求来源 IP → 放行，证明是白名单判定而非一刀切
                await admin.ok("PUT", admin_url, json={"ipWhitelist": "127.0.0.1"})
                assert await op.ok("GET", "/open/v1/meta")
            finally:
                await delete_app(admin, app["id"])

    run(_case())
