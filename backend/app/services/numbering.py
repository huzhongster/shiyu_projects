"""单号生成（严格走 ``number_serial`` 自增，禁止 MAX(no)+1）。"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import get_ctx
from app.infra.sequence import next_serial
from app.models.config import NumberRule


@dataclass(frozen=True, slots=True)
class RuleDefault:
    prefix: str
    date_pattern: str
    digits: int
    reset_cycle: str = "DAY"
    separator: str = ""


#: 内置单号规则（与 ``docs/01`` 单号约定一致）
DEFAULT_RULES: dict[str, RuleDefault] = {
    "work_order": RuleDefault("WO", "yyyyMMdd", 4),
    "work_order_out": RuleDefault("WO", "yyyyMMdd", 4),
    "work_report": RuleDefault("RP", "yyyyMMdd", 5),
    "stock_in": RuleDefault("SI", "yyyyMMdd", 4),
    "stock_out": RuleDefault("SO", "yyyyMMdd", 4),
    "stock_transfer": RuleDefault("ST", "yyyyMMdd", 4),
    "stock_adjust": RuleDefault("SA", "yyyyMMdd", 4),
    "stocktake": RuleDefault("PD", "yyyyMMdd", 3),
    "purchase_order": RuleDefault("PO", "yyyyMMdd", 4),
    "purchase_receipt": RuleDefault("PR", "yyyyMMdd", 4),
    "purchase_return": RuleDefault("PT", "yyyyMMdd", 3),
    "sales_order": RuleDefault("XS", "yyyyMMdd", 4),
    "shipment": RuleDefault("FH", "yyyyMMdd", 4),
    "sales_return": RuleDefault("XT", "yyyyMMdd", 3),
    "outsource_order": RuleDefault("WW", "yyyyMMdd", 3),
    "rework_order": RuleDefault("RW", "yyyyMMdd", 3),
    "scrap_order": RuleDefault("SC", "yyyyMMdd", 3),
    "inspection": RuleDefault("QC", "yyyyMMdd", 4),
    # ---- 财务 / 成本 / MRP（FN-007~023、PU-006~016）
    "receivable": RuleDefault("AR", "yyyyMMdd", 3),
    "payable": RuleDefault("AP", "yyyyMMdd", 3),
    "finance_receipt": RuleDefault("SK", "yyyyMMdd", 3),
    "finance_payment": RuleDefault("FK", "yyyyMMdd", 3),
    "statement": RuleDefault("DZ", "yyyyMMdd", 3),
    "cost_snapshot": RuleDefault("CB", "yyyyMMdd", 3),
    "cost_overhead": RuleDefault("FY", "yyyyMMdd", 3),
    "mrp_run": RuleDefault("MRP", "yyyyMMdd", 3),
    "wage_adjustment": RuleDefault("AD", "yyyyMM", 4),
    # ---- 报价链 / 让步接收 / 工程变更（第三批）
    "quotation": RuleDefault("BJ", "yyyyMMdd", 4),
    "concession": RuleDefault("RC", "yyyyMMdd", 3),
    "ecn": RuleDefault("ECN", "yyyyMMdd", 3),
    "import_job": RuleDefault("IM", "yyyyMMddHHmmss", 0, "NONE"),
    "export_job": RuleDefault("EX", "yyyyMMddHHmmss", 0, "NONE"),
    # ---- 图纸 / 排产 / 安灯 / 售后 / 打印（第四批）
    "drawing": RuleDefault("DWG", "yyyyMMdd", 4),
    "complaint": RuleDefault("CP", "yyyyMMdd", 4),
    "after_sales": RuleDefault("AS", "yyyyMMdd", 4),
    "andon": RuleDefault("AD", "yyyyMMdd", 4),
    "schedule_run": RuleDefault("SR", "yyyyMMdd", 3),
    "label_print": RuleDefault("PJ", "yyyyMMdd", 4),
    # ---- 账号有效期与在线续费（docs/17）
    "saas_order": RuleDefault("PA", "yyyyMMdd", 4),
}

_DATE_FORMATS = {
    "yyyyMMdd": "%Y%m%d",
    "yyyyMM": "%Y%m",
    "yyyy": "%Y",
    "yyyyMMddHHmmss": "%Y%m%d%H%M%S",
    "yyMMdd": "%y%m%d",
}


def _date_part(pattern: str, when: dt.datetime) -> str:
    fmt = _DATE_FORMATS.get(pattern)
    if fmt is None:
        return ""
    return when.strftime(fmt)


def _period_key(cycle: str, when: dt.datetime) -> str:
    return {
        "DAY": when.strftime("%Y%m%d"),
        "MONTH": when.strftime("%Y%m"),
        "YEAR": when.strftime("%Y"),
        "NONE": "",
    }.get(cycle.upper(), when.strftime("%Y%m%d"))


class NumberService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._cache: dict[str, NumberRule] = {}

    async def _rule(self, rule_key: str) -> tuple[str, str, int, str, str]:
        cached = self._cache.get(rule_key)
        if cached is None:
            stmt = (
                select(NumberRule)
                .where(
                    NumberRule.tenant_id == get_ctx().tenant_id,
                    NumberRule.rule_key == rule_key,
                    NumberRule.is_deleted == 0,
                    NumberRule.status == "ACTIVE",
                )
                .limit(1)
            )
            cached = (await self.session.execute(stmt)).scalars().first()
            if cached is not None:
                self._cache[rule_key] = cached
        if cached is not None:
            return (
                cached.prefix or "",
                cached.date_pattern or "",
                int(cached.digits or 0),
                cached.reset_cycle or "DAY",
                cached.separator or "",
            )
        default = DEFAULT_RULES.get(rule_key) or RuleDefault("NO", "yyyyMMdd", 4)
        return default.prefix, default.date_pattern, default.digits, default.reset_cycle, default.separator

    async def generate(self, rule_key: str, *, when: dt.datetime | None = None) -> str:
        prefix, pattern, digits, cycle, separator = await self._rule(rule_key)
        moment = when or dt.datetime.now()
        period = _period_key(cycle, moment)
        seq = await next_serial(
            self.session,
            tenant_id=get_ctx().tenant_id or 1,
            rule_key=rule_key,
            period_key=period,
        )
        parts = [prefix, separator, _date_part(pattern, moment)]
        if digits > 0:
            parts.append(str(seq).zfill(digits))
        return "".join(part for part in parts if part)

    async def preview(self, rule_key: str, *, when: dt.datetime | None = None) -> str:
        prefix, pattern, digits, cycle, separator = await self._rule(rule_key)
        moment = when or dt.datetime.now()
        seed = "1".zfill(digits) if digits > 0 else ""
        return "".join(p for p in [prefix, separator, _date_part(pattern, moment), seed] if p)


def preview_no(
    prefix: str, date_pattern: str = "yyyyMMdd", digits: int = 4,
    separator: str = "", *, when: dt.datetime | None = None,
) -> str:
    """根据规则参数生成一个样例单号（不做占号）。"""
    moment = when or dt.datetime.now()
    seed = "1".zfill(digits) if digits > 0 else ""
    return "".join(part for part in (prefix, separator, _date_part(date_pattern, moment), seed) if part)


def split_no(no: str) -> tuple[str, str]:
    """拆出前缀与流水号（用于展示）。"""
    digits = ""
    for ch in reversed(no):
        if ch.isdigit():
            digits = ch + digits
        else:
            break
    return no[: len(no) - len(digits)], digits


__all__ = ["NumberService", "DEFAULT_RULES", "split_no", "preview_no"]
