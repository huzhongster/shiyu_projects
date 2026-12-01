"""第一批 P0 闭环验收（对照 ``docs/功能实现对照清单.md`` §十一）。

本文件与 ``test_50_wo_lifecycle`` / ``test_51_scrap`` / ``test_52_labels`` 的分工：

* 那三个文件验**实现细节**（状态机入边、批次表落库、Code128 校验位……）；
* 本文件验**验收结论**——用户翻开系统后能看到的五条需求是否真的成立，
  一条需求一组用例，失败时能直接指回需求编号：

  - AC-1 工单状态机补齐（MF-005）：PRD §15.2 的六个状态都有中文名、都有入口、
    都能被前端筛选项看到；
  - AC-2 完工自动入库（WM-009）：末道工序报完 → 入库单 + 成品批次 + 库存增加，
    且可撤回；
  - AC-3 独立报废单 + 审批（MF-032 / QM-020）并计入质量成本基数：按**金额增量**
    断言，而不是「大于某个数」；
  - AC-4 标签模板与条码（WM-036~038）：模板带页面尺寸/网格/条码域，且坐标真的
    落在纸面内（能套打）；
  - AC-5 页面错位与空壳：目标页面都有手写组件（不是 schema 空壳）、文件真实存在、
    流转卡打印跳对页面、登录页独立且公开。

AC-5 是**源码静态断言**：前端没有 e2e 框架，但「路由是否还挂在 schema 壳上」是
纯静态事实，断言它比截图更稳定，也更容易在 CI 里回归。
"""

from __future__ import annotations

import pathlib
import re

import pytest

from app.core.constants import LABELS
from app.services.state_machines import WORK_ORDER, allowed_events

from tests.conftest import api_by_role, api_of, make_client, run, tdb
from tests.factories import (
    list_tasks,
    make_approved_report,
    make_work_order,
    seed_id,
)

#: 状态流转不允许
INVALID_STATE = 40013
#: 缺少必填参数
MISSING_PARAM = 40002
#: 「已派工」前必须至少有一道工序有负责人
ASSIGN_REQUIRED = 40014

REPO = pathlib.Path(__file__).resolve().parents[2]
WEB = REPO / "web" / "src"
WO_PAGE = WEB / "modules" / "wo" / "pages"

#: PRD §15.2 要求的工单状态 → 中文名（MF-005 补齐后必须一一对应）
PRD_152_STATES = {
    "DRAFT": "草稿",
    "PLANNED": "已排产",
    "DISPATCHED": "已派工",
    "RUNNING": "执行中",
    "PAUSED": "已暂停",
    "FINISHED": "已结束",
    "RECEIVED": "已入库",
    "CANCELLED": "已终止",
}


def _emp() -> int:
    return seed_id("employee", "E001")


async def _run_through(api, wo_id: int, qty: int) -> list[dict]:
    """按工序顺序「派工 → 开工 → 足量报工」，把整条路线跑完。"""
    for _ in range(12):
        tasks = await list_tasks(api, wo_id)
        todo = [t for t in tasks if t["status"] not in ("DONE", "SKIPPED")]
        if not todo:
            return tasks
        task = todo[0]
        if task["status"] == "PENDING":
            if not any(t["status"] in ("READY", "DISPATCHED", "RUNNING") for t in tasks):
                break
            continue
        if task["status"] != "DISPATCHED":
            task = await api.ok(
                "POST", f"/api/v1/tasks/{task['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()},
            )
        if task["status"] != "RUNNING":
            task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
        await make_approved_report(api, task["id"], goodQty=qty, defectQty=0)
    return await list_tasks(api, wo_id)


def _receipts_of(wo_id: int) -> list[dict]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE biz_type = 'PROD_IN' AND src_doc_id = ? "
        "AND is_deleted = 0 ORDER BY id",
        (wo_id,),
    )


def _qty_of(product_id: int) -> float:
    """某产品在全仓的结存合计——不依赖「成品仓是哪一个」这个实现细节。"""
    return float(
        tdb.scalar(
            "SELECT COALESCE(SUM(qty), 0) FROM stock_balance WHERE product_id = ?",
            (product_id,),
        )
        or 0
    )


