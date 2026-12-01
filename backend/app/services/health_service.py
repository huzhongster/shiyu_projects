"""租户定制健康度（F-PLT-007 / BR-PLT-070..072）。

用「定制资产加权分」衡量一个租户离标准产品有多远：

===============  =====  ====================================
资产             权重   说明
===============  =====  ====================================
自建字段         1      每个 custom_field
校验规则         2      每个 validate_rule
自定义事件       3      每个 custom_event
打印模板         2      每个 print_template
看板             3      每个 dashboard
自定义计价方案   5      非内置模板的 pay_scheme
术语别名         0.5    每个 term_alias
手工 DDL         10     每个已执行的字段层迁移（field_storage_meta）
===============  =====  ====================================

档位：``<=30`` 标准产品 / ``31..60`` 项目型 / ``61..100`` 定制预警 /
``>100`` 产品外。**超过 60 分禁止导出为配置包**（BR-PLT-071），
因为这类租户的配置已经无法被其他客户安全复用。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.models.config import (
    CustomEvent,
    CustomField,
    FieldStorageMeta,
    PrintTemplate,
    ValidateRule,
)
from app.models.master import PayScheme
from app.models.platform import ImplEffortLog, TenantHealthDaily, TermAlias
from app.models.report import Dashboard
from app.models.tenant import Tenant
from app.infra.db import transactional
from app.services.base import BaseService

#: 资产权重表（顺序即展示顺序）
WEIGHTS: tuple[tuple[str, str, float], ...] = (
    ("customField", "自建字段", 1.0),
    ("validateRule", "校验规则", 2.0),
    ("printTemplate", "打印模板", 2.0),
    ("customEvent", "自定义事件", 3.0),
    ("dashboard", "自定义看板", 3.0),
    ("payScheme", "自定义计价方案", 5.0),
    ("manualDdl", "手工字段迁移", 10.0),
    ("termAlias", "术语别名", 0.5),
)

#: 档位边界（含上界）
TIERS: tuple[tuple[float, str, str], ...] = (
    (30, "STANDARD", "标准产品"),
    (60, "PROJECT", "项目型定制"),
    (100, "CUSTOM_WARN", "定制预警"),
    (float("inf"), "OUT_OF_PRODUCT", "超出产品范围"),
)

#: 允许导出配置包的最高分（BR-PLT-071）
EXPORT_LIMIT = 60.0


def tier_of(score: float) -> tuple[str, str]:
    for limit, code, label in TIERS:
        if score <= limit:
            return code, label
    return "OUT_OF_PRODUCT", "超出产品范围"


class HealthService(BaseService):
    """定制健康度计算、每日快照与导出拦截。"""

    async def _count(self, model: type, *clauses: Any) -> int:
        stmt = select(func.count()).select_from(model).where(*clauses)
        if hasattr(model, "tenant_id"):
            stmt = stmt.where(model.tenant_id == self.tenant_id)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted == 0)
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def compute(self, *, persist: bool = False) -> dict[str, Any]:
        counts: dict[str, int] = {}
        counts["customField"] = await self._count(CustomField)
        counts["validateRule"] = await self._count(ValidateRule)
        counts["printTemplate"] = await self._count(PrintTemplate)
        counts["customEvent"] = await self._count(CustomEvent)
        counts["dashboard"] = await self._count(Dashboard)
        counts["payScheme"] = await self._count(PayScheme)
        counts["manualDdl"] = await self._count(
            FieldStorageMeta, FieldStorageMeta.ddl_applied == 1
        )
        counts["termAlias"] = await self._count(TermAlias)

        breakdown: list[dict[str, Any]] = []
        score = 0.0
        for key, label, weight in WEIGHTS:
            cnt = counts.get(key, 0)
            subtotal = round(cnt * weight, 2)
            score += subtotal
            breakdown.append({
                "key": key,
                "label": label,
                "count": cnt,
                "weight": weight,
                "score": subtotal,
            })
        score = round(score, 2)
        tier, tier_label = tier_of(score)
        result = {
            "score": score,
            "tier": tier,
            "tierLabel": tier_label,
            "breakdown": breakdown,
            "exportable": score <= EXPORT_LIMIT,
            "exportLimit": EXPORT_LIMIT,
            "suggestions": self._suggestions(counts, score),
        }
        if persist:
            await self._persist(result)
        return result

    def _suggestions(self, counts: dict[str, int], score: float) -> list[str]:
        tips: list[str] = []
        if counts.get("manualDdl", 0) > 0:
            tips.append("存在手工 DDL 迁移的字段，建议改回平台字段分层能力")
        if counts.get("payScheme", 0) > 3:
            tips.append("自定义计价方案较多，建议沉淀为平台计价模板")
        if counts.get("customEvent", 0) > 5:
            tips.append("自定义事件偏多，建议评估是否应纳入产品标准能力")
        if score > EXPORT_LIMIT:
            tips.append("定制分超过 60，无法导出配置包，需先做配置瘦身")
        return tips

    async def _persist(self, result: dict[str, Any]) -> None:
        today = dt.date.today()
        stmt = select(TenantHealthDaily).where(
            TenantHealthDaily.tenant_id == self.tenant_id,
            TenantHealthDaily.stat_date == today,
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            row = TenantHealthDaily(
                tenant_id=self.tenant_id,
                stat_date=today,
                score=int(round(result["score"])),
                tier=result["tier"],
                breakdown={"items": result["breakdown"]},
            )
            self.session.add(row)
        else:
            row.score = int(round(result["score"]))
            row.tier = result["tier"]
            row.breakdown = {"items": result["breakdown"]}
        await self.session.flush()

    @transactional
    async def refresh(self) -> dict[str, Any]:
        return await self.compute(persist=True)

    async def history(self, days: int = 30) -> dict[str, Any]:
        since = dt.date.today() - dt.timedelta(days=max(days, 1))
        stmt = (
            select(TenantHealthDaily)
            .where(
                TenantHealthDaily.tenant_id == self.tenant_id,
                TenantHealthDaily.stat_date >= since,
            )
            .order_by(TenantHealthDaily.stat_date.asc())
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return {
            "list": [
                {
                    "statDate": row.stat_date.strftime("%Y-%m-%d"),
                    "score": row.score,
                    "tier": row.tier,
                }
                for row in rows
            ],
            "total": len(rows),
        }

    async def assert_exportable(self) -> dict[str, Any]:
        """BR-PLT-071：定制分 > 60 的租户不允许导出配置包。"""

        result = await self.compute()
        if not result["exportable"]:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"定制健康度 {result['score']} 分（{result['tierLabel']}）超过"
                f" {EXPORT_LIMIT} 分，不能导出为配置包",
                detail={
                    "score": result["score"],
                    "tier": result["tier"],
                    "exportLimit": EXPORT_LIMIT,
                    "breakdown": result["breakdown"],
                },
            )
        return result

    async def effort_summary(self) -> dict[str, Any]:
        """实施工作量统计（ImplEffortLog 按类别汇总）。"""

        stmt = (
            select(
                ImplEffortLog.category,
                func.count(ImplEffortLog.id),
                func.coalesce(func.sum(ImplEffortLog.hours), 0),
                func.coalesce(func.sum(ImplEffortLog.weight), 0),
            )
            .where(
                ImplEffortLog.tenant_id == self.tenant_id,
            )
            .group_by(ImplEffortLog.category)
        )
        rows = (await self.session.execute(stmt)).all()
        items = [
            {
                "category": row[0],
                "count": int(row[1] or 0),
                "hours": float(row[2] or 0),
                "weight": int(row[3] or 0),
            }
            for row in rows
        ]
        return {
            "list": items,
            "totalHours": round(sum(item["hours"] for item in items), 2),
        }

    async def tenant_tier(self) -> dict[str, Any]:
        tenant = await self.session.get(Tenant, self.tenant_id)
        return {
            "tenantCode": getattr(tenant, "code", None),
            "industry": getattr(tenant, "industry", None),
        }
