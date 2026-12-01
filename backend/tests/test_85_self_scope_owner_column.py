"""数据范围 SELF 的收窄列回归（D-04）。

背景：``BaseRepository._apply_scope`` 早期把 ``SELF`` 数据范围一律翻译成
``created_by IN (userIds)``。对报工单来说，``created_by`` 是「谁把这条记录录进系统」，
而业务归属是「谁干的活」（``reporter_user_id``）——导入、班组长代录、迁移脚本写进来的
单据 ``created_by`` 常常是别人或 NULL，于是车间工人登录后看到的是「暂无报工记录」。

本用例把这条不变量固化成断言：**created_by 不是本人，只要回报人是本人，本人必须看得见**。
"""

from __future__ import annotations

import sqlite3

import pytest

from app.core.config import get_settings
from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support import db as tdb


def _test_db_path() -> str:
    """测试库文件路径（conftest 用 sqlite+aiosqlite:/// 指向临时库）。"""
    url = get_settings().database_url
    return url.split("///", 1)[1] if "///" in url else url


def _patch_created_by(report_id: int) -> None:
    """模拟导入/代录：把 created_by 抹掉（业务上仍属于回报人本人）。"""
    conn = sqlite3.connect(_test_db_path(), timeout=30)
    try:
        conn.execute("UPDATE work_report SET created_by = NULL WHERE id = ?", (report_id,))
        conn.commit()
    finally:
        conn.close()


@pytest.mark.permission
@pytest.mark.invariant
def test_self_scope_uses_reporter_not_created_by() -> None:
    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_of(client, "worker", "Aa123456")
            qc = await api_of(client, "qc", "Aa123456")
            employee_id = f.seed_id("employee", "E001")
            _order, task = await f.make_running_task(
                admin, plan_qty=10, assignee_id=employee_id
            )
            report = await f.make_report(
                worker, task["id"], reporterId=employee_id, goodQty=2
            )
            report_id = int(report["id"])

            baseline = await worker.ok(
                "GET", "/api/v1/work-reports", params={"page": 1, "pageSize": 50}
            )
            assert report_id in [int(x["id"]) for x in baseline["list"]]

            # created_by 被抹掉之后，本人仍然必须看得见自己的报工
            _patch_created_by(report_id)
            mine = await worker.ok(
                "GET", "/api/v1/work-reports", params={"page": 1, "pageSize": 50}
            )
            assert report_id in [int(x["id"]) for x in mine["list"]], (
                "SELF 数据范围按 created_by 收窄会把导入/代录的报工从本人列表里丢掉"
            )

            # 隔离性不变：别的 SELF 角色看不到
            other = await qc.ok(
                "GET", "/api/v1/work-reports", params={"page": 1, "pageSize": 50}
            )
            assert report_id not in [int(x["id"]) for x in other["list"]]

            # 管理员不受数据范围影响
            everything = await admin.ok(
                "GET", "/api/v1/work-reports", params={"page": 1, "pageSize": 50}
            )
            assert report_id in [int(x["id"]) for x in everything["list"]]

            # 库内事实：行还在，只是创建人未知
            row = tdb.fetch_one(
                "SELECT created_by, reporter_user_id FROM work_report WHERE id = ?",
                (report_id,),
            )
            assert row is not None and row["created_by"] is None
            assert row["reporter_user_id"] is not None

    run(_case())


@pytest.mark.contract
def test_report_repo_declares_reporter_scope_column() -> None:
    """收窄列必须显式声明，避免以后有人把它改回 created_by。"""
    from app.repositories.production_repo import ReportRepo

    assert ReportRepo.scope_user_column == "reporter_user_id"
