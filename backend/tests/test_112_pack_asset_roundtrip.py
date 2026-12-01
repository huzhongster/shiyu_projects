"""配置包资产往返（F-PLT-008 / BR-PLT-071 相邻能力）。

``test_28_term_pack`` 只覆盖了「自定义字段 + 术语别名」这两类资产，而
``pack_service.ASSETS`` 实际打包了 7 类，其中 ``dashboard`` 是**唯一带
DateTime 列**（``published_at``）的资产。用例验证两件事：

- 导出 → 安装的往返能还原一张已发布看板（D-19：当前 500）；
- 看板组件随包一起分发（D-20：当前只导出主表）。

两个用例互不依赖污染：看板建完即删，配置包本身不计入定制健康度。
"""

from __future__ import annotations

import httpx
import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

from app.main import app as fastapi_app

BOARDS = "/api/v1/dashboards"
PACKS = "/api/v1/packs"
INTERNAL = 50001


async def _board_with_widgets(admin: Api, count: int = 2) -> dict:
    """建一块看板并写入 ``count`` 个组件。"""
    board = await admin.ok("POST", BOARDS, json={
        "code": f.uniq("PKG"), "name": "配置包看板",
    })
    widgets = [
        {"widgetType": "KPI", "title": f"指标{index}",
         "dataSource": {"code": "production_output"}}
        for index in range(count)
    ]
    await admin.ok("PUT", f"{BOARDS}/{board['id']}/canvas",
                   json={"widgets": widgets})
    return board


async def _export(admin: Api) -> dict:
    return await admin.ok("POST", f"{PACKS}/export", json={
        "code": f.uniq("PKG").lower(), "name": "看板往返包",
        "version": "1.0.0", "industryCode": "METAL",
    })


async def _drop_board(admin: Api, board_id: int) -> None:
    """用例收尾即删：看板计入定制健康度（每个 3 分），留给后续用例会
    把 ``test_28`` 的配置包导出顶到 60 分上限之上。"""
    await admin.call("POST", f"{BOARDS}/{board_id}/offline")
    await admin.call("DELETE", f"{BOARDS}/{board_id}")


@pytest.mark.xfail(strict=True, reason=(
    "D-19：pack_service._dump 把 DateTime 列序列化成字符串（published_at="
    "'2026-11-11 15:28:01'），install 又原样 setattr 回 ORM，flush 时 SQLite "
    "DateTime 只接受 datetime 对象 → TypeError → HTTP 500"))
@pytest.mark.flow
def test_pack_install_restores_published_dashboard(seeded):
    """D-19：含已发布看板的配置包必须能装回来。"""

    async def _case() -> None:
        transport = httpx.ASGITransport(app=fastapi_app,
                                       raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://testserver") as client:
            admin = await api_of(client)
            board = await _board_with_widgets(admin, count=1)
            try:
                published = await admin.ok(
                    "POST", f"{BOARDS}/{board['id']}/publish")
                assert published["status"] == "PUBLISHED"

                exported = await _export(admin)
                pack_id = exported["packId"]
                assert exported["counts"]["dashboard"] >= 1, exported

                installed = await admin.ok(
                    "POST", f"{PACKS}/{pack_id}/install",
                    json={"mode": "OVERWRITE"})
                assert installed["status"] == "DONE"
                assert installed["summary"]["updated"] >= 1

                # 装回后发布态与令牌都不应丢失
                reloaded = await admin.ok("GET", f"{BOARDS}/{board['id']}")
                assert reloaded["status"] == "PUBLISHED"
                replay = await admin.get(
                    "GET", f"/api/v1/screen/play/{published['token']}")
                assert replay.status_code == 200, replay.text
            finally:
                await _drop_board(admin, board["id"])

    run(_case())


@pytest.mark.xfail(strict=True, reason=(
    "D-20：pack_service.ASSETS 只登记 dashboard 主表，DashboardWidget 不下发，"
    "导出包里看板条目没有 widgets，装回的看板组件数为 0"))
@pytest.mark.contract
def test_pack_payload_carries_dashboard_widgets(seeded):
    """D-20：看板资产必须连同组件一起打包。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            board = await _board_with_widgets(admin, count=2)
            try:
                exported = await _export(admin)
                payload = await admin.ok(
                    "GET",
                    f"{PACKS}/{exported['packId']}/versions/1.0.0/payload")
                entry = next(
                    row for row in payload["assets"]["dashboard"]
                    if row["code"] == board["code"]
                )
                assert entry["status"] == "DRAFT"
                assert len(entry["widgets"]) == 2, entry
            finally:
                await _drop_board(admin, board["id"])

    run(_case())
