"""模板化批量导入（F-PLT-005 / BR-PLT-060..064）。

三层校验：
1. **结构层** —— 列是否已知、必填是否齐全、类型与长度；
2. **业务层** —— 枚举取值、引用对象是否存在、文件内与库内唯一性；
3. **规则层** —— 模板自带的跨字段规则（例如产品类别、库位归属仓库）。

两种模式：
- ``precheck``：**零写入**试跑，只做 SELECT，返回冲突与错误清单；
- ``execute``：按 500 行分批落库，任一批失败即整单回滚并写入失败原因。

导入模式：
- ``ADD_ONLY``：已存在则跳过（计入 ``skipCnt``）；
- ``UPSERT``  ：已存在则更新；
- ``STRICT``  ：已存在即报错（整单拒绝）。
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import (
    Customer,
    DefectItem,
    Employee,
    Location,
    Process,
    Product,
    Supplier,
    Unit,
    Warehouse,
)
from app.models.org import Dept
from app.models.system import ImportJob
from app.services.base import BaseService, dec, get, q2
from app.services.xlsx_io import read_grid

#: 单批落库行数（BR-PLT-062：大批量分片，避免长事务锁表）
BATCH_SIZE = 500

#: 导入模式
MODES = ("ADD_ONLY", "UPSERT", "STRICT")

#: 单个文件允许的最大行数（超过请拆分）
MAX_ROWS = 20000

#: 单个上传文件允许的最大字节数（`fileBase64` 走内存）
MAX_FILE_BYTES = 8 * 1024 * 1024


@dataclass
class Column:
    key: str
    label: str
    required: bool = False
    type: str = "str"  # str / int / decimal / enum / ref
    enum: tuple[str, ...] = ()
    max_len: int = 128
    ref: str | None = None
    default: Any = None


@dataclass
class Template:
    code: str
    name: str
    entity: str
    model: type
    key: str  # 业务唯一键（模型属性名）
    key_column: str  # 业务唯一键（输入列 key，camelCase）
    columns: tuple[Column, ...]
    hint: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def column(self, key: str) -> Column | None:
        return next((col for col in self.columns if col.key == key), None)

    def catalog(self) -> dict:
        return {
            "templateType": self.code,
            "name": self.name,
            "entity": self.entity,
            "hint": self.hint,
            "columns": [
                {
                    "key": col.key,
                    "label": col.label,
                    "required": col.required,
                    "type": col.type,
                    "enum": list(col.enum),
                    "maxLength": col.max_len,
                    "ref": col.ref,
                    "default": col.default,
                }
                for col in self.columns
            ],
        }


TEMPLATES: dict[str, Template] = {
    "product": Template(
        code="product", name="产品", entity="产品", model=Product, key="code",
        key_column="code",
        hint="产品编号唯一；计量单位需填单位编码",
        columns=(
            Column("code", "产品编号", True, max_len=64),
            Column("name", "产品名称", True, max_len=128),
            Column("spec", "规格型号", max_len=128),
            Column("category", "产品类别", type="enum",
                   enum=("FG", "SFG", "RM", "VIRTUAL"), default="FG"),
            Column("unitCode", "计量单位编码", type="ref", ref="unit"),
            Column("safetyStock", "安全库存", type="decimal"),
            Column("status", "状态", type="enum", enum=("ACTIVE", "DISABLED"),
                   default="ACTIVE"),
        ),
    ),
    "customer": Template(
        code="customer", name="客户", entity="客户", model=Customer, key="code",
        key_column="code",
        columns=(
            Column("code", "客户编号", True, max_len=64),
            Column("name", "客户名称", True, max_len=128),
            Column("contact", "联系人", max_len=50),
            Column("phone", "联系电话", max_len=20),
            Column("address", "地址", max_len=255),
        ),
    ),
    "supplier": Template(
        code="supplier", name="供应商", entity="供应商", model=Supplier, key="code",
        key_column="code",
        columns=(
            Column("code", "供应商编号", True, max_len=64),
            Column("name", "供应商名称", True, max_len=128),
            Column("contact", "联系人", max_len=50),
            Column("phone", "联系电话", max_len=20),
            Column("address", "地址", max_len=255),
        ),
    ),
    "employee": Template(
        code="employee", name="员工", entity="员工", model=Employee,
        key="employee_no", key_column="employeeNo",
        hint="工号唯一；部门按「编码或名称」匹配",
        columns=(
            Column("employeeNo", "工号", True, max_len=32),
            Column("name", "姓名", True, max_len=50),
            Column("deptCode", "部门", type="ref", ref="dept"),
            Column("phone", "手机号", max_len=20),
            Column("position", "岗位", max_len=50),
            Column("status", "状态", type="enum", enum=("ACTIVE", "DISABLED"),
                   default="ACTIVE"),
        ),
    ),
    "process": Template(
        code="process", name="工序档案", entity="工序", model=Process, key="code",
        key_column="code",
        columns=(
            Column("code", "工序编号", True, max_len=64),
            Column("name", "工序名称", True, max_len=128),
            Column("category", "工序分类", max_len=32),
            Column("standardMinutes", "标准工时(分)", type="decimal"),
            Column("status", "状态", type="enum", enum=("ACTIVE", "DISABLED"),
                   default="ACTIVE"),
        ),
    ),
    "warehouse": Template(
        code="warehouse", name="仓库", entity="仓库", model=Warehouse, key="code",
        key_column="code",
        columns=(
            Column("code", "仓库编号", True, max_len=32),
            Column("name", "仓库名称", True, max_len=64),
            Column("type", "仓库类型", type="enum",
                   enum=("NORMAL", "RM", "FG", "WIP", "DEFECT"), default="NORMAL"),
            Column("address", "地址", max_len=255),
        ),
    ),
    "location": Template(
        code="location", name="库位", entity="库位", model=Location, key="code",
        key_column="code",
        hint="同一仓库下库位编码唯一；仓库按编码匹配",
        columns=(
            Column("warehouseCode", "仓库编码", True, type="ref", ref="warehouse"),
            Column("code", "库位编号", True, max_len=32),
            Column("name", "库位名称", max_len=64),
        ),
    ),
    "defect_item": Template(
        code="defect_item", name="不良项", entity="不良项", model=DefectItem,
        key="code", key_column="code",
        columns=(
            Column("code", "不良编号", True, max_len=64),
            Column("name", "不良名称", True, max_len=128),
            Column("category", "分类", max_len=32),
            Column("responsibility", "责任归属", max_len=32),
            Column("deduct", "扣款金额", type="decimal"),
        ),
    ),
}


def template_list() -> list[dict]:
    return [item.catalog() for item in TEMPLATES.values()]


def _sample_cell(col: Column) -> str:
    """给模板示例行生成一个能被预检接受的示例值。"""
    if col.type == "ref":
        # 引用列留空：用户必须自己去填目标编码，避免示例值被误当作有效数据
        return ""
    if col.default not in (None, ""):
        return str(col.default)
    if col.type == "enum" and col.enum:
        return str(col.enum[0])
    if col.type == "int":
        return "1"
    if col.type == "decimal":
        return "1.00"
    if col.key in {"code", "no", "jobNo", "orderNo"}:
        return "EX-0001"
    return f"示例{col.label}"


def template_csv(code: str) -> tuple[str, bytes]:
    """生成导入模板 CSV。

    返回 ``(文件名, 内容)``；表头用中文 label（必填加 ``*``），
    第二行给一行示例，提前把枚举/类型约束摆到用户眼前。
    内容带 UTF-8 BOM，Excel 双击直接识别中文。
    """
    key = str(code or "").strip().lower()
    template = TEMPLATES.get(key)
    if template is None:
        raise AppError(
            ErrorCode.VALIDATION,
            f"不支持的导入模板「{code}」",
            detail={"allowed": sorted(TEMPLATES)},
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([f"{col.label}*" if col.required else col.label for col in template.columns])
    writer.writerow([_sample_cell(col) for col in template.columns])
    return f"{template.code}-template.csv", ("\ufeff" + buffer.getvalue()).encode("utf-8")


class ImportService(BaseService):
    """模板化导入：预检 + 执行 + 任务留痕。"""

    @staticmethod
    def _rows_from_grid(template: Template, grid: list[list[str]]) -> list[dict]:
        """表头（中文 label 或列 key，可带必填 `*`）→ 列 key，并跳过全空行。"""
        if not grid:
            return []
        key_by_label: dict[str, str] = {}
        for col in template.columns:
            key_by_label[col.label] = col.key
            key_by_label[col.key] = col.key
        header = [str(cell).strip().rstrip("*").strip() for cell in grid[0]]
        keys = [key_by_label.get(name) for name in header]
        rows: list[dict] = []
        for raw in grid[1:]:
            if not any(str(cell).strip() for cell in raw):
                continue
            row: dict[str, Any] = {}
            for index, key in enumerate(keys):
                if key is None or index >= len(raw):
                    continue
                value = raw[index]
                if isinstance(value, str):
                    value = value.strip()
                if value not in (None, ""):
                    row[key] = value
            rows.append(row)
        return rows

    @classmethod
    def _resolve_rows(cls, template: Template, payload: Mapping[str, Any]) -> list[Any]:
        """`rows` 与 `fileBase64` 二选一；后者支持 CSV 与 XLSX。"""
        encoded = get(payload, "fileBase64")
        if not encoded:
            return get(payload, "rows") or []
        raw = str(encoded)
        if raw.startswith("data:"):
            raw = raw.split(",", 1)[-1]
        try:
            content = base64.b64decode(raw, validate=False)
        except Exception as exc:  # noqa: BLE001
            raise AppError(ErrorCode.VALIDATION, "文件内容不是合法的 Base64") from exc
        if len(content) > MAX_FILE_BYTES:
            raise AppError(
                ErrorCode.VALIDATION,
                f"文件不能超过 {MAX_FILE_BYTES // (1024 * 1024)}MB",
                detail={"maxBytes": MAX_FILE_BYTES, "size": len(content)},
            )
        grid = read_grid(content, str(get(payload, "fileName") or ""))
        return cls._rows_from_grid(template, grid)

    @staticmethod
    def _template(code: Any) -> Template:
        key = str(code or "").strip()
        template = TEMPLATES.get(key)
        if template is None:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"未知的导入模板「{key}」",
                detail={"field": "templateType", "allowed": list(TEMPLATES)},
            )
        return template

    @staticmethod
    def _mode(value: Any) -> str:
        text = str(value or "ADD_ONLY").strip().upper()
        if text not in MODES:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"导入模式 {value} 不合法",
                detail={"field": "mode", "allowed": list(MODES)},
            )
        return text

    # ------------------------------------------------------------------ 引用表
    async def _refs(self) -> dict[str, dict[str, int]]:
        async def mapping(model, key_attr: str = "code") -> dict[str, int]:
            stmt = select(model)
            if hasattr(model, "is_deleted"):
                stmt = stmt.where(model.is_deleted == 0)
            if hasattr(model, "tenant_id"):
                stmt = stmt.where(model.tenant_id == self.tenant_id)
            rows = (await self.session.execute(stmt)).scalars().all()
            out: dict[str, int] = {}
            for row in rows:
                value = getattr(row, key_attr, None)
                if value:
                    out[str(value).strip().upper()] = row.id
            return out

        units = await mapping(Unit)
        warehouses = await mapping(Warehouse)
        depts = await mapping(Dept)
        # 部门额外支持按名称匹配
        dept_rows = (
            await self.session.execute(
                select(Dept).where(Dept.tenant_id == self.tenant_id)
            )
        ).scalars().all()
        for row in dept_rows:
            if row.name:
                depts.setdefault(str(row.name).strip().upper(), row.id)
        return {"unit": units, "warehouse": warehouses, "dept": depts}

    async def _existing(
        self, template: Template
    ) -> dict[str, Any]:
        model = template.model
        stmt = select(model)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted == 0)
        if hasattr(model, "tenant_id"):
            stmt = stmt.where(model.tenant_id == self.tenant_id)
        rows = (await self.session.execute(stmt)).scalars().all()
        return {str(getattr(row, template.key)).strip().upper(): row for row in rows}

    # ------------------------------------------------------------------ 三层校验
    def _coerce(self, col: Column, raw: Any, row_no: int, errors: list[dict]) -> Any:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if col.required:
                errors.append({
                    "row": row_no, "field": col.key, "level": "STRUCTURE",
                    "message": f"{col.label}不能为空",
                })
                return None
            return col.default
        if col.type == "int":
            try:
                return int(str(raw).strip())
            except (TypeError, ValueError):
                errors.append({
                    "row": row_no, "field": col.key, "level": "STRUCTURE",
                    "message": f"{col.label}必须为整数",
                })
                return None
        if col.type == "decimal":
            try:
                return q2(Decimal(str(raw).strip()))
            except (InvalidOperation, ValueError):
                errors.append({
                    "row": row_no, "field": col.key, "level": "STRUCTURE",
                    "message": f"{col.label}必须为数字",
                })
                return None
        text = str(raw).strip()
        if len(text) > col.max_len:
            errors.append({
                "row": row_no, "field": col.key, "level": "STRUCTURE",
                "message": f"{col.label}长度不能超过 {col.max_len}",
            })
            return None
        if col.type == "enum":
            upper = text.upper()
            if upper not in col.enum:
                errors.append({
                    "row": row_no, "field": col.key, "level": "BUSINESS",
                    "message": f"{col.label}取值需为 {'/'.join(col.enum)}",
                })
                return None
            return upper
        return text

    async def _validate(
        self, template: Template, rows: Sequence[Mapping[str, Any]], mode: str
    ) -> dict:
        errors: list[dict] = []
        conflicts: list[dict] = []
        prepared: list[dict] = []
        skipped: list[dict] = []
        refs = await self._refs()
        existing = await self._existing(template)
        seen: dict[str, int] = {}

        for index, raw in enumerate(rows, start=1):
            if not isinstance(raw, Mapping):
                errors.append({
                    "row": index, "field": None, "level": "STRUCTURE",
                    "message": "数据行必须是对象",
                })
                continue
            unknown = [
                key for key in raw
                if template.column(str(key)) is None
                and str(key) not in ("rowNo", "_row")
            ]
            if unknown:
                errors.append({
                    "row": index, "field": unknown[0], "level": "STRUCTURE",
                    "message": f"未知列：{unknown[0]}",
                })
                continue
            values: dict[str, Any] = {}
            for col in template.columns:
                values[col.key] = self._coerce(col, get(raw, col.key), index, errors)
            if any(err["row"] == index for err in errors):
                continue

            key_value = str(values.get(template.key_column) or "").strip().upper()
            if key_value in seen:
                errors.append({
                    "row": index, "field": template.key_column,
                    "level": "BUSINESS",
                    "message": f"文件内第 {seen[key_value]} 行已有相同编号 {key_value}",
                })
                continue
            seen[key_value] = index

            model_values: dict[str, Any] = {}
            bad = False
            for col in template.columns:
                value = values.get(col.key)
                if col.ref:
                    table = refs.get(col.ref, {})
                    target = table.get(str(value or "").strip().upper())
                    if value and target is None:
                        errors.append({
                            "row": index, "field": col.key, "level": "BUSINESS",
                            "message": f"{col.label}「{value}」不存在",
                        })
                        bad = True
                        continue
                    if col.ref == "warehouse":
                        if target is not None:
                            model_values["warehouse_id"] = target
                    elif col.ref == "dept":
                        if target is not None:
                            model_values["dept_id"] = target
                    elif target is not None:
                        model_values["unit_id"] = target
                        model_values["unit_name"] = str(value).strip()
                    continue
                attr = _to_snake(col.key)
                if col.key == "employeeNo":
                    attr = "employee_no"
                if col.key == "standardMinutes":
                    attr = "standard_minutes"
                if col.key == "safetyStock":
                    attr = "safety_stock"
                # 未填写的可选列不写入：新增时交给模型默认值，更新时不致抹掉旧值
                if value is not None:
                    model_values[attr] = value
            if bad:
                continue
            if template.code == "product":
                model_values.setdefault("category", "FG")

            exists = existing.get(key_value)
            action = "CREATE"
            if exists is not None:
                if mode == "ADD_ONLY":
                    action = "SKIP"
                elif mode == "STRICT":
                    errors.append({
                        "row": index, "field": template.key_column,
                        "level": "BUSINESS",
                        "message": f"编号 {key_value} 已存在（严格模式不允许覆盖）",
                    })
                    continue
                else:
                    action = "UPDATE"
                    base = dec(getattr(exists, "version", 0) or 0)
                    summary = {
                        "row": index, "key": key_value, "action": action,
                        "version": int(base),
                    }
                    conflicts.append(summary)
                    prepared.append({
                        "row": index, "key": key_value, "action": action,
                        "values": model_values, "target": exists.id,
                    })
                    continue
            prepared.append({
                "row": index, "key": key_value, "action": action,
                "values": model_values, "target": None,
            })
            if action == "SKIP":
                skipped.append({"row": index, "key": key_value, "action": "SKIP"})

        return {
            "template": template,
            "prepared": prepared,
            "errors": errors,
            "conflicts": conflicts,
            "skipped": skipped,
        }

    # ------------------------------------------------------------------ 预检
    async def precheck(self, payload: Mapping[str, Any]) -> dict:
        template = self._template(get(payload, "templateType"))
        mode = self._mode(get(payload, "mode"))
        rows = self._resolve_rows(template, payload)
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise AppError(ErrorCode.VALIDATION, "rows 必须是数组")
        if len(rows) > MAX_ROWS:
            raise AppError(
                ErrorCode.VALIDATION, f"单次最多导入 {MAX_ROWS} 行，请拆分文件",
                detail={"maxRows": MAX_ROWS, "rowCnt": len(rows)},
            )
        result = await self._validate(template, rows, mode)
        creates = sum(1 for item in result["prepared"] if item["action"] == "CREATE")
        updates = sum(1 for item in result["prepared"] if item["action"] == "UPDATE")
        payload_out = {
            "templateType": template.code,
            "templateName": template.name,
            "mode": mode,
            "rowCnt": len(rows),
            "okCnt": creates,
            "updateCnt": updates,
            "skipCnt": len(result["skipped"]),
            "errCnt": len(result["errors"]),
            "pass": not result["errors"],
            "errors": result["errors"][:200],
            "conflicts": result["conflicts"][:200],
        }
        return payload_out

    # ------------------------------------------------------------------ 执行
    @transactional
    async def execute(self, payload: Mapping[str, Any]) -> dict:
        template = self._template(get(payload, "templateType"))
        mode = self._mode(get(payload, "mode"))
        rows = self._resolve_rows(template, payload)
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise AppError(ErrorCode.VALIDATION, "rows 必须是数组")
        if len(rows) > MAX_ROWS:
            raise AppError(
                ErrorCode.VALIDATION, f"单次最多导入 {MAX_ROWS} 行，请拆分文件",
                detail={"maxRows": MAX_ROWS},
            )
        result = await self._validate(template, rows, mode)
        raw_text = json.dumps(list(rows), ensure_ascii=False, sort_keys=True, default=str)
        job = ImportJob(
            tenant_id=self.tenant_id,
            job_no=await self._job_no(),
            entity=template.entity,
            template_type=template.code,
            file_name=str(get(payload, "fileName") or "")[:128] or None,
            file_hash=hashlib.sha256(raw_text.encode("utf-8")).hexdigest(),
            mode=mode,
            status="RUNNING",
            row_cnt=len(rows),
            ok_cnt=0,
            err_cnt=len(result["errors"]),
            skip_cnt=len(result["skipped"]),
            precheck={
                "pass": not result["errors"],
                "errors": result["errors"][:50],
                "conflicts": result["conflicts"][:50],
            },
        )
        self.session.add(job)
        await self.session.flush()

        if result["errors"] and mode == "STRICT":
            job.status = "FAILED"
            job.message = "严格模式下存在冲突或校验错误，未写入任何数据"
            await self.session.flush()
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                job.message,
                detail={"jobNo": job.job_no, "errCnt": len(result["errors"]),
                        "errors": result["errors"][:20]},
            )

        model = template.model
        ok_cnt = 0
        batch: list[dict] = []
        for item in result["prepared"]:
            batch.append(item)
            if len(batch) >= BATCH_SIZE:
                ok_cnt += await self._apply_batch(model, batch)
                batch.clear()
        if batch:
            ok_cnt += await self._apply_batch(model, batch)

        job.ok_cnt = ok_cnt
        job.err_cnt = len(result["errors"])
        job.skip_cnt = len(result["skipped"])
        job.status = "DONE" if not result["errors"] else "PARTIAL"
        job.remark = (
            f"成功 {ok_cnt} 行，跳过 {job.skip_cnt} 行，失败 {job.err_cnt} 行"
        )
        # 全量错误落库（`errors` 是现成的 JSON 列），供前台「下载错误清单」使用
        job.errors = result["errors"]
        if job.err_cnt:
            job.err_report_url = f"/api/v1/imports/jobs/{job.id}/errors"
        await self.session.flush()
        return {
            "jobId": job.id,
            "jobNo": job.job_no,
            "templateType": template.code,
            "mode": mode,
            "status": job.status,
            "rowCnt": job.row_cnt,
            "okCnt": job.ok_cnt,
            "skipCnt": job.skip_cnt,
            "errCnt": job.err_cnt,
            "message": job.remark,
            "errors": result["errors"][:100],
        }

    async def _apply_batch(self, model: type, batch: Sequence[dict]) -> int:
        done = 0
        for item in batch:
            values = dict(item["values"])
            if item["action"] == "SKIP":
                continue
            if item["action"] == "UPDATE" and item["target"] is not None:
                row = await self.session.get(model, item["target"])
                if row is None:
                    continue
                for attr, value in values.items():
                    setattr(row, attr, value)
            else:
                if hasattr(model, "tenant_id"):
                    values["tenant_id"] = self.tenant_id
                self.session.add(model(**values))
            done += 1
        await self.session.flush()
        return done

    async def _job_no(self) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
        count = (
            await self.session.execute(
                select(ImportJob.id).where(ImportJob.tenant_id == self.tenant_id)
            )
        ).all()
        return f"IMP{stamp}{len(count) + 1:04d}"

    # ------------------------------------------------------------------ 查询
    async def jobs(self, page: int = 1, page_size: int = 20) -> dict:
        from sqlalchemy import func

        stmt = select(ImportJob).where(ImportJob.tenant_id == self.tenant_id)
        total = (
            await self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            )
        ).scalar_one()
        rows = (
            await self.session.execute(
                stmt.order_by(ImportJob.id.desc())
                .offset(max(page - 1, 0) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        items = [
            {
                "id": row.id,
                "jobNo": row.job_no,
                "templateType": row.template_type,
                "templateName": (
                    TEMPLATES[str(row.template_type or "")].name
                    if str(row.template_type or "") in TEMPLATES
                    else row.template_type
                ),
                "mode": row.mode,
                "status": row.status,
                "rowCnt": row.row_cnt,
                "okCnt": row.ok_cnt,
                "skipCnt": row.skip_cnt,
                "errCnt": row.err_cnt,
                "message": row.remark,
                "fileName": row.file_name,
                "createdAt": row.created_at.strftime("%Y-%m-%d %H:%M:%S")
                if row.created_at else None,
            }
            for row in rows
        ]
        return {"list": items, "total": int(total), "page": page,
                "pageSize": page_size}

    async def job_detail(self, job_id: int) -> dict:
        row = await self.session.get(ImportJob, job_id)
        if row is None or int(row.tenant_id) != int(self.tenant_id):
            raise AppError(ErrorCode.NOT_FOUND, "导入任务不存在")
        return {
            "id": row.id,
            "jobNo": row.job_no,
            "templateType": row.template_type,
            "mode": row.mode,
            "status": row.status,
            "rowCnt": row.row_cnt,
            "okCnt": row.ok_cnt,
            "skipCnt": row.skip_cnt,
            "errCnt": row.err_cnt,
            "message": row.remark,
            "fileName": row.file_name,
            "fileHash": row.file_hash,
            "precheck": row.precheck,
            "errReportUrl": row.err_report_url,
            "createdAt": row.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if row.created_at else None,
            "errors": (row.errors or [])[:200],
        }

    async def job_errors_csv(self, job_id: int) -> tuple[str, bytes]:
        """把任务的全量错误清单导出成 CSV（租户隔离与 `job_detail` 一致）。"""
        row = await self.session.get(ImportJob, job_id)
        if row is None or int(row.tenant_id) != int(self.tenant_id):
            raise AppError(ErrorCode.NOT_FOUND, "导入任务不存在")
        errors = row.errors or (row.precheck or {}).get("errors") or []
        if not isinstance(errors, list):
            errors = []
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(["行号", "字段", "错误码", "错误原因", "原始值"])
        for item in errors:
            if not isinstance(item, Mapping):
                continue
            writer.writerow([
                item.get("row", ""),
                item.get("field") or item.get("column") or "",
                item.get("code", ""),
                item.get("message") or item.get("detail") or "",
                item.get("value", ""),
            ])
        return f"{row.job_no}-errors.csv", ("\ufeff" + buffer.getvalue()).encode("utf-8")


def _to_snake(key: str) -> str:
    out: list[str] = []
    for char in key:
        if char.isupper():
            out.append("_")
            out.append(char.lower())
        else:
            out.append(char)
    return "".join(out).lstrip("_")
