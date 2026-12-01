"""E-SOP 电子作业指导书服务。

功能：
* ``resolve`` —— 报工时按「产品优先、工序次之」定位当前生效文档（BR-QC-030）；
* ``versions`` —— 版本链查询，历史版本只读留存；
* ``create_version`` —— 从既有版本派生新版本，并把旧版本置为 ``is_current=0``；
* ``required_for`` —— 供报工服务做「未看 SOP 不允许报工」的校验。

版本链约定：同一 ``version_group`` 下仅一条 ``is_current=1``；新版本的
``prev_version_id`` 指向被替代的版本。
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Mapping

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Process, SopDoc
from app.repositories.master_repo import ProcessRepo, SopDocRepo
from app.schemas.serializer import serialize_row
from app.services.base import BaseService, get, required


def _bump_version(version: str | None) -> str:
    """``V1`` → ``V2``；无法识别时追加 ``-2``。"""
    raw = str(version or "V1").strip()
    match = re.fullmatch(r"[Vv](\d+)", raw)
    if match:
        return f"V{int(match.group(1)) + 1}"
    return f"{raw}-2"


class SopService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.docs = SopDocRepo(session)
        self.processes = ProcessRepo(session)

    # ------------------------------------------------------------------ 查询
    async def resolve(
        self,
        *,
        process_id: int | None = None,
        product_id: int | None = None,
    ) -> dict:
        doc = await self.docs.resolve(process_id=process_id, product_id=product_id)
        if doc is None:
            return {"found": False, "doc": None, "versions": [], "required": False}
        required = await self._required(process_id, doc)
        return {
            "found": True,
            "doc": self._payload(doc),
            "versions": [self._payload(item) for item in await self.versions_of(doc)],
            "required": required,
        }

    async def versions_of(self, doc: SopDoc) -> list[SopDoc]:
        group = doc.version_group or doc.code
        return await self.docs.versions(group)

    async def versions(self, doc_id: int) -> dict:
        doc = await self.docs.require(doc_id, message="SOP 文档不存在")
        items = await self.versions_of(doc)
        return {
            "groupId": doc.version_group or doc.code,
            "currentId": next((item.id for item in items if item.is_current), doc.id),
            "items": [self._payload(item) for item in items],
        }

    def _payload(self, doc: SopDoc) -> dict:
        data = serialize_row(doc)
        data["isCurrent"] = bool(doc.is_current)
        data["requiredBeforeReport"] = bool(doc.required_before_report)
        data["expired"] = bool(doc.expire_date and doc.expire_date < dt.date.today())
        return data

    # ------------------------------------------------------------------ 版本
    @transactional
    async def create_version(self, doc_id: int, payload: Mapping[str, Any]) -> dict:
        base = await self.docs.require(doc_id, message="SOP 文档不存在")
        group = base.version_group or base.code
        version = str(get(payload, "versionNo") or _bump_version(base.version_no))

        base.is_current = 0
        base.expire_date = base.expire_date or dt.date.today()
        await self.session.flush()

        doc = self.docs.new(
            code=base.code,
            name=get(payload, "name") or base.name,
            process_id=base.process_id,
            process_name=base.process_name,
            product_id=base.product_id,
            product_name=base.product_name,
            version_no=version,
            content=get(payload, "content") or base.content,
            file_url=get(payload, "fileUrl") or base.file_url,
            status="ACTIVE",
            target_type=base.target_type,
            doc_type=base.doc_type,
            effective_date=payload.get("effectiveDate") or dt.date.today(),
            expire_date=payload.get("expireDate"),
            required_before_report=int(
                get(payload, "requiredBeforeReport", base.required_before_report) or 0
            ),
            version_group=group,
            is_current=1,
            prev_version_id=base.id,
            author_id=self.user_id,
            approver_id=get(payload, "approverId"),
        )
        await self.session.flush()
        return self._payload(doc)

    # ------------------------------------------------------------------ 报工门禁
    async def _required(self, process_id: int | None, doc: SopDoc | None) -> bool:
        if doc is not None and doc.required_before_report:
            return True
        if process_id:
            process = await self.processes.get_by_id(process_id)
            if process is not None and int(process.require_sop or 0) == 1:
                return True
        return False

    async def gate(self, *, process_id: int | None, product_id: int | None) -> dict:
        """返回报工前的 SOP 门禁结论，供报工服务调用。

        ``blocked=True`` 表示该工序/产品要求先阅读 SOP 才能报工。
        """
        doc = await self.docs.resolve(process_id=process_id, product_id=product_id)
        required = await self._required(process_id, doc)
        return {
            "required": required,
            "found": doc is not None,
            "docId": doc.id if doc else None,
            "docName": doc.name if doc else None,
            "blocked": bool(required and doc is not None),
        }

    async def missing_message(self, *, process_id: int | None, product_id: int | None) -> str:
        gate = await self.gate(process_id=process_id, product_id=product_id)
        if gate["blocked"]:
            return f"该工序要求先阅读 SOP《{gate['docName']}》后再报工"
        return "该工序要求先阅读 SOP 后再报工"


__all__ = ["SopService"]
