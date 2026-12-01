"""图纸管理（RD-001~009）。

设计要点：

* **一图多版本**：``Drawing`` 是台账（图纸号唯一），版本落在 ``DrawingVersion``；
  同一图纸同一时刻只允许一个 ``is_controlled=1`` 的受控版本（BR-46：受控图纸
  不能覆盖，只能新增版本）。
* **三级关联**：``DrawingLink`` 把版本挂到物料 / BOM 子件 / 工序上（RD-003）。
* **派工快照**：``DrawingSnapshot`` 在派工时钉住当时的受控版本（BR-47），
  后续换版不改变已派工单的读取结果，只推送变更提醒。
* **访问留痕**：``DrawingAccessLog`` 记录查看/下载/打印与当时的水印文本，
  支撑 RD-004 的权限水印与 RD-008 的审计。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import JSON, BigInteger, DateTime, Integer, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, TimestampMixin
from app.models.ext import CustomFieldMixin


class Drawing(CustomFieldMixin, AuditModel):
    """图纸台账（按图纸号聚合所有版本）。"""

    __tablename__ = "drawing"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    drawing_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    #: PART（零件图）/ ASSEMBLY（装配图）/ PROCESS（工序图）/ PACKAGE（包装图）
    category: Mapped[str] = mapped_column(String(16), default="PART", index=True)
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    #: 当前受控版本 id（无受控版本时为空）
    current_version_id: Mapped[int | None] = mapped_column(BigInteger)
    current_version: Mapped[str | None] = mapped_column(String(32))
    #: DRAFT / PENDING / CONTROLLED / OBSOLETE
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    owner_id: Mapped[int | None] = mapped_column(BigInteger)
    owner_name: Mapped[str | None] = mapped_column(String(50))
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: 默认是否允许下载（可被版本级字段覆盖）
    allow_download: Mapped[int] = mapped_column(SmallInteger, default=0)
    allow_print: Mapped[int] = mapped_column(SmallInteger, default=1)
    #: 变更提醒接收人（工单负责人之外补充的人）
    notify_user_ids: Mapped[list | None] = mapped_column(JSON)
    last_changed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class DrawingVersion(SimpleModel):
    """图纸版本（文件 + 受控状态）。"""

    __tablename__ = "drawing_version"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    drawing_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    file_key: Mapped[str] = mapped_column(String(255), nullable=False)
    origin_name: Mapped[str | None] = mapped_column(String(255))
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    content_type: Mapped[str | None] = mapped_column(String(128))
    #: PDF / IMAGE / CAD（CAD 只能下载，不能内嵌预览）
    preview_kind: Mapped[str] = mapped_column(String(16), default="CAD")
    checksum: Mapped[str | None] = mapped_column(String(64))
    #: DRAFT / PENDING / CONTROLLED / REJECTED / OBSOLETE
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    is_controlled: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    change_note: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger)
    uploaded_by_name: Mapped[str | None] = mapped_column(String(50))
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    approved_by: Mapped[int | None] = mapped_column(BigInteger)
    approved_by_name: Mapped[str | None] = mapped_column(String(50))
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    rejected_reason: Mapped[str | None] = mapped_column(String(500))
    obsolete_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 版本级下载/打印覆盖（None 表示沿用图纸台账默认值）
    allow_download: Mapped[int | None] = mapped_column(SmallInteger)
    allow_print: Mapped[int | None] = mapped_column(SmallInteger)
    #: OCR 全文（RD-009，P2）；由 OcrTask 回填
    ocr_text: Mapped[str | None] = mapped_column(Text)
    ocr_status: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)


class DrawingLink(SimpleModel):
    """图纸与物料 / BOM 子件 / 工序的关联（三级）。"""

    __tablename__ = "drawing_link"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    drawing_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: PRODUCT / BOM_LINE / PROCESS
    link_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    link_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    link_code: Mapped[str | None] = mapped_column(String(64))
    link_name: Mapped[str | None] = mapped_column(String(128))
    #: 工序关联时的路线（可选，用于按路线过滤）
    route_id: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(255))


class DrawingAccessLog(Base, TimestampMixin):
    """图纸访问留痕（查看 / 下载 / 打印）。"""

    __tablename__ = "drawing_access_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    drawing_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: VIEW / DOWNLOAD / PRINT / DENIED
    action: Mapped[str] = mapped_column(String(16), default="VIEW", index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    user_name: Mapped[str | None] = mapped_column(String(50))
    device: Mapped[str | None] = mapped_column(String(32))
    ip: Mapped[str | None] = mapped_column(String(64))
    watermark_text: Mapped[str | None] = mapped_column(String(255))
    denied: Mapped[int] = mapped_column(SmallInteger, default=0)
    reason: Mapped[str | None] = mapped_column(String(255))


class DrawingSnapshot(SimpleModel):
    """派工时的图纸版本快照（BR-47）。"""

    __tablename__ = "drawing_snapshot"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wo_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    task_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    drawing_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version_id: Mapped[int | None] = mapped_column(BigInteger)
    version: Mapped[str | None] = mapped_column(String(32))
    file_key: Mapped[str | None] = mapped_column(String(255))
    origin_name: Mapped[str | None] = mapped_column(String(255))
    preview_kind: Mapped[str | None] = mapped_column(String(16))
    captured_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


__all__ = [
    "Drawing",
    "DrawingVersion",
    "DrawingLink",
    "DrawingAccessLog",
    "DrawingSnapshot",
]
