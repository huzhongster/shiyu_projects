# -*- coding: utf-8 -*-
"""tools/security/common.py —— 安全测试脚本共用工具（HTTP / 临时账号 / 结果收集）。

约定
----
* 被测服务地址取 ``JAC_TEST_BASE``（默认 ``http://127.0.0.1:8012``）；
* 账号相关用例只使用**临时注册**的测试账号，结束时按 ``user_id`` 删除自己写的
  ``jac_user_session`` / ``jac_user`` / ``jac_captcha`` 行（与 ``tests/test_auth_api.py``
  同一套自清理口径），不碰库内既有演示账号；
* 验证码答案只从归档库 ``jac_captcha`` 读取（测试环境可观测），生产环境验证码
  无法被这样读取；脚本自身不打印任何口令、token 明文。
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "skills" / "_shared"):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

BASE = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012").rstrip("/")
EVIDENCE_DIR = ROOT / "docs" / "准入测试" / "证据"
RAW_DIR = ROOT / "data" / "log" / "security"

_BOOTSTRAPPED = False


def bootstrap() -> None:
    """加载项目环境（``.env`` / ``.env.test``），让 dao 能连归档库。"""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    try:
        from core.config_env import bootstrap_environment

        bootstrap_environment(os.environ.get("JAC_JOB_ENV", "test"))
    except Exception:  # noqa: BLE001 - 测试脚本允许在无配置时继续（仅 HTTP 用例）
        pass
    _BOOTSTRAPPED = True


def archive_db():
    """返回归档库 DAO（``dao.base``）。"""
    bootstrap()
    from dao import base

    return base


# ============================================================
# HTTP
# ============================================================
@dataclass
class Resp:
    status: int
    data: Any
    text: str
    headers: dict[str, str] = field(default_factory=dict)
    elapsed_ms: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def code(self) -> Any:
        return self.data.get("code") if isinstance(self.data, dict) else None

    def err_code(self) -> Any:
        if isinstance(self.data, dict):
            err = self.data.get("error")
            if isinstance(err, dict) and err.get("code") is not None:
                return err.get("code")
            return self.data.get("code")
        return None


def http(
    method: str,
    path: str,
    body: Any = None,
    *,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    query: dict[str, Any] | None = None,
    timeout: float = 30.0,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    base: str | None = None,
) -> Resp:
    url = (base or BASE) + path
    if query:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query, doseq=True)
    hdrs = {"Accept": "application/json", **(headers or {})}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if raw_body is not None:
        data = raw_body
        hdrs["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            status = r.status
            resp_headers = {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        status = e.code
        resp_headers = {k.lower(): v for k, v in (e.headers or {}).items()}
    except Exception as e:  # noqa: BLE001
        return Resp(0, None, "", {}, (time.time() - t0) * 1000, f"{type(e).__name__}: {e}")
    elapsed = (time.time() - t0) * 1000
    try:
        payload = json.loads(text) if text else None
    except (ValueError, TypeError):
        payload = None
    return Resp(status, payload, text, resp_headers, elapsed)


# ============================================================
# 临时账号（自清理）
# ============================================================
class TempUser:
    """注册一个临时账号并拿到 Bearer Token；退出时删掉全部痕迹。

    用法::

        with TempUser(role="quality") as u:
            r = http("GET", "/api/v1/overview", token=u.token)
    """

    _counter = 0

    def __init__(
        self,
        *,
        role: str = "quality",
        display_name: str = "安全测试账号",
        password: str = "SecTest@CHANGE_ME",
        username: str | None = None,
    ) -> None:
        TempUser._counter += 1
        self.username = username or f"sectest_{secrets.token_hex(4)}"
        self.password = password
        self.role = role
        self.display_name = display_name
        self.token: str = ""
        self.user_id: int | None = None
        self._captcha_ids: list[str] = []

    # -- 内部 --
    def _captcha(self) -> tuple[str, str]:
        r = http("GET", "/api/v1/auth/captcha")
        if not r.ok or not isinstance(r.data, dict):
            raise RuntimeError(f"获取验证码失败：{r.status} {r.text[:120]}")
        data = r.data.get("data") or {}
        cid = str(data.get("captchaId") or "")
        if not cid:
            raise RuntimeError(f"验证码响应异常：{r.text[:120]}")
        self._captcha_ids.append(cid)
        db = archive_db()
        code = db.scalar("SELECT code FROM jac_captcha WHERE id = %s", (cid,))
        if not code:
            raise RuntimeError("读取验证码答案失败（归档库不可达或表结构变化）")
        return cid, str(code)

    def register(self) -> dict[str, Any]:
        cid, code = self._captcha()
        r = http(
            "POST",
            "/api/v1/auth/register",
            {
                "username": self.username,
                "password": self.password,
                "confirmPassword": self.password,
                "displayName": self.display_name,
                "captchaId": cid,
                "captchaCode": code,
            },
        )
        if not r.ok or not isinstance(r.data, dict):
            raise RuntimeError(f"注册临时账号失败：{r.status} {r.text[:200]}")
        data = r.data.get("data") or {}
        self.token = str(data.get("token") or "")
        user = data.get("user") or {}
        self.user_id = int(user.get("id") or 0) or None
        if self.role and user.get("role") != self.role:
            db = archive_db()
            db.execute(
                "UPDATE jac_user SET role = %s WHERE username_norm = %s",
                (self.role, self.username.lower()),
            )
        return data

    def __enter__(self) -> "TempUser":
        self.register()
        return self

    def cleanup(self) -> None:
        try:
            db = archive_db()
        except Exception:  # noqa: BLE001
            return
        try:
            if self.user_id:
                db.execute("DELETE FROM jac_user_session WHERE user_id = %s", (self.user_id,))
                db.execute("DELETE FROM jac_user WHERE id = %s", (self.user_id,))
            for cid in self._captcha_ids:
                db.execute("DELETE FROM jac_captcha WHERE id = %s", (cid,))
        except Exception:  # noqa: BLE001 - 清理失败不掩盖测试结论
            pass

    def __exit__(self, *exc) -> None:
        self.cleanup()


# ============================================================
# 结果收集
# ============================================================
@dataclass
class CheckItem:
    """一条安全检查结果。``status``: PASS / FAIL / WARN / INFO / SKIP。"""

    id: str
    title: str
    method: str
    target: str
    status: str
    detail: str = ""
    category: str = ""
    severity: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "method": self.method,
            "target": self.target,
            "status": self.status,
            "detail": self.detail,
            "category": self.category,
            "severity": self.severity,
        }


class Report:
    """收集检查项并落盘 JSON / 打印汇总。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.items: list[CheckItem] = []
        self.meta: dict[str, Any] = {}
        self._seq = 0

    def add(
        self,
        title: str,
        *,
        method: str = "",
        target: str = "",
        status: str = "INFO",
        detail: str = "",
        category: str = "",
        severity: str = "",
        item_id: str | None = None,
    ) -> CheckItem:
        self._seq += 1
        it = CheckItem(
            id=item_id or f"{self._seq:03d}",
            title=title,
            method=method,
            target=target,
            status=status,
            detail=detail,
            category=category,
            severity=severity,
        )
        self.items.append(it)
        return it

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for it in self.items:
            out[it.status] = out.get(it.status, 0) + 1
        return out

    def save(self, filename: str | None = None) -> Path:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        fn = filename or f"{self.name}.json"
        payload = {
            "name": self.name,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "base": BASE,
            "meta": self.meta,
            "counts": self.counts(),
            "items": [it.as_dict() for it in self.items],
        }
        path = EVIDENCE_DIR / fn
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def print_summary(self) -> None:
        c = self.counts()
        print(f"[{self.name}] 共 {len(self.items)} 项 | " + " ".join(f"{k}={v}" for k, v in sorted(c.items())))
        for it in self.items:
            if it.status in ("FAIL", "WARN"):
                print(f"  - {it.status} {it.id} {it.title} :: {it.detail[:160]}")
