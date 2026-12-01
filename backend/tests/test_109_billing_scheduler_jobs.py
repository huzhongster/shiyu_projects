"""第 109 组 · 进程内定时任务（``app/tasks/scheduler.py``）。

两支任务此前没有任何用例：

* ``close_expired_orders``：把超时未支付的续费订单转 ``CLOSED``；
* ``expiry_notices``：到期前 7/3/1 天给账号主人推站内信，同一到期日同一档位只发一次。

它们不是 HTTP 接口，只能直接 ``await`` 调用；真正容易错的是**开关**语义——
``billing_enabled=False`` 时两支任务都必须立即返回、一行库都不碰。
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.config import get_settings
from tests.conftest import api_of, make_client, run
from tests.factories import uniq
from tests.support import db as tdb


def _day(offset: int) -> str:
    return (dt.date.today() + dt.timedelta(days=offset)).strftime("%Y-%m-%d")


async def _plan(api) -> dict:
    return await api.ok("POST", "/api/v1/billing/admin/plans", json={
        "code": uniq("SJ").upper(),
        "name": "定时任务-套餐",
        "durationDays": 30,
        "priceCents": 990,
        "status": "ON",
    })


async def _account(api, *, expire_in: int) -> dict:
    account = uniq("job_").lower()
    user = await api.ok("POST", "/api/v1/users",
                        json={"account": account, "name": "定时-账号"})
    await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                 json={"expireAt": _day(expire_in)})
    return user


# ============================================================ 开关短路
@pytest.mark.contract
def test_billing_jobs_noop_when_billing_disabled(seeded, monkeypatch):
    """关闭计费后两支任务直接短路，不扫库、不写库。"""

    async def _case() -> None:
        from app.tasks.scheduler import close_expired_orders, expiry_notices

        monkeypatch.setattr(get_settings(), "billing_enabled", False)
        assert await close_expired_orders() == {
            "closed": 0, "skipped": "billing_disabled"}
        notices = await expiry_notices()
        assert notices["sent"] == 0
        assert notices["reason"] == "billing_disabled"

    run(_case())


# ============================================================ 超时关单
@pytest.mark.invariant
def test_close_expired_orders_only_touches_past_due(seeded):
    """只关 ``close_at`` 已过期的 PENDING 单，未过期的原样不动。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _plan(admin)
            stale = await admin.ok("POST", "/api/v1/billing/orders",
                                   json={"planId": plan["id"]})
            fresh = await admin.ok("POST", "/api/v1/billing/orders",
                                   json={"planId": plan["id"]})
            assert stale["status"] == fresh["status"] == "PENDING"

            # 下单时 close_at = now + 30min；把它按回过去，模拟“超时未支付”
            past = dt.datetime.now() - dt.timedelta(minutes=5)
            tdb.fixture_write(
                "UPDATE saas_order SET close_at = ? WHERE order_no = ?",
                (past.strftime("%Y-%m-%d %H:%M:%S.%f"), stale["orderNo"]))

            from app.tasks.scheduler import close_expired_orders
            result = await close_expired_orders()
            assert result["closed"] >= 1

            stale_status = tdb.scalar(
                "SELECT status FROM saas_order WHERE order_no = ?",
                (stale["orderNo"],))
            fresh_status = tdb.scalar(
                "SELECT status FROM saas_order WHERE order_no = ?",
                (fresh["orderNo"],))
            assert stale_status == "CLOSED"
            assert fresh_status == "PENDING"

            # 关单理由写进审计字段，且不能重复关（第二次已不是 PENDING）
            assert "超时" in (tdb.scalar(
                "SELECT cancel_reason FROM saas_order WHERE order_no = ?",
                (stale["orderNo"],)) or "")
            again = await close_expired_orders()
            assert stale["orderNo"] not in (again.get("orderNos") or [])

    run(_case())


