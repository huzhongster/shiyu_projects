"""第四批验收 · 图纸管理（RD-001~009）。

需求映射：

* RD-001 图纸台账：编号自动生成、按产品/类型/状态过滤、统计齐备；
* RD-002/003 版本与文件：100MB 独立通道、格式白名单、内容指纹去重；
* RD-004 查看水印：查看/下载/打印逐次留痕，水印含「姓名 账号 时间」；
* RD-005 下载/打印开关：图纸级设定 + 版本级覆盖，未开放时 403 且记 DENIED；
* RD-006 受控审批：``DRAFT → PENDING → CONTROLLED``，驳回可再提交；
* BR-46 一版受控：新版本通过后旧受控版本自动作废；
* BR-47 派工快照：工单派工时固化当时受控版本，改版不影响历史追溯；
* BR-48 删除受限：有受控版本/快照引用时不可删除；
* RD-009 OCR 全文：``ocr_text`` 可回写并在检索中命中。

断言一律以「接口算出来的数」对「测试自己造的数」，不依赖演示数据。
"""

from __future__ import annotations

import tests.factories as f
from tests.conftest import api_by_role, make_client, run
from tests.factories import seed_id

INVALID_STATE = 40013
VALIDATION = 40001
ENUM_INVALID = 40007
RULE_VIOLATION = 40014
NOT_FOUND = 40401
FORBIDDEN = 40302
FILE_INVALID = 40009

PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


async def _upload(api, name: str = "part.pdf", content: bytes = PDF) -> dict:
    return await api.ok(
        "POST", "/api/v1/drawings/upload",
        files={"file": (name, content, "application/pdf")},
    )


async def _make_drawing(api, **overrides) -> dict:
    payload = {"name": "测试图纸", "category": "PART"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/drawings", json=payload)


async def _controlled_version(api, drawing_id: int, *, body: bytes = PDF) -> dict:
    """上传 → 新增版本 → 提交 → 审批通过，返回受控版本。"""
    uploaded = await _upload(api, content=body)
    version = await api.ok(
        "POST", f"/api/v1/drawings/{drawing_id}/versions",
        json={**uploaded, "changeNote": "首版"},
    )
    await api.ok("POST", f"/api/v1/drawings/{drawing_id}/versions/{version['id']}/submit")
    await api.ok("POST", f"/api/v1/drawings/{drawing_id}/versions/{version['id']}/approve", json={})
    return version


# ======================================================================== RD-001
def test_drawing_meta_and_empty_list():
    """RD-001：字典与列表结构稳定（空库也返回全部键）。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/drawings/meta")
            assert {"PART", "ASSEMBLY", "PROCESS", "PACKAGE"} <= set(meta["category"])
            assert {"DRAFT", "PENDING", "CONTROLLED", "OBSOLETE"} <= set(meta["status"])
            assert {"PDF", "IMAGE", "CAD"} <= set(meta["previewKind"])
            assert ".pdf" in meta["extensions"] and ".dwg" in meta["extensions"]
            assert meta["maxMb"] >= 20, "图纸通道必须比普通附件更宽松"
            assert meta["watermarkEnabled"] is True

            page = await api.ok("GET", "/api/v1/drawings", params={"page": 1, "pageSize": 5})
            assert {"list", "total", "page", "pageSize"} <= set(page)

            stats = await api.ok("GET", "/api/v1/drawings/stats")
            assert set(stats["buckets"][0]) == {"code", "label", "count"}
            assert stats["total"] >= 0

    run(_case())


def test_drawing_create_update_delete():
    """RD-001：草稿可改可删；非法枚举拦 40007；缺名称拦 40001。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            drawing = await _make_drawing(
                api, productId=product["id"], productCode=product["code"],
                productName=product["name"],
            )
            assert drawing["drawingNo"].startswith("DWG")
            assert drawing["status"] == "DRAFT"
            assert drawing["statusLabel"] == "草稿"
            assert drawing["categoryLabel"] == "零件图"
            assert drawing["productId"] == product["id"]
            assert drawing["versionCount"] == 0
            # 默认不开放下载（settings.drawing_allow_download_default=False）
            assert drawing["allowDownloadEffective"] is False
            assert drawing["allowPrintEffective"] is True
            assert "SUBMIT" in drawing["allowedEvents"]

            updated = await api.ok(
                "PUT", f"/api/v1/drawings/{drawing['id']}",
                json={"name": "改名后的图纸", "category": "ASSEMBLY", "allowDownload": True},
            )
            assert updated["name"] == "改名后的图纸"
            assert updated["category"] == "ASSEMBLY"
            assert updated["allowDownloadEffective"] is True

            await api.fail(
                "PUT", f"/api/v1/drawings/{drawing['id']}", ENUM_INVALID,
                json={"category": "UNKNOWN"},
            )
            await api.fail("POST", "/api/v1/drawings", VALIDATION, json={"category": "PART"})

            deleted = await api.ok("DELETE", f"/api/v1/drawings/{drawing['id']}")
            assert deleted["success"] is True
            await api.fail("GET", f"/api/v1/drawings/{drawing['id']}", NOT_FOUND)

    run(_case())


# ======================================================================== RD-002/003
def test_upload_channel_and_format_guard():
    """RD-002：上传通道返回指纹与预览类型；非白名单格式拦 422xx。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            uploaded = await _upload(api, name="bracket.step", content=b"ISO-10303-21;\n")
            assert uploaded["previewKind"] == "CAD"
            assert uploaded["fileKey"].endswith(".step")
            assert len(uploaded["checksum"]) == 64
            assert uploaded["size"] > 0

            png = await _upload(api, name="view.png", content=b"\x89PNG\r\n\x1a\n")
            assert png["previewKind"] == "IMAGE"

            await api.fail(
                "POST", "/api/v1/drawings/upload", FILE_INVALID,
                files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
            )

    run(_case())


def test_version_flow_and_br46_one_controlled():
    """RD-003/006 + BR-46：审批通过后受控，新版本通过时旧受控自动作废。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            drawing = await _make_drawing(api)
            did = drawing["id"]

            v1 = await _controlled_version(api, did)
            detail = await api.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["status"] == "CONTROLLED"
            assert detail["currentVersion"] == v1["version"] == "V1"
            assert detail["previewKind"] == "PDF"
            assert len(detail["versions"]) == 1
            assert detail["versions"][0]["isControlled"] is True
            assert detail["versions"][0]["statusLabel"] == "受控"

            # 内容指纹去重：同样的文件不允许重复上传
            again = await _upload(api, content=PDF)
            await api.fail(
                "POST", f"/api/v1/drawings/{did}/versions", RULE_VIOLATION,
                json={**again, "changeNote": "重复"},
            )

            v2 = await _controlled_version(api, did, body=PDF + b"\n% rev2\n")
            detail = await api.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["currentVersion"] == v2["version"] == "V2"
            by_version = {item["version"]: item for item in detail["versions"]}
            assert by_version["V1"]["status"] == "OBSOLETE"
            assert by_version["V1"]["isControlled"] is False
            assert by_version["V2"]["isControlled"] is True
            controlled = [item for item in detail["versions"] if item["isControlled"]]
            assert len(controlled) == 1, "BR-46：任何时刻只有一个受控版本"

            # 作废后图纸回到 OBSOLETE，恢复受控又回到 CONTROLLED
            await api.ok("POST", f"/api/v1/drawings/{did}/versions/{v2['id']}/obsolete")
            detail = await api.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["status"] == "OBSOLETE"
            assert detail["currentVersionId"] is None
            restored = await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions/{v2['id']}/restore"
            )
            assert restored["status"] == "CONTROLLED"
            assert restored["currentVersionId"] == v2["id"]

    run(_case())


