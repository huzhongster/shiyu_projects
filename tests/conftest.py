# -*- coding: utf-8 -*-
"""pytest 公共夹具。

设计原则：
* **默认零外部依赖** —— 不打数据库、不调 LLM，``pytest`` 裸跑必须全绿；
* 需要真实资源的用例用 ``@pytest.mark.db`` / ``@pytest.mark.llm`` 标注，
  资源不可用时自动 ``skip``，而不是失败；
* 统一信封断言放这里，避免每个用例各写一遍。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 与 server.py 保持一致：先加载 .env，否则 `-m llm` / `-m db` 的用例会因为
# 环境变量只在启动脚本里注入而永远 skip（密钥仍不落库）。
try:  # pragma: no cover - 环境相关
    from dotenv import load_dotenv as _load_dotenv

    _load_dotenv(PROJECT_ROOT / ".env", override=False)
except Exception:  # noqa: BLE001
    pass


# --------------------------------------------------------------------------- #
# 信封断言
# --------------------------------------------------------------------------- #
def assert_envelope(payload: dict[str, Any], *, code: int = 0) -> Any:
    """校验统一信封并返回 ``data``。"""
    assert isinstance(payload, dict), payload
    assert "code" in payload and "message" in payload, payload
    assert payload["code"] == code, payload
    if code == 0:
        assert "data" in payload, payload
        return payload["data"]
    assert payload["data"] is None, payload
    assert "error" in payload and payload["error"]["code"] == code, payload
    return payload["error"]


# --------------------------------------------------------------------------- #
# 会话级夹具
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def client() -> Iterator[Any]:
    """整套用例共用一个应用实例（lifespan 只跑一次，省时间）。"""
    from fastapi.testclient import TestClient

    import server

    with TestClient(server.app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def openapi(client: Any) -> dict[str, Any]:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    return response.json()


# --------------------------------------------------------------------------- #
# 资源可用性判断
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def db_ready() -> bool:
    from subagents.core import config

    # ``has_db()`` 已经包含「环境变量 / config/db_config.json / 口令文件」三种来路，
    # 不要再另外要求某个文件存在，否则口令写进 json 时测试会被静默跳过。
    return bool(config.has_db())


@pytest.fixture(scope="session")
def llm_ready() -> bool:
    from core.llm_runtime import llm_available

    return bool(llm_available())


@pytest.fixture()
def requires_db(db_ready: bool) -> None:
    if not db_ready:
        pytest.skip("未配置只读数据库口令（config/db_config.json 或 MES_DB_PASSWORD）")


@pytest.fixture()
def requires_llm(llm_ready: bool) -> None:
    if not llm_ready:
        pytest.skip("未配置 LLM_API_KEY")
