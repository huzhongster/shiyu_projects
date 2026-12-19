#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本体知识管理 API 测试（v2.0 新增 35 端点）
============================================
覆盖：
  1. 实体 CRUD（GET/POST/PUT/DELETE + 404/409/400 校验）
  2. 规则 CRUD（sort_by/order 排序参数、min_rpn、class 别名）
  3. 关系 CRUD（predicate 白名单校验）
  4. PFMEA 溯源只读端点（backward/forward/steps/top/layers/stats/variants）
  5. 文档导入流程（上传/parse 失败/llm-model 前置校验/confirm/jobs）
  6. 快照重建 / 存量种子（rebuild/seed）
  7. /graph?namespace=pfmea 与 /schema pfmea 词汇（只读面 v2.0 变更）

说明：
  - conftest 已全局 mock pymysql.connect/redis，不会产生真实 DB 连接；
  - 本文件对 ontology_control.ontology_repo / ontology_service 的函数做
    monkeypatch（路由通过 repo.xxx / service.xxx 调用，patch 生效）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(PROJECT_ROOT), str(PROJECT_ROOT / "ontology_control")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from routes import ontology_manage_routes  # noqa: E402
from routes import ontology_routes  # noqa: E402


@pytest.fixture()
def client():
    """仅挂载本体层两个路由（管理面 + 只读面），不引入 server.py。"""
    app = FastAPI()
    app.include_router(ontology_manage_routes.router)
    app.include_router(ontology_routes.router)
    return TestClient(app)


# ── 通用 canned 数据 ──

def _entity_row(entity_id="STP-OP010", **kw):
    return {
        "entity_id": entity_id,
        "entity_type": kw.get("entity_type", "step"),
        "name": kw.get("name", "OP010 预装"),
        "name_en": kw.get("name_en"),
        "description": kw.get("description"),
        "properties": kw.get("properties") or {},
        "meta": kw.get("meta") or {},
        "source": kw.get("source", "manual"),
        "status": kw.get("status", "pending"),
        "doc_id": kw.get("doc_id"),
    }


def _rule_row(rule_id="RULE-OP130-01-02", **kw):
    return {
        "rule_id": rule_id,
        "step": kw.get("step", "OP130"),
        "cause_id": kw.get("cause_id", "CAU-OP130-01-02"),
        "cause": kw.get("cause", "焊接电流偏大"),
        "failure_mode_id": kw.get("failure_mode_id", "FM-OP130-01"),
        "failure_mode": kw.get("failure_mode", "焊点熔深不足"),
        "effect_id": kw.get("effect_id"),
        "effect": kw.get("effect", "焊点强度不足"),
        "sev": kw.get("sev", 9), "occ": kw.get("occ", 5), "detect": kw.get("detect", 6),
        "rpn": kw.get("rpn", 270), "class": kw.get("class", "SC"),
        "variants": kw.get("variants") or [], "status": kw.get("status", "confirmed"),
        "doc_id": kw.get("doc_id"),
    }


def _rel_row(rel_id="REL-FM-OP130-01-mappedToDefect-ERR01", **kw):
    return {
        "rel_id": rel_id,
        "source_id": kw.get("source_id", "FM-OP130-01"),
        "target_id": kw.get("target_id", "ERR01"),
        "predicate": kw.get("predicate", "mappedToDefect"),
        "properties": kw.get("properties") or {},
        "status": kw.get("status", "confirmed"),
        "doc_id": kw.get("doc_id"),
    }


