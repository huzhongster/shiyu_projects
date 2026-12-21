# -*- coding: utf-8 -*-
"""core.audit_log —— 防篡改结构化安全审计日志。

日志以 JSONL 追加到独立卷，每条记录使用 HMAC-SHA256 链接上一条哈希；
每日最后链状态写入数据库锚点，验证器可发现删除、插入、截断和改写。
只接受固定白名单字段，不记录请求体、查询值、令牌、密码、PII 或系统指纹。
"""
from __future__ import annotations

import contextlib
import contextvars
import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from core.paths import PROJECT_ROOT

logger = logging.getLogger("jac_s800.audit_log")

_EMIT_LOCK = threading.RLock()
_SUSPEND = contextvars.ContextVar("jac_audit_suspend", default=False)
_KEY_FALLBACK = "jac-audit-development-only-hmac-key"
_DETAIL_KEYS = frozenset({
    "method", "status", "durationMs", "validation", "permission", "backend",
    "latencyMs", "errorType", "role", "changed", "count", "page", "channel",
    "result", "targetType", "operation", "eventId", "success",
    "resource", "limit", "active", "min", "max",
})
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:@/-]{1,128}$")


def _is_prod() -> bool:
    return (os.environ.get("JAC_ENV") or "").strip().lower() in ("prod", "production")


