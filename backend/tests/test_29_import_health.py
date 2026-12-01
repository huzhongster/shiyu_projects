"""阶段 B/D 验收：模板化导入（F-PLT-006）与定制健康度（F-PLT-007）。

覆盖：
- 导入模板目录与列定义下发；
- 零写入预检：未知列（STRUCTURE）、必填缺失、枚举非法、同文件重复编号、
  引用不存在（BUSINESS）；
- 三种执行模式：ADD_ONLY（新增/跳过）、UPSERT（更新）、STRICT（整单拒绝 40014）；
- 导入任务列表与详情；
- IMPORT_TEMPLATE 开关关闭后执行被拒（40307）；
- 健康度：分项加权求和一致、档位推导、导出闸门阈值。
"""

from __future__ import annotations

import pytest

from app.services.health_service import EXPORT_LIMIT, TIERS, tier_of
from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

IMPORTS = "/api/v1/imports"
FEATURE_URL = "/api/v1/tenant/features/{code}"


async def _set_feature(api: Api, code: str, enabled: bool,
                       reason: str = "自动化测试") -> None:
    await api.ok("PUT", FEATURE_URL.format(code=code),
                 json={"enabled": enabled, "reason": reason})


def _product_rows(codes: list[str], **extra) -> list[dict]:
    return [{"code": code, "name": f"导入产品{code}", **extra} for code in codes]


def test_import_templates(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", f"{IMPORTS}/templates")
            rows = data["list"]
            assert data["total"] == len(rows) >= 5
            product = next(row for row in rows if row["templateType"] == "product")
            assert product["name"] == "产品"
            keys = [col["key"] for col in product["columns"]]
            assert keys[:2] == ["code", "name"]
            code_col = product["columns"][0]
            assert code_col["required"] is True
            assert any(col.get("ref") == "unit" for col in product["columns"])

    run(scenario())


def test_template_download_and_file_base64(seeded) -> None:
    """模板下载（CSV/BOM）+ fileBase64 上传（CSV 解析）+ 错误清单下载。"""
    import base64

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)

            resp = await api.raw("GET", f"{IMPORTS}/templates/product/download")
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/csv")
            assert "product-template.csv" in resp.headers["content-disposition"]
            text = resp.content.decode("utf-8-sig")
            lines = [line for line in text.splitlines() if line.strip()]
            assert len(lines) == 2, lines
            assert lines[0].split(",")[0] == "产品编号*"
            assert "产品名称*" in lines[0]

            # 未知模板 → 40001
            await api.fail("GET", f"{IMPORTS}/templates/unknown/download", code=40001)

            # 直接回传下载到的模板：示例行应能通过结构层校验
            encoded = base64.b64encode(text.encode("utf-8")).decode()
            pre = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "fileName": "product-template.csv", "fileBase64": encoded,
            })
            assert pre["rowCnt"] == 1, pre
            assert pre["errCnt"] == 0, pre["errors"]

            # 缺必填 → 产生错误并留痕，错误清单可下载
            bad = await api.ok("POST", f"{IMPORTS}/execute", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "EX-BAD-1"}],
            })
            assert bad["errCnt"] >= 1
            job_id = bad["jobId"]

            detail = await api.ok("GET", f"{IMPORTS}/jobs/{job_id}")
            assert detail["errors"], detail
            assert detail["errReportUrl"] == f"/api/v1/imports/jobs/{job_id}/errors"

            errors = await api.raw("GET", f"{IMPORTS}/jobs/{job_id}/errors")
            assert errors.status_code == 200
            assert errors.headers["content-type"].startswith("text/csv")
            body = errors.content.decode("utf-8-sig").splitlines()
            assert body[0].startswith("行号")
            assert len(body) >= 2

    run(scenario())