# ══════════════════════════════════════════════════════════════
# 1. 实体管理
# ══════════════════════════════════════════════════════════════
class TestEntities:
    def test_list_entities(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_entities",
            lambda **kw: ([_entity_row()], 1),
        )
        r = client.get("/api/ontology/entities?page=1&page_size=20")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1 and body["items"][0]["entity_id"] == "STP-OP010"

    def test_list_entities_invalid_type_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_entities",
            lambda **kw: ([], 0),
        )
        r = client.get("/api/ontology/entities?entity_type=bad_type")
        assert r.status_code == 400
        assert "非法实体类型" in r.json()["detail"]

    def test_get_entity_404(self, client, monkeypatch):
        monkeypatch.setattr("ontology_control.ontology_repo.get_entity", lambda eid: None)
        r = client.get("/api/ontology/entities/STP-XXX")
        assert r.status_code == 404
        assert "不存在" in r.json()["detail"]

    def test_get_entity_ok(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_entity",
            lambda eid: _entity_row(),
        )
        r = client.get("/api/ontology/entities/STP-OP010")
        assert r.status_code == 200
        assert r.json()["entity_type"] == "step"

    def test_create_entity_ok(self, client, monkeypatch):
        def _fake_create(payload):
            return {"success": True, "entity_id": payload["entity_id"]}
        monkeypatch.setattr("ontology_control.ontology_repo.create_entity", _fake_create)
        r = client.post("/api/ontology/entities", json={
            "entity_id": "STP-OP010",
            "entity_type": "step",
            "name": "OP010 预装",
            "status": "pending",
        })
        assert r.status_code == 200
        assert r.json()["success"] is True

    def test_create_entity_missing_fields_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_entity",
            lambda p: {"success": True, "entity_id": p["entity_id"]},
        )
        r = client.post("/api/ontology/entities", json={"entity_type": "step"})
        assert r.status_code == 400
        assert "必填" in r.json()["detail"]

    def test_create_entity_conflict_409(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_entity",
            lambda p: {"success": False, "error": "实体 ID 已存在: STP-OP010"},
        )
        r = client.post("/api/ontology/entities", json={
            "entity_id": "STP-OP010",
            "entity_type": "step",
            "name": "OP010",
        })
        assert r.status_code == 409
        assert "已存在" in r.json()["detail"]

    def test_update_entity_404(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.update_entity",
            lambda eid, body: {"success": False, "error": f"实体 {eid} 不存在"},
        )
        r = client.put("/api/ontology/entities/STP-XXX", json={"name": "改名"})
        assert r.status_code == 404

    def test_delete_entity_returns_refs(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.delete_entity",
            lambda eid: {
                "success": True,
                "deleted": eid,
                "referenced_by_rules": ["RULE-OP130-01-02"],
                "referenced_by_relationships": [],
            },
        )
        r = client.delete("/api/ontology/entities/CAU-OP130-01-02")
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["referenced_by_rules"] == ["RULE-OP130-01-02"]


# ══════════════════════════════════════════════════════════════
# 2. 规则管理
# ══════════════════════════════════════════════════════════════
class TestRules:
    def test_list_rules_sort_params(self, client, monkeypatch):
        captured = {}

        def _fake(**kw):
            captured.update(kw)
            return ([_rule_row()], 1)
        monkeypatch.setattr("ontology_control.ontology_repo.list_rules", _fake)
        r = client.get(
            "/api/ontology/rules?sort_by=rpn&order=desc&min_rpn=200&class=SC&step=OP130"
        )
        assert r.status_code == 200
        assert r.json()["total"] == 1
        # sort_by/order 透传到 repo
        assert captured["sort_by"] == "rpn"
        assert captured["order"] == "desc"
        assert captured["min_rpn"] == 200

    def test_list_rules_invalid_sort_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_rules", lambda **kw: ([], 0)
        )
        # sort_by 由 FastAPI Query pattern 校验（白名单正则），非法值 → 422
        r = client.get("/api/ontology/rules?sort_by=hacked")
        assert r.status_code == 422

    def test_create_rule_ok(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_rule",
            lambda p: {"success": True, "rule_id": p["rule_id"], "rpn": p.get("rpn")},
        )
        r = client.post("/api/ontology/rules", json={
            "rule_id": "RULE-OP130-01-02",
            "step": "OP130",
            "cause_id": "CAU-OP130-01-02",
            "failure_mode_id": "FM-OP130-01",
            "sev": 9, "occ": 5, "detect": 6,
        })
        assert r.status_code == 200
        assert r.json()["success"] is True

    def test_create_rule_missing_id_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_rule",
            lambda p: {"success": True, "rule_id": "x"},
        )
        r = client.post("/api/ontology/rules", json={"step": "OP130"})
        assert r.status_code == 400

    def test_delete_rule_404(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.delete_rule",
            lambda rid: {"success": False, "error": f"规则 {rid} 不存在"},
        )
        r = client.delete("/api/ontology/rules/RULE-NOPE")
        assert r.status_code == 404


