"""质检相关仓储：抽样方案、让步接收单（QM-003 / QM-021）。"""

from __future__ import annotations

from app.models.quality import ConcessionOrder, SamplingPlan
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class SamplingPlanRepo(BaseRepository):
    model = SamplingPlan
    entity = "抽样方案"
    data_scoped = False
    spec = SearchSpec(
        model=SamplingPlan,
        filters={
            "id": "id",
            "code": "code",
            "name": "name",
            "scope": "scope",
            "level": "level",
            "productId": "product_id",
            "productCategory": "product_category",
            "isDefault": "is_default",
            "status": "status",
        },
        sorts={"createdAt": "created_at", "code": "code", "aql": "aql"},
        keyword_columns=("code", "name", "note"),
        default_sort=("scope", "code"),
    )


class ConcessionRepo(BaseRepository):
    model = ConcessionOrder
    entity = "让步接收单"
    #: 让步单参与部门的范围裁剪
    spec = SearchSpec(
        model=ConcessionOrder,
        filters={
            "id": "id",
            "concessionNo": "concession_no",
            "source": "source",
            "status": "status",
            "inspectionId": "inspection_id",
            "receiptId": "receipt_id",
            "woId": "wo_id",
            "shipmentId": "shipment_id",
            "productId": "product_id",
            "batchNo": "batch_no",
            "severity": "severity",
        },
        sorts={
            "createdAt": "created_at",
            "concessionNo": "concession_no",
            "qty": "qty",
            "validUntil": "valid_until",
        },
        keyword_columns=("concession_no", "batch_no", "product_name", "ins_no", "wo_no"),
        default_sort=("-created_at",),
        date_columns=("created_at", "approved_at", "valid_until"),
    )
