"""告警通知通路：通道发送测试 + 外部投递日志。

覆盖 `POST /api/v1/notification-channels/{code}/test` 与
`GET /api/v1/notification-deliveries`。测试**不允许真连外网**：
- 通道未启用 → SKIPPED；
- 企业微信已启用但没配 webhookUrl → SKIPPED（根本不发请求）；
- 短信通道没有 provider 实现 → NOT_IMPLEMENTED。
"""

from __future__ import annotations

import pytest

from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract


def test_channel_test_reports_explicit_status(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            # 1) 默认 WECHAT 未启用 → SKIPPED
            skipped = await api.ok("POST", "/api/v1/notification-channels/WECHAT/test")
            assert skipped["code"] == "WECHAT"
            assert skipped["status"] == "SKIPPED"
            assert skipped["error"]

            # 2) 启用但没配 webhookUrl → 仍然 SKIPPED，且不发网络请求
            await api.ok(
                "PUT",
                "/api/v1/notification-channels/WECHAT",
                json={"enabled": True, "config": {"mode": "ROBOT"}},
            )
            no_url = await api.ok("POST", "/api/v1/notification-channels/WECHAT/test")
            assert no_url["status"] == "SKIPPED"
            assert "webhook" in str(no_url["error"]).lower()

            # 3) 短信有启用无实现 → NOT_IMPLEMENTED（不假装成功）
            await api.ok("PUT", "/api/v1/notification-channels/SMS", json={"enabled": True})
            sms = await api.ok("POST", "/api/v1/notification-channels/SMS/test")
            assert sms["status"] == "NOT_IMPLEMENTED"

            # 收尾：恢复默认，避免影响其他用例
            await api.ok("PUT", "/api/v1/notification-channels/WECHAT", json={"enabled": False})
            await api.ok("PUT", "/api/v1/notification-channels/SMS", json={"enabled": False})

    run(scenario())


def test_delivery_log_records_attempts(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.ok("PUT", "/api/v1/notification-channels/SMS", json={"enabled": True})
            await api.ok("POST", "/api/v1/notification-channels/SMS/test")
            await api.ok("PUT", "/api/v1/notification-channels/SMS", json={"enabled": False})

            page = await api.ok("GET", "/api/v1/notification-deliveries", params={"pageSize": 50})
            assert isinstance(page["list"], list)
            assert page["total"] >= 1
            row = page["list"][0]
            for key in ("channel", "event", "eventName", "title", "status", "attempts", "createdAt"):
                assert key in row
            sms_rows = [item for item in page["list"] if item["channel"] == "SMS"]
            assert sms_rows, "测试投递应落一条 SMS 记录"
            assert sms_rows[0]["event"] == "system.test"
            assert sms_rows[0]["status"] == "NOT_IMPLEMENTED"

            # 按通道过滤
            only = await api.ok(
                "GET", "/api/v1/notification-deliveries", params={"channel": "SMS"}
            )
            assert all(item["channel"] == "SMS" for item in only["list"])

    run(scenario())


def test_dispatch_route_writes_inbox(seeded):
    async def scenario():
        async with make_client() as client:
            me = await api_by_role(client, "R1")
            user_id = me.user_id if hasattr(me, "user_id") else None
            payload = {"event": "system.test", "title": "连通性自检", "content": "手动分发"}
            if user_id:
                payload["userIds"] = [user_id]
            result = await me.ok("POST", "/api/v1/notifications/dispatch", json=payload)
            assert result["event"] == "system.test"
            assert "channels" in result

    run(scenario())