# ══════════════════════════════════════════════════════════════
# 3. 关系管理
# ══════════════════════════════════════════════════════════════
class TestRelationships:
    def test_list_relationships_filter(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_relationships",
            lambda **kw: ([_rel_row()], 1),
        )
        r = client.get("/api/ontology/relationships?predicate=occursAt")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_list_relationships_invalid_predicate_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_relationships", lambda **kw: ([], 0)
        )
        r = client.get("/api/ontology/relationships?predicate=evil")
        assert r.status_code == 400
        assert "非法谓词" in r.json()["detail"]

    def test_create_relationship_ok(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_relationship",
            lambda p: {"success": True, "rel_id": p["rel_id"]},
        )
        r = client.post("/api/ontology/relationships", json={
            "rel_id": "REL-1",
            "source_id": "FM-OP130-01",
            "target_id": "ERR01",
            "predicate": "mappedToDefect",
        })
        assert r.status_code == 200
        assert r.json()["success"] is True

    def test_create_relationship_409(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_relationship",
            lambda p: {"success": False, "error": "关系已存在"},
        )
        r = client.post("/api/ontology/relationships", json={
            "source_id": "FM-OP130-01",
            "target_id": "ERR01",
            "predicate": "mappedToDefect",
        })
        assert r.status_code == 409


# ══════════════════════════════════════════════════════════════
# 4. PFMEA 溯源只读端点
# ══════════════════════════════════════════════════════════════
class TestPfmeaQueries:
    @pytest.fixture(autouse=True)
    def _patch_query(self, monkeypatch):
        """query_pfmea 打桩，避免依赖磁盘快照。"""
        def _fake(kind, keyword="", step="", layer="", n=10, variants=None):
            return {
                "kind": kind,
                "keyword": keyword,
                "step": step,
                "layer": layer,
                "n": n,
                "variants": variants,
                "count": 1,
                "items": [{"id": "RULE-1", "cause": "焊接电流偏大"}],
            }
        monkeypatch.setattr(
            "ontology_control.ontology_service.query_pfmea", _fake
        )

    def test_backward_requires_keyword(self, client):
        r = client.get("/api/ontology/pfmea/backward")
        assert r.status_code == 422

    def test_backward_ok(self, client):
        r = client.get("/api/ontology/pfmea/backward?keyword=ERR01&variants=2nd_40IB")
        assert r.status_code == 200
        body = r.json()
        assert body["kind"] == "backward"
        assert body["variants"] == ["2nd_40IB"]
        assert body["count"] == 1

    def test_forward_ok(self, client):
        r = client.get("/api/ontology/pfmea/forward?keyword=焊接参数&limit=5")
        assert r.status_code == 200
        assert r.json()["kind"] == "forward"

    def test_by_step_ok(self, client):
        r = client.get("/api/ontology/pfmea/steps/OP130")
        assert r.status_code == 200
        assert r.json()["step"] == "OP130"

    def test_top_ok(self, client):
        r = client.get("/api/ontology/pfmea/top?n=5")
        assert r.status_code == 200
        assert r.json()["n"] == 5

    def test_layers_with_layer(self, client):
        r = client.get("/api/ontology/pfmea/layers?layer=参数层")
        assert r.status_code == 200
        assert r.json()["layer"] == "参数层"

    def test_layers_without_layer_returns_stats(self, client):
        r = client.get("/api/ontology/pfmea/layers")
        assert r.status_code == 200
        assert r.json()["kind"] == "stats"

    def test_stats(self, client):
        r = client.get("/api/ontology/pfmea/stats")
        assert r.status_code == 200

    def test_steps(self, client):
        r = client.get("/api/ontology/pfmea/steps")
        assert r.status_code == 200

    def test_variants(self, client):
        r = client.get("/api/ontology/pfmea/variants")
        assert r.status_code == 200


# ══════════════════════════════════════════════════════════════
# 5. 文档导入流程
# ══════════════════════════════════════════════════════════════
_DOC = {
    "doc_id": "doc-123",
    "file_name": "Rev_A_Updated_20170111.xls",
    "file_path": "data/ontology_imports/doc-123.xls",
    "file_type": "xls",
    "status": "uploaded",
    "draft": None,
    "ai_modeling": None,
    "error": None,
}