def test_precheck_is_read_only(seeded) -> None:
    """预检不写入任何数据，且三层校验逐层命中。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            codes = [f.uniq("IMP").upper(), f.uniq("IMP").upper()]
            ok = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": _product_rows(codes),
            })
            assert ok["pass"] is True
            assert ok["okCnt"] == 2
            assert ok["errCnt"] == 0
            assert ok["templateName"] == "产品"

            listed = await api.ok("GET", "/api/v1/products",
                                  params={"keyword": codes[0]})
            rows = listed["list"] if isinstance(listed, dict) else listed
            assert not any(row["code"] == codes[0] for row in rows), "预检不应落库"

            unknown = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "X1", "name": "X", "ghostCol": "1"}],
            })
            assert unknown["pass"] is False
            assert unknown["errors"][0]["level"] == "STRUCTURE"
            assert "未知列" in unknown["errors"][0]["message"]

            missing = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "X2"}],
            })
            assert missing["pass"] is False
            assert missing["errors"][0]["field"] == "name"

            enum_bad = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "X3", "name": "X", "category": "BAD"}],
            })
            assert enum_bad["errors"][0]["level"] == "BUSINESS"

            dup = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "SAME", "name": "A"}, {"code": "SAME",
                                                          "name": "B"}],
            })
            assert dup["pass"] is False
            assert "相同编号" in dup["errors"][0]["message"]

            ref_bad = await api.ok("POST", f"{IMPORTS}/precheck", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": [{"code": "X4", "name": "X", "unitCode": "NO_SUCH_UNIT"}],
            })
            assert ref_bad["pass"] is False
            assert ref_bad["errors"][0]["field"] == "unitCode"

            await api.fail("POST", f"{IMPORTS}/precheck", code=40007, json={
                "templateType": "product", "mode": "BAD_MODE", "rows": [],
            })
            await api.fail("POST", f"{IMPORTS}/precheck", code=40007, json={
                "templateType": "ghost", "rows": [],
            })

    run(scenario())


def test_import_execute_modes(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            codes = [f.uniq("EXE").upper(), f.uniq("EXE").upper()]
            unit = await api.ok("GET", "/api/v1/units")
            unit_rows = unit["list"] if isinstance(unit, dict) else unit
            unit_code = unit_rows[0]["code"]

            added = await api.ok("POST", f"{IMPORTS}/execute", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": _product_rows(codes, unitCode=unit_code),
            })
            assert added["status"] == "DONE"
            assert added["okCnt"] == 2
            assert added["errCnt"] == 0
            assert added["jobNo"].startswith("IMP")

            again = await api.ok("POST", f"{IMPORTS}/execute", json={
                "templateType": "product", "mode": "ADD_ONLY",
                "rows": _product_rows(codes),
            })
            assert again["okCnt"] == 0
            assert again["skipCnt"] == 2

            updated_rows = [{"code": codes[0], "name": "改名后的产品"}]
            upsert = await api.ok("POST", f"{IMPORTS}/execute", json={
                "templateType": "product", "mode": "UPSERT",
                "rows": updated_rows,
            })
            assert upsert["okCnt"] == 1
            detail = await api.ok("GET", "/api/v1/products",
                                  params={"keyword": codes[0]})
            rows = detail["list"] if isinstance(detail, dict) else detail
            assert rows[0]["name"] == "改名后的产品"

            await api.fail("POST", f"{IMPORTS}/execute", code=40014, json={
                "templateType": "product", "mode": "STRICT",
                "rows": updated_rows,
            })

            jobs = await api.ok("GET", f"{IMPORTS}/jobs", params={"pageSize": 50})
            job_rows = jobs["list"]
            assert jobs["total"] >= 3
            job_detail = await api.ok("GET", f"{IMPORTS}/jobs/{added['jobId']}")
            assert job_detail["templateType"] == "product"
            assert job_detail["mode"] == "ADD_ONLY"

            try:
                await _set_feature(api, "IMPORT_TEMPLATE", False)
                await api.fail("POST", f"{IMPORTS}/execute", code=40307, json={
                    "templateType": "product", "mode": "ADD_ONLY",
                    "rows": [{"code": f.uniq("GATE").upper(), "name": "G"}],
                })
            finally:
                await _set_feature(api, "IMPORT_TEMPLATE", True)

    run(scenario())


def test_health_score_consistency(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", "/api/v1/health")
            total = sum(item["score"] for item in data["breakdown"])
            assert abs(total - data["score"]) < 0.01, data
            tier, label = tier_of(data["score"])
            assert (data["tier"], data["tierLabel"]) == (tier, label)
            assert data["exportLimit"] == EXPORT_LIMIT
            assert data["exportable"] == (data["score"] <= EXPORT_LIMIT)
            assert isinstance(data["suggestions"], list)

    run(scenario())


def test_tier_boundaries() -> None:
    assert tier_of(0)[0] == "STANDARD"
    assert tier_of(30)[0] == "STANDARD"
    assert tier_of(30.5)[0] == "PROJECT"
    assert tier_of(60)[0] == "PROJECT"
    assert tier_of(60.5)[0] == "CUSTOM_WARN"
    assert tier_of(100)[0] == "CUSTOM_WARN"
    assert tier_of(101)[0] == "OUT_OF_PRODUCT"
    assert [row[0] for row in TIERS] == [30, 60, 100, float("inf")]
    assert EXPORT_LIMIT == 60