def audit_dir() -> Path:
    raw = (os.environ.get("JAC_AUDIT_LOG_DIR") or "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else PROJECT_ROOT / p
    if _is_prod():
        return Path("/var/log/jac-audit")
    return PROJECT_ROOT / "logs" / "audit"


def stream_id() -> str:
    return (os.environ.get("JAC_AUDIT_STREAM") or "primary").strip()[:64] or "primary"


def key_id() -> str:
    return (os.environ.get("JAC_LOG_KEY_ID") or "v1").strip()[:32] or "v1"


def _key() -> bytes:
    raw = (os.environ.get("JAC_LOG_HMAC_KEY") or "").strip()
    if raw:
        return raw.encode("utf-8")
    if _is_prod():
        raise RuntimeError("生产环境必须配置 JAC_LOG_HMAC_KEY")
    return _KEY_FALLBACK.encode("utf-8")


def _retention_days() -> int:
    try:
        days = int(os.environ.get("JAC_AUDIT_RETENTION_DAYS") or 190)
    except ValueError:
        days = 190
    return max(180, days)


def _anchor_interval() -> int:
    try:
        return max(0, int(os.environ.get("JAC_AUDIT_ANCHOR_INTERVAL") or 20))
    except ValueError:
        return 20


def _clean(value: Any, limit: int = 128) -> str | None:
    if value is None:
        return None
    text = str(value)
    text = "".join(" " if ord(ch) < 32 else ch for ch in text).strip()
    try:
        from core.logging_setup import mask_text

        text = mask_text(text)
    except Exception:  # noqa: BLE001
        pass
    return text[:limit] or None


def _safe_id(value: Any) -> str | None:
    text = _clean(value, 128)
    if not text:
        return None
    if "@" in text or re.fullmatch(r"1[3-9]\d{9}", text) or re.fullmatch(r"\d{17}[\dXx]", text):
        return None
    return text if _SAFE_ID.match(text) else None


def _sanitize_details(details: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (details or {}).items():
        if key not in _DETAIL_KEYS:
            continue
        if key == "changed":
            if isinstance(value, (list, tuple, set)):
                out[key] = [_clean(x, 64) for x in list(value)[:40] if _clean(x, 64)]
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str):
            cleaned = _clean(value, 128)
            if cleaned:
                out[key] = cleaned
    return out


def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _record_hash(key: bytes, prev_hash: str, payload: dict[str, Any]) -> str:
    msg = prev_hash.encode("ascii") + b"\n" + _canonical(payload)
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def _state_path(directory: Path) -> Path:
    return directory / ".chain-state.json"


def _recover_state(directory: Path) -> dict[str, Any]:
    state = {"seq": 0, "hash": "0" * 64, "day": ""}
    files = sorted(directory.glob("audit-*.jsonl"))
    for path in reversed(files):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            return {"seq": int(rec.get("seq") or 0), "hash": str(rec.get("hash") or "0" * 64),
                    "day": str(rec.get("day") or "")}
    return state


def _read_state(directory: Path) -> dict[str, Any]:
    p = _state_path(directory)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and int(data.get("seq") or 0) >= 0:
            return data
    except (OSError, ValueError, TypeError):
        pass
    return _recover_state(directory)


def _write_state(directory: Path, state: dict[str, Any]) -> None:
    p = _state_path(directory)
    fd, tmp = tempfile.mkstemp(prefix=".chain-", dir=str(directory))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    finally:
        with contextlib.suppress(OSError):
            Path(tmp).unlink(missing_ok=True)


def _append_line(path: Path, line: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
    try:
        with contextlib.suppress(OSError):
            os.chmod(path, 0o640)
        os.write(fd, (line + "\n").encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_anchor(rec: dict[str, Any]) -> None:
    token = _SUSPEND.set(True)
    try:
        from dao import base as db

        now = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "INSERT INTO jac_audit_anchor (stream_id, day, seq, hash, key_id, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (stream_id(), rec["day"], int(rec["seq"]), rec["hash"], key_id(), now),
        )
    except Exception:  # noqa: BLE001
        logger.warning("写入审计日志锚点失败", exc_info=False)
    finally:
        _SUSPEND.reset(token)


def _purge_old_files(directory: Path, today: datetime) -> list[str]:
    removed: list[str] = []
    cutoff = (today.date() - timedelta(days=_retention_days())).strftime("%Y%m%d")
    for pattern in ("audit-*.jsonl",):
        for path in directory.glob(pattern):
            m = re.fullmatch(r"audit-(\d{8})\.jsonl", path.name)
            if m and m.group(1) < cutoff:
                with contextlib.suppress(OSError):
                    path.unlink()
                    removed.append(path.name)
    return removed


def emit(event: str, outcome: str = "success", *, actor: Any = None,
         target: Any = None, request_id: Any = None, route: Any = None,
         reason: Any = None, details: dict[str, Any] | None = None) -> bool:
    """追加一条防篡改审计事件；失败不抛异常，返回是否成功。"""
    if _SUSPEND.get():
        return False
    event_name = _clean(event, 96)
    result = _clean(outcome, 16) or "success"
    if not event_name or result not in ("success", "failure", "blocked"):
        return False
    payload = {
        "v": 1,
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "day": datetime.now(timezone.utc).strftime("%Y%m%d"),
        "event": event_name,
        "outcome": result,
        "actor": _safe_id(actor),
        "target": _safe_id(target),
        "requestId": _safe_id(request_id),
        "route": _clean(route, 160),
        "reason": _clean(reason, 64),
        "details": _sanitize_details(details),
    }
    directory = audit_dir()
    try:
        with _EMIT_LOCK:
            directory.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(directory, 0o750)
            lock_path = directory / ".append.lock"
            with open(lock_path, "a+", encoding="utf-8") as lock_fh:
                with contextlib.suppress(OSError):
                    os.chmod(lock_path, 0o640)
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                try:
                    state = _read_state(directory)
                    seq = int(state.get("seq") or 0) + 1
                    prev = str(state.get("hash") or ("0" * 64))
                    payload["seq"] = seq
                    key = _key()
                    digest = _record_hash(key, prev, payload)
                    record = {**payload, "prev": prev, "hash": digest}
                    path = directory / f"audit-{payload['day']}.jsonl"
                    _append_line(path, json.dumps(record, ensure_ascii=False,
                                                  separators=(",", ":")))
                    prev_day = str(state.get("day") or "")
                    if prev_day and prev_day != payload["day"] and _anchor_interval() > 0:
                        _write_anchor({"day": prev_day, "seq": int(state.get("seq") or 0),
                                       "hash": prev})
                    _write_state(directory, {"seq": seq, "hash": digest,
                                             "day": payload["day"]})
                    interval = _anchor_interval()
                    if interval and seq % interval == 0:
                        _write_anchor({"day": payload["day"], "seq": seq, "hash": digest})
                    _purge_old_files(directory, datetime.now(timezone.utc))
                    return True
                finally:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except Exception:  # noqa: BLE001
        logger.error("写入审计日志失败 | event=%s", event_name)
        return False


def _iter_records(directory: Path, start_day: str | None = None,
                  end_day: str | None = None) -> Iterable[tuple[Path, int, dict[str, Any]]]:
    for path in sorted(directory.glob("audit-*.jsonl")):
        m = re.fullmatch(r"audit-(\d{8})\.jsonl", path.name)
        if not m:
            continue
        day = m.group(1)
        if start_day and day < start_day:
            continue
        if end_day and day > end_day:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                rec = {"_invalid": True}
            yield path, lineno, rec


def query(*, start_day: str | None = None, end_day: str | None = None,
          event: str | None = None, outcome: str | None = None,
          actor: str | None = None, page: int = 1, page_size: int = 100) -> dict[str, Any]:
    page = max(1, min(int(page or 1), 10000))
    size = max(1, min(int(page_size or 100), 500))
    matched: list[dict[str, Any]] = []
    for _, _, rec in _iter_records(audit_dir(), start_day, end_day):
        if rec.get("_invalid"):
            continue
        if event and rec.get("event") != event:
            continue
        if outcome and rec.get("outcome") != outcome:
            continue
        if actor and rec.get("actor") != actor:
            continue
        matched.append(rec)
    matched.sort(key=lambda r: int(r.get("seq") or 0), reverse=True)
    total = len(matched)
    offset = (page - 1) * size
    items = [{
        "seq": r.get("seq"), "ts": r.get("ts"), "event": r.get("event"),
        "outcome": r.get("outcome"), "actor": r.get("actor"),
        "target": r.get("target"), "requestId": r.get("requestId"),
        "route": r.get("route"), "reason": r.get("reason"), "details": r.get("details") or {},
        "hash": r.get("hash"), "prev": r.get("prev"),
    } for r in matched[offset:offset + size]]
    return {"items": items, "total": total, "page": page, "pageSize": size}


def verify(*, start_day: str | None = None, end_day: str | None = None) -> dict[str, Any]:
    directory = audit_dir()
    errors: list[str] = []
    records = 0
    prev_hash: str | None = None
    prev_seq: int | None = None
    first_seq = None
    last_seq = None
    key = _key()
    anchor_rows: list[dict[str, Any]] = []
    _tok = _SUSPEND.set(True)
    try:
        with contextlib.suppress(Exception):
            from dao import base as db

            anchor_rows = db.query(
                "SELECT day, seq, hash FROM jac_audit_anchor WHERE stream_id=%s",
                (stream_id(),),
            )
    finally:
        _SUSPEND.reset(_tok)
    anchors_by_day: dict[str, list[dict[str, Any]]] = {}
    for row in anchor_rows:
        anchors_by_day.setdefault(str(row.get("day") or ""), []).append(row)

    seen_by_day: dict[str, list[tuple[int, str]]] = {}
    for path, lineno, rec in _iter_records(directory, start_day, end_day):
        records += 1
        if rec.get("_invalid"):
            errors.append(f"{path.name}:{lineno}: invalid JSON")
            continue
        seq = int(rec.get("seq") or 0)
        if first_seq is None:
            first_seq = seq
        last_seq = seq
        if prev_seq is not None and seq != prev_seq + 1:
            errors.append(f"{path.name}:{lineno}: sequence gap {prev_seq}->{seq}")
        if prev_hash is not None and rec.get("prev") != prev_hash:
            errors.append(f"{path.name}:{lineno}: prev hash mismatch")
        body = {k: v for k, v in rec.items() if k not in ("prev", "hash")}
        expected = _record_hash(key, str(rec.get("prev") or ""), body)
        if not hmac.compare_digest(expected, str(rec.get("hash") or "")):
            errors.append(f"{path.name}:{lineno}: hash mismatch seq={seq}")
        prev_seq, prev_hash = seq, str(rec.get("hash") or "")
        day = str(rec.get("day") or "")
        seen_by_day.setdefault(day, []).append((seq, str(rec.get("hash") or "")))

    # 锚点校验：窗口内某日日志被整日删除或尾部截断都能发现
    cutoff_day = (datetime.now(timezone.utc).date() - timedelta(days=_retention_days())).strftime("%Y%m%d")
    for day, anchors in anchors_by_day.items():
        if day < cutoff_day:
            continue
        if start_day and day < start_day:
            continue
        if end_day and day > end_day:
            continue
        seen = seen_by_day.get(day, [])
        if not seen:
            errors.append(f"{day}: anchored log missing")
            continue
        by_seq = {seq: h for seq, h in seen}
        max_seq = max(by_seq)
        for anchor in anchors:
            aseq = int(anchor.get("seq") or 0)
            if max_seq < aseq:
                errors.append(f"{day}: log truncated before anchor seq={aseq}")
            elif by_seq.get(aseq) != str(anchor.get("hash") or ""):
                errors.append(f"{day}: anchor hash mismatch seq={aseq}")
    return {
        "valid": not errors,
        "stream": stream_id(),
        "records": records,
        "firstSeq": first_seq,
        "lastSeq": last_seq,
        "errors": errors[:50],
        "keyId": key_id(),
        "anchors": len(anchor_rows),
    }


def purge_old_audit_logs(today: datetime | None = None) -> list[str]:
    directory = audit_dir()
    return _purge_old_files(directory, today or datetime.now(timezone.utc))


def snapshot_security_config(cfg: dict[str, Any]) -> None:
    """记录认证安全配置基线与变更（只记录非敏感键名）。"""
    safe_keys = (
        "require_https", "idle_ttl_seconds", "absolute_ttl_seconds",
        "captcha_ttl_seconds", "captcha_length", "captcha_max_failures",
        "password_min_length", "privileged_password_min_length",
        "password_history", "password_expire_days", "privileged_password_expire_days",
        "temp_password_ttl_seconds", "otp_ttl_seconds", "otp_max_attempts",
        "idle_warning_seconds", "activity_window_seconds",
        "max_sessions_per_account", "max_total_sessions",
    )
    snap = {k: cfg.get(k) for k in safe_keys if k in cfg}
    canonical = json.dumps(snap, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    try:
        from dao import base as db

        row = db.query_one("SELECT config_hash, config_snapshot FROM jac_auth_config_state WHERE id=1")
        now = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        if not row:
            db.execute(
                "INSERT INTO jac_auth_config_state (id, config_hash, config_snapshot, updated_at) "
                "VALUES (1,%s,%s,%s)", (digest, canonical, now),
            )
            emit("security_config.baseline", "success", details={"changed": list(snap)})
            return
        if row.get("config_hash") != digest:
            old = {}
            with contextlib.suppress(Exception):
                old = json.loads(str(row.get("config_snapshot") or "{}"))
            changed = sorted(k for k in snap if snap.get(k) != old.get(k))
            db.execute(
                "UPDATE jac_auth_config_state SET config_hash=%s, config_snapshot=%s, "
                "updated_at=%s WHERE id=1", (digest, canonical, now),
            )
            emit("security_config.changed", "success", details={"changed": changed})
    except Exception:  # noqa: BLE001
        logger.warning("记录安全配置基线失败", exc_info=False)
