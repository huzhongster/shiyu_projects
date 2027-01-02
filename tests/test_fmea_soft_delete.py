# -*- coding: utf-8 -*-
"""PFMEA 软删后复用业务键与活跃唯一索引的归档库回归。

**自清理**：测试只使用 ``pytest-fmea-`` 前缀的 fm_id，以及确认无任何归档
记录的 MES 基线 fm_id；结束按 fm_id 精确/按前缀清理事实表、审计、outbox。
"""
from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.slow

PREFIX = "pytest-fmea-"


def _cleanup(base, fm_ids: list[str] | None = None, prefix: str | None = None) -> None:
    """按 fm_id 精确列表或前缀清理三张表；清理失败不掩盖主断言。"""
    if fm_ids:
        for fm_id in fm_ids:
            for table, col in (
                ("jac_fmea_audit", "entity_id"),
                ("jac_fmea_graph_sync", "fm_id"),
                ("jac_pfmea_record", "fm_id"),
            ):
                try:
                    base.execute(
                        f"DELETE FROM {table} WHERE {col} = %s", (fm_id,),
                    )
                except Exception:  # noqa: BLE001
                    pass
    if prefix:
        try:
            base.execute(
                "DELETE FROM jac_fmea_audit WHERE entity_id LIKE %s",
                (prefix + "%",),
            )
            base.execute(
                "DELETE FROM jac_fmea_graph_sync WHERE fm_id LIKE %s",
                (prefix + "%",),
            )
            base.execute(
                "DELETE FROM jac_pfmea_record WHERE fm_id LIKE %s",
                (prefix + "%",),
            )
        except Exception:  # noqa: BLE001
            pass


@pytest.fixture(scope="module")
def fmea_db():
    """确保归档库可达且活跃唯一索引迁移成功；否则 skip/fail 明确。"""
    from dao import base  # noqa: PLC0415
    from db_schema import ensure_active_unique_indexes  # noqa: PLC0415

    try:
        base.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(exc).__name__}: {exc}")

    conn = base.connect(autocommit=True)
    try:
        result = ensure_active_unique_indexes(conn)
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    assert not result.get("failed"), f"活跃唯一索引迁移失败：{result.get('failed')}"

    _cleanup(base, prefix=PREFIX)
    try:
        from core.cache import clear_all  # noqa: PLC0415
        clear_all()
    except Exception:  # noqa: BLE001
        pass
    yield base
    _cleanup(base, prefix=PREFIX)
    try:
        clear_all()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture()
def fid(fmea_db, request):
    """按用例名生成唯一且符合 fm_id 规则的业务键。"""
    name = request.node.name.replace("_", "-")[:32]
    return f"{PREFIX}{name}"


def _payload(mode: str, *, cause: str = "旧原因") -> dict:
    return {
        "failure_mode": mode,
        "process_name": "涂装",
        "equipment_id": "EQ-01",
        "failure_cause": cause,
        "dim_category": "参数层",
        "effect": "旧影响",
        "effect_target": "质量",
        "severity_s": 4,
        "occurrence_o": 3,
        "detection_d": 2,
    }


def _raw_rows(base, fm_id: str) -> list[dict]:
    from dao import base as dao_base  # noqa: PLC0415

    return dao_base.query(
        "SELECT id, fm_id, failure_mode, failure_cause, is_deleted, version "
        "FROM jac_pfmea_record WHERE fm_id = %s ORDER BY id",
        (fm_id,),
    )


