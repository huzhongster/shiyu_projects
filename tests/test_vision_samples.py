# -*- coding: utf-8 -*-
"""视觉训练样本维护接口回归：上传/筛选/统计/批量/编辑/权限/软删恢复/彻底删除。"""
from __future__ import annotations

import hashlib
import io
import json

import pytest

from dao import base as db
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, create_active_user, insert_known_captcha,
    login_and_activate, username,
)


@pytest.fixture(scope="module", autouse=True)
def _db_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{exc}")


def _png(size=(48, 32), color=(200, 20, 30)) -> bytes:
    from PIL import Image  # noqa: PLC0415

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _sign_in(app, name, role="quality"):
    c = SignedTestClient(app)
    resp = login_and_activate(c, name, role=role)
    assert resp.status_code == 200, resp.text
    return c


def _cleanup_batch(batch_id: str) -> None:
    try:
        rows = db.query(
            "SELECT sample_id FROM jac_vision_sample WHERE batch_id=%s", (batch_id,)
        )
        for row in rows:
            sid = str(row["sample_id"])
            db.execute(
                "DELETE FROM jac_vision_blob WHERE owner_type='sample' AND owner_id=%s",
                (sid,),
            )
            db.execute("DELETE FROM jac_vision_sample WHERE sample_id=%s", (sid,))
    except Exception:  # noqa: BLE001
        pass


def test_vision_sample_upload_list_stats_update_batch_and_cleanup(server_module):
    app = server_module.app
    name = username("vsqa")
    c = _sign_in(app, name, role="quality")
    batch = "PYTEST-" + hashlib.sha1(name.encode()).hexdigest()[:10]
    sample_id = ""
    sys_admin = None
    sys_name = username("vssys")
    try:
        img = _png()
        ann = json.dumps([{
            "label": "scratch", "score": 0.9,
            "box": {"x": 2, "y": 2, "width": 10, "height": 8},
        }]).encode("utf-8")
        r = c.post("/api/v1/vision/samples/upload", data={
            "sample_type": "abnormal", "label": "scratch", "batch_id": batch,
        }, files=[
            ("images", ("img1.png", img, "image/png")),
            ("annotations", ("img1.json", ann, "application/json")),
        ])
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["accepted"] == 1 and data["failed"] == 0, data
        sample_id = data["items"][0]["sampleId"]
        assert data["items"][0]["boxCount"] == 1

        # 同图同类型再次上传 → 重复跳过
        r2 = c.post("/api/v1/vision/samples/upload", data={
            "sample_type": "abnormal", "batch_id": batch,
        }, files=[("images", ("img1.png", img, "image/png"))])
        assert r2.status_code == 200, r2.text
        assert r2.json()["data"]["accepted"] == 0
        assert r2.json()["data"]["duplicated"] == 1

        # 列表筛选/分页 + stats/facets
        lst = c.get("/api/v1/vision/samples", params={
            "batch_id": batch, "deleted": "active", "page": 1, "page_size": 20,
        })
        assert lst.status_code == 200, lst.text
        assert lst.json()["meta"]["total"] == 1
        stats = c.get("/api/v1/vision/samples/stats")
        assert stats.status_code == 200, stats.text
        assert stats.json()["data"]["batches"] >= 1
        facets = c.get("/api/v1/vision/samples/facets")
        assert facets.status_code == 200, facets.text
        assert any(x["value"] == batch for x in facets.json()["data"]["batches"])

        # 更新标注为空 -> hasAnnotation 清理，并校验乐观锁
        upd = c.patch(f"/api/v1/vision/samples/{sample_id}", json={
            "version": 1, "label": "updated", "annotationJson": [],
        })
        assert upd.status_code == 200, upd.text
        dto = upd.json()["data"]
        assert dto["label"] == "updated"
        assert dto["hasAnnotation"] is False
        assert dto["boxCount"] == 0
        conflict = c.patch(f"/api/v1/vision/samples/{sample_id}", json={
            "version": 1, "remark": "stale",
        })
        assert conflict.status_code == 409, conflict.text

        # 批量修改 + 批量软删/恢复
        b = c.post("/api/v1/vision/samples/batch", json={
            "action": "update", "sampleIds": [sample_id],
            "sampleType": "normal", "label": "batch-label",
        })
        assert b.status_code == 200, b.text
        assert b.json()["data"]["updated"] == 1
        bd = c.post("/api/v1/vision/samples/batch", json={
            "action": "delete", "sampleIds": [sample_id],
        })
        assert bd.status_code == 200, bd.text
        assert bd.json()["data"]["updated"] == 1
        only_deleted = c.get("/api/v1/vision/samples", params={"batch_id": batch, "deleted": "deleted"})
        assert only_deleted.json()["meta"]["total"] == 1
        br = c.post("/api/v1/vision/samples/batch", json={
            "action": "restore", "sampleIds": [sample_id],
        })
        assert br.status_code == 200, br.text
        assert br.json()["data"]["updated"] == 1

        # 软删后 sysadmin 可彻底删除（vision:write + 管理员角色组合）
        r_del = c.delete(f"/api/v1/vision/samples/{sample_id}")
        assert r_del.status_code == 200, r_del.text
        sys_admin = _sign_in(app, sys_name, role="sysadmin")
        purge = sys_admin.delete(f"/api/v1/vision/samples/{sample_id}", params={"purge": 1})
        assert purge.status_code == 200, purge.text
        assert purge.json()["data"]["purged"] is True
        sample_id = ""
    finally:
        c.close()
        if sys_admin is not None:
            sys_admin.close()
        _cleanup_batch(batch)
        cleanup_user(name)
        cleanup_user(sys_name)


def test_vision_sample_write_requires_vision_permission(server_module):
    app = server_module.app
    name = username("vsup")
    supplier = _sign_in(app, name, role="supplier")
    try:
        r = supplier.post("/api/v1/vision/samples/upload", data={
            "sample_type": "normal",
        }, files=[("images", ("x.png", _png(), "image/png"))])
        assert r.status_code == 403, r.text
        batch = supplier.post("/api/v1/vision/samples/batch", json={
            "action": "delete", "sampleIds": ["VS-none"],
        })
        assert batch.status_code == 403, batch.text
    finally:
        supplier.close()
        cleanup_user(name)