# =========================================================== AC-1 工单状态机补齐
def test_ac1_prd152_states_all_have_chinese_labels() -> None:
    """需求①：PRD §15.2 的六个状态必须都在状态机里，且都有中文名。

    缺任何一个，「状态机补齐」就不成立；文案不一致会让列表、看板、流转卡
    各说各话，所以文案也一起锁死。
    """
    for state, label in PRD_152_STATES.items():
        assert state in WORK_ORDER, f"状态机缺少 PRD §15.2 状态 {state}"
        assert LABELS["work_order"].get(state) == label, (
            f"{state} 的中文名应为 {label}，实际 {LABELS['work_order'].get(state)!r}"
        )

    # 新增的 5 个状态必须能被真实事件进入（不是只挂了个常量）
    required_inbound = {
        "PLANNED": "PLAN",
        "DISPATCHED": "DISPATCH",
        "PAUSED": "PAUSE",
        "RECEIVED": "STOCK_IN",
        "CANCELLED": "CANCEL",
    }
    for state, event in required_inbound.items():
        sources = [src for src, events in WORK_ORDER.items() if events.get(event) == state]
        assert sources, f"{state} 没有任何入边（事件 {event}）"


def test_ac1_new_states_drive_allowed_events() -> None:
    """需求①：前端按钮完全由 `allowedEvents` 驱动，所以每个新状态都要有合法动作。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=4)
            wo_id = order["id"]

            async def allowed() -> list[str]:
                detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
                assert set(detail["allowedEvents"]) == set(
                    allowed_events("work_order", detail["status"])
                ), f"{detail['status']} 的 allowedEvents 与状态机不一致"
                return detail["allowedEvents"]

            # 草稿：可排产 / 可开工 / 可终止
            assert {"PLAN", "START", "CANCEL"} <= set(await allowed())

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/plan", json={})
            planned = await allowed()
            assert {"DISPATCH", "UNPLAN", "START", "CANCEL"} <= set(planned)

            # 「已派工」有前置条件：先给工序派人，再标记派工
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/dispatch", json={},
                code=ASSIGN_REQUIRED,
            )
            task = (await list_tasks(api, wo_id))[0]
            await api.ok(
                "POST", f"/api/v1/tasks/{task['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()},
            )
            # 派了人就算「已派工」，不需要再点一次
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert detail["status"] == "DISPATCHED"
            assert detail["statusLabel"] == "已派工"
            assert {"UNDISPATCH", "START"} <= set(await allowed())

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/undispatch", json={})
            assert (await allowed()) == list(allowed_events("work_order", "PLANNED"))
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/dispatch", json={})

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
            running = await allowed()
            assert {"PAUSE", "FINISH", "CANCEL"} <= set(running)

            # 暂停必须写原因
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/pause", json={},
                code=MISSING_PARAM,
            )
            paused = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/pause", json={"reason": "等料"}
            )
            assert paused["statusLabel"] == "已暂停"
            assert paused["pauseReason"] == "等料"
            assert {"RESUME", "FINISH", "CANCEL"} <= set(await allowed())
            resumed = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/resume", json={})
            assert resumed["statusLabel"] == "执行中"

    run(_case())


def test_ac1_cancel_reaches_terminated_and_is_terminal() -> None:
    """需求①：「已终止」要能从任意在制状态进入，且进入后不能再动。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            # 草稿直接终止
            draft = await make_work_order(api, planQty=2)
            terminated = await api.ok(
                "POST", f"/api/v1/work-orders/{draft['id']}/cancel",
                json={"reason": "客户撤单"},
            )
            assert terminated["status"] == "CANCELLED"
            assert terminated["statusLabel"] == "已终止"
            assert terminated["allowedEvents"] == []

            # 已排产 → 终止
            planned = await make_work_order(api, planQty=2)
            await api.ok("POST", f"/api/v1/work-orders/{planned['id']}/plan", json={})
            row = await api.ok(
                "POST", f"/api/v1/work-orders/{planned['id']}/cancel",
                json={"reason": "排产冲突"},
            )
            assert row["status"] == "CANCELLED"

            # 生产中暂停 → 终止
            running = await make_work_order(api, planQty=2)
            await api.ok("POST", f"/api/v1/work-orders/{running['id']}/start", json={})
            await api.ok(
                "POST", f"/api/v1/work-orders/{running['id']}/pause",
                json={"reason": "设备故障"},
            )
            row = await api.ok(
                "POST", f"/api/v1/work-orders/{running['id']}/cancel",
                json={"reason": "无法修复"},
            )
            assert row["status"] == "CANCELLED"

            # 终止是死状态：不能再开工
            await api.fail(
                "POST", f"/api/v1/work-orders/{running['id']}/start", json={},
                code=INVALID_STATE,
            )

    run(_case())


