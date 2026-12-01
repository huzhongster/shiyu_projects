# -*- coding: utf-8 -*-
"""tests/conftest.py —— 回归测试夹具。

三条约定
--------
1. **自带 .env**：``.env`` 里是 DeepSeek key 与库口令。测试不假设调用方已经
   ``source .env``（人手动跑忘了 source 会得到一堆假失败），所以在收集阶段
   自己读进 ``os.environ``，且**不覆盖**已存在的值（便于 CI 注入）。
2. **拿不到就 skip，不 fail**：``slow`` 类用例依赖活体服务与三个存储，任一不可达
   就 ``pytest.skip``，并打印原因。回归门禁的意义是"能测的都测了"，不是
   "环境没起来就红一片"。
3. **路径常量集中在此**，用例里不写相对路径，避免 cwd 不同导致的行为差异。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SHARED = ROOT / "skills" / "_shared"
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

BASE_URL = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")


def _load_dotenv() -> None:
    """把项目根目录 ``.env`` 读进 ``os.environ``（不覆盖已有键）。"""
    env = ROOT / ".env"
    if not env.is_file():
        return
    for raw in env.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


# ============================================================
# HTTP 小工具
# ============================================================
def http_json(method: str, url: str, body: Any = None, timeout: float = 30.0) -> tuple[int, Any]:
    """返回 ``(status, payload)``；网络不通返回 ``(0, {"_error": ...})``。"""
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw or "{}")
            except ValueError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, raw
    except (urllib.error.URLError, OSError) as e:
        return 0, {"_error": str(e)}


class Api:
    """对 ``BASE_URL`` 的薄封装，避免每条用例重复拼 URL。"""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def get(self, path: str, timeout: float = 30.0) -> tuple[int, Any]:
        return http_json("GET", self.base + path, timeout=timeout)

    def post(self, path: str, body: Any = None, timeout: float = 60.0) -> tuple[int, Any]:
        return http_json("POST", self.base + path, body=body, timeout=timeout)

    def patch(self, path: str, body: Any = None, timeout: float = 30.0) -> tuple[int, Any]:
        return http_json("PATCH", self.base + path, body=body, timeout=timeout)

    def delete(self, path: str) -> tuple[int, Any]:
        return http_json("DELETE", self.base + path)


# ============================================================
# 夹具
# ============================================================
@pytest.fixture(scope="session")
def base_url() -> str:
    return BASE_URL


@pytest.fixture(scope="session")
def live(base_url: str) -> Api:
    """活体后端；不可达则整组 ``slow`` 用例 skip 而不是 fail。"""
    api = Api(base_url)
    status, payload = api.get("/health", timeout=5.0)
    if status != 200 or not isinstance(payload, dict):
        pytest.skip(f"后端未就绪（{base_url}/health → {status}），先启动 server.py")
    return api


@pytest.fixture(scope="session")
def server_module() -> Any:
    """``import server``（离线可用：只构建 app 与 OpenAPI，不连库）。"""
    try:
        import server  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"server 模块导入失败：{type(e).__name__}: {e}")
    return server


@pytest.fixture(scope="session")
def openapi(server_module: Any) -> dict[str, Any]:
    try:
        return server_module.app.openapi()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"OpenAPI 生成失败：{type(e).__name__}: {e}")


@pytest.fixture(scope="session")
def mysql():
    """返回 ``jac_db.scalar``；库不可达则 skip。"""
    try:
        import jac_db  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_db 导入失败：{e}")
    try:
        jac_db.scalar("SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{type(e).__name__}: {e}")
    return jac_db


# ============================================================
# 公共断言
# ============================================================
def assert_envelope(payload: Any, *, ok: bool) -> dict[str, Any]:
    """校验统一包络，返回 ``meta`` 段。

    失败响应也必须有 ``code``/``data``（``data`` 为 null）——前端 ``http.js``
    是先看 ``code`` 再决定抛不抛，少一个键就会把错误当数据。
    """
    assert isinstance(payload, dict), f"包络不是对象：{type(payload).__name__}"
    assert "code" in payload, "缺 code"
    assert "data" in payload, "缺 data（失败时也必须是 null）"
    meta = payload.get("meta")
    assert isinstance(meta, dict), f"缺 meta：{meta!r}"
    for key in ("trace_id", "ts", "timezone"):
        assert key in meta, f"meta 缺 {key}：{sorted(meta)}"
    assert meta["timezone"] == "Asia/Shanghai", meta["timezone"]
    assert len(str(meta["trace_id"])) >= 8, meta["trace_id"]
    # ts 必须是 'YYYY-MM-DD HH:mm:ss'（前端按此格式直接展示）
    import re  # noqa: PLC0415

    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", str(meta["ts"])), meta["ts"]
    if ok:
        assert payload["code"] == 0, payload
    else:
        assert payload["code"] != 0, "失败响应不应带 code=0"
        assert payload["data"] is None, "失败响应的 data 必须是 null"
        err = payload.get("error")
        assert isinstance(err, dict), f"失败响应缺 error 段：{sorted(payload)}"
        for key in ("code", "symbol", "hint"):
            assert key in err, f"error 缺 {key}：{sorted(err)}"
        assert str(payload.get("message") or "").strip(), "message 不得为空"
    return meta
