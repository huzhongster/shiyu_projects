"""账号有效期（``sys_user.expire_at``）的解析、判定与写入。

集中处理「到期」这一件事，避免判定逻辑散落在 auth / deps / 前端三处各写一份：

- :func:`parse_expire` 把前端传来的日期串归一化为**当日 23:59:59**，纯日期语义即
  「这一天还能用，第二天 0 点起失效」。
- :func:`account_state` 输出前端横幅/标签所需的全部信息（``NONE/NORMAL/SOON/EXPIRED``）。
- :func:`extend_expire` 顺延的基准是 ``max(now, 原有效期)``：提前续费不浪费天数，
  过期后续费也不会得到一份「已经过掉一半」的有效期。
- :class:`ExpiryService` 是唯一写 ``expire_at`` 的地方（管理员设置 / 续费 / 批量）。

约定：``expire_at is None`` 表示**永久有效**（历史数据全部如此，零回归）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.services.base import BaseService, parse_datetime

#: 一条有效期的日终时刻（纯日期输入按此补齐）
END_OF_DAY = dt.time(23, 59, 59)

#: 账号状态标签
STATE_NONE = "NONE"
STATE_NORMAL = "NORMAL"
STATE_SOON = "SOON"
STATE_EXPIRED = "EXPIRED"


def now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def parse_expire(value: Any, *, label: str = "失效日期") -> dt.datetime | None:
    """把 ``expireAt`` 归一化为本地 naive datetime。

    - ``None`` / ``""`` → ``None``（永久有效）
    - ``"2027-01-31"`` → ``2027-01-31 23:59:59``
    - 带时区的 ISO 串 → 去掉时区后使用
    """
    if value in (None, ""):
        return None
    parsed = parse_datetime(value, label)
    if parsed is None:
        return None
    parsed = parsed.replace(microsecond=0)
    if isinstance(value, str) and len(value.strip()) <= 10:
        parsed = dt.datetime.combine(parsed.date(), END_OF_DAY)
    elif parsed.time() == dt.time(0, 0):
        # 前端只传了日期部分（``2027-01-31T00:00:00``）时同理视为当日日终
        parsed = dt.datetime.combine(parsed.date(), END_OF_DAY)
    return parsed


def is_expired(expire_at: dt.datetime | None, at: dt.datetime | None = None) -> bool:
    if expire_at is None:
        return False
    return expire_at <= (at or now())


def days_left(expire_at: dt.datetime | None, at: dt.datetime | None = None) -> int | None:
    """剩余自然日；已过期返回负数（-1 表示昨天到期）。"""
    if expire_at is None:
        return None
    moment = at or now()
    return (expire_at.date() - moment.date()).days


def _notice_days() -> list[int]:
    from app.core.config import get_settings

    raw = str(get_settings().billing_notice_days or "")
    days: list[int] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            days.append(int(chunk))
    return sorted(set(days), reverse=True) or [7, 3, 1]


def account_state(
    expire_at: dt.datetime | None,
    at: dt.datetime | None = None,
) -> dict[str, Any]:
    """账号有效期状态快照（供接口返回与前端标签/横幅使用）。"""
    from app.core.config import get_settings

    moment = at or now()
    settings = get_settings()
    left = days_left(expire_at, moment)
    if expire_at is None:
        state = STATE_NONE
        message = "永久有效"
    elif left is not None and left < 0 or is_expired(expire_at, moment):
        state = STATE_EXPIRED
        message = f"账号已于 {expire_at:%Y-%m-%d} 到期，请充值续费"
    elif left is not None and left <= max(_notice_days()):
        state = STATE_SOON
        message = f"账号将于 {expire_at:%Y-%m-%d} 到期（还剩 {left} 天）"
    else:
        state = STATE_NORMAL
        message = f"有效期至 {expire_at:%Y-%m-%d}"
    return {
        "expireAt": expire_at.strftime("%Y-%m-%d %H:%M:%S") if expire_at else None,
        "daysLeft": left,
        "state": state,
        "message": message,
        #: 前端据此决定是否展示「去续费」入口
        "renewable": state in (STATE_SOON, STATE_EXPIRED),
        "noticeDays": _notice_days(),
        "billingEnabled": bool(settings.billing_enabled),
    }


def extend_expire(
    current: dt.datetime | None,
    days: int,
    at: dt.datetime | None = None,
) -> dt.datetime:
    """按天数顺延：基准取 ``max(now, 原有效期)``。"""
    if days <= 0:
        raise AppError(ErrorCode.VALIDATION, "续费天数必须大于 0", detail={"field": "days"})
    moment = at or now()
    base = moment if current is None or current < moment else current
    return base + dt.timedelta(days=days)


def expired_detail(expire_at: dt.datetime | None, at: dt.datetime | None = None) -> dict[str, Any]:
    """``ACCOUNT_EXPIRED`` 的 ``detail``：够前端直接渲染续费引导。"""
    state = account_state(expire_at, at)
    return {
        "expireAt": state["expireAt"],
        "daysLeft": state["daysLeft"],
        "state": state["state"],
        "message": state["message"],
        "renewPath": "/billing",
    }


class ExpiryService(BaseService):
    """管理员侧的有效期写入（设置 / 顺延 / 批量）。"""

    def _user_repo(self):
        from app.repositories.system_repo import UserRepo

        return UserRepo(self.session)

    def _audit(self, *, user_id: int, summary: str, payload: dict | None = None) -> None:
        from app.services.system_service import AuditLogService

        AuditLogService(self.session).write(
            module="system",
            action="UPDATE",
            entity="user_expiry",
            entity_id=user_id,
            summary=summary,
            payload=payload,
        )

    @transactional
    async def set_expire(
        self,
        user_id: int,
        expire_at: Any,
        *,
        reason: str | None = None,
    ) -> dict:
        """覆盖式设置失效日；``None`` 表示恢复为永久有效。"""
        user = await self._user_repo().require(user_id, message="用户不存在")
        target = parse_expire(expire_at)
        before = user.expire_at
        user.expire_at = target
        user.expire_set_by = self.user_id
        user.expire_set_at = now()
        if reason:
            user.remark = str(reason)[:500]
        await self.session.flush()
        self._audit(
            user_id=user_id,
            summary=f"设置账号有效期：{before or '永久'} → {target or '永久'}",
            payload={
                "before": before.strftime("%Y-%m-%d %H:%M:%S") if before else None,
                "after": target.strftime("%Y-%m-%d %H:%M:%S") if target else None,
                "reason": reason,
            },
        )
        return self.serialize_user(user)

    @transactional
    async def renew(
        self,
        user_id: int,
        *,
        days: int | None = None,
        expire_at: Any = None,
        reason: str | None = None,
    ) -> dict:
        """续费：给 ``days`` 则顺延，给 ``expireAt`` 则覆盖式设置。"""
        user = await self._user_repo().require(user_id, message="用户不存在")
        before = user.expire_at
        if expire_at not in (None, ""):
            target = parse_expire(expire_at)
            if target is None:
                raise AppError(ErrorCode.VALIDATION, "续费日期不合法", detail={"field": "expireAt"})
        elif days:
            target = extend_expire(before, int(days))
        else:
            raise AppError(
                ErrorCode.MISSING_PARAM, "请提供续费天数或新的失效日期",
                detail={"fields": ["days", "expireAt"]},
            )
        user.expire_at = target
        user.expire_set_by = self.user_id
        user.expire_set_at = now()
        await self.session.flush()
        self._audit(
            user_id=user_id,
            summary=f"账号续费：{before or '永久'} → {target}",
            payload={
                "before": before.strftime("%Y-%m-%d %H:%M:%S") if before else None,
                "after": target.strftime("%Y-%m-%d %H:%M:%S"),
                "days": days,
                "reason": reason,
            },
        )
        return self.serialize_user(user)

    @transactional
    async def batch(
        self,
        user_ids: Iterable[int],
        *,
        mode: str = "SET",
        expire_at: Any = None,
        days: int | None = None,
        reason: str | None = None,
    ) -> dict:
        """批量设置/顺延。单个失败不影响其它人，逐条回收错误。"""
        mode = str(mode or "SET").upper()
        if mode not in ("SET", "EXTEND"):
            raise AppError(ErrorCode.ENUM_INVALID, "mode 取值不合法", detail={"field": "mode"})
        ids = [int(x) for x in dict.fromkeys(user_ids or [])]
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择要设置的用户", detail={"field": "userIds"})
        repo = self._user_repo()
        updated: list[int] = []
        errors: list[dict[str, Any]] = []
        target = parse_expire(expire_at) if mode == "SET" else None
        for user_id in ids:
            user = await repo.get_by_id(user_id)
            if user is None:
                errors.append({"userId": user_id, "message": "用户不存在"})
                continue
            before = user.expire_at
            if mode == "SET":
                user.expire_at = target
            else:
                try:
                    user.expire_at = extend_expire(before, int(days or 0))
                except AppError as exc:
                    errors.append({"userId": user_id, "message": exc.message})
                    continue
            user.expire_set_by = self.user_id
            user.expire_set_at = now()
            updated.append(user_id)
            self._audit(
                user_id=user_id,
                summary=f"批量{'设置' if mode == 'SET' else '顺延'}有效期："
                        f"{before or '永久'} → {user.expire_at or '永久'}",
                payload={"mode": mode, "days": days, "reason": reason},
            )
        await self.session.flush()
        return {"updated": len(updated), "userIds": updated, "errors": errors}

    @staticmethod
    def serialize_user(user: Any) -> dict:
        from app.schemas.serializer import serialize_row

        data = serialize_row(user)
        data["accountState"] = account_state(getattr(user, "expire_at", None))
        return data