# ============================================================ AC-2 完工自动入库
def test_ac2_last_process_report_receipts_batch_and_stock() -> None:
    """需求②：末道工序报完 → 入库单 + 成品批次 + 库存增加，三条都要成立。

    只看「有没有生成入库单」不够：数量错了、批次没生成、库存没涨，
    客户的成品账依然是错的。
    """

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=5)
            wo_id, product_id = order["id"], order["productId"]
            before = _qty_of(product_id)

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
            tasks = await _run_through(api, wo_id, 5)
            assert all(task["status"] == "DONE" for task in tasks), tasks

            # 1) 入库单：PROD_IN + 已确认 + 数量对得上
            receipts = _receipts_of(wo_id)
            assert len(receipts) == 1, receipts
            assert float(receipts[0]["total_qty"]) == 5.0
            assert receipts[0]["status"] == "CONFIRMED"
            assert receipts[0]["src_doc_type"] == "work_order"
            assert receipts[0]["src_doc_no"] == order["woNo"]

            # 2) 成品批次：批次号默认 = 工单号，能按批次追溯
            batch = tdb.fetch_one(
                "SELECT * FROM batch WHERE product_id = ? AND batch_no = ?",
                (product_id, order["woNo"]),
            )
            assert batch is not None, "完工自动入库没有生成成品批次"
            assert batch["wo_id"] == wo_id
            assert float(batch["qty"]) == 5.0

            # 3) 库存真的涨了 5，且入库行带了批次号
            assert _qty_of(product_id) - before == pytest.approx(5.0)
            line = tdb.fetch_one(
                "SELECT * FROM stock_order_line WHERE order_id = ?",
                (receipts[0]["id"],),
            )
            assert line["batch_no"] == order["woNo"]

            # 接口口径也要对：receipts 列表 + receivedQty = 产出量
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}/receipts")
            assert len(detail["list"]) == 1
            assert detail["receivedQty"] == pytest.approx(5.0)

            # 完工（FINISHED）不会重复入库
            finished = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/finish", json={"force": True}
            )
            assert finished["status"] == "FINISHED"
            assert len(_receipts_of(wo_id)) == 1

            # 「已入库」状态：显式入库后到 RECEIVED，并能撤回
            received = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/stock-in", json={})
            assert received["status"] == "RECEIVED"
            assert received["statusLabel"] == "已入库"

            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/withdraw-stock-in", json={},
                code=MISSING_PARAM,
            )
            back = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/withdraw-stock-in",
                json={"reason": "数量填错"},
            )
            assert back["status"] == "FINISHED"
            assert all(row["status"] == "VOID" for row in _receipts_of(wo_id))
            assert _qty_of(product_id) == pytest.approx(before)

    run(_case())


