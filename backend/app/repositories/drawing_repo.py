"""图纸管理（RD-001~009）仓储：图纸主档 / 版本 / 关联 / 访问日志 / 派工快照。"""

from __future__ import annotations

from typing import Sequence

from sqlalchemy import select

from app.models.drawing import (
    Drawing,
    DrawingAccessLog,
    DrawingLink,
    DrawingSnapshot,
    DrawingVersion,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class DrawingRepo(BaseRepository):
    model = Drawing
    entity = "图纸"
    spec = SearchSpec(
        model=Drawing,
        filters={
            "id": "id",
            "drawingNo": "drawing_no",
            "category": "category",
            "status": "status",
            "productId": "product_id",
            "productCode": "product_code",
            "ownerId": "owner_id",
            "deptId": "dept_id",
            "currentVersion": "current_version",
        },
        sorts={
            "createdAt": "created_at",
            "drawingNo": "drawing_no",
            "name": "name",
            "lastChangedAt": "last_changed_at",
            "status": "status",
        },
        keyword_columns=("drawing_no", "name", "product_code", "product_name", "note"),
        default_sort=("-last_changed_at", "-id"),
        date_columns=("created_at", "last_changed_at"),
    )


class DrawingVersionRepo(BaseRepository):
    model = DrawingVersion
    entity = "图纸版本"
    #: 版本行不参与数据范围裁剪（随主档可见性）
    data_scoped = False
    spec = SearchSpec(
        model=DrawingVersion,
        filters={
            "id": "id",
            "drawingId": "drawing_id",
            "status": "status",
            "isControlled": "is_controlled",
            "previewKind": "preview_kind",
        },
        sorts={"seq": "seq", "version": "version", "uploadedAt": "created_at"},
        keyword_columns=("version", "origin_name", "change_note", "ocr_text"),
        default_sort=("-seq",),
        date_columns=("created_at", "submitted_at", "approved_at", "obsolete_at"),
    )

    async def of(self, drawing_id: int) -> list[DrawingVersion]:
        stmt = (
            select(DrawingVersion)
            .where(
                DrawingVersion.tenant_id == self.tenant_id,
                DrawingVersion.drawing_id == drawing_id,
            )
            .order_by(DrawingVersion.seq.desc(), DrawingVersion.id.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def controlled(self, drawing_id: int) -> DrawingVersion | None:
        stmt = (
            select(DrawingVersion)
            .where(
                DrawingVersion.tenant_id == self.tenant_id,
                DrawingVersion.drawing_id == drawing_id,
                DrawingVersion.is_controlled == 1,
            )
            .order_by(DrawingVersion.seq.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def max_seq(self, drawing_id: int) -> int:
        rows = await self.of(drawing_id)
        return max((int(row.seq or 0) for row in rows), default=0)


class DrawingLinkRepo(BaseRepository):
    model = DrawingLink
    entity = "图纸关联"
    data_scoped = False
    spec = SearchSpec(
        model=DrawingLink,
        filters={
            "id": "id",
            "drawingId": "drawing_id",
            "versionId": "version_id",
            "linkType": "link_type",
            "linkId": "link_id",
            "routeId": "route_id",
        },
        sorts={"linkType": "link_type", "linkCode": "link_code"},
        keyword_columns=("link_code", "link_name"),
        default_sort=("link_type", "id"),
    )

    async def of(self, drawing_id: int) -> list[DrawingLink]:
        stmt = (
            select(DrawingLink)
            .where(
                DrawingLink.tenant_id == self.tenant_id,
                DrawingLink.drawing_id == drawing_id,
            )
            .order_by(DrawingLink.link_type, DrawingLink.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def by_link(self, link_type: str, link_ids: Sequence[int]) -> list[DrawingLink]:
        if not link_ids:
            return []
        stmt = select(DrawingLink).where(
            DrawingLink.tenant_id == self.tenant_id,
            DrawingLink.link_type == link_type,
            DrawingLink.link_id.in_([int(x) for x in link_ids]),
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DrawingAccessLogRepo(BaseRepository):
    model = DrawingAccessLog
    entity = "图纸访问日志"
    soft_delete_enabled = False
    data_scoped = False
    spec = SearchSpec(
        model=DrawingAccessLog,
        filters={
            "id": "id",
            "drawingId": "drawing_id",
            "versionId": "version_id",
            "action": "action",
            "userId": "user_id",
            "denied": "denied",
        },
        sorts={"createdAt": "created_at"},
        keyword_columns=("user_name", "watermark_text", "reason", "ip"),
        default_sort=("-id",),
        date_columns=("created_at",),
    )


class DrawingSnapshotRepo(BaseRepository):
    model = DrawingSnapshot
    entity = "图纸派工快照"
    data_scoped = False
    spec = SearchSpec(
        model=DrawingSnapshot,
        filters={"id": "id", "woId": "wo_id", "taskId": "task_id", "drawingId": "drawing_id"},
        sorts={"capturedAt": "captured_at"},
        keyword_columns=("version", "origin_name"),
        default_sort=("-id",),
        date_columns=("captured_at",),
    )

    async def of_wo(self, wo_id: int) -> list[DrawingSnapshot]:
        stmt = (
            select(DrawingSnapshot)
            .where(
                DrawingSnapshot.tenant_id == self.tenant_id,
                DrawingSnapshot.wo_id == wo_id,
            )
            .order_by(DrawingSnapshot.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())


__all__ = [
    "DrawingRepo",
    "DrawingVersionRepo",
    "DrawingLinkRepo",
    "DrawingAccessLogRepo",
    "DrawingSnapshotRepo",
]