class TestImportFlow:
    def test_upload_rejects_bad_extension(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_document",
            lambda p: {"success": True, "doc_id": p["doc_id"]},
        )
        r = client.post(
            "/api/ontology/import/documents",
            files={"file": ("evil.txt", b"not excel", "text/plain")},
        )
        assert r.status_code == 400
        assert "仅支持" in r.json()["detail"]

    def test_upload_ok(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_document",
            lambda p: {"success": True, "doc_id": p["doc_id"]},
        )
        r = client.post(
            "/api/ontology/import/documents",
            files={"file": ("Rev_A_Updated_20170111.xls", b"\xd0\xcf\x11\xe0", "application/vnd.ms-excel")},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["status"] == "uploaded"
        assert body["next"][0].endswith("/parse")

    def test_parse_doc_404(self, client, monkeypatch):
        monkeypatch.setattr("ontology_control.ontology_repo.get_document", lambda did: None)
        r = client.post("/api/ontology/import/documents/doc-nope/parse")
        assert r.status_code == 404

    def test_parse_value_error_400(self, client, monkeypatch):
        doc = dict(_DOC)
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_job", lambda p: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.finish_job", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.update_document", lambda *a, **k: None
        )

        def _boom(path):
            raise ValueError("无法解析文件")
        monkeypatch.setattr(
            "ontology_control.ontology_service.parse_document_file", _boom
        )
        r = client.post("/api/ontology/import/documents/doc-123/parse")
        assert r.status_code == 400
        assert "无法解析" in r.json()["detail"]

    def test_parse_ok(self, client, monkeypatch):
        doc = dict(_DOC)
        kb = {
            "steps": ["OP010", "OP130"],
            "variants": ["2nd_40IB"],
            "failureModes": [{"id": "FM-OP130-01"}],
            "causes": [{"id": "CAU-1"}],
            "rules": [{"rule_id": "RULE-1"}],
        }
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_job", lambda p: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.finish_job", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.update_document", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.parse_document_file",
            lambda path: kb,
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.draft_summary",
            lambda draft: {"steps": len(draft["steps"])},
        )
        r = client.post("/api/ontology/import/documents/doc-123/parse")
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["status"] == "drafted"
        assert body["summary"] == {"steps": 2}

    def test_llm_model_requires_draft(self, client, monkeypatch):
        doc = dict(_DOC)  # draft=None
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        r = client.post("/api/ontology/import/documents/doc-123/llm-model")
        assert r.status_code == 400
        assert "parse" in r.json()["detail"]

    def test_llm_model_ok_async(self, client, monkeypatch):
        doc = dict(_DOC, draft={"failureModes": [], "causes": [], "rules": []})
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_job", lambda p: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.update_document", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.finish_job", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.build_llm_modeling_suggestions",
            lambda draft: {
                "summary": "建议",
                "entityMappings": [{"id": "FM-1", "reason": "r"}],
                "relationshipSuggestions": [],
                "classificationFixes": [],
            },
        )
        r = client.post("/api/ontology/import/documents/doc-123/llm-model")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "running"
        assert body["poll"].startswith("GET /api/ontology/import/documents/")

    def test_model_preview_requires_draft(self, client, monkeypatch):
        doc = dict(_DOC)
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        r = client.get("/api/ontology/import/documents/doc-123/model-preview")
        assert r.status_code == 400

    def test_model_preview_ok(self, client, monkeypatch):
        doc = dict(
            _DOC,
            status="ai_drafted",
            draft={
                "failureModes": [{"id": "FM-1", "step": "OP130", "name": "熔深不足",
                                  "mappedDefect": "ERR01", "class": "SC", "rpn": 270}],
                "causes": [{"id": "CAU-1", "name": "电流偏大", "layerZh": "参数层"}],
                "rules": [{"rule_id": "RULE-1"}],
            },
            ai_modeling={"summary": "建议"},
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.draft_summary",
            lambda draft: {"failureModes": 1},
        )
        r = client.get("/api/ontology/import/documents/doc-123/model-preview")
        assert r.status_code == 200
        body = r.json()
        assert body["preview"]["failureModes"][0]["mappedDefect"] == "ERR01"
        assert body["ai_modeling"]["summary"] == "建议"

    def test_confirm_ok(self, client, monkeypatch):
        doc = dict(_DOC, status="ai_drafted", draft={"rules": []})
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.create_job", lambda p: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.update_document", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.finish_job", lambda *a, **k: None
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.confirm_to_db",
            lambda draft, ai_modeling=None: {
                "success": True, "entities": 44, "rules": 59, "relationships": 3,
            },
        )
        monkeypatch.setattr(
            "ontology_control.ontology_service.rebuild_snapshots",
            lambda: {"success": True, "written": ["json", "jsonld"], "stats": {}},
        )
        r = client.post("/api/ontology/import/documents/doc-123/confirm")
        assert r.status_code == 200
        body = r.json()
        assert body["success"] is True
        assert body["result"]["rules"] == 59
        assert body["rebuild"]["success"] is True

    def test_confirm_requires_draft(self, client, monkeypatch):
        doc = dict(_DOC)
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: doc
        )
        r = client.post("/api/ontology/import/documents/doc-123/confirm")
        assert r.status_code == 400

    def test_documents_list(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_documents", lambda **kw: ([_DOC], 1)
        )
        r = client.get("/api/ontology/import/documents?status=uploaded")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_document_detail_404(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: None
        )
        r = client.get("/api/ontology/import/documents/doc-nope")
        assert r.status_code == 404

    def test_delete_document_404(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: None
        )
        r = client.delete("/api/ontology/import/documents/doc-nope")
        assert r.status_code == 404

    def test_delete_document_ok(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.get_document", lambda did: dict(_DOC)
        )
        monkeypatch.setattr(
            "ontology_control.ontology_repo.delete_document",
            lambda did: {"success": True, "deleted": did},
        )
        r = client.delete("/api/ontology/import/documents/doc-123")
        assert r.status_code == 200
        assert r.json()["success"] is True

    def test_jobs_list(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_jobs",
            lambda **kw: ([{"job_id": "j1", "job_type": "parse", "status": "success"}], 1),
        )
        r = client.get("/api/ontology/import/jobs?job_type=parse&status=success")
        assert r.status_code == 200
        assert r.json()["total"] == 1

    def test_jobs_invalid_type_400(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_repo.list_jobs", lambda **kw: ([], 0)
        )
        r = client.get("/api/ontology/import/jobs?job_type=hacked")
        assert r.status_code == 400

    def test_job_detail_404(self, client, monkeypatch):
        monkeypatch.setattr("ontology_control.ontology_repo.get_job", lambda jid: None)
        r = client.get("/api/ontology/import/jobs/job-nope")
        assert r.status_code == 404