def test_soft_delete_then_recreate_same_fm_id_keeps_history(fmea_db, fid) -> None:
    from core.api_errors import ApiError  # noqa: PLC0415
    from dao import base  # noqa: PLC0415
    from services import fmea  # noqa: PLC0415

    first = fmea.create({**_payload("旧模式"), "fm_id": fid}, actor="pytest")
    assert first["id"] == fid and first["mode"] == "旧模式"
    assert first["rpn"] == 24 and first["version"] == 1

    deleted = fmea.delete(fid, actor="pytest")
    assert deleted["deleted"] is True and deleted["isDeleted"] is True
    with pytest.raises(ApiError) as err:
        fmea.get_record(fid)
    assert err.value.http_status == 404

    visible = {r["id"] for r in fmea.list_records()}
    assert fid not in visible
    with_deleted = [
        r for r in fmea.list_records(include_deleted=True) if r["id"] == fid
    ]
    assert len(with_deleted) == 1 and with_deleted[0]["isDeleted"] is True
    assert fid in fmea.deleted_ids()

    second = fmea.create({**_payload("新模式", cause="新原因"), "fm_id": fid}, actor="pytest")
    assert second["id"] == fid and second["mode"] == "新模式"
    assert second["cause"] == "新原因" and second["isDeleted"] is False

    rows = _raw_rows(base, fid)
    assert [(r["failure_mode"], int(r["is_deleted"])) for r in rows] == [
        ("旧模式", 1), ("新模式", 0),
    ]
    assert [r["id"] for r in rows] == sorted(r["id"] for r in rows)

    visible = [r for r in fmea.list_records() if r["id"] == fid]
    assert len(visible) == 1 and visible[0]["mode"] == "新模式"
    assert fid not in fmea.deleted_ids()

    updated = fmea.update(
        fid, {"failure_cause": "已更新原因", "version": 1}, actor="pytest",
    )
    assert updated["cause"] == "已更新原因" and updated["version"] == 2
    with pytest.raises(ApiError) as stale:
        fmea.update(fid, {"failure_cause": "过期写入", "version": 1}, actor="pytest")
    assert stale.value.http_status == 409

    # 历史软删行未被 update 误改
    rows = _raw_rows(base, fid)
    assert rows[0]["failure_cause"] == "旧原因"
    assert rows[1]["failure_cause"] == "已更新原因"

    outbox = base.query(
        "SELECT desired_op, status FROM jac_fmea_graph_sync WHERE fm_id = %s", (fid,),
    )
    assert len(outbox) == 1
    assert outbox[0]["desired_op"] == "upsert" and outbox[0]["status"] == "pending"


def test_second_delete_updates_active_row_and_preserves_deleted_history(fmea_db, fid) -> None:
    from core.api_errors import ApiError  # noqa: PLC0415
    from dao import base  # noqa: PLC0415
    from services import fmea  # noqa: PLC0415

    fmea.create({**_payload("第一版"), "fm_id": fid}, actor="pytest")
    fmea.delete(fid, actor="pytest")
    fmea.create({**_payload("第二版"), "fm_id": fid}, actor="pytest")
    fmea.delete(fid, actor="pytest")

    rows = _raw_rows(base, fid)
    assert [(r["failure_mode"], int(r["is_deleted"])) for r in rows] == [
        ("第一版", 1), ("第二版", 1),
    ]
    assert fid in fmea.deleted_ids()
    with pytest.raises(ApiError) as err:
        fmea.get_record(fid)
    assert err.value.http_status == 404
    latest = fmea.get_record(fid, include_deleted=True)
    assert latest["mode"] == "第二版" and latest["isDeleted"] is True
    listed = [r for r in fmea.list_records(include_deleted=True) if r["id"] == fid]
    assert len(listed) == 1 and listed[0]["mode"] == "第二版"


def test_restore_conflicts_with_active_row_and_allows_deleted_only_history(
    fmea_db, fid,
) -> None:
    from core.api_errors import ApiError  # noqa: PLC0415
    from dao import base  # noqa: PLC0415
    from services import fmea  # noqa: PLC0415

    fmea.create({**_payload("第一版"), "fm_id": fid}, actor="pytest")
    fmea.delete(fid, actor="pytest")
    fmea.create({**_payload("第二版"), "fm_id": fid}, actor="pytest")

    with pytest.raises(ApiError) as err:
        fmea.restore(fid, actor="pytest")
    assert err.value.http_status == 409
    assert fmea.get_record(fid)["mode"] == "第二版"
    assert len(_raw_rows(base, fid)) == 2

    # 删除当前活跃行后，只剩余软删历史，恢复最新一条是允许的
    fmea.delete(fid, actor="pytest")
    restored = fmea.restore(fid, actor="pytest")
    assert restored["restored"] is True
    assert restored["mode"] == "第二版" and restored["isDeleted"] is False
    rows = _raw_rows(base, fid)
    assert [(r["failure_mode"], int(r["is_deleted"])) for r in rows] == [
        ("第一版", 1), ("第二版", 0),
    ]
    assert fmea.get_record(fid)["mode"] == "第二版"


def test_restore_deleted_only_row(fmea_db, fid) -> None:
    from dao import base  # noqa: PLC0415
    from services import fmea  # noqa: PLC0415

    fmea.create({**_payload("可恢复"), "fm_id": fid}, actor="pytest")
    fmea.delete(fid, actor="pytest")
    restored = fmea.restore(fid, actor="pytest")
    assert restored["restored"] is True
    assert restored["mode"] == "可恢复" and restored["version"] == 3
    rows = _raw_rows(base, fid)
    assert len(rows) == 1 and int(rows[0]["is_deleted"]) == 0
    # 再次恢复无软删历史且已活跃：幂等返回 restored=False
    again = fmea.restore(fid, actor="pytest")
    assert again["restored"] is False