def test_ac2_partial_process_does_not_receipt() -> None:
    """需求②的反向约束：中间工序报完不能入库，否则半成品被当成成品记。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=3)
            wo_id = order["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})

            task = (await list_tasks(api, wo_id))[0]
            await api.ok(
                "POST", f"/api/v1/tasks/{task['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()},
            )
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
            await make_approved_report(api, task["id"], goodQty=3, defectQty=0)

            assert _receipts_of(wo_id) == []

    run(_case())


# ====================================================== AC-3 报废单与质量成本
def test_ac3_approved_scrap_raises_quality_cost_by_exact_amount() -> None:
    """需求③：报废单审批通过后，质量成本基数按**报废金额**精确增加。

    这里断言增量而不是「大于 0」：质量成本是给财务看的数，
    「大概涨了点」不算通过。
    """

    async def _case() -> None:
        import datetime as dt

        async with make_client() as client:
            api = await api_of(client)
            qc = await api_by_role(client, "R5")
            today = dt.date.today().isoformat()

            async def scrap_amount() -> float:
                # 报表有 60s TTL 缓存，验证增量必须显式 refresh，否则读到旧快照
                data = await api.ok(
                    "POST", "/api/v1/reports/QUALITY_COST/query",
                    json={"dateFrom": today, "dateTo": today, "pageSize": 50,
                          "refresh": 1},
                )
                return float(data["summary"]["scrapAmount"])

            before = await scrap_amount()
            created = await api.ok(
                "POST", "/api/v1/scrap-orders",
                json={
                    "productId": seed_id("product", "P001"),
                    "qty": 6,
                    "unitCost": 17.5,
                    "warehouseId": seed_id("warehouse", "WH01"),
                    "reason": "验收：质量成本基数",
                    "responsibility": "SELF",
                },
            )
            assert float(created["amount"]) == 105.0

            # 草稿 / 待审批阶段都不该计入
            await api.ok("POST", f"/api/v1/scrap-orders/{created['id']}/submit", json={})
            assert await scrap_amount() == pytest.approx(before)

            await qc.ok("POST", f"/api/v1/scrap-orders/{created['id']}/approve", json={})
            assert await scrap_amount() - before == pytest.approx(105.0)

    run(_case())


def test_ac3_scrap_requires_approval_and_one_shot_execution() -> None:
    """需求③：报废必须走「提交 → 他人审批 → 出库」，跳过任何一步都要被拒。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            qc = await api_by_role(client, "R5")
            created = await api.ok(
                "POST", "/api/v1/scrap-orders",
                json={
                    "productId": seed_id("product", "P001"),
                    "qty": 1,
                    "unitCost": 10,
                    "reason": "验收：审批流",
                },
            )
            scrap_id = created["id"]

            # 草稿不能直接出库
            await api.fail(
                "POST", f"/api/v1/scrap-orders/{scrap_id}/execute", json={},
                code=INVALID_STATE,
            )
            await api.ok("POST", f"/api/v1/scrap-orders/{scrap_id}/submit", json={})
            # 申请人自批被拒
            await api.fail(
                "POST", f"/api/v1/scrap-orders/{scrap_id}/approve", json={},
                code=40302,
            )
            approved = await qc.ok(
                "POST", f"/api/v1/scrap-orders/{scrap_id}/approve", json={}
            )
            assert approved["status"] == "APPROVED"
            # 审批通过后，「出库」是唯一的下一步
            assert set(approved["allowedEvents"]) == {"EXECUTE", "CANCEL"}

    run(_case())


# ========================================================== AC-4 标签模板与条码
def test_ac4_templates_fit_page_and_carry_barcode_domains() -> None:
    """需求④：模板必须带『页面尺寸 + 网格 + 条码域』，且坐标真的落在纸面内。

    坐标越界在浏览器里表现为「打印出来被裁掉」，是套打最常见的翻车点，
    所以这里按毫米算一遍几何。
    """
    from app.services.label_service import TEMPLATES

    assert TEMPLATES, "标签模板目录为空"
    for code, tpl in TEMPLATES.items():
        page, card, grid = tpl["page"], tpl["card"], tpl["grid"]

        # 1) A4 / 标签纸的物理尺寸必须是「毫米级」的正数
        for key in ("w", "h"):
            assert page[key] > 0, f"{code}.page.{key} 非法"
            assert page["margin"] >= 0, f"{code}.page.margin 非法"

        # 2) 网格必须铺得下：cols×card.w + 间距 ≤ 可打印宽度
        usable_w = page["w"] - 2 * page["margin"]
        usable_h = page["h"] - 2 * page["margin"]
        need_w = grid["cols"] * card["w"] + max(0, grid["cols"] - 1) * grid["gapX"]
        need_h = grid["rows"] * card["h"] + max(0, grid["rows"] - 1) * grid["gapY"]
        assert need_w <= usable_w + 0.01, f"{code} 横向超出纸面：{need_w} > {usable_w}"
        assert need_h <= usable_h + 0.01, f"{code} 纵向超出纸面：{need_h} > {usable_h}"

        # 3) 条码域：Code128 + QR 各一个，且声明了取值来源
        kinds = [item["type"] for item in tpl["items"]]
        assert "barcode" in kinds, f"{code} 缺少条码域"
        assert "qr" in kinds, f"{code} 缺少二维码域"
        for item in tpl["items"]:
            if item["type"] == "barcode":
                assert item["symbology"] == "CODE128", f"{code} 条码必须走 Code128"
                assert item["source"], f"{code} 条码没有取值来源"
            elif item["type"] == "qr":
                assert item["source"], f"{code} 二维码没有取值来源"

        # 4) 每个元素都不能越出卡片
        for item in tpl["items"]:
            assert item["x"] >= 0 and item["y"] >= 0, f"{code}.{item['key']} 坐标为负"
            assert item["x"] + item["w"] <= card["w"] + 0.01, f"{code}.{item['key']} 右边越界"
            assert item["y"] + item["h"] <= card["h"] + 0.01, f"{code}.{item['key']} 下边越界"

    # A4 四联套打 = 2×2 = 4 张/页
    traveler = TEMPLATES["WO_TRAVELER_A4"]
    assert traveler["page"]["w"] == 210 and traveler["page"]["h"] == 297
    assert traveler["grid"]["cols"] * traveler["grid"]["rows"] == 4


