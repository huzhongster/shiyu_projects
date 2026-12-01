"""图纸管理（RD-001~009）。

关键业务规则：

* **BR-46 一版受控**：同一图纸任何时刻只有一个受控版本；新版本审批通过时，
  旧受控版本自动降级为「已作废」。
* **BR-47 派工快照**：工单派工时把当时受控版本的文件指纹固化到
  ``drawing_snapshot``，后续改版不影响已下发工单的追溯。
* **BR-48 删除受限**：只有草稿图纸、且没有任何受控版本/派工快照引用时才允许删除。
* **水印与权限双控**：``allow_download`` / ``allow_print`` 可在图纸级设定，
  版本级可覆盖；每次查看/下载/打印都写 ``drawing_access_log``，
  被拒绝的访问同样留痕（``denied=1``）方便追责。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.drawing import Drawing, DrawingAccessLog, DrawingLink, DrawingSnapshot, DrawingVersion
from app.models.org import User
from app.models.work_order import WorkOrder
from app.repositories.drawing_repo import (
    DrawingAccessLogRepo,
    DrawingLinkRepo,
    DrawingRepo,
    DrawingSnapshotRepo,
    DrawingVersionRepo,
)
from app.schemas.serializer import page_payload, serialize_row
from app.services import drawing_store
from app.services.base import BaseService, as_id_list, get, required
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, transit

settings = get_settings()

CATEGORY_LABELS = {
    "PART": "零件图",
    "ASSEMBLY": "装配图",
    "PROCESS": "工序图",
    "PACKAGE": "包装图",
}
STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING": "审批中",
    "CONTROLLED": "受控",
    "REJECTED": "已驳回",
    "OBSOLETE": "已作废",
    "CANCELLED": "已取消",
}
VERSION_STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING": "审批中",
    "CONTROLLED": "受控",
    "REJECTED": "已驳回",
    "OBSOLETE": "已作废",
}
PREVIEW_LABELS = {"PDF": "PDF 文档", "IMAGE": "图片", "CAD": "CAD 图纸（需下载）"}
LINK_TYPE_LABELS = {"PRODUCT": "产品", "BOM_LINE": "BOM 行", "PROCESS": "工序"}
ACCESS_LABELS = {"VIEW": "查看", "DOWNLOAD": "下载", "PRINT": "打印", "DENIED": "被拒绝"}
STATUS_TONES = {
    "DRAFT": "idle",
    "PENDING": "warning",
    "CONTROLLED": "done",
    "REJECTED": "delay",
    "OBSOLETE": "neutral",
    "CANCELLED": "neutral",
}
#: 允许编辑图档属性的状态（作废后只读）
EDITABLE_STATUSES = ("DRAFT", "PENDING", "REJECTED", "CONTROLLED")


class DrawingService(BaseService):
    """图纸主档 + 版本 + 关联 + 访问审计。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.docs = DrawingRepo(session)
        self.versions = DrawingVersionRepo(session)
        self.links = DrawingLinkRepo(session)
        self.access_logs = DrawingAccessLogRepo(session)
        self.snapshots = DrawingSnapshotRepo(session)
        self.numbering = NumberService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        return {
            "status": STATUS_LABELS,
            "statusTones": STATUS_TONES,
            "versionStatus": VERSION_STATUS_LABELS,
            "category": CATEGORY_LABELS,
            "previewKind": PREVIEW_LABELS,
            "linkType": LINK_TYPE_LABELS,
            "access": ACCESS_LABELS,
            "extensions": drawing_store.allowed_extensions(),
            "maxMb": int(settings.drawing_max_mb),
            "watermarkEnabled": bool(settings.drawing_watermark_enabled),
            "allowDownloadDefault": bool(settings.drawing_allow_download_default),
            "notifyOnChange": bool(settings.drawing_notify_on_change),
            "ocrEnabled": bool(settings.drawing_ocr_enabled),
        }

    # ================================================================ 查询
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.docs.paginate(params, scope=self.data_scope())
        items = [await self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, drawing_id: int) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        data = await self._decorate(row)
        data["versions"] = [await self._decorate_version(item) for item in
                            await self.versions.of(drawing_id)]
        data["links"] = [serialize_row(item) for item in await self.links.of(drawing_id)]
        data["accessCount"] = await self.access_logs.count(drawing_id=drawing_id)
        return data

    async def versions_of(self, drawing_id: int) -> list[dict]:
        await self.docs.require(drawing_id, message="图纸不存在")
        return [await self._decorate_version(item) for item in await self.versions.of(drawing_id)]

    async def links_of(self, drawing_id: int) -> list[dict]:
        await self.docs.require(drawing_id, message="图纸不存在")
        return [serialize_row(item) for item in await self.links.of(drawing_id)]

    async def access_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.access_logs.paginate(params)
        items = [serialize_row(row) for row in result.items]
        for item, row in zip(items, result.items):
            item["actionLabel"] = ACCESS_LABELS.get(item.get("action") or "", item.get("action"))
            item["denied"] = int(row.denied or 0) == 1
        return page_payload(items, result.total, result.page, result.page_size)

    async def search(self, params: Mapping[str, Any]) -> dict:
        """图纸检索：主档关键字 + 版本 OCR 全文（RD-009）。"""
        keyword = str(params.get("keyword") or "").strip()
        result = await self.docs.paginate(params, scope=self.data_scope())
        items = [await self._decorate(row) for row in result.items]
        ocr_hits: list[dict] = []
        if keyword:
            stmt = (
                select(DrawingVersion)
                .where(
                    DrawingVersion.tenant_id == self.tenant_id,
                    DrawingVersion.ocr_text.is_not(None),
                    DrawingVersion.ocr_text.like(f"%{keyword}%"),
                )
                .order_by(DrawingVersion.id.desc())
                .limit(50)
            )
            for row in (await self.session.execute(stmt)).scalars().all():
                ocr_hits.append({
                    "drawingId": row.drawing_id,
                    "versionId": row.id,
                    "version": row.version,
                    "originName": row.origin_name,
                    "snippet": self._snippet(row.ocr_text or "", keyword),
                })
        payload = page_payload(items, result.total, result.page, result.page_size)
        payload["ocrHits"] = ocr_hits
        return payload

    async def stats(self, params: Mapping[str, Any] | None = None) -> dict:
        rows = await self.docs.find_all(limit=6000)
        buckets: dict[str, int] = {}
        for row in rows:
            buckets[row.status] = buckets.get(row.status, 0) + 1
        now = dt.datetime.now()
        changed = sum(
            1 for row in rows
            if row.last_changed_at is not None and (now - row.last_changed_at).days <= 7
        )
        denied = (await self.session.execute(
            select(func.count()).select_from(DrawingAccessLog).where(
                DrawingAccessLog.tenant_id == self.tenant_id,
                DrawingAccessLog.denied == 1,
            )
        )).scalar() or 0
        pending = buckets.get("PENDING", 0)
        allow_download = sum(1 for row in rows if int(row.allow_download or 0) == 1)
        return {
            "total": len(rows),
            "controlled": buckets.get("CONTROLLED", 0),
            "pending": pending,
            "draft": buckets.get("DRAFT", 0),
            "obsolete": buckets.get("OBSOLETE", 0),
            "changed7d": changed,
            "deniedAccess": int(denied),
            "allowDownload": allow_download,
            "buckets": [
                {"code": code, "label": label, "count": buckets.get(code, 0)}
                for code, label in STATUS_LABELS.items()
            ],
        }

    # ================================================================ 主档写入
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        name = str(required(payload, "name", "图纸名称")).strip()
        category = self._enum(payload, "category", CATEGORY_LABELS, "PART", "图纸类型")
        product_id = get(payload, "productId")
        owner_id = get(payload, "ownerId")
        owner_name = get(payload, "ownerName")
        if owner_id and not owner_name:
            owner = await self._get(User, owner_id)
            owner_name = owner.name if owner is not None else None
        if not owner_id:
            owner_id = self.user_id
            owner_name = owner_name or await self._user_name()
        row = Drawing(
            tenant_id=self.tenant_id,
            drawing_no=str(get(payload, "drawingNo") or "").strip()
            or await self.numbering.generate("drawing"),
            name=name,
            category=category,
            product_id=int(product_id) if product_id else None,
            product_code=get(payload, "productCode"),
            product_name=get(payload, "productName"),
            status="DRAFT",
            owner_id=int(owner_id) if owner_id else None,
            owner_name=owner_name,
            dept_id=get(payload, "deptId"),
            allow_download=1 if get(payload, "allowDownload") else (
                1 if settings.drawing_allow_download_default else 0
            ),
            allow_print=0 if get(payload, "allowPrint") is False else 1,
            notify_user_ids=as_id_list(get(payload, "notifyUserIds")) or None,
            last_changed_at=dt.datetime.now(),
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        await self.write_custom_fields("drawing", row.id, payload)
        return await self._decorate(row)

    @transactional
    async def update(self, drawing_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        if row.status not in EDITABLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态（{STATUS_LABELS.get(row.status, row.status)}）不可修改",
            )
        if get(payload, "name") is not None:
            row.name = str(get(payload, "name")).strip() or row.name
        if get(payload, "drawingNo") is not None:
            row.drawing_no = str(get(payload, "drawingNo")).strip() or row.drawing_no
        if get(payload, "category") is not None:
            row.category = self._enum(
                payload, "category", CATEGORY_LABELS, row.category, "图纸类型"
            )
        for field, column in (
            ("productCode", "product_code"),
            ("productName", "product_name"),
            ("deptId", "dept_id"),
            ("note", "note"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, value)
        if get(payload, "productId") is not None:
            row.product_id = int(get(payload, "productId")) or None
        if get(payload, "ownerId") is not None:
            row.owner_id = int(get(payload, "ownerId")) or None
            owner = await self._get(User, row.owner_id) if row.owner_id else None
            row.owner_name = get(payload, "ownerName") or (owner.name if owner else None)
        if get(payload, "ownerName") is not None:
            row.owner_name = get(payload, "ownerName")
        if get(payload, "allowDownload") is not None:
            row.allow_download = 1 if get(payload, "allowDownload") else 0
        if get(payload, "allowPrint") is not None:
            row.allow_print = 1 if get(payload, "allowPrint") else 0
        if get(payload, "notifyUserIds") is not None:
            row.notify_user_ids = as_id_list(get(payload, "notifyUserIds")) or None
        row.updated_by = self.user_id
        await self.session.flush()
        await self.write_custom_fields("drawing", row.id, payload)
        return await self._decorate(row)

    @transactional
    async def delete(self, drawing_id: int) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        versions = await self.versions.of(drawing_id)
        if any(int(item.is_controlled or 0) == 1 for item in versions):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "存在受控版本，需先作废后才能删除（BR-48）",
            )
        used = (await self.session.execute(
            select(func.count()).select_from(DrawingSnapshot).where(
                DrawingSnapshot.tenant_id == self.tenant_id,
                DrawingSnapshot.drawing_id == drawing_id,
            )
        )).scalar() or 0
        if used:
            raise AppError(
                ErrorCode.REFERENCED,
                f"该图纸已被 {int(used)} 个工单快照引用，无法删除（BR-48）",
            )
        for item in versions:
            drawing_store.remove(self.tenant_id, item.file_key)
            await self.versions.soft_delete(item)
        for link in await self.links.of(drawing_id):
            await self.links.soft_delete(link)
        await self.docs.soft_delete(row)
        return {"success": True, "id": drawing_id, "removedVersions": len(versions)}

    # ================================================================ 版本
    @transactional
    async def add_version(self, drawing_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        if row.status == "OBSOLETE":
            raise AppError(ErrorCode.INVALID_STATE, "图纸已作废，请先恢复受控再新增版本")
        versions = await self.versions.of(drawing_id)
        if any(item.status == "PENDING" for item in versions):
            raise AppError(ErrorCode.RULE_VIOLATION, "已有审批中的版本，请先完成审批")
        file_key = get(payload, "fileKey")
        if not file_key:
            raise AppError(
                ErrorCode.VALIDATION, "请先上传图纸文件", detail={"field": "fileKey"}
            )
        checksum = get(payload, "checksum")
        if checksum:
            dup = next((item for item in versions if item.checksum == checksum), None)
            if dup is not None:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    f"文件内容与版本 {dup.version} 完全一致，无需重复上传",
                    detail={"versionId": dup.id},
                )
        seq = (max((int(item.seq or 0) for item in versions), default=0)) + 1
        version = str(get(payload, "version") or f"V{seq}").strip()
        item = DrawingVersion(
            tenant_id=self.tenant_id,
            drawing_id=drawing_id,
            version=version,
            seq=seq,
            file_key=str(file_key),
            origin_name=get(payload, "originName"),
            file_size=int(get(payload, "fileSize") or 0),
            content_type=get(payload, "contentType"),
            preview_kind=get(payload, "previewKind")
            or drawing_store.preview_kind_of(get(payload, "originName")),
            checksum=checksum,
            status="DRAFT",
            is_controlled=0,
            change_note=get(payload, "changeNote"),
            uploaded_by=self.user_id,
            uploaded_by_name=await self._user_name(),
            allow_download=None if get(payload, "allowDownload") is None
            else (1 if get(payload, "allowDownload") else 0),
            allow_print=None if get(payload, "allowPrint") is None
            else (1 if get(payload, "allowPrint") else 0),
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        self.session.add(item)
        await self.session.flush()
        row.last_changed_at = dt.datetime.now()
        row.updated_by = self.user_id
        await self.session.flush()
        return await self._decorate_version(item)

    @transactional
    async def update_version(
        self, drawing_id: int, version_id: int, payload: Mapping[str, Any]
    ) -> dict:
        item = await self._require_version(drawing_id, version_id)
        if item.status not in ("DRAFT", "REJECTED"):
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿或已驳回的版本可以修改")
        for field, column in (
            ("version", "version"),
            ("changeNote", "change_note"),
            ("note", "note"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(item, column, value)
        if get(payload, "allowDownload") is not None:
            item.allow_download = 1 if get(payload, "allowDownload") else 0
        if get(payload, "allowPrint") is not None:
            item.allow_print = 1 if get(payload, "allowPrint") else 0
        await self.session.flush()
        return await self._decorate_version(item)

    @transactional
    async def delete_version(self, drawing_id: int, version_id: int) -> dict:
        item = await self._require_version(drawing_id, version_id)
        if item.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿版本可以删除（BR-48）")
        drawing_store.remove(self.tenant_id, item.file_key)
        await self.versions.soft_delete(item)
        return {"success": True, "id": version_id}

    @transactional
    async def submit_version(self, drawing_id: int, version_id: int) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        item = await self._require_version(drawing_id, version_id)
        if item.status not in ("DRAFT", "REJECTED"):
            raise AppError(ErrorCode.INVALID_STATE, "该版本不在可提交状态")
        transit("drawing", "DRAFT" if item.status == "REJECTED" else item.status, "SUBMIT")
        item.status = "PENDING"
        item.submitted_at = dt.datetime.now()
        row.status = "PENDING"
        row.updated_by = self.user_id
        await self.session.flush()
        await self._notify(
            row,
            title=f"图纸待审批：{row.name}",
            content=f"{item.version} 由 {await self._user_name()} 提交，等待受控审批",
            user_ids=as_id_list(row.notify_user_ids),
            biz_id=drawing_id,
        )
        return await self._decorate(row)

    @transactional
    async def approve_version(
        self, drawing_id: int, version_id: int, payload: Mapping[str, Any] | None = None
    ) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        item = await self._require_version(drawing_id, version_id)
        if item.status != "PENDING":
            raise AppError(ErrorCode.INVALID_STATE, "只有审批中的版本可以通过")
        transit("drawing", row.status if row.status in ("PENDING",) else "PENDING", "APPROVE")
        now = dt.datetime.now()
        # BR-46：一版受控 —— 旧受控版本自动作废
        for other in await self.versions.of(drawing_id):
            if other.id != item.id and int(other.is_controlled or 0) == 1:
                other.is_controlled = 0
                other.status = "OBSOLETE"
                other.obsolete_at = now
        item.status = "CONTROLLED"
        item.is_controlled = 1
        item.approved_by = self.user_id
        item.approved_by_name = await self._user_name()
        item.approved_at = now
        row.status = "CONTROLLED"
        row.current_version_id = item.id
        row.current_version = item.version
        row.last_changed_at = now
        row.updated_by = self.user_id
        await self.session.flush()
        if settings.drawing_notify_on_change:
            await self._notify_change(row, item)
        return await self._decorate(row)

    @transactional
    async def reject_version(
        self, drawing_id: int, version_id: int, payload: Mapping[str, Any] | None = None
    ) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        item = await self._require_version(drawing_id, version_id)
        if item.status != "PENDING":
            raise AppError(ErrorCode.INVALID_STATE, "只有审批中的版本可以驳回")
        transit("drawing", row.status if row.status == "PENDING" else "PENDING", "REJECT")
        reason = str(get(payload or {}, "reason") or get(payload or {}, "rejectedReason") or "").strip()
        item.status = "REJECTED"
        item.rejected_reason = reason or "未填写驳回原因"
        item.approved_by = self.user_id
        item.approved_by_name = await self._user_name()
        item.approved_at = dt.datetime.now()
        row.status = "REJECTED"
        row.updated_by = self.user_id
        await self.session.flush()
        await self._notify(
            row,
            title=f"图纸被驳回：{row.name}",
            content=f"{item.version} 被 {item.approved_by_name} 驳回：{item.rejected_reason}",
            user_ids=[int(item.uploaded_by)] if item.uploaded_by else [],
            biz_id=drawing_id,
            level="WARNING",
        )
        return await self._decorate(row)

    @transactional
    async def obsolete_version(self, drawing_id: int, version_id: int) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        item = await self._require_version(drawing_id, version_id)
        if int(item.is_controlled or 0) != 1:
            raise AppError(ErrorCode.INVALID_STATE, "只有受控版本可以作废")
        item.is_controlled = 0
        item.status = "OBSOLETE"
        item.obsolete_at = dt.datetime.now()
        row.status = "OBSOLETE"
        row.current_version_id = None
        row.last_changed_at = dt.datetime.now()
        row.updated_by = self.user_id
        await self.session.flush()
        return await self._decorate(row)

    @transactional
    async def restore_version(self, drawing_id: int, version_id: int) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        item = await self._require_version(drawing_id, version_id)
        if item.status != "OBSOLETE":
            raise AppError(ErrorCode.INVALID_STATE, "只有已作废版本可以恢复受控")
        current = await self.versions.controlled(drawing_id)
        if current is not None:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"已有受控版本 {current.version}，请先作废再恢复（BR-46）",
            )
        item.status = "CONTROLLED"
        item.is_controlled = 1
        item.obsolete_at = None
        row.status = "CONTROLLED"
        row.current_version_id = item.id
        row.current_version = item.version
        row.last_changed_at = dt.datetime.now()
        row.updated_by = self.user_id
        await self.session.flush()
        return await self._decorate(row)

    @transactional
    async def set_ocr(self, drawing_id: int, version_id: int, payload: Mapping[str, Any]) -> dict:
        """回写 OCR 全文（RD-009，由外部 OCR 任务调用）。"""
        item = await self._require_version(drawing_id, version_id)
        item.ocr_text = str(get(payload, "text") or "").strip() or None
        item.ocr_status = str(get(payload, "status") or "DONE").upper()
        await self.session.flush()
        return await self._decorate_version(item)

    # ================================================================ 关联
    @transactional
    async def add_link(self, drawing_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.docs.require(drawing_id, message="图纸不存在")
        link_type = self._enum(payload, "linkType", LINK_TYPE_LABELS, "PRODUCT", "关联类型")
        link_id = get(payload, "linkId")
        if link_id in (None, ""):
            raise AppError(ErrorCode.VALIDATION, "请选择关联对象", detail={"field": "linkId"})
        exists = await self.links.find_one(
            drawing_id=drawing_id, link_type=link_type, link_id=int(link_id)
        )
        if exists is not None:
            raise AppError(ErrorCode.RULE_VIOLATION, "该关联已存在")
        link = DrawingLink(
            tenant_id=self.tenant_id,
            drawing_id=drawing_id,
            version_id=get(payload, "versionId"),
            link_type=link_type,
            link_id=int(link_id),
            link_code=get(payload, "linkCode"),
            link_name=get(payload, "linkName"),
            route_id=get(payload, "routeId"),
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        self.session.add(link)
        await self.session.flush()
        row.updated_by = self.user_id
        return serialize_row(link)

    @transactional
    async def delete_link(self, drawing_id: int, link_id: int) -> dict:
        await self.docs.require(drawing_id, message="图纸不存在")
        link = await self.links.find_one(drawing_id=drawing_id, id=link_id)
        if link is None:
            raise AppError(ErrorCode.NOT_FOUND, "关联不存在")
        await self.links.soft_delete(link)
        return {"success": True, "id": link_id}

    # ================================================================ 派工快照（BR-47）
    @transactional
    async def capture_snapshots(self, wo_id: int) -> dict:
        wo = await self._get(WorkOrder, wo_id)
        if wo is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        links = await self.links.by_link("PRODUCT", [wo.product_id] if wo.product_id else [])
        created: list[dict] = []
        existing = {int(item.drawing_id) for item in await self.snapshots.of_wo(wo_id)}
        for link in links:
            if int(link.drawing_id) in existing:
                continue
            version = await self.versions.controlled(link.drawing_id)
            if version is None:
                continue
            snap = DrawingSnapshot(
                tenant_id=self.tenant_id,
                wo_id=wo_id,
                drawing_id=link.drawing_id,
                version_id=version.id,
                version=version.version,
                file_key=version.file_key,
                origin_name=version.origin_name,
                preview_kind=version.preview_kind,
                captured_at=dt.datetime.now(),
                created_by=self.user_id,
            )
            self.session.add(snap)
            await self.session.flush()
            created.append(serialize_row(snap))
        return {"woId": wo_id, "created": len(created), "items": created}

    async def snapshots_of_wo(self, wo_id: int) -> dict:
        items = [serialize_row(row) for row in await self.snapshots.of_wo(wo_id)]
        return {"woId": wo_id, "count": len(items), "items": items}

    async def drawings_of_wo(self, wo_id: int) -> dict:
        """工单可用图纸：优先用快照（保证与派工时一致），无快照时回退到产品关联。"""
        snaps = await self.snapshots.of_wo(wo_id)
        if snaps:
            return {
                "woId": wo_id,
                "source": "SNAPSHOT",
                "items": [serialize_row(row) for row in snaps],
            }
        wo = await self._get(WorkOrder, wo_id)
        if wo is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        links = await self.links.by_link("PRODUCT", [wo.product_id] if wo.product_id else [])
        items: list[dict] = []
        for link in links:
            row = await self.docs.get_by_id(link.drawing_id)
            if row is None:
                continue
            version = await self.versions.controlled(row.id)
            items.append({
                "drawingId": row.id,
                "drawingNo": row.drawing_no,
                "name": row.name,
                "versionId": version.id if version else None,
                "version": version.version if version else None,
                "fileKey": version.file_key if version else None,
                "previewKind": version.preview_kind if version else None,
                "allowDownload": self._allow(row, version, "download"),
                "allowPrint": self._allow(row, version, "print"),
            })
        return {"woId": wo_id, "source": "LINK", "items": items}

    # ================================================================ 访问控制与审计
    async def watermark_text(self) -> str:
        name = await self._user_name()
        account = await self._user_account()
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        return f"{name} {account} {stamp}".strip()

    async def access(self, drawing_id: int, action: str, *, version_id: int | None = None) -> dict:
        """校验权限并留痕，返回水印与可用的查看参数。"""
        action = str(action or "VIEW").upper()
        if action not in ACCESS_LABELS:
            raise AppError(ErrorCode.ENUM_INVALID, f"未知的访问类型：{action}")
        row = await self.docs.require(drawing_id, message="图纸不存在")
        version = await self._resolve_version(row, version_id)
        if version is None:
            raise AppError(ErrorCode.NOT_FOUND, "该图纸暂无可用版本")
        allowed = True
        reason: str | None = None
        if action == "DOWNLOAD" and not self._allow(row, version, "download"):
            allowed, reason = False, "该图纸未开放下载，只能在线查看"
        if action == "PRINT" and not self._allow(row, version, "print"):
            allowed, reason = False, "该图纸未开放打印"
        watermark = await self.watermark_text() if settings.drawing_watermark_enabled else None
        await self._log(row, version, action if allowed else "DENIED",
                        watermark=watermark, denied=not allowed, reason=reason)
        if not allowed:
            raise AppError(ErrorCode.FORBIDDEN_PERMISSION, reason or "无访问权限",
                           detail={"drawingId": drawing_id, "action": action})
        return {
            "drawingId": drawing_id,
            "versionId": version.id,
            "version": version.version,
            "fileKey": version.file_key,
            "originName": version.origin_name,
            "previewKind": version.preview_kind,
            "contentType": version.content_type,
            "fileSize": int(version.file_size or 0),
            "watermark": watermark,
            "allowDownload": self._allow(row, version, "download"),
            "allowPrint": self._allow(row, version, "print"),
            "url": f"/drawings/{drawing_id}/versions/{version.id}/raw",
        }

    async def file_of(
        self, drawing_id: int, version_id: int | None = None, *, action: str = "DOWNLOAD"
    ) -> tuple[str, str]:
        """返回 ``(磁盘路径, 原始文件名)``，权限校验已在 ``access`` 中完成。"""
        row = await self.docs.require(drawing_id, message="图纸不存在")
        version = await self._resolve_version(row, version_id)
        if version is None:
            raise AppError(ErrorCode.NOT_FOUND, "该图纸暂无可用版本")
        if action == "DOWNLOAD" and not self._allow(row, version, "download"):
            await self._log(row, version, "DENIED", denied=True, reason="未开放下载")
            raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "该图纸未开放下载")
        if action == "PRINT" and not self._allow(row, version, "print"):
            await self._log(row, version, "DENIED", denied=True, reason="未开放打印")
            raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "该图纸未开放打印")
        path = drawing_store.safe_path(self.tenant_id, version.file_key or "")
        await self._log(row, version, action)
        return str(path), version.origin_name or version.file_key or "drawing"

    async def raw_file(self, drawing_id: int, version_id: int) -> tuple[str, str]:
        """在线预览：只校验"能看"，不要求下载权限。"""
        row = await self.docs.require(drawing_id, message="图纸不存在")
        version = await self._require_version(drawing_id, version_id)
        await self._log(row, version, "VIEW")
        path = drawing_store.safe_path(self.tenant_id, version.file_key or "")
        return str(path), version.origin_name or version.file_key or "drawing"

    # ================================================================ 内部
    async def _decorate(self, row: Drawing) -> dict:
        data = serialize_row(row)
        version = await self._current_version(row)
        data["allowDownload"] = int(row.allow_download or 0) == 1
        data["allowPrint"] = int(row.allow_print or 0) == 1
        data["currentVersionStatus"] = version.status if version else None
        data["previewKind"] = version.preview_kind if version else None
        data["originName"] = version.origin_name if version else None
        data["allowDownloadEffective"] = self._allow(row, version, "download")
        data["allowPrintEffective"] = self._allow(row, version, "print")
        data["versionCount"] = await self.versions.count(drawing_id=row.id)
        data["linkCount"] = await self.links.count(drawing_id=row.id)
        data["statusLabel"] = STATUS_LABELS.get(row.status, row.status)
        data["statusTone"] = STATUS_TONES.get(row.status, "neutral")
        data["categoryLabel"] = CATEGORY_LABELS.get(row.category or "", row.category)
        data["previewLabel"] = drawing_store.preview_label(
            version.preview_kind if version else None
        )
        data["allowedEvents"] = allowed_events("drawing", row.status)
        return data

    async def _decorate_version(self, item: DrawingVersion) -> dict:
        data = serialize_row(item)
        data["statusLabel"] = VERSION_STATUS_LABELS.get(item.status, item.status)
        data["previewLabel"] = drawing_store.preview_label(item.preview_kind)
        data["isControlled"] = int(item.is_controlled or 0) == 1
        data["allowDownload"] = None if item.allow_download is None else int(item.allow_download) == 1
        data["allowPrint"] = None if item.allow_print is None else int(item.allow_print) == 1
        return data

    async def _current_version(self, row: Drawing) -> DrawingVersion | None:
        if row.current_version_id:
            version = await self.versions.get_by_id(row.current_version_id)
            if version is not None:
                return version
        return await self.versions.controlled(row.id)

    async def _require_version(self, drawing_id: int, version_id: int) -> DrawingVersion:
        item = await self.versions.get_by_id(version_id)
        if item is None or int(item.drawing_id) != int(drawing_id):
            raise AppError(ErrorCode.NOT_FOUND, "图纸版本不存在")
        return item

    async def _resolve_version(
        self, row: Drawing, version_id: int | None
    ) -> DrawingVersion | None:
        if version_id:
            return await self._require_version(row.id, version_id)
        return await self._current_version(row)

    @staticmethod
    def _allow(row: Drawing, version: DrawingVersion | None, field: str) -> bool:
        override = getattr(version, f"allow_{field}", None) if version else None
        if override is not None:
            return bool(int(override))
        return bool(int(getattr(row, f"allow_{field}", 0) or 0))

    async def _log(
        self,
        row: Drawing,
        version: DrawingVersion | None,
        action: str,
        *,
        watermark: str | None = None,
        denied: bool = False,
        reason: str | None = None,
    ) -> None:
        ctx = self.ctx
        self.session.add(DrawingAccessLog(
            tenant_id=self.tenant_id,
            drawing_id=row.id,
            version_id=version.id if version else None,
            action=action,
            user_id=self.user_id,
            user_name=await self._user_name(),
            device=ctx.device,
            ip=ctx.ip,
            watermark_text=watermark,
            denied=1 if denied else 0,
            reason=reason,
        ))
        await self.session.flush()

    async def _notify(
        self,
        row: Drawing,
        *,
        title: str,
        content: str,
        user_ids: Sequence[int],
        biz_id: int,
        level: str = "INFO",
    ) -> None:
        targets = [int(x) for x in user_ids if int(x) > 0 and int(x) != int(self.user_id or 0)]
        if not targets:
            return
        from app.services.system_service import NotificationService

        await NotificationService(self.session).push(
            title=title, content=content, user_ids=targets, category="DRAWING",
            level=level, biz_type="drawing", biz_id=biz_id, link=f"/rd/RD-20?id={biz_id}",
        )

    async def _notify_change(self, row: Drawing, version: DrawingVersion) -> None:
        """受控版本变更：通知关注人 + 该产品在制工单的负责人。"""
        targets = set(as_id_list(row.notify_user_ids))
        if row.product_id:
            stmt = (
                select(WorkOrder.owner_user_id)
                .where(
                    WorkOrder.tenant_id == self.tenant_id,
                    WorkOrder.product_id == row.product_id,
                    WorkOrder.status.in_(("PLANNED", "DISPATCHED", "RUNNING", "PAUSED")),
                    WorkOrder.owner_user_id.is_not(None),
                )
                .limit(50)
            )
            targets.update(int(x) for x in (await self.session.execute(stmt)).scalars().all())
        await self._notify(
            row,
            title=f"图纸受控版本变更：{row.name}",
            content=f"{version.version} 已生效，请在制工单核对最新图纸",
            user_ids=sorted(targets),
            biz_id=row.id,
            level="WARNING",
        )

    async def _user_name(self) -> str | None:
        if not self.user_id:
            return None
        user = await self._get(User, self.user_id)
        return user.name if user is not None else None

    async def _user_account(self) -> str | None:
        if not self.user_id:
            return None
        user = await self._get(User, self.user_id)
        return user.account if user is not None else None

    async def _get(self, model, pk: Any):
        if pk in (None, "", 0):
            return None
        stmt = select(model).where(model.id == int(pk))
        if hasattr(model, "tenant_id"):
            stmt = stmt.where(model.tenant_id == self.tenant_id)
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    @staticmethod
    def _enum(
        payload: Mapping[str, Any] | None,
        key: str,
        labels: Mapping[str, str],
        default: str,
        label: str,
    ) -> str:
        value = str(get(payload, key) or default).strip().upper()
        if value not in labels:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"{label}取值不合法",
                detail={"field": key, "allowed": list(labels)},
            )
        return value

    @staticmethod
    def _snippet(text: str, keyword: str, size: int = 40) -> str:
        index = text.find(keyword)
        if index < 0:
            return text[:size]
        start = max(0, index - size // 2)
        return text[start:start + size]


__all__ = ["DrawingService"]
