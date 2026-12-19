# -*- coding: utf-8 -*-
"""tools/_bench_auth.py —— 基准测试脚本共用登录令牌获取。

为什么不用 ``tests/conftest.py::auth_token_for``
------------------------------------------------
后者使用 ``jac_test_user``，而 pytest 会话结束的 ``_cleanup_test_account`` 会把
该账号删除；若基准测试与 pytest 并行运行，令牌会在测量中途失效（页面 401）。
因此基准测试使用**独立且持久**的账号 ``jac_bench_user``，不受 pytest 清理影响。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BENCH_USER = "jac_bench_user"
BENCH_PASSWORD = "BenchUser@123"
BENCH_DISPLAY_NAME = "基准测试账号"


def _load_dotenv() -> None:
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


def _call(base: str, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw or "null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "null")
        except Exception:  # noqa: BLE001
            return e.code, None
    except Exception as e:  # noqa: BLE001
        return 0, {"_error": f"{type(e).__name__}: {e}"}


def _captcha_pair(base: str) -> tuple[str, str] | None:
    status, payload = _call(base, "GET", "/api/v1/auth/captcha")
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 0:
        return None
    captcha_id = str((payload.get("data") or {}).get("captchaId") or "")
    if not captcha_id:
        return None
    try:
        _load_dotenv()
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from dao import base as dao_base  # noqa: PLC0415

        code = dao_base.scalar("SELECT code FROM jac_captcha WHERE id = %s", (captcha_id,))
    except Exception:  # noqa: BLE001
        return None
    return (captcha_id, str(code)) if code else None


def resolve_bench_token(base: str) -> str:
    """返回基准测试用 Bearer Token（env 优先，其次登录/注册 jac_bench_user）。"""
    token = os.environ.get("JAC_TEST_TOKEN", "").strip()
    if token:
        return token

    pair = _captcha_pair(base)
    if not pair:
        return ""
    captcha_id, code = pair
    status, payload = _call(
        base, "POST", "/api/v1/auth/login",
        {
            "username": BENCH_USER,
            "password": BENCH_PASSWORD,
            "captchaId": captcha_id,
            "captchaCode": code,
        },
    )
    if status == 200 and isinstance(payload, dict) and payload.get("code") == 0:
        return str((payload.get("data") or {}).get("token") or "")

    pair = _captcha_pair(base)
    if not pair:
        return ""
    captcha_id, code = pair
    status, payload = _call(
        base, "POST", "/api/v1/auth/register",
        {
            "username": BENCH_USER,
            "password": BENCH_PASSWORD,
            "displayName": BENCH_DISPLAY_NAME,
            "captchaId": captcha_id,
            "captchaCode": code,
        },
    )
    if status == 200 and isinstance(payload, dict) and payload.get("code") == 0:
        return str((payload.get("data") or {}).get("token") or "")
    return ""