# ============================================================ 到期预警
@pytest.mark.invariant
def test_expiry_notice_sent_once_per_expiry_date(seeded):
    """同一到期日同一档位只发一次；改到期日后重新提醒。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            user = await _account(admin, expire_in=3)
            uid = user["id"]

            from app.tasks.scheduler import expiry_notices
            first = await expiry_notices()
            assert first["sent"] >= 1
            assert tdb.count("notification",
                             "user_id = ? AND biz_type = 'account_expiry'",
                             (uid,)) == 1
            assert tdb.count("account_expiry_notice",
                             "user_id = ? AND days_before = 3", (uid,)) == 1
            notice = tdb.fetch_one(
                "SELECT title, level, link FROM notification "
                "WHERE user_id = ? ORDER BY id DESC LIMIT 1", (uid,))
            assert notice["title"] == "账号即将到期"
            # 剩余 <= 3 天升为 WARN（见 ``ExpiryNoticeService.run``）
            assert notice["level"] == "WARN"
            assert notice["link"] == "/billing"

            # 7 天档位在默认配置下根本不会被扫描到，单独见 D-16 用例

            # 再跑一次：同一 (账号, 到期日, 档位) 已发过，不再补发
            await expiry_notices()
            assert tdb.count("notification",
                             "user_id = ? AND biz_type = 'account_expiry'",
                             (uid,)) == 1

            # 续费把到期日推到明天 → 新的档位记录，允许再提醒一次
            await admin.ok("PUT", f"/api/v1/users/{uid}/expire",
                           json={"expireAt": _day(1)})
            await expiry_notices()
            assert tdb.count("notification",
                             "user_id = ? AND biz_type = 'account_expiry'",
                             (uid,)) == 2
            assert tdb.count("account_expiry_notice",
                             "user_id = ? AND days_before = 1", (uid,)) == 1

    run(_case())


# ============================================================ D-16
@pytest.mark.xfail(strict=True, reason=(
    "D-16：ExpiryNoticeService.run 拿 now+N 天（带时刻）去比 expire_at"
    "（当日 23:59:59），7 天档位正好落在窗口外，默认 7,3,1 的第一档永远不发"))
@pytest.mark.invariant
def test_seven_day_notice_slot_is_scanned(seeded):
    """D-16：到期前 7 天的账号应收到第一档提醒。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            user = await _account(admin, expire_in=7)

            from app.tasks.scheduler import expiry_notices
            await expiry_notices()
            assert tdb.count("notification",
                             "user_id = ? AND biz_type = 'account_expiry'",
                             (user["id"],)) == 1

    run(_case())


# ============================================================ 提醒时刻
@pytest.mark.contract
def test_notice_due_hour_gate(seeded, monkeypatch):
    """提醒循环每小时醒一次，但只有过了 ``billing_notice_hour`` 才真正执行。"""

    from app.tasks.scheduler import _notice_due

    monkeypatch.setattr(get_settings(), "billing_notice_hour", 8)
    assert not _notice_due(dt.datetime(2026, 1, 1, 7, 59))
    assert _notice_due(dt.datetime(2026, 1, 1, 8, 0))
    assert _notice_due(dt.datetime(2026, 1, 1, 23, 30))

    # 配成 0 点**不会**生效：``int(settings.billing_notice_hour or 8)`` 里 0 是
    # 假值，被 ``or`` 兜底成 8 点。这是已知配置坑（D-15），这里锁住现状。
    monkeypatch.setattr(get_settings(), "billing_notice_hour", 0)
    assert not _notice_due(dt.datetime(2026, 1, 1, 0, 0))
    assert _notice_due(dt.datetime(2026, 1, 1, 8, 0))


# ============================================================ 启停
@pytest.mark.contract
def test_scheduler_start_and_stop_respect_switches(seeded, monkeypatch):
    """两个开关都开着才起任务；停机要能把任务取消掉。"""

    async def _case() -> None:
        from app.tasks.scheduler import start_scheduler, stop_scheduler

        settings = get_settings()
        monkeypatch.setattr(settings, "billing_scheduler_enabled", False)
        assert await start_scheduler() == []

        monkeypatch.setattr(settings, "billing_scheduler_enabled", True)
        monkeypatch.setattr(settings, "billing_enabled", False)
        assert await start_scheduler() == []

        monkeypatch.setattr(settings, "billing_enabled", True)
        tasks = await start_scheduler()
        assert len(tasks) == 2
        await stop_scheduler(tasks)
        assert all(task.done() for task in tasks)

    run(_case())