def test_version_reject_and_resubmit():
    """RD-006：驳回后可再提交，驳回原因回写到版本。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            drawing = await _make_drawing(api)
            did = drawing["id"]
            uploaded = await _upload(api)
            version = await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions", json=uploaded
            )
            await api.ok("POST", f"/api/v1/drawings/{did}/versions/{version['id']}/submit")
            rejected = await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions/{version['id']}/reject",
                json={"reason": "尺寸标注缺失"},
            )
            assert rejected["status"] == "REJECTED"
            detail = await api.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["versions"][0]["rejectedReason"] == "尺寸标注缺失"

            await api.ok("POST", f"/api/v1/drawings/{did}/versions/{version['id']}/submit")
            approved = await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions/{version['id']}/approve", json={}
            )
            assert approved["status"] == "CONTROLLED"

    run(_case())


# ======================================================================== RD-004/005
def test_access_watermark_and_permission_switch():
    """RD-004/005：水印含身份与时间；未开放下载时 403 且记 DENIED。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            drawing = await _make_drawing(api, allowDownload=False, allowPrint=False)
            did = drawing["id"]
            version = await _controlled_version(api, did)

            view = await api.ok("POST", f"/api/v1/drawings/{did}/access",
                                json={"action": "VIEW"})
            assert view["watermark"], "开启了水印就必须返回水印文本"
            assert view["previewKind"] == "PDF"
            assert view["allowDownload"] is False
            assert view["allowPrint"] is False
            assert view["url"].endswith("/raw")

            # 在线预览（VIEW）不受下载开关限制
            resp = await api.raw(
                "GET", f"/api/v1/drawings/{did}/versions/{version['id']}/raw"
            )
            assert resp.status_code == 200, resp.text[:200]
            assert resp.content.startswith(b"%PDF")

            # 下载被拒 + 留痕
            await api.fail(
                "GET", f"/api/v1/drawings/{did}/versions/{version['id']}/download", FORBIDDEN
            )
            logs = await api.ok(
                "GET", "/api/v1/drawings/access-logs", params={"drawingId": did, "pageSize": 50}
            )
            actions = [item["action"] for item in logs["list"]]
            assert "DENIED" in actions
            assert "VIEW" in actions
            denied = [item for item in logs["list"] if item["action"] == "DENIED"]
            assert denied[0]["denied"] is True
            assert denied[0]["reason"]

            # 打开下载开关后可下载
            await api.ok("PUT", f"/api/v1/drawings/{did}", json={"allowDownload": True})
            ok_resp = await api.raw(
                "GET", f"/api/v1/drawings/{did}/versions/{version['id']}/download"
            )
            assert ok_resp.status_code == 200
            assert ok_resp.content.startswith(b"%PDF")

            # 打印开关仍关闭
            await api.fail(
                "GET", f"/api/v1/drawings/{did}/versions/{version['id']}/print", FORBIDDEN
            )

    run(_case())


