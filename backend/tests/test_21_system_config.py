"""系统配置：工厂信息、功能开关、通知规则、用户 IP 策略、初始化进度。"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract


def test_tenant_overview_and_update(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/tenant")
            assert data["code"] == "F001"
            assert data["name"]
            assert "timezone" in data
            assert isinstance(data["features"], list)
            assert data["features"], "种子应写入功能开关"
            codes = {row["featureCode"] for row in data["features"]}
            assert {"USER_ACCOUNT", "SMS"} <= codes
            sub = data["subscription"]
            assert sub is not None and sub["planCode"]
            assert isinstance(data["remainingDays"], int)

            updated = await api.ok("PUT", "/api/v1/tenant",
                                   json={"industry": "测试行业", "contactName": "王厂长"})
            assert updated["industry"] == "测试行业"
            assert updated["contactName"] == "王厂长"
            # 未提交的字段保持不变
            assert updated["name"] == data["name"]

            reread = await api.ok("GET", "/api/v1/tenant")
            assert reread["industry"] == "测试行业"

    run(scenario())


def test_tenant_features_toggle(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            listed = await api.ok("GET", "/api/v1/tenant/features")
            assert listed["total"] == len(listed["list"])
            assert all("featureCode" in row for row in listed["list"])

            toggled = await api.ok("PUT", "/api/v1/tenant/features/PURCHASE",
                                   json={"enabled": True, "quota": 10, "used": 2})
            assert toggled["featureCode"] == "PURCHASE"
            assert toggled["enabled"] is True
            assert int(toggled["quota"]) == 10

            again = await api.ok("GET", "/api/v1/tenant/features")
            row = next(item for item in again["list"] if item["featureCode"] == "PURCHASE")
            assert row["enabled"] is True

            await api.ok("PUT", "/api/v1/tenant/features/PURCHASE",
                         json={"enabled": False})

    run(scenario())


def test_notification_rule_crud(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            listed = await api.ok("GET", "/api/v1/notification-rules")
            assert listed["total"] >= 1, "种子应写入通知规则"

            code = f.uniq("NR")
            created = await api.ok("POST", "/api/v1/notification-rules", json={
                "code": code, "name": "测试规则", "event": "work_order.created",
                "channel": "INBOX", "receivers": {"roles": ["R1"], "users": []},
                "enabled": True,
            })
            assert created["code"] == code
            assert created["enabled"] is True

            await api.fail("POST", "/api/v1/notification-rules", code=40016, json={
                "code": code, "name": "重复", "event": "x", "channel": "SMS",
            })

            updated = await api.ok(
                "PUT", f"/api/v1/notification-rules/{created['id']}",
                json={"enabled": False, "name": "测试规则-改"},
            )
            assert updated["enabled"] is False
            assert updated["name"] == "测试规则-改"

            filtered = await api.ok("GET", "/api/v1/notification-rules",
                                    params={"channel": "INBOX", "event": "work_order.created"})
            assert any(row["code"] == code for row in filtered["list"])

            await api.ok("DELETE", f"/api/v1/notification-rules/{created['id']}")

    run(scenario())


def test_user_ip_policy_crud(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            users = await api.ok("GET", "/api/v1/users", params={"pageSize": 1})
            user_id = users["list"][0]["id"]

            created = await api.ok("POST", "/api/v1/user-ip-policies", json={
                "userId": user_id, "bindIps": ["192.168.1.20"], "enabled": True,
            })
            assert int(created["userId"]) == int(user_id)
            assert created["bindIps"] == ["192.168.1.20"]

            listed = await api.ok("GET", "/api/v1/user-ip-policies",
                                  params={"userId": user_id})
            assert any(row["id"] == created["id"] for row in listed["list"])

            await api.ok("DELETE", f"/api/v1/user-ip-policies/{created['id']}")
            after = await api.ok("GET", "/api/v1/user-ip-policies",
                                 params={"userId": user_id})
            assert all(row["id"] != created["id"] for row in after["list"])

    run(scenario())


def test_init_status_aggregation(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/init-status")
            assert data["totalCount"] == len(data["steps"]) == 8
            assert 0 <= data["percent"] <= 100
            keys = {step["key"] for step in data["steps"]}
            assert {"factory", "dept", "user", "role", "notify"} <= keys
            for step in data["steps"]:
                assert isinstance(step["done"], bool)
                assert step["link"].startswith("/")

    run(scenario())


def test_tenant_requires_permission(seeded):
    async def scenario():
        async with make_client() as client:
            # R3（车间工人）没有 system:view
            api = await api_by_role(client, "R3")
            await api.fail("GET", "/api/v1/tenant", code=40302)

    run(scenario())


def test_notification_channels_config(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            listed = await api.ok("GET", "/api/v1/notification-channels")
            assert listed["total"] == len(listed["list"]) == 4
            codes = [row["code"] for row in listed["list"]]
            assert codes == ["INBOX", "WECHAT", "SMS", "EMAIL"]
            for row in listed["list"]:
                assert isinstance(row["config"], dict)
                assert isinstance(row["required"], list)
                assert isinstance(row["configured"], bool)

            saved = await api.ok("PUT", "/api/v1/notification-channels/EMAIL", json={
                "enabled": True,
                "provider": "SMTP",
                "config": {
                    "smtpHost": "smtp.example.com",
                    "smtpPort": "465",
                    "fromAddr": "mes@example.com",
                    "password": "P@ssw0rd",
                },
            })
            assert saved["enabled"] is True
            assert saved["configured"] is True
            assert saved["config"]["smtpHost"] == "smtp.example.com"
            # 敏感字段不回显明文
            assert saved["config"]["password"] == "******"

            # 提交掩码值表示不修改密码
            again = await api.ok("PUT", "/api/v1/notification-channels/EMAIL", json={
                "config": {"password": "******", "fromName": "工厂通知"},
            })
            assert again["config"]["password"] == "******"
            assert again["config"]["fromName"] == "工厂通知"

            # 清空字段会被移除
            cleared = await api.ok("PUT", "/api/v1/notification-channels/WECHAT", json={
                "config": {"corpId": "", "agentId": "1000002", "secret": "S3cret"},
            })
            assert "corpId" not in cleared["config"]
            assert cleared["config"]["agentId"] == "1000002"
            assert cleared["config"]["secret"] == "******"

            await api.ok("PUT", "/api/v1/notification-channels/EMAIL",
                         json={"enabled": False})
            await api.ok("PUT", "/api/v1/notification-channels/WECHAT",
                         json={"config": {"agentId": "", "secret": ""}})

    run(scenario())


def test_notification_quiet_setting(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/notification-setting")
            assert set(data) >= {"enabled", "startTime", "endTime", "channels"}
            assert isinstance(data["enabled"], bool)

            saved = await api.ok("PUT", "/api/v1/notification-setting", json={
                "enabled": True, "startTime": "21:30", "endTime": "06:30",
                "channels": ["SMS", "EMAIL"],
            })
            assert saved["enabled"] is True
            assert saved["startTime"] == "21:30"
            assert saved["endTime"] == "06:30"
            assert saved["channels"] == ["SMS", "EMAIL"]

            reread = await api.ok("GET", "/api/v1/notification-setting")
            assert reread["startTime"] == "21:30"
            assert reread["channels"] == ["SMS", "EMAIL"]

            # 复原默认
            await api.ok("PUT", "/api/v1/notification-setting", json={
                "startTime": "22:00", "endTime": "07:00",
                "channels": ["WECHAT", "SMS", "EMAIL"],
            })

    run(scenario())


def test_notification_channel_requires_permission(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            await api.fail("GET", "/api/v1/notification-channels", code=40302)

    run(scenario())