def _pick_clean_baseline(base, fmea) -> str | None:
    for raw in fmea._mes_rows():
        fid = str(raw.get("fm_id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_\-]{2,48}", fid):
            continue
        try:
            counts = [
                int(base.scalar(
                    "SELECT COUNT(*) AS n FROM jac_pfmea_record WHERE fm_id = %s",
                    (fid,), default=0,
                ) or 0),
                int(base.scalar(
                    "SELECT COUNT(*) AS n FROM jac_fmea_audit WHERE entity_id = %s",
                    (fid,), default=0,
                ) or 0),
                int(base.scalar(
                    "SELECT COUNT(*) AS n FROM jac_fmea_graph_sync WHERE fm_id = %s",
                    (fid,), default=0,
                ) or 0),
            ]
        except Exception:  # noqa: BLE001
            return None
        if counts == [0, 0, 0]:
            return fid
    return None


def test_mes_baseline_deleted_tombstone_masks_and_can_be_recreated(fmea_db) -> None:
    from core.api_errors import ApiError  # noqa: PLC0415
    from core.cache import clear_all  # noqa: PLC0415
    from services import fmea  # noqa: PLC0415

    fid = _pick_clean_baseline(fmea_db, fmea)
    if not fid:
        pytest.skip("MES 基线为空或所有基线 fm_id 已有归档/审计记录，跳过以免污染真实数据")

    try:
        baseline = fmea.get_record(fid)
        assert baseline["origin"] == "mes" and baseline["isDeleted"] is False
        assert any(r["id"] == fid for r in fmea.list_records())

        deleted = fmea.delete(fid, actor="pytest")
        assert deleted["deleted"] is True and deleted["isDeleted"] is True
        with pytest.raises(ApiError) as err:
            fmea.get_record(fid)
        assert err.value.http_status == 404
        assert all(r["id"] != fid for r in fmea.list_records())
        assert fid in fmea.deleted_ids()
        with_deleted = [
            r for r in fmea.list_records(include_deleted=True) if r["id"] == fid
        ]
        assert len(with_deleted) == 1 and with_deleted[0]["isDeleted"] is True

        recreated = fmea.create({**_payload("覆盖基线"), "fm_id": fid}, actor="pytest")
        assert recreated["origin"] == "manual" and recreated["mode"] == "覆盖基线"
        assert fmea.get_record(fid)["mode"] == "覆盖基线"
        assert any(r["id"] == fid and r["mode"] == "覆盖基线"
                   for r in fmea.list_records())
        assert fid not in fmea.deleted_ids()
    finally:
        _cleanup(fmea_db, fm_ids=[fid])
        clear_all()


def test_db_active_unique_index_allows_deleted_history_but_blocks_two_active(
    fmea_db, fid,
) -> None:
    from core import db_driver  # noqa: PLC0415
    from dao import base  # noqa: PLC0415

    try:
        base.execute(
            "INSERT INTO jac_pfmea_record (fm_id, is_deleted) VALUES (%s, %s)",
            (fid, 1),
        )
        base.execute(
            "INSERT INTO jac_pfmea_record (fm_id, is_deleted) VALUES (%s, %s)",
            (fid, 1),
        )
        assert int(base.scalar(
            "SELECT COUNT(*) AS n FROM jac_pfmea_record WHERE fm_id = %s",
            (fid,), default=0,
        ) or 0) == 2

        base.execute(
            "INSERT INTO jac_pfmea_record (fm_id, is_deleted) VALUES (%s, %s)",
            (fid, 0),
        )
        with pytest.raises(Exception) as exc:
            base.execute(
                "INSERT INTO jac_pfmea_record (fm_id, is_deleted) VALUES (%s, %s)",
                (fid, 0),
            )
        assert db_driver.is_duplicate_key(exc.value), (
            f"重复活跃业务键应触发唯一键冲突，实际异常：{type(exc.value).__name__}: {exc.value}"
        )
        assert int(base.scalar(
            "SELECT COUNT(*) AS n FROM jac_pfmea_record "
            "WHERE fm_id = %s AND is_deleted = 0",
            (fid,), default=0,
        ) or 0) == 1
    finally:
        _cleanup(base, fm_ids=[fid])
        from core.cache import clear_all  # noqa: PLC0415
        clear_all()
