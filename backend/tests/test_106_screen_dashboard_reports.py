"""第 106 组 · 大屏 / 看板 / 报表契约（``/api/v1/screen``、``/api/v1/dashboards``）。

覆盖三块此前没有用例守住的链路：

* **大屏取数**：``/screen/metrics``、``/screen/dashboard`` 的口径与字段；
* **报表块**：``/screen/reports/{code}`` 对 ``CATALOG`` 全量代码可用，未知代码
  报 404 且 ``data.detail.code`` 回带请求值；
* **免登录播放**：发布 → 令牌 → 匿名快照 → 组件取数 → 下线/吊销后失效，以及
  脱敏（工资/成本/客户联系方式不出现在快照里）。

看板与令牌是「投屏安全」的唯一出口，因此这里既断言状态流转，也断言**匿名**
请求拿不到敏感字段。
"""

from __future__ import annotations

import pytest

from tests.conftest import STAFF_PASSWORD, api_of, make_client, run
from tests.factories import make_approved_report, make_running_task, uniq
from tests.support.api import Api, error_detail

UNAUTHENTICATED = 40101
TOKEN_INVALID = 40109
FORBIDDEN = 40302
NOT_FOUND = 40401

#: ``app/services/report_service.py::CATALOG`` 的全部代码（历史引擎，``/reports/catalog``）
CATALOG_CODES = (
    "production_output",
    "employee_efficiency",
    "defect_rate",
    "wage_stats",
    "stock_turnover",
    "delivery_rate",
    "task_progress",
)

#: 报表引擎代码（``/reports/engine/catalog``，大写）。大屏组件走的是这一套，
#: 与上面 ``/screen/reports/{code}`` 的历史引擎代码是**两个命名空间**。
ENGINE_OUTPUT = "OUTPUT_STATS"
ENGINE_WAGE = "WAGE_SHEET"

#: 大屏公开取数的错误码（``ErrorCode.SCREEN_TOKEN_INVALID``）
SHORT_TOKEN = "abc"


def _anonymous(client) -> Api:
    """匿名播放端：不带任何令牌，模拟投屏浏览器。"""
    return Api(client, None, device="SCREEN")


async def _make_board(admin: Api, *, widgets: list[dict] | None = None) -> dict:
    board = await admin.ok("POST", "/api/v1/dashboards",
                           json={"code": uniq("SCR"), "name": "车间大屏"})
    if widgets is not None:
        await admin.ok("PUT", f"/api/v1/dashboards/{board['id']}/canvas",
                       json={"widgets": widgets, "canvasW": 1920})
    return board


async def _drop_board(admin: Api, board_id: int) -> None:
    """用例收尾即删：看板计入定制健康度（每个 3 分），留给后续用例会
    把 ``test_28`` 的配置包导出顶到 60 分上限之上。"""
    await admin.call("POST", f"/api/v1/dashboards/{board_id}/offline")
    await admin.call("DELETE", f"/api/v1/dashboards/{board_id}")


# ================================================================ 大屏取数
@pytest.mark.contract
def test_screen_metrics_and_context_shape():
    """IF-40：大屏核心指标与上下文接口字段齐全。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)

            metrics = await admin.ok("GET", "/api/v1/screen/metrics")
            assert {"generatedAt", "output", "tasks", "defects",
                    "workOrders"} <= set(metrics)
            assert isinstance(metrics["output"], list)
            assert isinstance(metrics["workOrders"], list)

            ctx = await admin.ok("GET", "/api/v1/screen/context")
            assert {"timezone", "device", "traceId"} <= set(ctx)
            assert ctx["device"] == "WEB"

    run(_case())


@pytest.mark.invariant
def test_screen_dashboard_reflects_new_approved_report():
    """IF-41：今产量/报工数随审批通过的报工同步增加，待审数不受影响。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            before = await admin.ok("GET", "/api/v1/screen/dashboard")
            assert {"todayGoodQty", "todayReportCount", "runningWorkOrders",
                    "pendingApprovals", "trend"} <= set(before)

            _order, task = await make_running_task(admin, plan_qty=20)
            await make_approved_report(admin, task["id"], goodQty=5)

            after = await admin.ok("GET", "/api/v1/screen/dashboard")
            assert after["todayGoodQty"] == before["todayGoodQty"] + 5
            assert after["todayReportCount"] == before["todayReportCount"] + 1
            # 审批通过后不再计入待审
            assert after["pendingApprovals"] == before["pendingApprovals"]
            assert after["runningWorkOrders"] >= before["runningWorkOrders"]

    run(_case())