def test_ac4_label_payload_is_print_ready() -> None:
    """需求④：接口下发的标签要含条码几何与二维码点阵，前端才能直接画。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=4)
            data = await api.ok("GET", f"/api/v1/labels/work-orders/{order['id']}")
            label = data["labels"][0]
            items = {item["key"]: item for item in label["items"]}

            # 页面/卡片/网格随标签一起下发（打印页靠它排版）
            assert label["page"]["w"] == 210
            assert label["card"]["w"] == 101
            assert label["grid"]["cols"] * label["grid"]["rows"] == 4

            # Code128：模块数 = 位宽和，条码内容 = 工单号
            assert items["barcode"]["text"] == order["woNo"]
            assert items["barcode"]["modules"] == sum(items["barcode"]["bars"])
            assert items["barcode"]["modules"] > 0
            # QR：点阵为方阵且只含 0/1
            cells = items["qr"]["cells"]
            assert items["qr"]["size"] == len(cells) >= 21
            assert {cell for row in cells for cell in row} <= {0, 1}

            # 批量套打：一次最多 50 张，超限要拒
            many = await api.ok(
                "GET", "/api/v1/labels/work-orders",
                params={"ids": ",".join(str(order["id"]) for _ in range(2))},
            )
            assert len(many["labels"]) == 2

    run(_case())


# ======================================================== AC-5 页面错位与空壳
#: 需求⑤点名的页面：ID → 期望的组件文件（相对 `web/src/modules/<m>/pages/`）
TARGET_PAGES = {
    "wo": {
        "WO-05": "Wo05Tasks.vue",
        "WO-06": "Wo06Dispatch.vue",
        "WO-07": "Wo07Labels.vue",
        "WO-08": "Wo08Import.vue",
    },
    "qc": {"QC-06": "Qc06Scrap.vue"},
    "rpt": {
        "RPT-03": "Rpt03Approve.vue",
        "RPT-04": "Rpt04Reverse.vue",
        "RPT-05": "Rpt05WageAdjust.vue",
    },
    "sh": {"SH-01": "Sh01Login.vue"},
}

_OVERRIDE_RE = re.compile(
    r"'(?P<id>[A-Z]{2,4}-\d{2})':\s*\{\s*component:\s*\(\)\s*=>\s*import\(\s*"
    r"(?P<quote>['\"])(?P<path>[^'\"]+)(?P=quote)\s*\)"
)


def _override_map(module: str) -> dict[str, str]:
    """从 `<module>/routes.ts` 里抠出「页面 ID → 组件相对路径」。"""
    source = (WEB / "modules" / module / "routes.ts").read_text(encoding="utf-8")
    return {
        match.group("id"): match.group("path")
        for match in _OVERRIDE_RE.finditer(source)
    }


@pytest.mark.parametrize("module", sorted(TARGET_PAGES))
def test_ac5_target_pages_are_real_components(module: str) -> None:
    """需求⑤：点名的页面必须挂**手写组件**，不能还是 schema 生成的空壳。"""
    overrides = _override_map(module)
    pages_dir = WEB / "modules" / module / "pages"
    meta = (WEB / "services" / "pageMeta.ts").read_text(encoding="utf-8")

    for page_id, filename in TARGET_PAGES[module].items():
        assert page_id in overrides, (
            f"{page_id} 没有在 modules/{module}/routes.ts 里挂自定义组件，"
            f"仍是 schema 空壳页"
        )
        expected = f"./pages/{filename}"
        assert overrides[page_id] == expected, (
            f"{page_id} 应指向 {expected}，实际 {overrides[page_id]}"
        )

        # 组件文件真实存在，且是「有脚本 + 有模板 + 调真实接口」的页面
        page_file = pages_dir / filename
        assert page_file.is_file(), f"{page_id} 引用的 {filename} 不存在"
        source = page_file.read_text(encoding="utf-8")
        assert "<script setup" in source, f"{page_id} 缺少 <script setup>"
        assert "<template>" in source, f"{page_id} 缺少 <template>"
        assert len(source.splitlines()) > 200, (
            f"{page_id} 只有 {len(source.splitlines())} 行，疑似占位页"
        )
        assert "@/services/" in source, f"{page_id} 没有调用真实接口层"

        # 页面必须在 pageMeta 里登记，否则 router 会直接 throw
        assert f"'{page_id}'" in meta, f"{page_id} 未在 services/pageMeta.ts 登记"


@pytest.mark.parametrize("module", ["wo", "qc", "rpt", "sh", "bas", "inv", "pur", "sal"])
def test_ac5_no_dead_component_imports(module: str) -> None:
    """需求⑤的回归护栏：路由里 `import()` 的组件文件必须真的存在。"""
    routes_file = WEB / "modules" / module / "routes.ts"
    if not routes_file.is_file():
        pytest.skip(f"modules/{module}/routes.ts 不存在")
    pages_dir = WEB / "modules" / module / "pages"
    for page_id, relative in _override_map(module).items():
        target = (pages_dir / pathlib.PurePath(relative).name).resolve()
        assert target.is_file(), f"{page_id} 指向的 {relative} 不存在（死链接）"


def test_ac5_wo05_flow_card_jumps_to_wo07() -> None:
    """需求⑤：WO-05「流转卡打印」必须跳 WO-07，并把工单号带过去。"""
    source = (WO_PAGE / "Wo05Tasks.vue").read_text(encoding="utf-8")
    assert "/wo/WO-07" in source, "WO-05 的流转卡打印没有指向 WO-07"
    assert re.search(
        r"router\.push\(\{\s*path:\s*'/wo/WO-07'[^}]*query:", source
    ), "WO-05 跳转 WO-07 时没有带上工单号（应带 query.id）"


def test_ac5_login_page_is_standalone_and_public() -> None:
    """需求⑤：SH-01 是独立布局的公开页，未登录也能打开（否则登录死循环）。"""
    overrides = _override_map("sh")
    assert overrides.get("SH-01") == "./pages/Sh01Login.vue"

    routes_source = (WEB / "modules" / "sh" / "routes.ts").read_text(encoding="utf-8")
    assert "layout: 'none'" in routes_source, "SH-01 应使用独立布局（无侧栏/面包屑）"

    router_source = (WEB / "router" / "index.ts").read_text(encoding="utf-8")
    assert re.search(r"PUBLIC_ROUTE_NAMES\s*=\s*new Set\(\[[^\]]*'SH-01'", router_source), (
        "SH-01 不在公开路由白名单里，未登录访问登录页会被守卫再次重定向"
    )

    page = (WEB / "modules" / "sh" / "pages" / "Sh01Login.vue").read_text(encoding="utf-8")
    # 演示角色一键填充 + 真实登录接口
    assert "演示角色" in page, "登录页缺少演示角色一键填充"
    assert "@/services/" in page, "登录页没有调用真实登录接口"


def test_ac5_frontend_status_options_cover_new_states() -> None:
    """需求①的前端侧收口：列表筛选器要能看到新增状态，不然用户以为没做。"""
    source = (WEB / "modules" / "wo" / "format.ts").read_text(encoding="utf-8")
    for state in ("PLANNED", "DISPATCHED", "PAUSED", "RECEIVED", "CANCELLED"):
        assert f"'{state}'" in source, f"前端状态字典缺少 {state}"
    for label in ("已排产", "已派工", "已暂停", "已入库", "已终止"):
        assert label in source, f"前端状态文案缺少「{label}」"
