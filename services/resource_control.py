# -*- coding: utf-8 -*-
"""services.resource_control —— 按账号/请求的最小与最大资源配额。

语义：
* ``min_*`` 是保底配额/策略下限，也是管理员可分配的最小基线；
* ``max_*`` 是实际拒绝阈值，管理员配置必须满足 ``min <= max <= 硬上限``；
* 并发/频率计数器为进程内实时计数（当前单 worker 部署），日字节用量落库；
* 所有拒绝事件只写资源类型、上限和当前值，不写账号、IP 或请求体。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from core.api_errors import bad_param, not_found
from dao import base as dao_base
from services.auth_settings import get_config as auth_config

logger = logging.getLogger("jac_s800.resource_control")

__all__ = [
    "QuotaExceeded", "get_config", "clear_config_cache", "default_policy",
    "effective_policy", "invalidate_policy_cache", "policy_to_api",
    "validate_policy_payload", "save_policy", "list_quotas",
    "admit", "release", "get_usage", "resource_status",
]

#: 全局与默认配额（均可用环境变量覆盖）
_DEFAULTS: dict[str, int] = {
    # 单账号（同一登录会话）并发请求上限 1000，硬上限同步放开到 1000；
    # 全局在途请求上限保持 2048（覆盖单会话 1000 并发并留有余量）。
    # 每分钟请求频率同步放宽到 60000，避免 1000 并发突发先撞频率限额。
    "global_max_inflight_requests": 2048,
    "global_max_request_body_bytes": 32 * 1024 * 1024,
    "min_concurrent_requests": 1,
    "max_concurrent_requests": 1000,
    "min_requests_per_minute": 10,
    "max_requests_per_minute": 60000,
    "min_upload_bytes_per_day": 1024 * 1024,
    "max_upload_bytes_per_day": 100 * 1024 * 1024,
    "max_request_body_bytes": 32 * 1024 * 1024,
    "hard_max_concurrent_requests": 1000,
    "hard_max_requests_per_minute": 60000,
    "hard_max_upload_bytes_per_day": 1024 * 1024 * 1024,
    "hard_max_sessions": 10,
}

_ENV_MAP = {
    "global_max_inflight_requests": "JAC_RESOURCE_GLOBAL_MAX_INFLIGHT",
    "global_max_request_body_bytes": "JAC_RESOURCE_GLOBAL_MAX_BODY_BYTES",
    "min_concurrent_requests": "JAC_RESOURCE_MIN_CONCURRENT",
    "max_concurrent_requests": "JAC_RESOURCE_MAX_CONCURRENT",
    "min_requests_per_minute": "JAC_RESOURCE_MIN_RPM",
    "max_requests_per_minute": "JAC_RESOURCE_MAX_RPM",
    "min_upload_bytes_per_day": "JAC_RESOURCE_MIN_UPLOAD_BYTES",
    "max_upload_bytes_per_day": "JAC_RESOURCE_MAX_UPLOAD_BYTES",
    "max_request_body_bytes": "JAC_RESOURCE_MAX_BODY_BYTES",
}

_API_FIELDS = (
    ("minConcurrentRequests", "min_concurrent_requests"),
    ("maxConcurrentRequests", "max_concurrent_requests"),
    ("minRequestsPerMinute", "min_requests_per_minute"),
    ("maxRequestsPerMinute", "max_requests_per_minute"),
    ("minUploadBytesPerDay", "min_upload_bytes_per_day"),
    ("maxUploadBytesPerDay", "max_upload_bytes_per_day"),
    ("maxSessions", "max_sessions"),
    ("maxRequestBodyBytes", "max_request_body_bytes"),
)
_POLICY_FIELDS = tuple(snake for _, snake in _API_FIELDS)

_POLICY_CACHE: dict[int, tuple[float, dict[str, int]]] = {}
_CACHE_LOCK = threading.Lock()
_POLICY_TTL = 10.0

_COUNT_LOCK = threading.Lock()
_GLOBAL_INFLIGHT = 0
_ACCOUNT_INFLIGHT: dict[int, int] = {}
_RATE_WINDOWS: dict[int, tuple[int, int]] = {}  # user_id -> (minute_epoch, count)


class QuotaExceeded(Exception):
    def __init__(self, reason: str, resource: str, *, limit: int, active: int = 0,
                 retry_after: int = 0, status: int = 429, message: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.resource = resource
        self.limit = int(limit)
        self.active = int(active)
        self.retry_after = int(retry_after)
        self.status = int(status)
        self.message = message or _REASON_MESSAGES.get(reason, "资源配额已达上限，请稍后重试")


_REASON_MESSAGES = {
    "global_inflight_limit": "系统请求并发已达上限，请稍后重试",
    "account_concurrency_limit": "当前账号并发请求数已达上限，请稍后重试",
    "account_rate_limit": "当前账号访问过于频繁，请稍后重试",
    "request_body_limit": "请求体超过允许的最大大小",
    "upload_quota_exceeded": "当前账号今日上传/写入流量配额已用尽",
}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw in (None, ""):
        return int(default)
    try:
        return int(str(raw).strip())
    except ValueError:
        logger.warning("资源控制环境变量不是整数 | %s", name)
        return int(default)


def get_config() -> dict[str, int]:
    cfg = {k: _env_int(_ENV_MAP.get(k, ""), v) if k in _ENV_MAP else int(v)
           for k, v in _DEFAULTS.items()}
    cfg["hard_max_concurrent_requests"] = max(1, cfg["hard_max_concurrent_requests"])
    cfg["hard_max_requests_per_minute"] = max(1, cfg["hard_max_requests_per_minute"])
    cfg["hard_max_upload_bytes_per_day"] = max(1, cfg["hard_max_upload_bytes_per_day"])
    cfg["hard_max_sessions"] = max(1, cfg["hard_max_sessions"])
    cfg["global_max_inflight_requests"] = min(
        2048, max(1, cfg["global_max_inflight_requests"]))
    global_body = min(64 * 1024 * 1024, max(1024, cfg["global_max_request_body_bytes"]))
    cfg["global_max_request_body_bytes"] = global_body
    cfg["max_concurrent_requests"] = min(
        cfg["hard_max_concurrent_requests"], max(1, cfg["max_concurrent_requests"]))
    cfg["min_concurrent_requests"] = min(
        cfg["max_concurrent_requests"], max(1, cfg["min_concurrent_requests"]))
    cfg["max_requests_per_minute"] = min(
        cfg["hard_max_requests_per_minute"], max(1, cfg["max_requests_per_minute"]))
    cfg["min_requests_per_minute"] = min(
        cfg["max_requests_per_minute"], max(1, cfg["min_requests_per_minute"]))
    cfg["max_upload_bytes_per_day"] = min(
        cfg["hard_max_upload_bytes_per_day"], max(0, cfg["max_upload_bytes_per_day"]))
    cfg["min_upload_bytes_per_day"] = min(
        cfg["max_upload_bytes_per_day"], max(0, cfg["min_upload_bytes_per_day"]))
    cfg["max_request_body_bytes"] = min(
        global_body, max(1024, cfg["max_request_body_bytes"]))
    return cfg


def clear_config_cache() -> None:
    with _CACHE_LOCK:
        _POLICY_CACHE.clear()


def invalidate_policy_cache(user_id: int | None = None) -> None:
    with _CACHE_LOCK:
        if user_id is None:
            _POLICY_CACHE.clear()
        else:
            _POLICY_CACHE.pop(int(user_id), None)


def default_policy(cfg: dict[str, int] | None = None) -> dict[str, int]:
    cfg = cfg or get_config()
    max_sessions = int(auth_config().get("max_sessions_per_account") or 1)
    return {
        "min_concurrent_requests": int(cfg["min_concurrent_requests"]),
        "max_concurrent_requests": int(cfg["max_concurrent_requests"]),
        "min_requests_per_minute": int(cfg["min_requests_per_minute"]),
        "max_requests_per_minute": int(cfg["max_requests_per_minute"]),
        "min_upload_bytes_per_day": int(cfg["min_upload_bytes_per_day"]),
        "max_upload_bytes_per_day": int(cfg["max_upload_bytes_per_day"]),
        "max_sessions": min(int(cfg["hard_max_sessions"]), max(1, max_sessions)),
        "max_request_body_bytes": min(
            int(cfg["global_max_request_body_bytes"]),
            int(cfg["max_request_body_bytes"]),
        ),
    }


def _clamp_policy(raw: dict[str, Any], cfg: dict[str, int]) -> dict[str, int]:
    base = default_policy(cfg)
    out: dict[str, int] = {}
    for key in _POLICY_FIELDS:
        try:
            value = int(raw.get(key)) if raw.get(key) is not None else int(base[key])
        except (TypeError, ValueError):
            value = int(base[key])
        out[key] = value
    hard_conc = int(cfg["hard_max_concurrent_requests"])
    out["min_concurrent_requests"] = min(hard_conc, max(1, out["min_concurrent_requests"]))
    out["max_concurrent_requests"] = min(
        hard_conc, max(out["min_concurrent_requests"], out["max_concurrent_requests"]))
    hard_rpm = int(cfg["hard_max_requests_per_minute"])
    out["min_requests_per_minute"] = min(hard_rpm, max(1, out["min_requests_per_minute"]))
    out["max_requests_per_minute"] = min(
        hard_rpm, max(out["min_requests_per_minute"], out["max_requests_per_minute"]))
    hard_up = int(cfg["hard_max_upload_bytes_per_day"])
    out["min_upload_bytes_per_day"] = min(hard_up, max(0, out["min_upload_bytes_per_day"]))
    out["max_upload_bytes_per_day"] = min(
        hard_up, max(out["min_upload_bytes_per_day"], out["max_upload_bytes_per_day"]))
    out["max_sessions"] = min(
        int(cfg["hard_max_sessions"]), max(1, out["max_sessions"]))
    hard_body = min(
        int(cfg["global_max_request_body_bytes"]),
        int(cfg["max_request_body_bytes"]),
    )
    out["max_request_body_bytes"] = min(
        hard_body, max(1024, out["max_request_body_bytes"]))
    return out


def effective_policy(user_id: int) -> dict[str, int]:
    uid = int(user_id or 0)
    if uid <= 0:
        return default_policy()
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _POLICY_CACHE.get(uid)
        if cached and now - cached[0] < _POLICY_TTL:
            return dict(cached[1])
    cfg = get_config()
    raw: dict[str, Any] = {}
    try:
        row = dao_base.query_one(
            "SELECT min_concurrent_requests, max_concurrent_requests, "
            "min_requests_per_minute, max_requests_per_minute, "
            "min_upload_bytes_per_day, max_upload_bytes_per_day, max_sessions, "
            "max_request_body_bytes FROM jac_resource_quota WHERE user_id=%s",
            (uid,),
        )
        if row:
            raw = dict(row)
    except Exception:  # noqa: BLE001 - 表未初始化时退回默认策略
        logger.debug("读取账号资源配额失败，使用默认策略", exc_info=False)
    policy = _clamp_policy(raw, cfg)
    with _CACHE_LOCK:
        _POLICY_CACHE[uid] = (now, policy)
    return dict(policy)


def policy_to_api(policy: dict[str, int]) -> dict[str, int]:
    return {api: int(policy.get(snake) or 0) for api, snake in _API_FIELDS}


def validate_policy_payload(payload: dict[str, Any],
                            current: dict[str, int] | None = None) -> dict[str, int]:
    """校验管理员提交的最小/最大配额；不合法时抛 400。"""
    cfg = get_config()
    merged = dict(current or default_policy(cfg))
    provided = 0
    for api_key, snake in _API_FIELDS:
        if api_key in payload and payload[api_key] is not None:
            provided += 1
            try:
                merged[snake] = int(payload[api_key])
            except (TypeError, ValueError) as exc:
                raise bad_param(f"{api_key} 必须为整数") from exc
    if provided == 0:
        raise bad_param("至少提供一个资源配额字段")

    def _check(lo_key: str, hi_key: str, hard: int, label: str, floor: int = 1) -> None:
        lo, hi = int(merged[lo_key]), int(merged[hi_key])
        if lo < floor:
            raise bad_param(f"{label}最小限额不得低于 {floor}")
        if hi > hard:
            raise bad_param(f"{label}最大限额不得超过系统上限 {hard}")
        if hi < lo:
            raise bad_param(f"{label}最大限额不得小于最小限额")

    _check("min_concurrent_requests", "max_concurrent_requests",
           int(cfg["hard_max_concurrent_requests"]), "并发请求数")
    _check("min_requests_per_minute", "max_requests_per_minute",
           int(cfg["hard_max_requests_per_minute"]), "每分钟请求数")
    _check("min_upload_bytes_per_day", "max_upload_bytes_per_day",
           int(cfg["hard_max_upload_bytes_per_day"]), "每日上传字节数", floor=0)
    hard_sessions = int(cfg["hard_max_sessions"])
    if not (1 <= int(merged["max_sessions"]) <= hard_sessions):
        raise bad_param(f"并发会话数必须在 1–{hard_sessions} 之间")
    hard_body = min(
        int(cfg["global_max_request_body_bytes"]),
        int(cfg["max_request_body_bytes"]),
    )
    body = int(merged["max_request_body_bytes"])
    if body < 1024 or body > hard_body:
        raise bad_param(f"单请求体上限必须在 1024–{hard_body} 字节之间")
    return {key: int(merged[key]) for key in _POLICY_FIELDS}


def _fmt_now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def save_policy(user_id: int, policy: dict[str, int], *, actor_uid: str = "") -> dict[str, int]:
    uid = int(user_id)
    now = _fmt_now()
    cols = [
        "min_concurrent_requests", "max_concurrent_requests",
        "min_requests_per_minute", "max_requests_per_minute",
        "min_upload_bytes_per_day", "max_upload_bytes_per_day",
        "max_sessions", "max_request_body_bytes",
    ]
    values = [int(policy[k]) for k in cols]
    try:
        affected = dao_base.execute(
            "UPDATE jac_resource_quota SET "
            "min_concurrent_requests=%s, max_concurrent_requests=%s, "
            "min_requests_per_minute=%s, max_requests_per_minute=%s, "
            "min_upload_bytes_per_day=%s, max_upload_bytes_per_day=%s, "
            "max_sessions=%s, max_request_body_bytes=%s, updated_by=%s, updated_at=%s "
            "WHERE user_id=%s",
            [*values, str(actor_uid or "")[:64], now, uid],
        )
    except Exception:
        affected = 0
    if not affected:
        exists = dao_base.query_one(
            "SELECT user_id FROM jac_resource_quota WHERE user_id=%s", (uid,))
        if not exists:
            try:
                dao_base.execute(
                    "INSERT INTO jac_resource_quota (user_id, min_concurrent_requests, "
                    "max_concurrent_requests, min_requests_per_minute, max_requests_per_minute, "
                    "min_upload_bytes_per_day, max_upload_bytes_per_day, max_sessions, "
                    "max_request_body_bytes, updated_by, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [uid, *values, str(actor_uid or "")[:64], now],
                )
            except Exception as exc:  # noqa: BLE001
                from core import db_driver
                if not db_driver.is_duplicate_key(exc):
                    raise
                dao_base.execute(
                    "UPDATE jac_resource_quota SET "
                    "min_concurrent_requests=%s, max_concurrent_requests=%s, "
                    "min_requests_per_minute=%s, max_requests_per_minute=%s, "
                    "min_upload_bytes_per_day=%s, max_upload_bytes_per_day=%s, "
                    "max_sessions=%s, max_request_body_bytes=%s, updated_by=%s, updated_at=%s "
                    "WHERE user_id=%s",
                    [*values, str(actor_uid or "")[:64], now, uid],
                )
    invalidate_policy_cache(uid)
    return effective_policy(uid)


def list_quotas(*, keyword: str = "", page: int = 1, page_size: int = 50) -> dict[str, Any]:
    page = max(1, int(page or 1))
    size = max(1, min(int(page_size or 50), 200))
    where = ""
    params: list[Any] = []
    if keyword:
        like = f"%{keyword.strip()}%"
        where = "WHERE username LIKE %s OR display_name LIKE %s OR user_uid LIKE %s"
        params = [like, like, like]
    total_row = dao_base.query_one(f"SELECT COUNT(*) AS c FROM jac_user {where}", params or None)
    total = int((total_row or {}).get("c") or 0)
    offset = (page - 1) * size
    rows = dao_base.query(
        f"SELECT id, user_uid, username, display_name, role, status FROM jac_user {where} "
        "ORDER BY id ASC LIMIT %s OFFSET %s",
        [*params, size, offset],
    )
    cfg = get_config()
    defaults = default_policy(cfg)
    quota_rows = dao_base.query(
        "SELECT user_id, min_concurrent_requests, max_concurrent_requests, "
        "min_requests_per_minute, max_requests_per_minute, min_upload_bytes_per_day, "
        "max_upload_bytes_per_day, max_sessions, max_request_body_bytes, updated_at "
        "FROM jac_resource_quota",
    )
    overrides = {int(r["user_id"]): r for r in quota_rows}
    items = []
    for row in rows:
        uid = int(row["id"])
        raw = overrides.get(uid) or {}
        policy = _clamp_policy(raw, cfg)
        items.append({
            "userUid": str(row.get("user_uid") or ""),
            "username": row.get("username") or "",
            "displayName": row.get("display_name") or row.get("username") or "",
            "role": row.get("role") or "",
            "status": int(row.get("status") or 0),
            "overridden": bool(raw),
            "quota": policy_to_api(policy),
            "updatedAt": (str(raw.get("updated_at")) if raw.get("updated_at") else None),
        })
    return {
        "defaults": policy_to_api(defaults),
        "hardLimits": {
            "maxConcurrentRequests": int(cfg["hard_max_concurrent_requests"]),
            "maxRequestsPerMinute": int(cfg["hard_max_requests_per_minute"]),
            "maxUploadBytesPerDay": int(cfg["hard_max_upload_bytes_per_day"]),
            "maxSessions": int(cfg["hard_max_sessions"]),
            "maxRequestBodyBytes": min(
                int(cfg["global_max_request_body_bytes"]), int(cfg["max_request_body_bytes"])),
        },
        "items": items,
        "total": total,
        "page": page,
        "pageSize": size,
    }


def _today_key(now_ts: float | None = None) -> str:
    ts = time.time() if now_ts is None else now_ts
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y%m%d")


def get_usage(user_id: int, day: str | None = None) -> dict[str, int]:
    uid = int(user_id)
    day = day or _today_key()
    try:
        row = dao_base.query_one(
            "SELECT request_bytes, request_count FROM jac_resource_usage "
            "WHERE user_id=%s AND day=%s",
            (uid, day),
        )
        if row:
            return {
                "request_bytes": int(row.get("request_bytes") or 0),
                "request_count": int(row.get("request_count") or 0),
            }
    except Exception:  # noqa: BLE001
        logger.debug("读取账号资源用量失败", exc_info=False)
    return {"request_bytes": 0, "request_count": 0}


def record_usage(user_id: int, nbytes: int, day: str | None = None) -> None:
    uid = int(user_id)
    nbytes = max(0, int(nbytes or 0))
    day = day or _today_key()
    now = _fmt_now()
    try:
        affected = dao_base.execute(
            "UPDATE jac_resource_usage SET request_bytes=request_bytes+%s, "
            "request_count=request_count+1, updated_at=%s WHERE user_id=%s AND day=%s",
            (nbytes, now, uid, day),
        )
        if affected:
            return
        try:
            dao_base.execute(
                "INSERT INTO jac_resource_usage (user_id, day, request_bytes, "
                "request_count, updated_at) VALUES (%s,%s,%s,1,%s)",
                (uid, day, nbytes, now),
            )
        except Exception as exc:  # noqa: BLE001
            from core import db_driver
            if not db_driver.is_duplicate_key(exc):
                raise
            dao_base.execute(
                "UPDATE jac_resource_usage SET request_bytes=request_bytes+%s, "
                "request_count=request_count+1, updated_at=%s WHERE user_id=%s AND day=%s",
                (nbytes, now, uid, day),
            )
    except Exception:  # noqa: BLE001 - 用量统计失败不阻断已通过校验的请求
        logger.debug("记录账号资源用量失败", exc_info=False)


class Lease:
    __slots__ = ("user_id", "released")

    def __init__(self, user_id: int | None) -> None:
        self.user_id = user_id
        self.released = False


def admit(user_id: int | None, *, method: str, content_length: int = 0,
          now_ts: float | None = None) -> Lease:
    """准入控制：体量 → 全局并发 → 账号并发 → 账号频率 → 日字节配额。"""
    global _GLOBAL_INFLIGHT
    cfg = get_config()
    uid = int(user_id) if user_id else None
    policy = effective_policy(uid) if uid else None
    cl = max(0, int(content_length or 0))
    body_limit = min(
        int(cfg["global_max_request_body_bytes"]),
        int(policy["max_request_body_bytes"]) if policy else int(cfg["global_max_request_body_bytes"]),
    )
    if cl > body_limit:
        raise QuotaExceeded(
            "request_body_limit", "request_body", limit=body_limit, active=cl,
            status=413, message="请求体超过允许的最大大小",
        )
    day = _today_key(now_ts)
    write_method = method.upper() in ("POST", "PUT", "PATCH")
    if uid and policy and write_method and cl > 0:
        used = get_usage(uid, day)["request_bytes"]
        limit = int(policy["max_upload_bytes_per_day"])
        if used + cl > limit:
            raise QuotaExceeded(
                "upload_quota_exceeded", "upload_bytes", limit=limit, active=used + cl,
            )
    now = time.time() if now_ts is None else float(now_ts)
    with _COUNT_LOCK:
        global_cur = _GLOBAL_INFLIGHT
        if global_cur + 1 > int(cfg["global_max_inflight_requests"]):
            raise QuotaExceeded(
                "global_inflight_limit", "inflight_requests",
                limit=int(cfg["global_max_inflight_requests"]), active=global_cur,
                retry_after=1,
            )
        if uid and policy:
            acct_cur = int(_ACCOUNT_INFLIGHT.get(uid, 0))
            acct_max = int(policy["max_concurrent_requests"])
            if acct_cur + 1 > acct_max:
                raise QuotaExceeded(
                    "account_concurrency_limit", "account_inflight_requests",
                    limit=acct_max, active=acct_cur, retry_after=1,
                )
            minute = int(now // 60)
            win, count = _RATE_WINDOWS.get(uid, (minute, 0))
            if win != minute:
                win, count = minute, 0
            rate_max = int(policy["max_requests_per_minute"])
            if count + 1 > rate_max:
                retry_after = max(1, 60 - int(now % 60))
                raise QuotaExceeded(
                    "account_rate_limit", "account_requests_per_minute",
                    limit=rate_max, active=count, retry_after=retry_after,
                )
            _RATE_WINDOWS[uid] = (win, count + 1)
            _ACCOUNT_INFLIGHT[uid] = acct_cur + 1
        _GLOBAL_INFLIGHT = global_cur + 1
    lease = Lease(uid)
    if uid and cl > 0 and write_method:
        record_usage(uid, cl, day)
    return lease


def release(lease: Lease | None) -> None:
    if lease is None or lease.released:
        return
    lease.released = True
    with _COUNT_LOCK:
        global _GLOBAL_INFLIGHT
        _GLOBAL_INFLIGHT = max(0, _GLOBAL_INFLIGHT - 1)
        if lease.user_id:
            cur = int(_ACCOUNT_INFLIGHT.get(int(lease.user_id), 0))
            if cur <= 1:
                _ACCOUNT_INFLIGHT.pop(int(lease.user_id), None)
            else:
                _ACCOUNT_INFLIGHT[int(lease.user_id)] = cur - 1


def reset_runtime_state() -> None:
    """测试/维护用：清空进程内并发与频率计数。"""
    global _GLOBAL_INFLIGHT
    with _COUNT_LOCK:
        _GLOBAL_INFLIGHT = 0
        _ACCOUNT_INFLIGHT.clear()
        _RATE_WINDOWS.clear()
    invalidate_policy_cache()


def resource_status() -> dict[str, Any]:
    cfg = get_config()
    now = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
    active_sessions = 0
    active_users = 0
    try:
        row = dao_base.query_one(
            "SELECT COUNT(*) AS c, COUNT(DISTINCT user_id) AS u FROM jac_auth_session "
            "WHERE revoked_at IS NULL AND idle_expires_at > %s AND absolute_expires_at > %s",
            (now, now),
        ) or {}
        active_sessions = int(row.get("c") or 0)
        active_users = int(row.get("u") or 0)
    except Exception:  # noqa: BLE001
        pass
    with _COUNT_LOCK:
        inflight = _GLOBAL_INFLIGHT
        accounts = dict(_ACCOUNT_INFLIGHT)
        rate_window = {str(k): v[1] for k, v in _RATE_WINDOWS.items()}
    acfg = auth_config()
    return {
        "globalMaxInflightRequests": int(cfg["global_max_inflight_requests"]),
        "globalMaxRequestBodyBytes": int(cfg["global_max_request_body_bytes"]),
        "inflightRequests": inflight,
        "accountInflightRequests": {str(k): int(v) for k, v in accounts.items()},
        "accountRateWindowRequests": rate_window,
        "maxTotalSessions": int(acfg["max_total_sessions"]),
        "maxSessionsPerAccount": int(acfg["max_sessions_per_account"]),
        "activeSessions": active_sessions,
        "activeSessionAccounts": active_users,
        "idleTtlSeconds": int(acfg["idle_ttl_seconds"]),
        "absoluteTtlSeconds": int(acfg["absolute_ttl_seconds"]),
    }