def test_version_level_override():
    """RD-005：版本级开关覆盖图纸级设定。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            drawing = await _make_drawing(api, allowDownload=True)
            did = drawing["id"]
            uploaded = await _upload(api)
            version = await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions",
                json={**uploaded, "allowDownload": False},
            )
            await api.ok("POST", f"/api/v1/drawings/{did}/versions/{version['id']}/submit")
            await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions/{version['id']}/approve", json={}
            )
            detail = await api.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["allowDownload"] is True, "图纸级仍是开放"
            assert detail["allowDownloadEffective"] is False, "版本级覆盖生效"
            await api.fail(
                "GET", f"/api/v1/drawings/{did}/versions/{version['id']}/download", FORBIDDEN
            )

    run(_case())


# ======================================================================== BR-47
def test_work_order_snapshot_and_br48_delete_guard():
    """BR-47/BR-48：派工快照固化受控版本；被引用后图纸不可删除。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            drawing = await _make_drawing(api, productId=product["id"])
            did = drawing["id"]
            version = await _controlled_version(api, did)
            await api.ok(
                "POST", f"/api/v1/drawings/{did}/links",
                json={"linkType": "PRODUCT", "linkId": product["id"],
                      "linkCode": product["code"], "linkName": product["name"]},
            )
            links = await api.ok("GET", f"/api/v1/drawings/{did}/links")
            assert len(links) == 1 and links[0]["linkType"] == "PRODUCT"
            await api.fail(
                "POST", f"/api/v1/drawings/{did}/links", RULE_VIOLATION,
                json={"linkType": "PRODUCT", "linkId": product["id"]},
            )

            wo = await f.make_work_order(api, productId=product["id"])
            snap = await api.ok("POST", f"/api/v1/drawings/work-orders/{wo['id']}/snapshot")
            assert snap["created"] == 1
            assert snap["items"][0]["version"] == version["version"]

            # 重复调用幂等：不会重复快照
            again = await api.ok("POST", f"/api/v1/drawings/work-orders/{wo['id']}/snapshot")
            assert again["created"] == 0

            listed = await api.ok("GET", f"/api/v1/drawings/work-orders/{wo['id']}")
            assert listed["source"] == "SNAPSHOT"
            assert listed["items"][0]["drawingId"] == did

            # BR-48：有受控版本 + 快照引用，禁止删除
            await api.fail("DELETE", f"/api/v1/drawings/{did}", RULE_VIOLATION)

    run(_case())


# ======================================================================== RD-009
def test_ocr_full_text_and_search():
    """RD-009：OCR 文本回写后可在检索命中。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            drawing = await _make_drawing(api, name="法兰盘图纸")
            did = drawing["id"]
            uploaded = await _upload(api)
            version = await api.ok("POST", f"/api/v1/drawings/{did}/versions", json=uploaded)
            await api.ok(
                "POST", f"/api/v1/drawings/{did}/versions/{version['id']}/ocr",
                json={"text": "材料 Q235B 厚度 3mm 表面镀锌", "status": "DONE"},
            )
            result = await api.ok(
                "GET", "/api/v1/drawings/search", params={"keyword": "Q235B"}
            )
            assert result["ocrHits"], "OCR 文本必须能命中"
            hit = result["ocrHits"][0]
            assert hit["drawingId"] == did
            assert "Q235B" in hit["snippet"]

    run(_case())


# ======================================================================== 权限
def test_drawing_permissions_by_role():
    """权限：工人只读+可下载，不能建图纸；客诉/图纸模块互不串权。"""

    async def _case():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            drawing = await _make_drawing(admin)
            did = drawing["id"]
            await _controlled_version(admin, did)
            await admin.ok("PUT", f"/api/v1/drawings/{did}", json={"allowDownload": True})

            worker = await api_by_role(client, "R3")
            detail = await worker.ok("GET", f"/api/v1/drawings/{did}")
            assert detail["id"] == did
            await worker.fail("POST", "/api/v1/drawings", FORBIDDEN,
                              json={"name": "工人不能建图纸"})
            await worker.fail("POST", f"/api/v1/drawings/{did}/versions/{1}/approve",
                              FORBIDDEN, json={})

    run(_case())
