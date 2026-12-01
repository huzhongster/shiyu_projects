"""工程变更（RD-017~023）仓储：变更单 / 明细 / 审批节点 / 影响分析。"""

from __future__ import annotations

from app.models.rd import EcnApproval, EcnDoc, EcnImpact, EcnLine
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class EcnRepo(BaseRepository):
    model = EcnDoc
    entity = "工程变更单"
    spec = SearchSpec(
        model=EcnDoc,
        filters={
            "id": "id",
            "ecnNo": "ecn_no",
            "status": "status",
            "changeType": "change_type",
            "source": "source",
            "riskLevel": "risk_level",
            "effectMode": "effect_mode",
            "productId": "product_id",
            "bomId": "bom_id",
            "routeId": "route_id",
            "applicantId": "applicant_id",
            "urgent": "urgent",
            "verifyResult": "verify_result",
        },
        sorts={
            "createdAt": "created_at",
            "ecnNo": "ecn_no",
            "riskLevel": "risk_level",
            "effectDate": "effect_date",
            "verifyDueAt": "verify_due_at",
            "executedAt": "executed_at",
        },
        keyword_columns=("ecn_no", "title", "product_name", "reason"),
        default_sort=("-created_at",),
        date_columns=("created_at", "submitted_at", "executed_at", "verify_due_at"),
    )


class EcnLineRepo(BaseRepository):
    model = EcnLine
    entity = "变更明细"
    #: 明细行不参与数据范围裁剪
    data_scoped = False
    spec = SearchSpec(
        model=EcnLine,
        filters={
            "id": "id",
            "ecnId": "ecn_id",
            "action": "action",
            "materialId": "material_id",
            "newMaterialId": "new_material_id",
        },
        sorts={"seq": "seq"},
        keyword_columns=("material_code", "material_name", "remark"),
        default_sort=("seq", "id"),
    )


class EcnApprovalRepo(BaseRepository):
    model = EcnApproval
    entity = "审批节点"
    data_scoped = False
    spec = SearchSpec(
        model=EcnApproval,
        filters={
            "id": "id",
            "ecnId": "ecn_id",
            "node": "node",
            "status": "status",
            "approverUserId": "approver_user_id",
        },
        sorts={"seq": "seq"},
        keyword_columns=("node_name", "approver_name", "comment"),
        default_sort=("seq", "id"),
    )


class EcnImpactRepo(BaseRepository):
    model = EcnImpact
    entity = "影响分析"
    data_scoped = False
    spec = SearchSpec(
        model=EcnImpact,
        filters={
            "id": "id",
            "ecnId": "ecn_id",
            "objectType": "object_type",
            "objectId": "object_id",
            "handled": "handled",
            "stage": "stage",
        },
        sorts={"objectType": "object_type", "qty": "qty", "amount": "amount"},
        keyword_columns=("object_no", "product_name", "note"),
        default_sort=("object_type", "id"),
    )


__all__ = ["EcnRepo", "EcnLineRepo", "EcnApprovalRepo", "EcnImpactRepo"]
