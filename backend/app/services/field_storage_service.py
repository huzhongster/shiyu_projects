"""自定义字段存储分层与报表预聚合（F-PLT-009 / BR-PLT-090..097）。

三层存储：

* ``HOT``  —— 热列：声明为「进报表 + 可筛选」且配额未满，走实体物理列 ``cf_<key>``
* ``WARM`` —— 温层：``searchable=true``（可筛选不可报表）或热层配额已满，走 ``cf_ext`` JSON
* ``COLD`` —— 冷层：既不进报表也不可筛选，走 ``custom_field_value`` 行存

一期（M1）只落**元数据**与读写路由，不真正执行在线 DDL；升列任务写入 ``cf_migrate_job``
并由 ``run_jobs`` 推进到成功，``ddl_applied`` 记录是否已具备物理列。业务读写统一走
``FieldStorageService.values`` / ``save_values``，调用方不感知存储位置（BR-PLT-097）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select, update

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.config import (
    CfMigrateJob,
    CustomField,
    CustomFieldValue,
    FieldStorageMeta,
    ReportDailyAgg,
)
from app.models.tenant import Subscription
from app.models.work_report import WorkReport
from app.services import cf_registry
from app.services.base import BaseService, get, parse_date

LAYERS = ("HOT", "WARM", "COLD")
LAYER_LABELS = {"HOT": "热列", "WARM": "温层", "COLD": "冷层"}
#: 热列只支持这五种类型（PRD 15 册 F-PLT-009 §2）
HOT_FIELD_TYPES = frozenset({"TEXT", "NUMBER", "MONEY", "DATE", "BOOL"})
NUMERIC_TYPES = frozenset({"NUMBER", "MONEY"})

#: 字段配额（BR-PLT-090 / 修订 F-CFG-009）
PLAN_QUOTAS: dict[str, dict[str, int]] = {
    "STANDARD": {"fields": 80, "reportable": 20, "searchable": 30, "hot": 12, "indexed": 5},
    "PRO": {"fields": 80, "reportable": 20, "searchable": 30, "hot": 12, "indexed": 5},
    "FLAGSHIP": {"fields": 200, "reportable": 40, "searchable": 60, "hot": 20, "indexed": 8},
}
#: 日粒度可累加指标（BR-PLT-095），比率类一律现算不预存
AGG_METRICS = ("report_qty", "good_qty", "defect_qty", "duration_min", "wage_amount")


def jsonable_value(value: Any, field_type: str | None) -> Any:
    """把 ``_decode`` 的文本化结果还原成 JSON 原生类型（供 ``cf_ext`` 与统计使用）。

    ``_decode`` 为了兼容旧接口返回 ``"12.5"`` / ``"1"`` 这类字符串；投影列要参与
    筛选、排序与图表聚合，必须落成 ``12.5`` / ``true`` 才能被 JSON/前端正确处理。
    """
    if value is None:
        return None
    ftype = (field_type or "TEXT").upper()
    if ftype in NUMERIC_TYPES:
        try:
            number = Decimal(str(value))
        except (ArithmeticError, ValueError):
            return None
        return float(number)
    if ftype == "BOOL":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("1", "true", "yes", "是", "y", "t"):
            return True
        if text in ("0", "false", "no", "否", "n", "f"):
            return False
        # ``value_num`` 是 Numeric(18,6)，回读时是 ``Decimal("1.000000")``：
        # 只认字符串 "1"/"0" 会把布尔值误判成 False，所以再按数字判一次
        try:
            return Decimal(text) != 0
        except (ArithmeticError, ValueError):
            return False
    if ftype == "MULTI":
        return value if isinstance(value, list) else [value]
    if isinstance(value, str) and not value:
        return None
    return value


class FieldStorageService(BaseService):
    """字段分层声明、升列任务、值读写与日粒度预聚合。"""

    # ------------------------------------------------------------ 配额
    async def _plan(self) -> str:
        row = await self.session.execute(
            select(Subscription.plan_code)
            .where(Subscription.tenant_id == self.tenant_id, Subscription.status == "ACTIVE")
            .order_by(Subscription.id.desc())
            .limit(1)
        )
        code = (row.scalar_one_or_none() or "STANDARD").upper()
        return code if code in PLAN_QUOTAS else "FLAGSHIP" if code.startswith("FLAG") else "STANDARD"

    def _quota(self, plan: str) -> dict[str, int]:
        return dict(PLAN_QUOTAS.get(plan, PLAN_QUOTAS["STANDARD"]))

    async def _field(self, field_id: int) -> CustomField:
        row = await self.session.get(CustomField, field_id)
        if row is None or row.is_deleted or row.tenant_id != self.tenant_id:
            raise AppError(ErrorCode.NOT_FOUND, "自定义字段不存在", detail={"field": "id"})
        return row

    async def _fields(self, entity: str | None = None, enabled_only: bool = False) -> list[CustomField]:
        stmt = select(CustomField).where(
            CustomField.tenant_id == self.tenant_id, CustomField.is_deleted == 0
        )
        if entity:
            stmt = stmt.where(CustomField.entity == entity)
        if enabled_only:
            stmt = stmt.where(CustomField.enabled == 1)
        rows = await self.session.execute(stmt.order_by(CustomField.entity, CustomField.sort_no, CustomField.id))
        return list(rows.scalars())

    async def _metas(self) -> dict[tuple[str, str], FieldStorageMeta]:
        stmt = select(FieldStorageMeta).where(FieldStorageMeta.tenant_id == self.tenant_id)
        rows = await self.session.execute(stmt)
        return {(row.entity, row.field_key): row for row in rows.scalars()}

    async def _meta(self, field: CustomField, create: bool = False) -> FieldStorageMeta | None:
        stmt = select(FieldStorageMeta).where(
            FieldStorageMeta.tenant_id == self.tenant_id,
            FieldStorageMeta.entity == field.entity,
            FieldStorageMeta.field_key == field.field_key,
        )
        row = (await self.session.execute(stmt.limit(1))).scalar_one_or_none()
        if row is None and create:
            row = FieldStorageMeta(
                tenant_id=self.tenant_id,
                entity=field.entity,
                field_key=field.field_key,
                layer=field.layer or "COLD",
                hot_column=field.hot_column,
                rows_total=0,
                ddl_applied=0,
            )
            self.session.add(row)
            await self.session.flush()
        return row

    # ------------------------------------------------------------ 概览
    async def overview(self, entity: str | None = None) -> dict[str, Any]:
        plan = await self._plan()
        quota = self._quota(plan)
        fields = await self._fields(entity)
        metas = await self._metas()
        by_layer = {layer: 0 for layer in LAYERS}
        entity_hot: dict[str, int] = {}
        items: list[dict[str, Any]] = []
        for field in fields:
            meta = metas.get((field.entity, field.field_key))
            layer = field.layer or (meta.layer if meta else "COLD")
            by_layer[layer] = by_layer.get(layer, 0) + 1
            if layer == "HOT":
                entity_hot[field.entity] = entity_hot.get(field.entity, 0) + 1
            items.append({
                "id": field.id,
                "entity": field.entity,
                "fieldKey": field.field_key,
                "label": field.label,
                "fieldType": field.field_type,
                "layer": layer,
                "layerLabel": LAYER_LABELS.get(layer, layer),
                "reportable": bool(field.reportable),
                "searchable": bool(field.searchable),
                "hotColumn": field.hot_column,
                "ddlApplied": bool(meta and meta.ddl_applied),
                "rowsTotal": int(meta.rows_total) if meta else 0,
                "note": meta.note if meta else None,
                "reportUsable": layer in ("HOT", "WARM"),
            })
        usage = {
            "fields": len(fields),
            "reportable": sum(1 for field in fields if field.reportable),
            "searchable": sum(1 for field in fields if field.searchable),
            "hot": by_layer.get("HOT", 0),
            "byLayer": by_layer,
            "entityHot": entity_hot,
        }
        return {
            "plan": plan,
            "quotas": quota,
            "usage": usage,
            "remaining": {
                "fields": max(quota["fields"] - usage["fields"], 0),
                "reportable": max(quota["reportable"] - usage["reportable"], 0),
                "searchable": max(quota["searchable"] - usage["searchable"], 0),
                "hot": max(quota["hot"] - usage["hot"], 0),
            },
            "fields": items,
            "layers": [{"code": code, "label": LAYER_LABELS[code]} for code in LAYERS],
        }

    async def meta_list(self, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        stmt = select(FieldStorageMeta).where(FieldStorageMeta.tenant_id == self.tenant_id)
        entity = get(params, "entity")
        if entity:
            stmt = stmt.where(FieldStorageMeta.entity == entity)
        rows = await self.session.execute(stmt.order_by(FieldStorageMeta.entity, FieldStorageMeta.id))
        fields = {(field.entity, field.field_key): field for field in await self._fields(entity)}
        result: list[dict[str, Any]] = []
        for meta in rows.scalars():
            field = fields.get((meta.entity, meta.field_key))
            result.append({
                "entity": meta.entity,
                "fieldKey": meta.field_key,
                "label": field.label if field else meta.field_key,
                "layer": meta.layer,
                "layerLabel": LAYER_LABELS.get(meta.layer, meta.layer),
                "hotColumn": meta.hot_column,
                "rowsTotal": int(meta.rows_total or 0),
                "ddlApplied": bool(meta.ddl_applied),
                "note": meta.note,
                "fieldType": field.field_type if field else None,
            })
        return result

    # ------------------------------------------------------------ 分层声明
    async def _decide_layer(self, field: CustomField, reportable: bool, searchable: bool,
                            meta: FieldStorageMeta | None) -> str:
        if not reportable and not searchable:
            return "COLD"
        if meta is not None and meta.layer == "HOT" and meta.ddl_applied:
            # BR-PLT-093 降级不删列：已升列字段保持热层存储，只从报表维度移除
            return "HOT"
        if not (reportable and searchable):
            return "WARM"
        if field.field_type not in HOT_FIELD_TYPES:
            return "WARM"
        plan = await self._plan()
        quota = self._quota(plan)
        entity_hot = sum(
            1 for row in await self._fields(field.entity)
            if (row.layer or "") == "HOT"
        )
        return "HOT" if entity_hot < quota["hot"] else "WARM"

    @transactional
    async def declare(self, field_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
        """声明字段用途（进报表 / 可筛选），命中热层则排队升列（BR-PLT-090/091）。"""
        return await self._declare(field_id, payload)

    @transactional
    async def promote(self, field_id: int) -> dict[str, Any]:
        """手动升列：等价于声明「进报表 + 可筛选」并排队升列任务（AC-PLT-091）。"""
        return await self._declare(field_id, {"reportable": True, "searchable": True})

    @transactional
    async def demote(self, field_id: int, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """降级到温层或冷层；已升列的物理列保留（BR-PLT-093）。"""
        target = str(get(payload, "layer", "COLD")).upper()
        if target not in ("WARM", "COLD"):
            raise AppError(
                ErrorCode.ENUM_INVALID, "只能降级到 WARM 或 COLD",
                detail={"field": "layer", "value": target},
            )
        return await self._declare(
            field_id,
            {"reportable": target == "WARM", "searchable": target == "WARM", "forceLayer": target},
        )

    async def _declare(self, field_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
        field = await self._field(field_id)
        reportable = bool(get(payload, "reportable", bool(field.reportable)))
        searchable = bool(get(payload, "searchable", bool(field.searchable)))
        plan = await self._plan()
        quota = self._quota(plan)
        siblings = await self._fields(field.entity)
        if reportable and not field.reportable:
            used = sum(1 for row in siblings if row.reportable)
            if used >= quota["reportable"]:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    f"可报表字段已达 {quota['reportable']} 个上限，请先关闭部分字段的「进报表」",
                    detail={"quota": "reportable", "used": used, "limit": quota["reportable"]},
                )
        if searchable and not field.searchable:
            used = sum(1 for row in siblings if row.searchable)
            if used >= quota["searchable"]:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    f"可筛选字段已达 {quota['searchable']} 个上限，请先关闭部分字段的「可筛选」",
                    detail={"quota": "searchable", "used": used, "limit": quota["searchable"]},
                )
        meta = await self._meta(field, create=True)
        assert meta is not None
        from_layer = meta.layer or field.layer or "COLD"
        forced = get(payload, "forceLayer")
        layer = (
            str(forced).upper()
            if forced
            else await self._decide_layer(field, reportable, searchable, meta)
        )
        field.reportable = 1 if reportable else 0
        field.searchable = 1 if searchable else 0
        field.layer = layer
        meta.layer = layer
        meta.note = f"declare:report={int(reportable)},filter={int(searchable)}"
        job = None
        if layer == "HOT" and from_layer != "HOT":
            job = await self._queue(field, from_layer, "HOT")
        elif layer != "HOT" and meta.ddl_applied:
            meta.note = f"{meta.note};keep-ddl:{meta.hot_column}"
        await self.session.flush()
        return {
            "id": field.id,
            "entity": field.entity,
            "fieldKey": field.field_key,
            "layer": layer,
            "layerLabel": LAYER_LABELS.get(layer, layer),
            "reportable": bool(field.reportable),
            "searchable": bool(field.searchable),
            "hotSaturated": layer == "WARM" and reportable and searchable,
            "job": self._job_view(job) if job else None,
        }

    # ------------------------------------------------------------ 升列任务
    async def _queue(self, field: CustomField, from_layer: str, to_layer: str) -> CfMigrateJob:
        job = CfMigrateJob(
            tenant_id=self.tenant_id,
            job_no=await self._job_no(),
            entity=field.entity,
            field_key=field.field_key,
            from_layer=from_layer,
            to_layer=to_layer,
            status="QUEUED",
            moved_rows=0,
            message=f"{field.label} 分层迁移",
        )
        self.session.add(job)
        await self.session.flush()
        meta = await self._meta(field, create=True)
        if meta is not None:
            meta.note = f"{meta.note or ''} job#{job.id}".strip()
        return job

    async def _job_no(self) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
        total = (await self.session.execute(
            select(func.count()).select_from(CfMigrateJob).where(
                CfMigrateJob.tenant_id == self.tenant_id
            )
        )).scalar_one()
        return f"CFM{stamp}{int(total) + 1:04d}"

    def _job_view(self, job: CfMigrateJob) -> dict[str, Any]:
        return {
            "id": job.id,
            "jobNo": job.job_no,
            "entity": job.entity,
            "fieldKey": job.field_key,
            "fromLayer": job.from_layer,
            "toLayer": job.to_layer,
            "status": job.status,
            "movedRows": int(job.moved_rows or 0),
            "message": job.message,
            "createdAt": job.created_at.strftime("%Y-%m-%d %H:%M:%S") if job.created_at else None,
        }

    async def jobs(self, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        stmt = select(CfMigrateJob).where(CfMigrateJob.tenant_id == self.tenant_id)
        status = get(params, "status")
        if status:
            stmt = stmt.where(CfMigrateJob.status == str(status).upper())
        rows = await self.session.execute(stmt.order_by(CfMigrateJob.id.desc()).limit(200))
        return [self._job_view(job) for job in rows.scalars()]

    @transactional
    async def run_jobs(self, limit: int = 20) -> dict[str, Any]:
        """推进排队中的迁移任务（模拟影子表→回填→切换，AC-PLT-091/093）。"""
        rows = await self.session.execute(
            select(CfMigrateJob)
            .where(CfMigrateJob.tenant_id == self.tenant_id, CfMigrateJob.status == "QUEUED")
            .order_by(CfMigrateJob.id)
            .limit(max(int(limit), 1))
        )
        done = 0
        moved = 0
        for job in rows.scalars():
            field = next(
                (row for row in await self._fields(job.entity) if row.field_key == job.field_key),
                None,
            )
            if field is None:
                job.status = "FAILED"
                job.message = "字段已删除，任务终止"
                continue
            if job.to_layer not in LAYERS:
                job.status = "FAILED"
                job.message = f"目标层不合法：{job.to_layer}"
                continue
            count = (await self.session.execute(
                select(func.count()).select_from(CustomFieldValue).where(
                    CustomFieldValue.tenant_id == self.tenant_id,
                    CustomFieldValue.entity == job.entity,
                    CustomFieldValue.field_key == job.field_key,
                    CustomFieldValue.is_deleted == 0,
                )
            )).scalar_one()
            await self.session.execute(
                CustomFieldValue.__table__.update()
                .where(
                    CustomFieldValue.tenant_id == self.tenant_id,
                    CustomFieldValue.entity == job.entity,
                    CustomFieldValue.field_key == job.field_key,
                    CustomFieldValue.is_deleted == 0,
                )
                .values(layer=job.to_layer)
            )
            meta = await self._meta(field, create=True)
            field.layer = job.to_layer
            if meta is not None:
                meta.layer = job.to_layer
                meta.rows_total = int(count)
                meta.ddl_applied = 1 if job.to_layer == "HOT" else meta.ddl_applied
                meta.hot_column = f"cf_{job.field_key}"
                meta.note = f"migrated:job#{job.id}"
            job.status = "SUCCESS"
            job.moved_rows = int(count)
            job.message = f"{LAYER_LABELS.get(job.from_layer, job.from_layer)} → {LAYER_LABELS.get(job.to_layer, job.to_layer)} 完成"
            done += 1
            moved += int(count)
        await self.session.flush()
        return {"processed": done, "movedRows": moved}

    # ------------------------------------------------------------ 值读写
    @staticmethod
    def _decode(row: CustomFieldValue) -> Any:
        if row.value_json is not None:
            return row.value_json
        if row.value_num is not None:
            return str(row.value_num) if isinstance(row.value_num, Decimal) else row.value_num
        if row.value_date is not None:
            return row.value_date.strftime("%Y-%m-%d %H:%M:%S")
        return row.value_text

    @staticmethod
    def _encode(row: CustomFieldValue, field_type: str, value: Any) -> None:
        row.value_text = None
        row.value_num = None
        row.value_date = None
        row.value_json = None
        if value is None:
            return
        ftype = (field_type or "TEXT").upper()
        if ftype in NUMERIC_TYPES:
            row.value_num = Decimal(str(value))
            row.value_text = str(value)
        elif ftype == "DATE":
            if isinstance(value, dt.datetime):
                row.value_date = value
            elif isinstance(value, dt.date):
                row.value_date = dt.datetime.combine(value, dt.time())
            else:
                text = str(value).replace("T", " ")
                row.value_date = dt.datetime.fromisoformat(text) if len(text) > 10 else dt.datetime.combine(
                    parse_date(value), dt.time()
                )
            row.value_text = row.value_date.strftime("%Y-%m-%d %H:%M:%S")
        elif ftype in ("MULTI", "JSON") or isinstance(value, (list, dict)):
            row.value_json = value
        elif ftype == "BOOL":
            row.value_num = Decimal(1 if value else 0)
            row.value_text = "1" if value else "0"
        else:
            row.value_text = str(value)

    async def _field_map(self, entity: str) -> dict[str, CustomField]:
        return {field.field_key: field for field in await self._fields(entity, enabled_only=True)}

    async def values(self, entity: str, biz_id: int) -> dict[str, Any]:
        rows = await self.session.execute(
            select(CustomFieldValue).where(
                CustomFieldValue.tenant_id == self.tenant_id,
                CustomFieldValue.entity == entity,
                CustomFieldValue.biz_id == int(biz_id),
                CustomFieldValue.is_deleted == 0,
            )
        )
        return {row.field_key: self._decode(row) for row in rows.scalars()}

    async def values_bulk(self, entity: str, biz_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """批量读（列表页专用）：一次 ``IN`` 查询，返回 ``{biz_id: {field_key: value}}``。

        空值（全列 NULL）的行不返回——前端按字段定义渲染控件，缺值即空。
        """
        ids = sorted({int(item) for item in biz_ids if item})
        if not ids:
            return {}
        rows = await self.session.execute(
            select(CustomFieldValue).where(
                CustomFieldValue.tenant_id == self.tenant_id,
                CustomFieldValue.entity == entity,
                CustomFieldValue.biz_id.in_(ids),
                CustomFieldValue.is_deleted == 0,
            )
        )
        result: dict[int, dict[str, Any]] = {}
        for row in rows.scalars():
            if not self._has_value(row):
                continue
            result.setdefault(int(row.biz_id), {})[row.field_key] = self._decode(row)
        return result

    @staticmethod
    def _has_value(row: CustomFieldValue) -> bool:
        return not (
            row.value_text is None
            and row.value_num is None
            and row.value_date is None
            and row.value_json is None
        )

    @transactional
    async def clear_values(self, entity: str, biz_id: int) -> None:
        """主记录删除时清理值行并清空投影列（软删，保留审计）。"""
        await self.session.execute(
            update(CustomFieldValue)
            .where(
                CustomFieldValue.tenant_id == self.tenant_id,
                CustomFieldValue.entity == entity,
                CustomFieldValue.biz_id == int(biz_id),
                CustomFieldValue.is_deleted == 0,
            )
            .values(is_deleted=1, deleted_at=dt.datetime.now())
        )
        await self.sync_projection(entity, int(biz_id))

    @transactional
    async def purge_field(self, entity: str, field_key: str) -> int:
        """字段定义被删除后收拾存量：值行软删 + 投影里剔除该键。

        属于配置期操作（一个租户一天也不会删几个字段），存量记录逐条重算投影
        即可；真正的高并发删除请求走不到这里。
        """
        target = (
            CustomFieldValue.tenant_id == self.tenant_id,
            CustomFieldValue.entity == entity,
            CustomFieldValue.field_key == field_key,
            CustomFieldValue.is_deleted == 0,
        )
        biz_ids = await self.session.execute(
            select(CustomFieldValue.biz_id).where(*target).distinct()
        )
        affected = [int(item) for item in biz_ids.scalars()]
        if not affected:
            return 0
        await self.session.execute(
            update(CustomFieldValue)
            .where(*target)
            .values(is_deleted=1, deleted_at=dt.datetime.now())
        )
        for biz_id in affected:
            await self.sync_projection(entity, biz_id)
        return len(affected)

    @transactional
    async def save_values(self, entity: str, biz_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
        """按字段当前层级写入值（HOT/WARM/COLD 统一入口，BR-PLT-097）。

        写入后立即重算主表 ``cf_ext`` 投影（双写）：EAV 是真相源，投影只是加速层，
        因此即使投影写失败也不会丢数据；读取时投影缺失会自动回退 EAV。
        """
        fields = await self._field_map(entity)
        incoming = get(payload, "values") or {}
        if not isinstance(incoming, Mapping):
            raise AppError(ErrorCode.VALIDATION, "values 必须为对象", detail={"field": "values"})
        unknown = sorted(key for key in incoming if key not in fields)
        if unknown:
            raise AppError(
                ErrorCode.VALIDATION,
                f"未知自定义字段：{'、'.join(unknown)}",
                detail={"entity": entity, "fields": unknown},
            )
        # 已软删的值行也要查出来，否则「删了再填」会撞 uk_cfv 唯一键
        existing_rows = await self.session.execute(
            select(CustomFieldValue).where(
                CustomFieldValue.tenant_id == self.tenant_id,
                CustomFieldValue.entity == entity,
                CustomFieldValue.biz_id == int(biz_id),
            )
        )
        existing = {row.field_key: row for row in existing_rows.scalars()}
        metas = await self._metas()
        written: list[str] = []
        for key, value in incoming.items():
            field = fields[key]
            meta = metas.get((entity, key))
            layer = (meta.layer if meta else None) or field.layer or "COLD"
            row = existing.get(key)
            if row is None:
                # 空值且历史上没有该字段的行：不必新建（表单把空字段也提交成
                # null，直接建行会留下一条 is_deleted=1 的垃圾值行）
                if value is None or value == "" or (
                    isinstance(value, (list, tuple)) and len(value) == 0
                ):
                    continue
                row = CustomFieldValue(
                    tenant_id=self.tenant_id,
                    entity=entity,
                    biz_id=int(biz_id),
                    field_key=key,
                    layer=layer,
                )
                self.session.add(row)
            row.layer = layer
            self._encode(row, field.field_type, value)
            # 清空值等价于软删该行，避免留下一条全 NULL 的孤儿
            row.is_deleted = 0 if self._has_value(row) else 1
            if not row.is_deleted:
                row.deleted_at = None
                row.deleted_by = None
            written.append(key)
        await self.session.flush()
        await self.sync_projection(entity, int(biz_id), fields=fields)
        return {"entity": entity, "bizId": int(biz_id), "written": written}

    async def sync_projection(
        self,
        entity: str,
        biz_id: int,
        *,
        fields: Mapping[str, CustomField] | None = None,
    ) -> dict[str, Any] | None:
        """把 EAV 值全量重算进主表 ``cf_ext``（投影层）。

        ``_decode`` 为了接口兼容会把数字/布尔文本化（``"12.5"``、``"1"``），
        但投影列要参与筛选/排序/图表，必须是 JSON 原生类型，因此这里按字段类型再还原一次。
        """
        model = cf_registry.model_of(entity)
        if model is None or not hasattr(model, "cf_ext"):
            return None
        field_map = dict(fields) if fields is not None else await self._field_map(entity)
        values = await self.values(entity, biz_id)
        projection: dict[str, Any] = {}
        for key, raw in values.items():
            field = field_map.get(key)
            typed = jsonable_value(raw, field.field_type if field else None)
            if typed is not None:
                projection[key] = typed
        row = await self.session.get(model, int(biz_id))
        if row is None or int(getattr(row, "tenant_id", self.tenant_id) or 0) != int(self.tenant_id):
            return None
        row.cf_ext = projection or None
        return projection

    # ------------------------------------------------------------ 报表维度
    async def report_dimensions(self, entity: str) -> list[dict[str, Any]]:
        """报表设计器可选维度：冷层置灰（BR-PLT-094）。"""
        fields = await self._fields(entity, enabled_only=True)
        metas = await self._metas()
        result: list[dict[str, Any]] = []
        for field in fields:
            meta = metas.get((entity, field.field_key))
            layer = (meta.layer if meta else None) or field.layer or "COLD"
            result.append({
                "fieldKey": field.field_key,
                "label": field.label,
                "fieldType": field.field_type,
                "layer": layer,
                "layerLabel": LAYER_LABELS.get(layer, layer),
                "usable": layer in ("HOT", "WARM"),
                "reason": None if layer in ("HOT", "WARM") else "该字段未开启报表维度，请在字段设置中开启",
            })
        return result

    async def assert_reportable(self, entity: str, field_key: str) -> CustomField:
        """报表取值前校验存储层级，命中冷层直接报错，不做全表扫描（BR-PLT-094）。"""
        fields = await self._field_map(entity)
        field = fields.get(field_key)
        if field is None:
            raise AppError(
                ErrorCode.NOT_FOUND, "自定义字段不存在",
                detail={"entity": entity, "fieldKey": field_key},
            )
        meta = await self._meta(field)
        layer = (meta.layer if meta else None) or field.layer or "COLD"
        if layer == "COLD":
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"「{field.label}」未开启报表维度，无法用于筛选",
                detail={"entity": entity, "fieldKey": field_key, "layer": layer},
            )
        return field

    # ------------------------------------------------------------ 预聚合
    async def _agg_rows(self, stat_date: dt.date) -> dict[str, tuple[Decimal, int]]:
        stmt = select(
            func.coalesce(func.sum(WorkReport.report_qty), 0),
            func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
            func.coalesce(func.sum(WorkReport.duration_min), 0),
            func.coalesce(func.sum(WorkReport.wage_amount), 0),
            func.count(),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.report_date == stat_date,
            WorkReport.is_deleted == 0,
            WorkReport.is_reverse == 0,
            WorkReport.approve_status.in_(("NONE", "APPROVED")),
        )
        row = (await self.session.execute(stmt)).one()
        counts = int(row[5] or 0)
        return {
            "report_qty": (Decimal(str(row[0] or 0)), counts),
            "good_qty": (Decimal(str(row[1] or 0)), counts),
            "defect_qty": (Decimal(str(row[2] or 0)), counts),
            "duration_min": (Decimal(str(row[3] or 0)), counts),
            "wage_amount": (Decimal(str(row[4] or 0)), counts),
        }

    @transactional
    async def refresh_daily(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """刷新日粒度预聚合（只存可累加指标，比率类现算）。"""
        day = parse_date(get(payload, "date") or dt.date.today(), "统计日期")
        agg = await self._agg_rows(day)
        existing = await self.session.execute(
            select(ReportDailyAgg).where(
                ReportDailyAgg.tenant_id == self.tenant_id,
                ReportDailyAgg.stat_date == day,
            )
        )
        rows = {row.metric: row for row in existing.scalars()}
        now = dt.datetime.now().replace(microsecond=0)
        for metric, (value, cnt) in agg.items():
            row = rows.get(metric)
            if row is None:
                row = ReportDailyAgg(
                    tenant_id=self.tenant_id, stat_date=day, metric=metric, dim_key=""
                )
                self.session.add(row)
            row.value = value
            row.cnt = cnt
            row.refreshed_at = now
        await self.session.flush()
        return {
            "statDate": day.isoformat(),
            "metrics": [
                {"metric": metric, "value": str(value), "cnt": cnt}
                for metric, (value, cnt) in agg.items()
            ],
            "refreshedAt": now.strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def daily_agg(self, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        stmt = select(ReportDailyAgg).where(ReportDailyAgg.tenant_id == self.tenant_id)
        start = get(params, "startDate")
        end = get(params, "endDate")
        if start:
            stmt = stmt.where(ReportDailyAgg.stat_date >= parse_date(start, "开始日期"))
        if end:
            stmt = stmt.where(ReportDailyAgg.stat_date <= parse_date(end, "结束日期"))
        metric = get(params, "metric")
        if metric:
            stmt = stmt.where(ReportDailyAgg.metric == str(metric))
        rows = await self.session.execute(
            stmt.order_by(ReportDailyAgg.stat_date.desc(), ReportDailyAgg.id).limit(500)
        )
        items = [
            {
                "statDate": row.stat_date.isoformat(),
                "metric": row.metric,
                "dimKey": row.dim_key,
                "value": str(row.value),
                "cnt": int(row.cnt or 0),
                "refreshedAt": row.refreshed_at.strftime("%Y-%m-%d %H:%M:%S") if row.refreshed_at else None,
            }
            for row in rows.scalars()
        ]
        return {"metrics": list(AGG_METRICS), "items": items, "count": len(items)}


__all__ = [
    "FieldStorageService",
    "LAYERS",
    "LAYER_LABELS",
    "PLAN_QUOTAS",
    "HOT_FIELD_TYPES",
    "AGG_METRICS",
]