@pytest.mark.contract
def test_screen_report_blocks_cover_catalog_and_reject_unknown():
    """IF-42：报表块对 CATALOG 全量代码可用，未知代码 404 且回带 code。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)

            for code in CATALOG_CODES:
                data = await admin.ok("GET", f"/api/v1/screen/reports/{code}")
                assert isinstance(data, dict) and data, code

            body = await admin.fail("GET", "/api/v1/screen/reports/not_a_report",
                                    NOT_FOUND)
            assert error_detail(body)["code"] == "not_a_report"

            # 两套目录各自独立：历史引擎代码不在报表引擎里，反之亦然
            legacy = await admin.ok("GET", "/api/v1/reports/catalog")
            engine = await admin.ok("GET", "/api/v1/reports/engine/catalog")
            legacy_codes = {item["code"] for item in legacy}
            engine_codes = {item["code"] for item in engine["list"]}
            assert set(CATALOG_CODES) <= legacy_codes
            assert {ENGINE_OUTPUT, ENGINE_WAGE} <= engine_codes
            assert not (legacy_codes & engine_codes)

    run(_case())


# ================================================================ 播放令牌
@pytest.mark.flow
def test_screen_play_token_lifecycle():
    """IF-43：发布 → 匿名播放 → 组件取数 → 下线后全部失效。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            anon = _anonymous(client)
            board = await _make_board(admin, widgets=[
                {"widgetType": "KPI", "title": "今日产量",
                 "dataSource": {"code": ENGINE_OUTPUT}},
            ])

            published = await admin.ok(
                "POST", f"/api/v1/dashboards/{board['id']}/publish")
            assert published["status"] == "PUBLISHED"
            token = published["token"]
            assert published["url"] == f"/scr/{token}"
            assert len(token) >= 16

            snapshot = await anon.ok("GET", f"/api/v1/screen/play/{token}")
            assert snapshot["dashboardId"] == board["id"]
            assert snapshot["code"] == board["code"]
            assert snapshot["widgets"][0]["dataSource"]["code"] == ENGINE_OUTPUT

            data = await anon.ok(
                "POST", f"/api/v1/screen/play/{token}/data",
                json={"code": ENGINE_OUTPUT})
            assert isinstance(data, dict) and data
            assert data["code"] == ENGINE_OUTPUT

            # 未在看板中配置的报表代码一律拒绝（代码统一大写后比对）
            body = await anon.fail(
                "POST", f"/api/v1/screen/play/{token}/data", FORBIDDEN,
                json={"code": ENGINE_WAGE.lower()})
            assert error_detail(body)["code"] == ENGINE_WAGE

            # 令牌过短直接判无效，不需要查库
            await anon.fail("GET", f"/api/v1/screen/play/{SHORT_TOKEN}",
                            TOKEN_INVALID)

            await admin.ok("POST", f"/api/v1/dashboards/{board['id']}/offline")
            await anon.fail("GET", f"/api/v1/screen/play/{token}", TOKEN_INVALID)

            await _drop_board(admin, board["id"])

    run(_case())


