"""标签与条码（WM-036~038）：Code128 / QR 几何与 A4 套打数据。

条码不比对整串像素，而是校验**编码的数学不变量**：

* 每个码值 11 个模块、STOP 13 个模块；
* 校验位 == (起始符 + Σ(位序×码值)) % 103；
* 纯数字偶数长度走 Code C，其余走 Code B。
"""

from __future__ import annotations

from app.services.barcode import CODE128_PATTERNS, encode_code128

from tests.conftest import api_of, make_client, run
from tests.factories import make_product, make_work_order

MISSING_PARAM = 40002
VALIDATION = 40001
NOT_FOUND = 40401


def test_code128_encoding_invariants() -> None:
    for text in ("WO20250815001", "A-1", "123456"):
        geometry = encode_code128(text)
        codes = geometry["codes"]
        assert codes[0] in (104, 105)          # START B / START C
        assert codes[-1] == 106                # STOP
        checksum = (codes[0] + sum(i * v for i, v in enumerate(codes[1:-2], start=1))) % 103
        assert codes[-2] == checksum
        # 位宽之和 == 模块数；除 STOP 外每个码值 11 模块
        assert geometry["modules"] == sum(geometry["bars"])
        assert geometry["modules"] == 11 * (len(codes) - 1) + 13
        assert all(width > 0 for width in geometry["bars"])
        assert geometry["quietZone"] == 10

    assert encode_code128("123456")["codeSet"] == "C"
    assert encode_code128("WO20250815001")["codeSet"] == "B"


def test_code128_rejects_unencodable_text() -> None:
    for bad in ("", "  ", "工单"):
        try:
            encode_code128(bad)
        except Exception as exc:  # AppError
            assert getattr(exc, "code", None) in (MISSING_PARAM, VALIDATION), bad
        else:  # pragma: no cover
            raise AssertionError(f"未拦截非法条码内容：{bad!r}")

    assert len(CODE128_PATTERNS) == 107


def test_barcode_and_qr_endpoints() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            bar = await api.ok("GET", "/api/v1/labels/barcode",
                               params={"text": "WO20250815001"})
            assert bar["symbology"] == "CODE128"
            assert bar["bars"] and bar["modules"] > 0

            qr = await api.ok("GET", "/api/v1/labels/barcode",
                              params={"text": "WO:F001:WO20250815001", "symbology": "QR"})
            assert qr["symbology"] == "QR"
            assert qr["size"] == len(qr["cells"]) and qr["size"] >= 21
            assert {cell for row in qr["cells"] for cell in row} <= {0, 1}

            await api.fail("GET", "/api/v1/labels/barcode",
                           params={"text": ""}, code=MISSING_PARAM)
            await api.fail("GET", "/api/v1/labels/barcode",
                           params={"text": "X", "symbology": "EAN13"}, code=VALIDATION)

    run(_case())


def test_label_templates_catalog() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", "/api/v1/labels/templates")
            codes = {item["code"] for item in data["list"]}
            assert {"WO_TRAVELER_A4", "WO_LABEL_100x80", "PRODUCT_LABEL_A4_50x30"} <= codes
            for item in data["list"]:
                assert item["page"]["w"] > 0 and item["card"]["w"] > 0
                assert item["grid"]["cols"] >= 1 and item["grid"]["rows"] >= 1

            only_wo = await api.ok("GET", "/api/v1/labels/templates",
                                   params={"scene": "WORK_ORDER"})
            assert all(item["scene"] == "WORK_ORDER" for item in only_wo["list"])

            await api.fail("GET", "/api/v1/labels/work-orders/999999", code=NOT_FOUND)

    run(_case())


def test_work_order_label_carries_barcode_qr_and_tasks() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=8)
            tasks = await api.ok("GET", f"/api/v1/work-orders/{order['id']}/tasks")

            data = await api.ok("GET", f"/api/v1/labels/work-orders/{order['id']}")
            assert data["template"]["code"] == "WO_TRAVELER_A4"
            assert data["template"]["grid"]["cols"] == 2
            label = data["labels"][0]
            items = {item["key"]: item for item in label["items"]}

            assert items["woNo"]["value"] == order["woNo"]
            assert items["planQty"]["value"].startswith("8")
            assert items["barcode"]["text"] == order["woNo"]
            assert items["barcode"]["bars"]
            assert items["qr"]["text"].startswith("WO:") and items["qr"]["cells"]
            # 流转卡的工序表 = 路线上真实的任务数
            assert len(items["tasks"]["rows"]) == len(tasks)
            assert items["tasks"]["rows"][0]["process"]

            batch = await api.ok("GET", "/api/v1/labels/work-orders",
                                 params={"ids": str(order["id"])})
            assert len(batch["labels"]) == 1
            await api.fail("GET", "/api/v1/labels/work-orders",
                           params={"ids": ""}, code=MISSING_PARAM)
            await api.fail("GET", f"/api/v1/labels/work-orders/{order['id']}",
                           params={"template": "NOPE"}, code=NOT_FOUND)

    run(_case())


def test_product_label_uses_batch_and_qty() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, name="标签测试产品")
            data = await api.ok(
                "GET", f"/api/v1/labels/products/{product['id']}",
                params={"batchNo": "B20250815001", "qty": 12},
            )
            items = {item["key"]: item for item in data["labels"][0]["items"]}
            assert items["productName"]["value"] == "标签测试产品"
            assert items["batchNo"]["value"] == "B20250815001"
            assert items["barcode"]["text"] == "B20250815001"
            assert items["qty"]["value"].startswith("12")
            assert items["qr"]["text"].endswith("B20250815001")

    run(_case())
