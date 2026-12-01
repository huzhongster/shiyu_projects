"""标签模板与套打数据（WM-036~038）。

模板是**纯数据**：尺寸、栅格、字段坐标全部以毫米为单位，接口只负责把业务值
填进去；页面按同一份数据用绝对定位渲染，``@page`` 决定纸张，因此「屏幕所见」
与「打印所得」是同一套坐标，不会出现预览与实物错位。

字段 ``type``：

* ``text``    —— 文本，``size`` 为字号（pt）
* ``barcode`` —— 一维码，由 :mod:`app.services.barcode` 计算宽度序列
* ``qr``      —— 二维码模块矩阵
* ``table``   —— 明细表（流转卡的工序行）

每个坐标都是**相对卡片左上角**的毫米值，``w`` / ``h`` 为毫米。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from app.core.constants import LABELS
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.repositories.label_repo import LabelPrintJobRepo
from app.repositories.master_repo import ProductRepo
from app.repositories.production_repo import TaskRepo, WorkOrderRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services import label_printer
from app.services.barcode import encode_code128, encode_qr
from app.services.base import BaseService, dec
from app.services.numbering import NumberService

settings = get_settings()

# --------------------------------------------------------------------------- 模板
_FIELD = {
    "woNo": ("工单号", "woNo"),
    "productName": ("产品", "productName"),
    "productSpec": ("规格", "productSpec"),
    "planQty": ("计划数", "planQty"),
    "planEndAt": ("交期", "planEndAt"),
    "customerName": ("客户", "customerName"),
    "statusLabel": ("状态", "statusLabel"),
    "batchNo": ("批次", "batchNo"),
    "qty": ("数量", "qty"),
    "productCode": ("编码", "productCode"),
    "printAt": ("打印时间", "printAt"),
    "signature": ("操作工 / 检验员签字", "signature"),
}

TEMPLATES: dict[str, dict[str, Any]] = {
    "WO_TRAVELER_A4": {
        "code": "WO_TRAVELER_A4",
        "name": "流转卡（A4 四联套打）",
        "scene": "WORK_ORDER",
        "desc": "一张 A4 打 4 张流转卡，随工单流转、随工序签字",
        "page": {"w": 210, "h": 297, "margin": 3},
        "card": {"w": 101, "h": 144.5},
        "grid": {"cols": 2, "rows": 2, "gapX": 2, "gapY": 2},
        "items": [
            {"key": "title", "label": "流转卡", "type": "text", "x": 4, "y": 3,
             "w": 93, "h": 7, "size": 9, "align": "center", "bold": True},
            {"key": "woNo", "type": "text", "x": 4, "y": 12, "w": 62, "h": 5,
             "size": 7, "bold": True},
            {"key": "productName", "type": "text", "x": 4, "y": 17.5, "w": 62, "h": 5,
             "size": 6.5},
            {"key": "productSpec", "type": "text", "x": 4, "y": 23, "w": 62, "h": 5,
             "size": 6.5},
            {"key": "planQty", "type": "text", "x": 4, "y": 28.5, "w": 32, "h": 5,
             "size": 6.5},
            {"key": "planEndAt", "type": "text", "x": 38, "y": 28.5, "w": 28, "h": 5,
             "size": 6.5},
            {"key": "customerName", "type": "text", "x": 4, "y": 34, "w": 62, "h": 5,
             "size": 6.5},
            {"key": "statusLabel", "type": "text", "x": 68, "y": 12, "w": 29, "h": 5,
             "size": 6.5, "align": "right"},
            {"key": "barcode", "type": "barcode", "x": 4, "y": 41, "w": 62, "h": 12,
             "symbology": "CODE128", "source": "woNo", "showText": True},
            {"key": "qr", "type": "qr", "x": 70, "y": 41, "w": 27, "h": 27,
             "source": "qrText"},
            {"key": "tasks", "type": "table", "x": 4, "y": 58, "w": 93, "h": 74,
             "columns": [
                 {"key": "seq", "label": "序", "w": 8},
                 {"key": "process", "label": "工序", "w": 27},
                 {"key": "planQty", "label": "计划", "w": 14, "align": "right"},
                 {"key": "goodQty", "label": "良品", "w": 14, "align": "right"},
                 {"key": "assignee", "label": "操作工", "w": 30},
             ]},
            {"key": "signature", "type": "text", "x": 4, "y": 135, "w": 62, "h": 6,
             "size": 6},
            {"key": "printAt", "type": "text", "x": 68, "y": 135, "w": 29, "h": 6,
             "size": 5.5, "align": "right"},
        ],
    },
    "WO_LABEL_100x80": {
        "code": "WO_LABEL_100x80",
        "name": "工单标签 100×80",
        "scene": "WORK_ORDER",
        "desc": "单张标签纸打印，贴在随工物料箱上",
        "page": {"w": 100, "h": 80, "margin": 2},
        "card": {"w": 96, "h": 76},
        "grid": {"cols": 1, "rows": 1, "gapX": 0, "gapY": 0},
        "items": [
            {"key": "woNo", "type": "text", "x": 3, "y": 3, "w": 58, "h": 6,
             "size": 9, "bold": True},
            {"key": "statusLabel", "type": "text", "x": 62, "y": 3, "w": 31, "h": 6,
             "size": 7, "align": "right"},
            {"key": "productName", "type": "text", "x": 3, "y": 10, "w": 90, "h": 6,
             "size": 7.5},
            {"key": "productSpec", "type": "text", "x": 3, "y": 17, "w": 90, "h": 5,
             "size": 6.5},
            {"key": "barcode", "type": "barcode", "x": 3, "y": 24, "w": 60, "h": 14,
             "symbology": "CODE128", "source": "woNo", "showText": True},
            {"key": "qr", "type": "qr", "x": 66, "y": 24, "w": 27, "h": 27,
             "source": "qrText"},
            {"key": "planQty", "type": "text", "x": 3, "y": 41, "w": 30, "h": 6,
             "size": 7},
            {"key": "planEndAt", "type": "text", "x": 34, "y": 41, "w": 30, "h": 6,
             "size": 7},
            {"key": "customerName", "type": "text", "x": 3, "y": 48, "w": 90, "h": 6,
             "size": 6.5},
            {"key": "printAt", "type": "text", "x": 3, "y": 68, "w": 90, "h": 5,
             "size": 5.5},
        ],
    },
    "PRODUCT_LABEL_A4_50x30": {
        "code": "PRODUCT_LABEL_A4_50x30",
        "name": "产品标签（A4 36 联）",
        "scene": "PRODUCT",
        "desc": "50×30mm 小标签整版打印，适合临时补打",
        "page": {"w": 210, "h": 297, "margin": 3},
        "card": {"w": 50, "h": 30},
        "grid": {"cols": 4, "rows": 9, "gapX": 0, "gapY": 0},
        "items": [
            {"key": "productName", "type": "text", "x": 2, "y": 2, "w": 46, "h": 5,
             "size": 6.5, "bold": True},
            {"key": "productSpec", "type": "text", "x": 2, "y": 7.5, "w": 46, "h": 4,
             "size": 5.5},
            {"key": "barcode", "type": "barcode", "x": 2, "y": 12, "w": 34, "h": 9,
             "symbology": "CODE128", "source": "batchNo", "showText": True},
            {"key": "qr", "type": "qr", "x": 37, "y": 12, "w": 11, "h": 11,
             "source": "qrText"},
            {"key": "batchNo", "type": "text", "x": 2, "y": 21, "w": 30, "h": 4,
             "size": 5.5},
            {"key": "qty", "type": "text", "x": 32, "y": 21, "w": 16, "h": 4,
             "size": 5.5, "align": "right"},
        ],
    },
    "BATCH_LABEL_60x40": {
        "code": "BATCH_LABEL_60x40",
        "name": "批次标签 60×40",
        "scene": "BATCH",
        "desc": "批次 / 库位标签，扫二维码可直接追溯",
        "page": {"w": 60, "h": 40, "margin": 1},
        "card": {"w": 58, "h": 38},
        "grid": {"cols": 1, "rows": 1, "gapX": 0, "gapY": 0},
        "items": [
            {"key": "productName", "type": "text", "x": 2, "y": 2, "w": 54, "h": 5,
             "size": 6.5, "bold": True},
            {"key": "batchNo", "type": "text", "x": 2, "y": 7.5, "w": 54, "h": 5,
             "size": 7},
            {"key": "barcode", "type": "barcode", "x": 2, "y": 13, "w": 40, "h": 10,
             "symbology": "CODE128", "source": "batchNo", "showText": True},
            {"key": "qr", "type": "qr", "x": 43, "y": 13, "w": 13, "h": 13,
             "source": "qrText"},
            {"key": "qty", "type": "text", "x": 2, "y": 26, "w": 26, "h": 5,
             "size": 6.5},
            {"key": "printAt", "type": "text", "x": 26, "y": 26, "w": 30, "h": 5,
             "size": 5, "align": "right"},
        ],
    },
}

DEFAULT_TEMPLATE = {
    "WORK_ORDER": "WO_TRAVELER_A4",
    "PRODUCT": "PRODUCT_LABEL_A4_50x30",
    "BATCH": "BATCH_LABEL_60x40",
}


def _num(value: Any, scale: int = 4) -> float:
    return round(float(dec(value)), scale)


def _fmt_date(value: dt.datetime | None) -> str:
    return value.strftime("%Y-%m-%d") if value else "-"


class LabelService(BaseService):
    """标签数据装配。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = WorkOrderRepo(session)
        self.tasks = TaskRepo(session)
        self.products = ProductRepo(session)
        self.jobs = LabelPrintJobRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 模板
    @staticmethod
    def template_list(scene: str | None = None) -> list[dict]:
        wanted = str(scene or "").strip().upper()
        return [
            {
                "code": item["code"],
                "name": item["name"],
                "scene": item["scene"],
                "desc": item["desc"],
                "page": item["page"],
                "card": item["card"],
                "grid": item["grid"],
            }
            for item in TEMPLATES.values()
            if not wanted or item["scene"] == wanted
        ]

    @staticmethod
    def template(code: str | None, scene: str = "WORK_ORDER") -> dict:
        key = str(code or "").strip().upper() or DEFAULT_TEMPLATE.get(scene, "WO_TRAVELER_A4")
        found = TEMPLATES.get(key)
        if found is None:
            raise AppError(
                ErrorCode.NOT_FOUND, f"标签模板不存在：{code}",
                detail={"code": code, "available": list(TEMPLATES)},
            )
        return found

    # ------------------------------------------------------------------ 装配
    def _render(self, template: dict, values: Mapping[str, Any],
                rows: list[dict] | None = None) -> dict:
        """把业务值填进模板坐标，返回可直出打印的卡片描述。"""
        items: list[dict] = []
        for spec in template["items"]:
            kind = spec["type"]
            item = {key: value for key, value in spec.items()}
            if kind == "text":
                if spec["key"] == "title":
                    item["value"] = spec["label"]
                else:
                    label, _ = _FIELD.get(spec["key"], (spec["key"], spec["key"]))
                    item["label"] = label
                    item["value"] = values.get(spec["key"])
            elif kind == "barcode":
                text = str(values.get(spec["source"]) or "").strip()
                item["label"] = _FIELD.get(spec["source"], ("条码", ""))[0]
                if text:
                    geometry = encode_code128(text)
                    item["text"] = geometry["text"]
                    item["modules"] = geometry["modules"]
                    item["bars"] = geometry["bars"]
                    item["quietZone"] = geometry["quietZone"]
                else:
                    item["text"] = ""
                    item["modules"] = 0
                    item["bars"] = []
            elif kind == "qr":
                text = str(values.get(spec["source"]) or "").strip()
                item["label"] = "扫码报工"
                if text:
                    geometry = encode_qr(text)
                    item["text"] = geometry["text"]
                    item["size"] = geometry["size"]
                    item["cells"] = geometry["cells"]
                else:
                    item["text"] = ""
                    item["size"] = 0
                    item["cells"] = []
            elif kind == "table":
                item["rows"] = list(rows or [])
            items.append(item)
        return {
            "templateCode": template["code"],
            "card": template["card"],
            "page": template["page"],
            "grid": template["grid"],
            "items": items,
        }

    async def _wo_values(self, wo_id: int) -> tuple[Any, dict, list[dict]]:
        wo = await self.orders.require(wo_id, message="工单不存在")
        tasks = await self.tasks.by_wo(wo_id)
        qr_text = f"WO:{self.tenant_id}:{wo.wo_no}"
        try:
            from app.core.security import build_qr_payload
            from app.repositories.system_repo import TenantRepo

            tenant = await TenantRepo(self.session).get_by_id(self.tenant_id)
            if tenant is not None:
                qr_text = build_qr_payload("WO", tenant.code, wo.wo_no)
        except Exception:  # pragma: no cover - 降级为内部格式，不影响打印
            pass

        unit = wo.unit_name or ""
        values = {
            "woNo": wo.wo_no,
            "productName": wo.product_name or "-",
            "productSpec": wo.product_spec or "-",
            "productCode": wo.product_code or "-",
            "planQty": f"{_num(wo.plan_qty, 2):g} {unit}".strip(),
            "planEndAt": _fmt_date(wo.plan_end_at),
            "customerName": wo.customer_name or "-",
            "statusLabel": LABELS["work_order"].get(wo.status, wo.status),
            "batchNo": wo.wo_no,
            "qty": f"{_num(wo.plan_qty, 2):g} {unit}".strip(),
            "printAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "signature": "",
            "qrText": qr_text,
        }
        rows = [
            {
                "seq": task.seq,
                "process": task.process_name_snapshot or "-",
                "planQty": f"{_num(task.plan_qty, 2):g}",
                "goodQty": f"{_num(task.good_qty, 2):g}",
                "assignee": task.assignee_name or "",
            }
            for task in tasks
        ]
        return wo, values, rows

    async def work_order_label(self, wo_id: int, template_code: str | None = None) -> dict:
        template = self.template(template_code, "WORK_ORDER")
        _wo, values, rows = await self._wo_values(wo_id)
        return {
            "template": {
                "code": template["code"],
                "name": template["name"],
                "page": template["page"],
                "card": template["card"],
                "grid": template["grid"],
            },
            "labels": [self._render(template, values, rows)],
        }

    async def work_order_labels(self, wo_ids: list[int],
                                template_code: str | None = None) -> dict:
        ids = [int(item) for item in wo_ids if str(item).strip().isdigit()]
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请至少选择一个工单",
                           detail={"field": "ids"})
        if len(ids) > 50:
            raise AppError(ErrorCode.VALIDATION, "一次最多打印 50 张标签",
                           detail={"field": "ids", "max": 50})
        template = self.template(template_code, "WORK_ORDER")
        labels: list[dict] = []
        for wo_id in ids:
            _wo, values, rows = await self._wo_values(wo_id)
            labels.append(self._render(template, values, rows))
        return {
            "template": {
                "code": template["code"],
                "name": template["name"],
                "page": template["page"],
                "card": template["card"],
                "grid": template["grid"],
            },
            "labels": labels,
        }

    async def product_label(self, product_id: int, *, template_code: str | None = None,
                            batch_no: str | None = None, qty: float | None = None) -> dict:
        template = self.template(template_code, "PRODUCT")
        product = await self.products.require(product_id, message="产品不存在")
        batch = (batch_no or "").strip() or product.code
        values = {
            "productName": product.name or "-",
            "productSpec": product.spec or "-",
            "productCode": product.code,
            "batchNo": batch,
            "qty": f"{_num(qty, 2):g} {product.unit_name or ''}".strip(),
            "printAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "qrText": f"BATCH:{self.tenant_id}:{batch}",
        }
        return {
            "template": {
                "code": template["code"],
                "name": template["name"],
                "page": template["page"],
                "card": template["card"],
                "grid": template["grid"],
            },
            "labels": [self._render(template, values)],
        }

    # ------------------------------------------------------------- 标签机下发
    async def _cards(self, payload: Mapping[str, Any]) -> tuple[dict, list[dict], dict]:
        scene = str(payload.get("scene") or "WORK_ORDER").upper()
        template_code = payload.get("templateCode")
        if scene == "WORK_ORDER":
            ids = payload.get("woIds") or payload.get("ids") or []
            ids = [int(item) for item in ids if str(item).strip()]
            if not ids:
                raise AppError(ErrorCode.MISSING_PARAM, "请选择要打印的工单",
                               detail={"field": "woIds"})
            data = await self.work_order_labels(ids, template_code=template_code)
            return scene, data["labels"], data["template"]
        if scene == "PRODUCT":
            product_id = payload.get("productId") or payload.get("bizId")
            if not product_id:
                raise AppError(ErrorCode.MISSING_PARAM, "请选择要打印的产品",
                               detail={"field": "productId"})
            data = await self.product_label(
                int(product_id),
                template_code=template_code,
                batch_no=payload.get("batchNo"),
                qty=payload.get("qty"),
            )
            return scene, data["labels"], data["template"]
        raise AppError(ErrorCode.ENUM_INVALID, f"不支持的打印场景：{scene}",
                       detail={"field": "scene", "allowed": ["WORK_ORDER", "PRODUCT"]})

    async def print_label(self, payload: Mapping[str, Any]) -> dict:
        """生成指令文本 + 落打印记录（返回内容供前端蓝牙/串口下发）。"""
        scene, cards, template = await self._cards(payload)
        protocol = payload.get("protocol") or settings.label_printer_protocol
        copies = int(payload.get("copies") or 1)
        dpi = int(payload.get("dpi") or 203)
        rendered = label_printer.render(cards, protocol=protocol, copies=copies, dpi=dpi)
        job_no = await self.numbering.generate("label_print")
        biz_type = payload.get("bizType") or scene
        raw_biz_id = payload.get("bizId") or payload.get("productId")
        if raw_biz_id in (None, "") and scene == "WORK_ORDER":
            wo_ids = payload.get("woIds") or []
            raw_biz_id = wo_ids[0] if wo_ids else None
        try:
            biz_id = int(raw_biz_id) if raw_biz_id not in (None, "") else None
        except (TypeError, ValueError):
            biz_id = None
        rows = []
        for index, card in enumerate(cards):
            job = self.jobs.new(
                job_no=job_no if index == 0 else f"{job_no}-{index + 1}",
                template_code=template["code"],
                protocol=rendered["protocol"],
                payload=dict(card.get("values") or card.get("value") or {}) or None,
                content=label_printer.render([card], protocol=rendered["protocol"],
                                             copies=copies, dpi=dpi)["content"],
                copies=copies,
                printer_name=payload.get("printerName"),
                scene=scene,
                biz_type=biz_type,
                biz_id=biz_id,
                status="SENT",
                operator_id=self.user_id,
                operator_name=payload.get("operatorName") or str(self.user_id or ""),
            )
            self.jobs.add(job)
            rows.append(job)
        await self.jobs.flush()
        return {
            "jobId": rows[0].id,
            "jobNo": job_no,
            "jobIds": [row.id for row in rows],
            "scene": scene,
            "templateCode": template["code"],
            **rendered,
        }

    async def print_jobs(self, params: Mapping[str, Any]) -> dict:
        result = await self.jobs.paginate(params)
        return page_payload(
            serialize_list(result.items), result.total, result.page, result.page_size
        )

    async def reprint(self, job_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """重打：复制原记录生成新流水，原记录标记 REPRINTED。"""
        payload = payload or {}
        origin = await self.jobs.require(job_id, message="打印记录不存在")
        job_no = await self.numbering.generate("label_print")
        copies = int(payload.get("copies") or origin.copies or 1)
        content = origin.content or ""
        job = self.jobs.new(
            job_no=job_no,
            template_code=origin.template_code,
            protocol=origin.protocol,
            payload=origin.payload,
            content=content,
            copies=copies,
            printer_name=payload.get("printerName") or origin.printer_name,
            scene=origin.scene,
            biz_type=origin.biz_type,
            biz_id=origin.biz_id,
            status="SENT",
            operator_id=self.user_id,
            operator_name=payload.get("operatorName") or str(self.user_id or ""),
            reprint_of_id=origin.id,
        )
        self.jobs.add(job)
        self.jobs.set_fields(origin, {"status": "REPRINTED"})
        await self.jobs.flush()
        return {
            "jobId": job.id,
            "jobNo": job.job_no,
            "reprintOfId": origin.id,
            "reprintOfNo": origin.job_no,
            "protocol": job.protocol,
            "copies": copies,
            "content": content,
            "bytes": len(content.encode("utf-8")),
        }


__all__ = ["DEFAULT_TEMPLATE", "LabelService", "TEMPLATES", "_FIELD"]