@pytest.mark.invariant
def test_screen_snapshot_sanitizes_sensitive_fields():
    """IF-44：播放快照剔除工资/成本/客户联系方式等敏感字段。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            anon = _anonymous(client)
            board = await _make_board(admin, widgets=[
                {"widgetType": "TABLE", "title": "工资明细",
                 "dataSource": {
                     "code": ENGINE_WAGE,
                     "wageAmount": 1234.5,
                     "salary": 999,
                     "cost": 42,
                     "customerName": "某客户",
                     "customerPhone": "13800000000",
                     "keyword": "工资",
                 }},
            ])
            published = await admin.ok(
                "POST", f"/api/v1/dashboards/{board['id']}/publish")
            snapshot = await anon.ok(
                "GET", f"/api/v1/screen/play/{published['token']}")

            source = snapshot["widgets"][0]["dataSource"]
            assert source["code"] == ENGINE_WAGE
            assert source["keyword"] == "工资"
            for key in ("wageAmount", "salary", "cost", "customerName",
                        "customerPhone"):
                assert key not in source, key

            await _drop_board(admin, board["id"])

    run(_case())


@pytest.mark.flow
def test_dashboard_canvas_version_and_duplicate():
    """IF-45：画布保存递增版本号、组件全量替换，复制得到独立看板。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            board = await _make_board(admin)
            first = await admin.ok("GET", f"/api/v1/dashboards/{board['id']}")
            version = int(first["versionNo"])

            saved = await admin.ok(
                "PUT", f"/api/v1/dashboards/{board['id']}/canvas",
                json={"widgets": [
                    {"widgetType": "KPI", "title": "A",
                     "dataSource": {"code": "production_output"}},
                    {"widgetType": "BAR", "title": "B",
                     "dataSource": {"code": "defect_rate"}},
                ]})
            assert saved["widgetCount"] == 2
            assert int(saved["versionNo"]) > version

            widgets = await admin.ok(
                "GET", f"/api/v1/dashboards/{board['id']}/widgets")
            assert [item["title"] for item in widgets["list"]] == ["A", "B"]

            copy = await admin.ok(
                "POST", f"/api/v1/dashboards/{board['id']}/duplicate")
            assert copy["code"] != board["code"]
            copied = await admin.ok("GET", f"/api/v1/dashboards/{copy['id']}")
            assert len(copied["widgets"]) == 2

            await admin.ok("DELETE", f"/api/v1/dashboards/{copy['id']}")
            await admin.fail("GET", f"/api/v1/dashboards/{copy['id']}", NOT_FOUND)

            await _drop_board(admin, board["id"])

    run(_case())


# ================================================================ 权限
@pytest.mark.permission
def test_screen_requires_login_and_report_permission():
    """IF-46：大屏接口未登录 401；无 ``report:view`` 的角色 403 且提示所需权限。

    内置 6 个角色（R1~R6）都带 ``report:view``，因此护栏只能靠临时角色验证：
    只给 ``master:view`` 的账号进大屏必须被拦。
    """

    async def _case() -> None:
        async with make_client() as client:
            anon = _anonymous(client)
            body = await anon.fail("GET", "/api/v1/screen/metrics", UNAUTHENTICATED)
            assert body["code"] == UNAUTHENTICATED

            admin = await api_of(client)
            role = await admin.ok("POST", "/api/v1/roles", json={
                "code": uniq("SCR"),
                "name": "大屏无关角色",
                "permissions": ["master:view"],
                "dataScope": {"type": "ALL"},
            })
            account = uniq("screen_")
            await admin.ok("POST", "/api/v1/users", json={
                "account": account,
                "name": "大屏无关用户",
                "password": STAFF_PASSWORD,
                "roleIds": [role["id"]],
            })
            limited = await api_of(client, account, STAFF_PASSWORD)

            for path in ("/api/v1/screen/metrics", "/api/v1/screen/dashboard",
                         f"/api/v1/screen/reports/{CATALOG_CODES[0]}"):
                denied = await limited.fail("GET", path, FORBIDDEN)
                assert error_detail(denied).get("required")

    run(_case())
