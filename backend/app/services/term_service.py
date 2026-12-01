"""术语别名（F-PLT-004 / BR-PLT-050..052）。

只改**展示层**：别名不参与计算、不改变接口字段名、不影响导出列顺序，
仅替换菜单、表头、详情标题、导出表头与打印占位符的人类可读文案。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.platform import TermAlias, TermAliasLog
from app.services.base import BaseService, get

#: 允许改名的对象与字段白名单（12 个对象 / 40 个字段）
TERM_FIELDS: dict[str, tuple[str, dict[str, str]]] = {
    "work_order": ("生产工单", {
        "code": "工单号",
        "planQty": "计划数量",
        "statusLabel": "工单状态",
        "productName": "产品名称",
        "planStartDate": "计划开工日",
        "planEndDate": "计划完工日",
        "priority": "优先级",
    }),
    "task": ("工序任务", {
        "processName": "工序",
        "planQty": "任务数量",
        "statusLabel": "任务状态",
        "workerName": "负责人",
    }),
    "work_report": ("报工记录", {
        "code": "报工单号",
        "goodQty": "合格数量",
        "defectQty": "不良数量",
        "reportQty": "报工数量",
        "metricValue": "计量值",
        "reporterName": "报工人",
        "reportDate": "报工日期",
        "statusLabel": "报工状态",
        "unitPrice": "单价",
        "wageAmount": "计件工资",
    }),
    "product": ("产品", {
        "code": "产品编号",
        "name": "产品名称",
        "spec": "规格型号",
        "unitName": "计量单位",
    }),
    "process": ("工序档案", {
        "name": "工序名称",
        "code": "工序编号",
        "standardMinutes": "标准工时",
    }),
    "route": ("工艺路线", {
        "name": "路线名称",
        "code": "路线编号",
    }),
    "stock_order": ("库存单据", {
        "orderNo": "单据号",
        "orderTypeLabel": "单据类型",
        "totalQty": "合计数量",
    }),
    "purchase_order": ("采购订单", {
        "orderNo": "订单号",
        "supplierName": "供应商",
        "totalAmount": "订单金额",
    }),
    "sales_order": ("销售订单", {
        "orderNo": "订单号",
        "customerName": "客户",
        "totalAmount": "订单金额",
    }),
    "quality_defect": ("不良记录", {
        "defectQty": "不良数量",
        "defectReason": "不良原因",
        "handler": "处理人",
    }),
    "employee": ("员工", {
        "name": "员工姓名",
        "employeeNo": "工号",
    }),
    "pay_scheme": ("计价方案", {
        "name": "方案名称",
        "unitPrice": "计件单价",
        "metricLabel": "计量维度",
    }),
}

#: 菜单 / 页面标题的合成对象编码。字段键 = 页面 ID（与前端 `pageMeta.ts` 对齐）。
MENU_ENTITY = "menu"

#: 可改名的菜单与页面标题（与 `web/src/services/pageMeta.ts` 的 PAGES 保持一致）
TERM_PAGES: dict[str, str] = {
    # 侧栏一级分组（前端 `navigation.ts` 的 group id，键前缀 `group.`）
    "group.home": "主页", "group.production": "生产管理", "group.base": "基础数据",
    "group.inventory": "库存管理", "group.purchase": "采购管理", "group.sales": "销售管理",
    "group.quality": "质量与设备", "group.reports": "报表", "group.config": "自定义配置",
    "group.system": "系统配置",
    # 基础数据
    "BAS-01": "单位", "BAS-02": "产品定义", "BAS-03": "物料清单",
    "BAS-04": "工序", "BAS-05": "工艺路线", "BAS-06": "不良品项",
    "BAS-07": "仓库与库位", "BAS-08": "员工档案", "BAS-09": "绩效工资配置",
    "BAS-10": "客户档案", "BAS-11": "供应商档案", "BAS-12": "客户价目表",
    "BAS-13": "数据导入中心",
    # 生产工单
    "WO-01": "工单", "WO-02": "创建工单", "WO-03": "工单编辑",
    "WO-04": "工单详情", "WO-05": "任务", "WO-06": "派工与改派",
    "WO-07": "流转卡与标签打印", "WO-08": "工单导入与导出",
    "WO-09": "委外单", "WO-10": "工单领料与退料",
    # 报工与工资
    "RPT-01": "报工列表", "RPT-02": "创建报工", "RPT-03": "报工审批",
    "RPT-04": "报工冲销", "RPT-05": "工资调整单",
    # 库存
    "INV-01": "库存余额", "INV-02": "入库单", "INV-03": "出库单",
    "INV-04": "调拨单", "INV-05": "盘点单", "INV-06": "调整单",
    "INV-07": "库存收发明细", "INV-08": "进销存汇总", "INV-09": "齐套计算",
    "INV-10": "库存预警",
    # 采购 / 销售
    "PUR-01": "采购订单", "PUR-02": "采购收货", "PUR-03": "采购退货",
    "PUR-04": "采购明细", "PUR-05": "智能补货", "PUR-06": "采购履约",
    "SAL-01": "销售订单", "SAL-02": "销售发货", "SAL-03": "履约助手",
    "SAL-04": "销售明细", "SAL-05": "销售退货", "SAL-06": "客户价目表",
    # 质量与设备
    "QC-01": "不良品记录", "QC-02": "返工单", "QC-03": "检验记录",
    "QC-04": "追溯查询", "QC-05": "E-SOP 作业指导书",
    "EQ-01": "设备台账", "EQ-02": "保养与点检",
    # 报表
    "RS-01": "生产进度", "RS-02": "产量统计", "RS-03": "生产报表",
    "RS-04": "在制品", "RS-05": "不良品项分析", "RS-06": "员工绩效",
    "RS-07": "工资报表", "RS-08": "进销存报表", "RS-09": "自定义报表",
    "RS-10": "车间看板", "RS-11": "数据大屏",
    # 自定义配置
    "CFG-01": "自定义字段", "CFG-02": "自定义表单", "CFG-03": "编号规则",
    "CFG-04": "校验规则", "CFG-05": "打印模板", "CFG-06": "自定义事件",
    "CFG-07": "列表配置", "CFG-08": "移动端卡片", "CFG-09": "配置额度",
    "CFG-10": "配置包", "CFG-11": "模板导入",
    # 系统配置
    "SYS-01": "工厂信息", "SYS-02": "部门", "SYS-03": "用户",
    "SYS-04": "角色与权限", "SYS-05": "操作日志", "SYS-06": "消息通知",
    "SYS-07": "IP 访问限制", "SYS-08": "初始化向导", "SYS-11": "能力开关",
    # 全局框架
    "SH-01": "登录页", "SH-02": "全局框架", "SH-03": "全局搜索",
    "SH-04": "导入导出弹窗", "SH-05": "消息中心",
    # 端侧
    "KIO-01": "报工工作台", "SCR-01": "数据大屏·播放态",
    "MOB-01": "登录与绑定", "MOB-02": "首页", "MOB-03": "扫码报工",
    "MOB-04": "我的任务", "MOB-05": "任务详情", "MOB-06": "我的工资",
}

#: 打印模板占位符短名 -> 字典键（BR-PLT-054，`{{label:wo_no}}` 用）
TERM_ALIAS_KEYS: dict[str, str] = {
    "wo_no": "work_order.code",
    "wo_qty": "work_order.planQty",
    "wo_status": "work_order.statusLabel",
    "wo_product": "work_order.productName",
    "wo_start": "work_order.planStartDate",
    "wo_end": "work_order.planEndDate",
    "wo_priority": "work_order.priority",
    "proc_name": "task.processName",
    "proc_qty": "task.planQty",
    "worker": "task.workerName",
    "report_no": "work_report.code",
    "report_qty": "work_report.reportQty",
    "good_qty": "work_report.goodQty",
    "defect_qty": "work_report.defectQty",
    "metric_value": "work_report.metricValue",
    "reporter": "work_report.reporterName",
    "report_date": "work_report.reportDate",
    "report_status": "work_report.statusLabel",
    "unit_price": "work_report.unitPrice",
    "wage_amount": "work_report.wageAmount",
    "product_code": "product.code",
    "product_name": "product.name",
    "product_spec": "product.spec",
    "product_unit": "product.unitName",
    "supplier": "purchase_order.supplierName",
    "customer": "sales_order.customerName",
}

#: 对象编码 -> (中文名)
OBJECT_LABELS: dict[str, str] = {key: value[0] for key, value in TERM_FIELDS.items()}
OBJECT_LABELS[MENU_ENTITY] = "菜单与页面"

#: 允许的最大别名字数（表头空间有限，超长会挤压布局）
MAX_ALIAS_LEN = 16


def _label(entity: str, field_key: str) -> str | None:
    if entity == MENU_ENTITY:
        return TERM_PAGES.get(field_key)
    spec = TERM_FIELDS.get(entity)
    if spec is None:
        return None
    return spec[1].get(field_key)


class TermService(BaseService):
    """术语别名的读写与字典下发。"""

    entity_label = "术语别名"

    # ------------------------------------------------------------ 校验
    def _check_target(self, entity: str, field_key: str) -> str:
        key = (entity or "").strip()
        field = (field_key or "").strip()
        if key == MENU_ENTITY:
            if field not in TERM_PAGES:
                raise AppError(
                    ErrorCode.ENUM_INVALID,
                    f"不支持的页面「{field}」",
                    detail={"field": "fieldKey", "allowed": list(TERM_PAGES)},
                )
            return key
        if key not in TERM_FIELDS:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"不支持改名的对象「{key}」",
                detail={"field": "entity", "allowed": [*TERM_FIELDS, MENU_ENTITY]},
            )
        if field not in TERM_FIELDS[key][1]:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"对象「{TERM_FIELDS[key][0]}」不支持修改字段「{field}」",
                detail={"field": "fieldKey", "allowed": list(TERM_FIELDS[key][1])},
            )
        return key

    def _check_alias(self, alias: Any) -> str:
        text = str(alias or "").strip()
        if not text:
            raise AppError(ErrorCode.MISSING_PARAM, "术语名称不能为空",
                           detail={"field": "alias"})
        if len(text) > MAX_ALIAS_LEN:
            raise AppError(
                ErrorCode.VALIDATION,
                f"术语名称最多 {MAX_ALIAS_LEN} 个字",
                detail={"field": "alias", "maxLength": MAX_ALIAS_LEN},
            )
        return text

    async def _rows(self, entity: str | None = None) -> list[TermAlias]:
        stmt = select(TermAlias).where(
            TermAlias.tenant_id == self.tenant_id, TermAlias.is_deleted == 0
        )
        if entity:
            stmt = stmt.where(TermAlias.entity == entity)
        stmt = stmt.order_by(TermAlias.entity.asc(), TermAlias.sort_no.asc(),
                             TermAlias.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def _conflict(
        self, entity: str, field_key: str, alias: str, *, exclude_id: int | None = None
    ) -> TermAlias | None:
        """BR-PLT-052：同租户内别名不得与其他字段重名（跨对象也算），
        否则报表导出会出现两列同名。"""

        rows = await self._rows()
        for row in rows:
            if exclude_id is not None and row.id == exclude_id:
                continue
            if (row.alias or "").strip() != alias:
                continue
            if row.entity == entity and row.field_key == field_key:
                continue
            return row
        return None

    # ------------------------------------------------------------ 读
    async def dict_view(self) -> dict:
        """前端启动时拉取的术语字典（含未改名的默认文案）。"""

        rows = await self._rows()
        custom = {(row.entity, row.field_key): row for row in rows}
        objects: list[dict] = []
        flat: dict[str, str] = {}
        entries: list[dict] = []
        grouped: list[tuple[str, str, dict[str, str]]] = [
            (entity, label, fields) for entity, (label, fields) in TERM_FIELDS.items()
        ]
        # 菜单/页面标题作为合成对象追加在末尾，前端 `menu()` 走同一张 map
        grouped.append((MENU_ENTITY, OBJECT_LABELS[MENU_ENTITY], dict(TERM_PAGES)))
        for entity, label, fields in grouped:
            items: list[dict] = []
            for field_key, default_label in fields.items():
                row = custom.get((entity, field_key))
                alias = (row.alias if row is not None else None) or default_label
                items.append({
                    "entity": entity,
                    "fieldKey": field_key,
                    "defaultLabel": default_label,
                    "alias": alias,
                    "customized": row is not None,
                    "status": (row.status if row is not None else "ACTIVE"),
                    "sortNo": (row.sort_no if row is not None else 0),
                    "id": (row.id if row is not None else None),
                })
                flat[f"{entity}.{field_key}"] = alias
            objects.append({"entity": entity, "label": label, "fields": items})
            entries.extend(items)
        return {
            "objects": objects,
            "map": flat,
            # 打印模板占位符用短名：`{{label:wo_no}}` -> 查 alias 表
            "alias": {name: flat[key] for name, key in TERM_ALIAS_KEYS.items() if key in flat},
            "customizedCount": len(rows),
            "maxAliasLength": MAX_ALIAS_LEN,
            "list": entries,
            "total": len(entries),
        }

    async def list_aliases(self, entity: str | None = None) -> dict:
        rows = await self._rows(entity)
        items = []
        for row in rows:
            data = {
                "id": row.id,
                "entity": row.entity,
                "entityLabel": OBJECT_LABELS.get(row.entity, row.entity),
                "fieldKey": row.field_key,
                "defaultLabel": row.default_label,
                "alias": row.alias,
                "status": row.status,
                "sortNo": row.sort_no,
            }
            items.append(data)
        return {"list": items, "total": len(items)}

    # ------------------------------------------------------------ 写
    async def _gate(self) -> None:
        """TERM_ALIAS 未开通时不允许自定义术语（能力开关）。"""

        from app.services import feature_gate

        await feature_gate.require(self.session, "TERM_ALIAS")

    @transactional
    async def save(self, payload: Mapping[str, Any]) -> dict:
        await self._gate()
        await self._save_one(payload)
        return await self.dict_view()

    async def _save_one(self, payload: Mapping[str, Any]) -> None:
        entity = self._check_target(
            str(get(payload, "entity") or ""), str(get(payload, "fieldKey") or "")
        )
        field_key = str(get(payload, "fieldKey")).strip()
        alias = self._check_alias(get(payload, "alias"))
        default_label = _label(entity, field_key) or field_key
        existing = (
            await self.session.execute(
                select(TermAlias).where(
                    TermAlias.tenant_id == self.tenant_id,
                    TermAlias.entity == entity,
                    TermAlias.field_key == field_key,
                    TermAlias.is_deleted == 0,
                ).limit(1)
            )
        ).scalars().first()
        if alias == default_label:
            # 改回默认即视为删除自定义
            if existing is not None:
                await self._soft_delete(existing)
                self._log(entity, field_key, existing.alias, default_label)
            return
        conflict = await self._conflict(
            entity, field_key, alias, exclude_id=existing.id if existing else None
        )
        if conflict is not None:
            raise AppError(
                ErrorCode.CODE_DUPLICATED,
                f"术语「{alias}」已被 {OBJECT_LABELS.get(conflict.entity, conflict.entity)}"
                f"·{conflict.default_label or conflict.field_key} 使用",
                detail={
                    "entity": conflict.entity,
                    "fieldKey": conflict.field_key,
                    "alias": alias,
                },
                errors=[{"field": "alias", "message": "术语名称重复"}],
            )
        if existing is None:
            existing = TermAlias(
                tenant_id=self.tenant_id,
                entity=entity,
                field_key=field_key,
                alias=alias,
                default_label=default_label,
                status="ACTIVE",
                sort_no=int(get(payload, "sortNo") or 0),
            )
            self.session.add(existing)
            old_alias = None
        else:
            old_alias = existing.alias
            existing.alias = alias
            existing.default_label = default_label
        status = get(payload, "status")
        if status is not None:
            text = str(status).upper()
            if text not in ("ACTIVE", "DISABLED"):
                raise AppError(ErrorCode.ENUM_INVALID, "status 只能是 ACTIVE 或 DISABLED")
            existing.status = text
        await self.session.flush()
        self._log(entity, field_key, old_alias, alias)

    @transactional
    async def save_batch(self, payload: Mapping[str, Any]) -> dict:
        """批量保存（前端「术语设置」页一次提交多行）。"""

        await self._gate()
        items = get(payload, "items") or get(payload, "list") or []
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            raise AppError(ErrorCode.VALIDATION, "items 必须是数组")
        for item in items:
            await self._save_one(item)
        return await self.dict_view()

    @transactional
    async def reset(self, entity: str | None = None) -> dict:
        await self._gate()
        rows = await self._rows(entity)
        for row in rows:
            await self._soft_delete(row)
            self._log(row.entity, row.field_key, row.alias, row.default_label)
        await self.session.flush()
        return await self.dict_view()

    @transactional
    async def remove(self, pk: int) -> dict:
        row = (
            await self.session.execute(
                select(TermAlias).where(
                    TermAlias.id == pk,
                    TermAlias.tenant_id == self.tenant_id,
                    TermAlias.is_deleted == 0,
                ).limit(1)
            )
        ).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "术语别名不存在")
        await self._soft_delete(row)
        self._log(row.entity, row.field_key, row.alias, row.default_label)
        await self.session.flush()
        return await self.dict_view()

    async def _soft_delete(self, row: TermAlias) -> None:
        row.is_deleted = 1
        row.deleted_at = dt.datetime.now()
        await self.session.flush()

    def _log(
        self, entity: str, field_key: str, old_alias: str | None, new_alias: str | None
    ) -> None:
        self.session.add(
            TermAliasLog(
                tenant_id=self.tenant_id,
                entity=entity,
                field_key=field_key,
                old_alias=old_alias,
                new_alias=new_alias,
                operator_id=self.user_id,
            )
        )

    # ------------------------------------------------------------ 下发
    async def for_tenant(self) -> dict[str, str]:
        """给前端做文案替换用的扁平字典 ``{"work_order.code": "工单号"}``。"""

        data = await self.dict_view()
        return data["map"]
