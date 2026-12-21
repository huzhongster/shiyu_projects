# -*- coding: utf-8 -*-
"""标准库 HTTP 客户端。

特点：不跟随重定向、不自动重试、不记录 Token、限制响应大小。
"""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import Config
from .errors import SafetyViolation
from .safety import SafetyGate

_MAX_BODY = 8 * 1024 * 1024


class TransportError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes
    json_body: Any
    truncated: bool = False

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "")

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    @property
    def is_json(self) -> bool:
        return isinstance(self.json_body, (dict, list))

    @property
    def envelope(self) -> dict[str, Any] | None:
        return self.json_body if isinstance(self.json_body, dict) else None

    @property
    def code(self) -> Any:
        env = self.envelope
        return env.get("code") if env is not None else None

    @property
    def data(self) -> Any:
        env = self.envelope
        return env.get("data") if env is not None else None

    @property
    def message(self) -> str:
        env = self.envelope
        if env is None:
            return ""
        msg = env.get("message")
        if isinstance(msg, str):
            return msg
        err = env.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or "")
        return ""

    @property
    def success(self) -> bool:
        return self.status == 200 and self.code == 0


class HttpClient:
    def __init__(self, config: Config, gate: SafetyGate):
        self.config = config
        self.gate = gate
        self.target = config.target
        if self.target.kind == "production" and not self.target.verify_tls:
            raise SafetyViolation("生产目标禁止关闭 TLS 校验")
        if self.target.base_url.lower().startswith("https://"):
            if self.target.verify_tls:
                try:
                    ctx = ssl.create_default_context(cafile=self.target.ca_file)
                except (OSError, ssl.SSLError) as exc:
                    raise SafetyViolation(
                        f"TLS 校验配置无法加载：{type(exc).__name__}"
                    ) from None
            else:
                ctx = ssl._create_unverified_context()  # noqa: SLF001 - 仅预生产显式配置
        else:
            ctx = None
        handlers: list[Any] = [_NoRedirect()]
        if ctx is not None:
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self._opener = urllib.request.build_opener(*handlers)

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        json_body: Any = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Response:
        if not path.startswith("/"):
            raise ValueError("path 必须以 / 开头")
        clean_path = path.split("?", 1)[0]
        self.gate.authorize_and_consume(method.upper(), clean_path)

        url = self.target.base_url + clean_path
        if query:
            url += "?" + urllib.parse.urlencode(query, doseq=True)

        hdrs = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "jac-prod-acceptance/1.0",
        }
        if headers:
            hdrs.update(headers)
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        if token:
            hdrs["Authorization"] = f"Bearer {token}"

        req = urllib.request.Request(url, data=body, headers=hdrs, method=method.upper())
        try:
            with self._opener.open(req, timeout=timeout or self.target.timeout_seconds) as resp:
                raw = resp.read(_MAX_BODY + 1)
                status = int(resp.status)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raw = exc.read(_MAX_BODY + 1)
            status = int(exc.code)
            resp_headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise TransportError(f"{method.upper()} {clean_path} 无法完成：{type(reason).__name__}") from None

        truncated = len(raw) > _MAX_BODY
        raw = raw[:_MAX_BODY]
        parsed: Any = None
        if raw:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = None
        return Response(status=status, headers=resp_headers, body=raw,
                        json_body=parsed, truncated=truncated)