# ══════════════════════════════════════════════════════════════
# 6. 快照重建 / 存量种子
# ══════════════════════════════════════════════════════════════
class TestMaintenance:
    def test_rebuild(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_service.rebuild_snapshots",
            lambda: {"success": True, "source": "confirmed_doc",
                     "written": ["data/pfmea_knowledge.json"], "stats": {"rules": 59}},
        )
        r = client.post("/api/ontology/rebuild")
        assert r.status_code == 200
        assert r.json()["success"] is True

    def test_seed(self, client, monkeypatch):
        monkeypatch.setattr(
            "ontology_control.ontology_service.seed_from_json",
            lambda path=None: {
                "success": True, "source": "skills/ontology/data/pfmea_knowledge.json",
                "entities": 200, "rules": 59, "relationships": 3,
            },
        )
        r = client.post("/api/ontology/seed")
        assert r.status_code == 200
        assert r.json()["entities"] == 200


# ══════════════════════════════════════════════════════════════
# 7. 只读面 v2.0 变更（graph namespace / schema pfmea）
# ══════════════════════════════════════════════════════════════
class TestReadOnlyV2:
    def test_schema_has_pfmea(self, client):
        r = client.get("/api/ontology/schema")
        assert r.status_code == 200
        body = r.json()
        assert "pfmea" in body
        assert "classes" in body["pfmea"]
        assert "FailureMode" in body["pfmea"]["classes"]
        assert "causes" in body["pfmea"]["properties"]

    def test_graph_namespace_pfmea(self, client):
        r = client.get("/api/ontology/graph?namespace=pfmea")
        assert r.status_code == 200
        body = r.json()
        assert body["namespaces"] == ["pfmea"]
        assert "graph" in body

    def test_graph_namespace_default_seat(self, client):
        r = client.get("/api/ontology/graph")
        assert r.status_code == 200
        body = r.json()
        assert body["namespaces"] == ["seat"]
        assert "stats" in body

    def test_graph_namespace_invalid_400(self, client):
        r = client.get("/api/ontology/graph?namespace=hacked")
        assert r.status_code in (400, 422)
