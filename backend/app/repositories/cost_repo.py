"""成本与 MRP 仓储。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.cost import CostCollect, CostOverheadRule, CostSnapshot
from app.models.mrp import MaterialPlan, MrpRun, MrpSuggestion
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class CostCollectRepo(BaseRepository):
    model = CostCollect
    entity = "成本归集"
    data_scoped = False
    spec = SearchSpec(
        model=CostCollect,
        filters={
            "woId": "wo_id",
            "soId": "so_id",
            "costType": "cost_type",
            "refType": "ref_type",
            "refId": "ref_id",
        },
        default_sort=("id",),
    )

    async def for_order(self, so_id: int) -> list[CostCollect]:
        stmt = (
            select(CostCollect)
            .where(
                CostCollect.tenant_id == self.tenant_id,
                CostCollect.so_id == so_id,
                CostCollect.is_deleted == 0,
            )
            .order_by(CostCollect.wo_id.asc(), CostCollect.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def for_work_order(self, wo_id: int) -> list[CostCollect]:
        stmt = (
            select(CostCollect)
            .where(
                CostCollect.tenant_id == self.tenant_id,
                CostCollect.wo_id == wo_id,
                CostCollect.is_deleted == 0,
            )
            .order_by(CostCollect.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class CostSnapshotRepo(BaseRepository):
    model = CostSnapshot
    entity = "成本快照"
    data_scoped = False
    spec = SearchSpec(
        model=CostSnapshot,
        filters={
            "id": "id",
            "soId": "so_id",
            "soNo": "so_no",
            "customerId": "customer_id",
            "status": "status",
            "isLoss": "is_loss",
            "createdAt": "created_at",
        },
        sorts={"createdAt": "created_at", "grossMargin": "gross_margin", "revenue": "revenue"},
        keyword_columns=("so_no", "customer_name", "snapshot_no"),
        default_sort=("-created_at",),
        date_columns=("created_at",),
    )

    async def latest_for_order(self, so_id: int) -> CostSnapshot | None:
        stmt = (
            select(CostSnapshot)
            .where(
                CostSnapshot.tenant_id == self.tenant_id,
                CostSnapshot.so_id == so_id,
                CostSnapshot.is_deleted == 0,
            )
            .order_by(CostSnapshot.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()


class CostOverheadRuleRepo(BaseRepository):
    model = CostOverheadRule
    entity = "费用分摊规则"
    data_scoped = False
    spec = SearchSpec(
        model=CostOverheadRule,
        filters={"id": "id", "basis": "basis", "status": "status", "period": "period"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("rule_name", "rule_no"),
        default_sort=("-created_at",),
    )


class MaterialPlanRepo(BaseRepository):
    model = MaterialPlan
    entity = "物料计划参数"
    data_scoped = False
    spec = SearchSpec(
        model=MaterialPlan,
        filters={"id": "id", "productId": "product_id", "lotRule": "lot_rule", "status": "status"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("product_code", "product_name"),
        default_sort=("-created_at",),
    )

    async def by_product(self, product_id: int) -> MaterialPlan | None:
        stmt = (
            select(MaterialPlan)
            .where(
                MaterialPlan.tenant_id == self.tenant_id,
                MaterialPlan.product_id == product_id,
                MaterialPlan.is_deleted == 0,
            )
            .order_by(MaterialPlan.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()


class MrpRunRepo(BaseRepository):
    model = MrpRun
    entity = "MRP 运算"
    data_scoped = False
    spec = SearchSpec(
        model=MrpRun,
        filters={"id": "id", "runNo": "run_no", "scope": "scope", "status": "status"},
        sorts={"createdAt": "created_at", "startedAt": "started_at"},
        keyword_columns=("run_no",),
        default_sort=("-created_at",),
    )


class MrpSuggestionRepo(BaseRepository):
    model = MrpSuggestion
    entity = "采购建议"
    data_scoped = False
    spec = SearchSpec(
        model=MrpSuggestion,
        filters={
            "id": "id",
            "runId": "run_id",
            "productId": "product_id",
            "supplierId": "supplier_id",
            "status": "status",
            "level": "level",
            "isOverdue": "is_overdue",
        },
        sorts={"suggestDate": "suggest_date", "needDate": "need_date", "amount": "amount"},
        keyword_columns=("product_code", "product_name", "supplier_name"),
        default_sort=("level", "suggest_date", "id"),
    )

    async def for_run(self, run_id: int) -> list[MrpSuggestion]:
        stmt = (
            select(MrpSuggestion)
            .where(
                MrpSuggestion.tenant_id == self.tenant_id,
                MrpSuggestion.run_id == run_id,
                MrpSuggestion.is_deleted == 0,
            )
            .order_by(MrpSuggestion.level.asc(), MrpSuggestion.suggest_date.asc(),
                      MrpSuggestion.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())
