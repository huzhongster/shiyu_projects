"""阶段 B/D 验收：术语别名（F-PLT-004）与配置包（F-PLT-008）。

覆盖：
- 术语字典下发 12 个对象 / 40 个字段，默认文案与别名覆盖；
- 单条/批量保存、改回默认即删除、跨对象重名冲突（BR-PLT-052）；
- 未知对象/字段/超长别名报错；TERM_ALIAS 开关关闭后写入被拒（40307）；
- 配置包导出（含健康度闸门 BR-PLT-071）、预检、安装、覆盖明细、任务记录；
- 定制分 > 60 时禁止导出（40014）。
"""

from __future__ import annotations

import math

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

from app.services.term_service import TERM_ALIAS_KEYS, TERM_FIELDS, TERM_PAGES

TERMS = "/api/v1/terms"
FEATURE_URL = "/api/v1/tenant/features/{code}"
PACKS = "/api/v1/packs"


async def _set_feature(api: Api, code: str, enabled: bool,
                       reason: str = "自动化测试") -> None:
    await api.ok("PUT", FEATURE_URL.format(code=code),
                 json={"enabled": enabled, "reason": reason})


# --------------------------------------------------------------------- 术语
def test_term_dict_and_save_flow(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            data = await api.ok("GET", f"{TERMS}/dict")
            assert data["map"]["work_order.code"] == "工单号"
            assert data["maxAliasLength"] == 16
            entities = [item["entity"] for item in data["objects"]]
            assert len(entities) == len(TERM_FIELDS) + 1, entities
            assert "pay_scheme" in entities
            # 菜单键域作为合成对象下发，字段键 = 页面 ID（含侧栏一级分组）
            assert "menu" in entities
            menu = next(item for item in data["objects"] if item["entity"] == "menu")
            assert menu["label"] == "菜单与页面"
            menu_fields = {row["fieldKey"]: row["defaultLabel"] for row in menu["fields"]}
            assert menu_fields["WO-01"] == "工单"
            assert menu_fields["group.production"] == "生产管理"
            assert set(menu_fields) == set(TERM_PAGES)

            field_total = sum(len(item["fields"]) for item in data["objects"])
            assert field_total == sum(len(spec[1]) for spec in TERM_FIELDS.values()) + len(TERM_PAGES)
            assert data["total"] == field_total

            # 打印占位符短名随字典一起下发（未启用别名的键不出现在 alias 中）
            assert isinstance(data["alias"], dict)
            assert all(isinstance(v, str) and v for v in data["alias"].values())
            assert len(data["alias"]) <= len(TERM_ALIAS_KEYS)

            saved = await api.ok("POST", TERMS, json={
                "entity": "work_order", "fieldKey": "code", "alias": "单号",
            })
            entry = next(
                row for obj in saved["objects"] if obj["entity"] == "work_order"
                for row in obj["fields"] if row["fieldKey"] == "code"
            )
            assert entry["alias"] == "单号"
            assert entry["customized"] is True
            assert saved["map"]["work_order.code"] == "单号"
            assert saved["customizedCount"] >= 1

            listed = await api.ok("GET", TERMS, params={"entity": "work_order"})
            rows = listed["list"] if isinstance(listed, dict) else listed
            assert any(row.get("alias") == "单号" for row in rows), listed

            # 同租户内别名不得与其他字段重名（跨对象也算）
            dup = await api.fail("POST", TERMS, code=40016, json={
                "entity": "task", "fieldKey": "processName", "alias": "单号",
            })
            assert dup["data"]["detail"]["entity"] in ("work_order", "task")

            # 改回默认文案 = 删除自定义
            reverted = await api.ok("POST", TERMS, json={
                "entity": "work_order", "fieldKey": "code", "alias": "工单号",
            })
            assert reverted["map"]["work_order.code"] == "工单号"

            batch = await api.ok("POST", f"{TERMS}/batch", json={"items": [
                {"entity": "product", "fieldKey": "spec", "alias": "规格"},
                {"entity": "route", "fieldKey": "name", "alias": "路线"},
                {"entity": "menu", "fieldKey": "WO-01", "alias": "制造单"},
                {"entity": "menu", "fieldKey": "group.production", "alias": "制造"},
            ]})
            assert batch["map"]["product.spec"] == "规格"
            assert batch["map"]["route.name"] == "路线"
            assert batch["map"]["menu.WO-01"] == "制造单"
            assert batch["map"]["menu.group.production"] == "制造"

            # 菜单键域只接受 TERM_PAGES 里的页面 ID
            await api.fail("POST", TERMS, code=40007, json={
                "entity": "menu", "fieldKey": "WO-99", "alias": "不存在",
            })

            reset = await api.ok("POST", f"{TERMS}/reset", json={})
            assert reset["map"]["product.spec"] == "规格型号"
            assert reset["map"]["work_order.code"] == "工单号"
            assert reset["customizedCount"] == 0

    run(scenario())


def test_term_validation_and_gate(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            await api.fail("POST", TERMS, code=40007, json={
                "entity": "unknown", "fieldKey": "code", "alias": "X",
            })
            await api.fail("POST", TERMS, code=40007, json={
                "entity": "work_order", "fieldKey": "ghost", "alias": "X",
            })
            await api.fail("POST", TERMS, code=40002, json={
                "entity": "work_order", "fieldKey": "code", "alias": "",
            })
            await api.fail("POST", TERMS, code=40001, json={
                "entity": "work_order", "fieldKey": "code", "alias": "一" * 17,
            })

            try:
                await _set_feature(api, "TERM_ALIAS", False)
                await api.fail("POST", TERMS, code=40307, json={
                    "entity": "work_order", "fieldKey": "code", "alias": "单号",
                })
            finally:
                await _set_feature(api, "TERM_ALIAS", True)

            saved = await api.ok("POST", TERMS, json={
                "entity": "work_order", "fieldKey": "priority", "alias": "紧急度",
            })
            assert saved["map"]["work_order.priority"] == "紧急度"
            await api.ok("POST", f"{TERMS}/reset")

    run(scenario())


# ------------------------------------------------------------------- 配置包
def test_health_snapshot_and_export_gate(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            health = await api.ok("GET", "/api/v1/health")
            assert health["exportLimit"] == 60
            assert health["exportable"] == (health["score"] <= 60)
            keys = [item["key"] for item in health["breakdown"]]
            assert keys == ["customField", "validateRule", "printTemplate",
                            "customEvent", "dashboard", "payScheme",
                            "manualDdl", "termAlias"]

            refreshed = await api.ok("POST", "/api/v1/health/refresh")
            assert refreshed["score"] == health["score"]
            history = await api.ok("GET", "/api/v1/health/history")
            assert history["total"] >= 1
            effort = await api.ok("GET", "/api/v1/health/effort")
            assert effort["totalHours"] >= 0
            assert isinstance(effort["list"], list)

    run(scenario())


def test_pack_export_preflight_install(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            field_key = f.uniq("cf").lower().replace("-", "_")
            await api.ok("POST", "/api/v1/config/custom-fields", json={
                "entity": "work_order", "fieldKey": field_key,
                "label": "客户订单号", "fieldType": "TEXT",
            })
            await api.ok("POST", TERMS, json={
                "entity": "work_order", "fieldKey": "planQty",
                "alias": "计划数",
            })

            exported = await api.ok("POST", f"{PACKS}/export", json={
                "code": f.uniq("PACK").lower(), "name": "五金行业标准配置",
                "version": "1.0.0", "industryCode": "METAL",
            })
            assert exported["counts"]["customField"] >= 1
            assert exported["counts"]["termAlias"] >= 1
            assert len(exported["checksum"]) == 64
            pack_id = exported["packId"]

            catalog = await api.ok("GET", PACKS)
            rows = catalog["list"] if isinstance(catalog, dict) else catalog
            assert any(row["id"] == pack_id for row in rows), catalog

            detail = await api.ok("GET", f"{PACKS}/{pack_id}")
            assert detail["latestVersion"] == "1.0.0"

            payload = await api.ok(
                "GET", f"{PACKS}/{pack_id}/versions/1.0.0/payload")
            assert payload["manifest"]["platformVersion"]
            assert payload["checksum"] == exported["checksum"]

            preflight = await api.ok("POST", f"{PACKS}/preflight",
                                     json={"packId": pack_id})
            summary = preflight["summary"]
            assert summary["create"] + summary["same"] >= 1, preflight
            assert preflight["list"], preflight
            assert preflight["platformCompatible"] is True

            installed = await api.ok("POST", f"{PACKS}/{pack_id}/install",
                                     json={"mode": "SKIP_EXISTING"})
            assert installed["status"] == "DONE"
            assert installed["summary"]["skipped"] >= 1

            overwritten = await api.ok("POST", f"{PACKS}/{pack_id}/install",
                                       json={"mode": "OVERWRITE"})
            assert overwritten["summary"]["updated"] >= 1

            jobs = await api.ok("GET", f"{PACKS}/jobs")
            job_rows = jobs["list"] if isinstance(jobs, dict) else jobs
            assert len(job_rows) >= 2

            installed_list = await api.ok("GET", f"{PACKS}/installed")
            assert installed_list["total"] >= 1

            overrides = await api.ok("GET", f"{PACKS}/overrides")
            assert "list" in overrides

            await api.fail("POST", f"{PACKS}/{pack_id}/install", code=40007,
                           json={"mode": "BAD_MODE"})
            await api.fail("GET", f"{PACKS}/999999", code=40401)

    run(scenario())


def test_pack_export_blocked_by_health(seeded) -> None:
    """定制分 > 60 时禁止导出配置包（BR-PLT-071）。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            health = await api.ok("GET", "/api/v1/health")
            need = max(1, math.ceil((61 - health["score"]) / 5))
            created: list[int] = []
            try:
                for index in range(need):
                    row = await api.ok("POST", "/api/v1/pay-schemes", json={
                        "code": f"PS{index:04d}X", "name": f"超限方案{index}",
                        "metric": "QTY",
                    })
                    created.append(int(row["id"]))
                latest = await api.ok("GET", "/api/v1/health")
                assert latest["score"] > 60, latest
                assert latest["exportable"] is False
                body = await api.fail("POST", f"{PACKS}/export", code=40014,
                                      json={"code": "OVERFLOW", "name": "超限包"})
                assert "定制健康度" in body["message"], body
            finally:
                for pk in created:
                    await api.ok("DELETE", f"/api/v1/pay-schemes/{pk}")

    run(scenario())
