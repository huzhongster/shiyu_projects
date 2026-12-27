# -*- coding: utf-8 -*-
"""services.feishu_client —— 飞书应用机器人（tenant token + 发送消息）。

凭证只从环境变量读取：``JAC_FEISHU_APP_ID`` / ``JAC_FEISHU_APP_SECRET``。
禁止把 App Secret 写进代码、配置文件、日志或响应。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("jac_s800.feishu")

__all__ = ["FeishuError", "configured", "health", "send_card", "send_text", "resolve_open_id"]

_API_BASE = lambda: (os.environ.get("JAC_FEISHU_API_BASE") or "https://open.feishu.cn").rstrip("/")
_TIMEOUT = lambda: float(os.environ.get("JAC_FEISHU_TIMEOUT_SECONDS") or 10)

_token_lock = threading.Lock()
_token_cache: dict[str, Any] = {"token": "", "expires_at": 0.0}


class FeishuError(RuntimeError):
    pass


def _app_id() -> str:
    return (os.environ.get("JAC_FEISHU_APP_ID") or "").strip()


def _app_secret() -> str:
    return (os.environ.get("JAC_FEISHU_APP_SECRET") or "").strip()


def configured() -> bool:
    return bool(_app_id() and _app_secret())


def _mock() -> bool:
    mode = (os.environ.get("JAC_FEISHU_MODE") or "").strip().lower()
    return mode in ("mock", "test", "offline")


def _post_json(url: str, body: dict[str, Any], *, headers: dict[str, str] | None = None) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json; charset=utf-8",
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT()) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise FeishuError(f"飞书接口 HTTP {exc.code}: {detail}") from exc
    except Exception as exc:  # noqa: BLE001
        raise FeishuError(f"飞书接口不可达：{type(exc).__name__}: {exc}") from exc
    try:
        return json.loads(raw or "{}")
    except ValueError as exc:
        raise FeishuError("飞书接口返回非 JSON") from exc


def _token(force: bool = False) -> str:
    if _mock():
        return "mock-tenant-token"
    if not configured():
        raise FeishuError("未配置 JAC_FEISHU_APP_ID / JAC_FEISHU_APP_SECRET")
    now_m = time.time()
    with _token_lock:
        if not force and _token_cache["token"] and _token_cache["expires_at"] > now_m + 60:
            return _token_cache["token"]
        payload = _post_json(
            f"{_API_BASE()}/open-apis/auth/v3/tenant_access_token/internal",
            {"app_id": _app_id(), "app_secret": _app_secret()},
        )
        if int(payload.get("code") or 0) != 0:
            raise FeishuError(f"获取 tenant_access_token 失败：code={payload.get('code')} msg={payload.get('msg')}")
        token = str(payload.get("tenant_access_token") or "")
        expire = int(payload.get("expire") or 7200)
        if not token:
            raise FeishuError("飞书未返回 tenant_access_token")
        _token_cache.update({"token": token, "expires_at": now_m + expire})
        return token


def health() -> dict[str, Any]:
    """连通性检查：只返回状态/错误码，不输出密钥或 token。"""
    if _mock():
        return {"ok": True, "mode": "mock", "configured": configured()}
    if not configured():
        return {"ok": False, "mode": "live", "configured": False, "error": "missing_credentials"}
    try:
        _token(force=True)
        return {"ok": True, "mode": "live", "configured": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "mode": "live", "configured": True,
                "error": type(exc).__name__, "detail": str(exc)[:160]}


def _send_message(
    target: str,
    msg_type: str,
    content: dict[str, Any],
    *,
    receive_id_type: str = "open_id",
    uuid: str = "",
) -> dict[str, Any]:
    rid = str(target or "").strip()
    if not rid:
        raise FeishuError("缺少接收目标（open_id / chat_id）")
    rid_type = "chat_id" if str(receive_id_type or "") == "chat_id" else "open_id"
    if _mock():
        logger.info("飞书 Mock 发送 | %s=%s msg_type=%s", rid_type, rid[:10] + "…", msg_type)
        return {"ok": True, "mock": True, "message_id": "mock"}
    token = _token()
    url = f"{_API_BASE()}/open-apis/im/v1/messages?receive_id_type={rid_type}"
    body: dict[str, Any] = {
        "receive_id": rid,
        "msg_type": msg_type,
        "content": json.dumps(content, ensure_ascii=False),
    }
    if uuid:
        body["uuid"] = str(uuid)[:50]
    try:
        payload = _post_json(url, body, headers={"Authorization": f"Bearer {token}"})
    except FeishuError:
        # token 可能提前失效：强制刷新后重试一次
        token = _token(force=True)
        payload = _post_json(url, body, headers={"Authorization": f"Bearer {token}"})
    if int(payload.get("code") or 0) != 0:
        raise FeishuError(f"飞书发送失败：code={payload.get('code')} msg={payload.get('msg')}")
    return {"ok": True, "message_id": (payload.get("data") or {}).get("message_id")}


def send_text(open_id: str, text: str, *, receive_id_type: str = "open_id", uuid: str = "") -> dict[str, Any]:
    return _send_message(open_id, "text", {"text": str(text or "")[:4000]},
                         receive_id_type=receive_id_type, uuid=uuid)


def send_card(
    open_id: str,
    title: str,
    markdown: str,
    *,
    link_url: str = "",
    receive_id_type: str = "open_id",
    uuid: str = "",
) -> dict[str, Any]:
    """发送一张简洁信息卡片；链接放在正文 markdown 末尾。"""
    body = str(markdown or "")
    if link_url and link_url not in body:
        body += f"\n[查看工单]({link_url})"
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red",
            "title": {"tag": "plain_text", "content": str(title or "预警工单")[:120]},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body[:3500] or "—"}},
        ],
    }
    return _send_message(open_id, "interactive", card,
                         receive_id_type=receive_id_type, uuid=uuid)


def resolve_open_id(*, email: str = "", mobile: str = "") -> str | None:
    """尝试用通讯录接口按邮箱/手机解析 open_id；无权限时返回 None。"""
    if _mock():
        return f"mock-open-{email or mobile or 'user'}" if (email or mobile) else None
    if not configured() or not (email or mobile):
        return None
    try:
        token = _token()
        query = urllib.parse.urlencode({"user_id_type": "open_id"})
        url = f"{_API_BASE()}/open-apis/contact/v3/users/batch_get_id?{query}"
        body: dict[str, Any] = {}
        if email:
            body["emails"] = [email]
        if mobile:
            body["mobiles"] = [mobile]
        payload = _post_json(url, body, headers={"Authorization": f"Bearer {token}"})
        if int(payload.get("code") or 0) != 0:
            return None
        users = ((payload.get("data") or {}).get("user_list") or [])
        for item in users:
            uid = item.get("user_id") or item.get("open_id")
            if uid:
                return str(uid)
    except Exception:  # noqa: BLE001
        return None
    return None
