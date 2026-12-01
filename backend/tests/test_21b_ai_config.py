"""SYS-12 大模型接入配置：加密入库、掩码回显、连通性分阶段诊断。

不变量：

1. 明文密钥**永不出现在**任何响应体与审计载荷中；
2. 提交 ``******`` 表示「保持不变」，不会覆盖已存密钥；
3. 出站探测一律返回 ``200 + ok/stage``，连不上不是 500；
4. 仅当测试目标与库中配置一致时才回写 ``last_test_*``（不含草稿误报）。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterator

import httpx
import pytest

from app.core.secrets import decrypt_secret
from tests.conftest import api_by_role, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

BASE = "/api/v1/ai-config"

#: 用例里写入的假密钥，用于断言「明文不落库、不回显」
FAKE_KEY = "sk-blacklake-test-0000-wxyz"


@contextlib.contextmanager
def mock_upstream(handler: Callable[[httpx.Request], httpx.Response]) -> Iterator[None]:
    """把服务层的出站传输替换为 MockTransport。"""
    from app.services import ai_config_service as svc

    previous = svc.HTTP_TRANSPORT
    svc.HTTP_TRANSPORT = httpx.MockTransport(handler)
    try:
        yield
    finally:
        svc.HTTP_TRANSPORT = previous


def _cipher() -> str:
    value = tdb.scalar("SELECT api_key_cipher FROM ai_model_config ORDER BY id DESC LIMIT 1")
    assert value, "库内应存在密文"
    return str(value)


def test_empty_state_and_provider_presets(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", BASE)
            assert data["apiKeySet"] is False
            assert data["apiKeyMasked"] == ""
            assert data["configured"] is False
            assert data["enabled"] is False
            assert data["cryptoAvailable"] is True
            assert "apiKeyCipher" not in data and "apiKey" not in data
            presets = {row["code"]: row for row in data["providers"]}
            assert {"deepseek", "qwen", "kimi", "openai", "ollama", "custom"} <= set(presets)
            assert presets["deepseek"]["baseUrl"].startswith("https://api.deepseek.com")
            assert presets["deepseek"]["defaultModel"] == "deepseek-chat"
            assert presets["ollama"]["keyRequired"] is False
            assert set(data["stageLabels"]) >= {"validate", "connect", "auth", "ok"}

    run(scenario())


def test_save_encrypts_secret_and_masks_response(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("PUT", BASE, json={
                "provider": "deepseek",
                "baseUrl": "https://api.deepseek.com/v1/",
                "model": "deepseek-chat",
                "apiKey": FAKE_KEY,
                "enabled": True,
            })
            assert data["provider"] == "deepseek"
            assert data["providerName"] == "DeepSeek"
            assert data["baseUrl"] == "https://api.deepseek.com/v1", "应去掉结尾斜杠"
            assert data["apiKeySet"] is True
            assert data["apiKeyMasked"] == "******"
            assert data["apiKeyHint"] == "wxyz"
            assert data["configured"] is True and data["enabled"] is True
            assert FAKE_KEY not in json.dumps(data, ensure_ascii=False)

            cipher = _cipher()
            assert cipher.startswith("enc:v1:")
            assert FAKE_KEY not in cipher
            assert decrypt_secret(cipher) == FAKE_KEY, "密文应可被服务端还原"
            assert tdb.scalar("SELECT COUNT(*) FROM ai_model_config") == 1, "一租户只允许一条"

            # 列表/详情接口都不回显明文
            again = await api.ok("GET", BASE)
            assert FAKE_KEY not in json.dumps(again, ensure_ascii=False)
            audit = tdb.fetch_one(
                "SELECT payload FROM audit_log WHERE action = 'AI_CONFIG_SAVE' "
                "ORDER BY id DESC LIMIT 1"
            )
            assert audit is not None, "保存应写审计日志"
            assert FAKE_KEY not in str(audit["payload"])

    run(scenario())


def test_masked_key_keeps_stored_secret(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            before = _cipher()
            data = await api.ok("PUT", BASE, json={
                "provider": "deepseek",
                "baseUrl": "https://api.deepseek.com/v1",
                "model": "deepseek-chat",
                "apiKey": "******",
                "temperature": 0.7,
                "maxTokens": 2048,
                "timeoutSec": 45,
                "enabled": True,
            })
            assert _cipher() == before, "掩码提交不应改写密钥"
            assert data["apiKeyHint"] == "wxyz"
            assert data["temperature"] == 0.7
            assert data["maxTokens"] == 2048
            assert data["timeoutSec"] == 45

            resolved = await api.ok("GET", f"{BASE}/resolve")
            assert resolved["configured"] is True and resolved["enabled"] is True
            assert "apiKey" not in resolved, "resolve 只回调用参数，不含密钥"
            assert FAKE_KEY not in json.dumps(resolved, ensure_ascii=False)

    run(scenario())


def test_save_validation(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            # 启用前必须有模型
            await api.fail("PUT", BASE, 40001, json={
                "provider": "deepseek", "baseUrl": "https://api.deepseek.com/v1",
                "model": "", "apiKey": "******", "enabled": True,
            })
            # 协议不支持
            await api.fail("PUT", BASE, 40001, json={
                "provider": "deepseek", "baseUrl": "api.deepseek.com",
                "model": "deepseek-chat", "apiKey": "******",
            })
            # 数值越界
            await api.fail("PUT", BASE, 40001, json={
                "provider": "deepseek", "baseUrl": "https://api.deepseek.com/v1",
                "model": "deepseek-chat", "apiKey": "******", "temperature": 9,
            })
            # 失败不应污染已存配置
            still = await api.ok("GET", BASE)
            assert still["model"] == "deepseek-chat" and still["enabled"] is True

    run(scenario())


def test_connectivity_ok_via_models(seeded):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        assert request.headers["Authorization"] == f"Bearer {FAKE_KEY}"
        return httpx.Response(200, json={
            "object": "list",
            "data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}],
        })

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            with mock_upstream(handler):
                data = await api.ok("POST", f"{BASE}/test", json={
                    "provider": "deepseek",
                    "baseUrl": "https://api.deepseek.com/v1",
                    "model": "deepseek-chat",
                    "apiKey": "******",
                })
            assert data["ok"] is True
            assert data["stage"] == "ok"
            assert data["modelCount"] == 2
            assert "deepseek-reasoner" in data["models"]
            assert data["endpoint"] == "GET /models"
            assert data["attempts"] == 1
            assert data["latencyMs"] >= 0
            assert data["persisted"] is True, "草稿与库内一致时应回写测试状态"
            assert calls == ["GET /v1/models"]

            detail = await api.ok("GET", BASE)
            assert detail["lastTestOk"] is True
            assert detail["lastTestStage"] == "ok"
            assert detail["lastTestMessage"]
            assert detail["lastTestAt"]

    run(scenario())


def test_connectivity_auth_failure(seeded):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            with mock_upstream(handler):
                data = await api.ok("POST", f"{BASE}/test", json={"apiKey": "sk-bad"})
            assert data["ok"] is False
            assert data["stage"] == "auth"
            assert data["httpStatus"] == 401
            assert data["message"]
            assert data["persisted"] is False, "密钥与库内不同，不应回写"

            detail = await api.ok("GET", BASE)
            assert detail["enabled"] is True, "测试失败不应改变启用状态"

    run(scenario())


def test_connectivity_network_error(seeded):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            with mock_upstream(handler):
                data = await api.ok("POST", f"{BASE}/test", json={"apiKey": "******"})
            assert data["ok"] is False
            assert data["stage"] == "connect"
            assert "无法连接" in data["message"]
            assert data["latencyMs"] >= 0

    run(scenario())


def test_connectivity_falls_back_to_chat(seeded):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/models"):
            return httpx.Response(404, text="not found")
        body = json.loads(request.content)
        assert body["model"] == "deepseek-chat"
        assert body["messages"][0]["role"] == "user"
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            with mock_upstream(handler):
                data = await api.ok("POST", f"{BASE}/test", json={"apiKey": "******"})
            assert data["ok"] is True
            assert data["stage"] == "ok"
            assert data["endpoint"] == "POST /chat/completions"
            assert data["attempts"] == 2
            assert seen == ["GET /v1/models", "POST /v1/chat/completions"]

    run(scenario())


def test_test_endpoint_requires_permission(seeded):
    async def scenario():
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", BASE, 40302)
            await worker.fail("PUT", BASE, 40302, json={"provider": "custom"})
            await worker.fail("POST", f"{BASE}/test", 40302, json={})

    run(scenario())
