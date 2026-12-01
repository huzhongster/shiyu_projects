"""语音报工（AI-011~022）服务。

流程：语音/文本 → 归一化（中文数字、口语同义词、噪声词）→ 四槽位抽取（工单/工序/
合格数/不良数）→ 主数据解析与候选消歧 → 缺省补全 → 置信度与防误报校验 → 回到
"确认卡片"由人工确认后调用报工服务落库（BR-86/BR-87）。识别失败时输出扫码降级指引。
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re
import uuid
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.voice import VoiceConfig, VoiceLog
from app.models.work_order import WorkOrder, WorkOrderTask
from app.repositories.production_repo import ReportRepo
from app.repositories.voice_repo import VoiceConfigRepo, VoiceLogRepo
from app.schemas.serializer import page_payload, serialize_row
from app.services import anomaly_taxonomy as tax
from app.services import asr as asr_layer
from app.services.asr.audio import detect_format, prepare as prepare_audio
from app.services.asr.audio import transcode_to_pcm
from app.services.base import (
    BaseService,
    as_int,
    dec,
    get,
    num,
    q2,
    q4,
    required,
)
from app.services.numbering import NumberService
from app.services.voice_intent import VoiceIntentService
from app.services.work_report_service import WorkReportService

settings = get_settings()

#: 语音用途
MODE_REPORT = "REPORT"
MODE_ANOMALY = "ANOMALY"
MODES = (MODE_REPORT, MODE_ANOMALY)
MODE_LABELS = {MODE_REPORT: "语音报工", MODE_ANOMALY: "语音报异常"}

#: 音频留痕目录（``voice_keep_audio`` 打开时才写）
VOICE_AUDIO_DIR = pathlib.Path(__file__).resolve().parents[2] / "var" / "voice"

#: 中文数字
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}

#: 噪声词（AI-018 噪声鲁棒）：语气词、连接词直接丢弃
NOISE_WORDS = ("嗯", "啊", "那个", "这个", "然后", "就是", "的话", "麻烦", "帮我",
               "一下", "请问", "哦", "呃", "唉", "嘛", "吧")

#: 口语同义词（AI-019 方言/口语容忍）
ACTION_WORDS = ("完成", "做了", "做", "干了", "干", "整了", "整", "搞了", "搞",
                "生产", "加工", "报工", "出了", "出")
DEFECT_WORDS = ("不良", "报废", "次品", "坏", "废", "ng", "NG", "异常", "不合格")
UNIT_WORDS = ("件", "个", "只", "台", "套", "pcs", "PCS", "根", "箱", "批")

CN_NUMBER_RE = re.compile(r"[零〇一二两三四五六七八九十百千万]+")
# 工单号前组可配置（默认 WO，也可能被拖成 T / MO 等），不能硬编码 "WO"
WO_RE = re.compile(r"\b([A-Za-z]{1,4}\d{8,})\b")
SEQ_RE = re.compile(r"第\s*(\d+)\s*(?:道|序|步)|(\d+)\s*号\s*(?:工序|道|步)")
OP_RE = re.compile(r"(OP\s*\d+|op\s*\d+)")
QTY_RE = re.compile(
    r"(?:" + "|".join(ACTION_WORDS) + r")\s*(\d+(?:\.\d+)?)\s*(?:"
    + "|".join(UNIT_WORDS) + r")?"
)
LOOSE_QTY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:" + "|".join(UNIT_WORDS) + r")")
DEFECT_RE = re.compile(
    r"(?:" + "|".join(DEFECT_WORDS) + r")\s*(?:了|数)?\s*(\d+(?:\.\d+)?)"
)

STATUS_LABELS = {
    "PARSED": "已解析待确认",
    "NEED_INFO": "待补充信息",
    "CONFIRMED": "已确认报工",
    "FAILED": "解析失败",
    "CANCELLED": "已取消",
}
STATUS_TONES = {
    "PARSED": "warning",
    "NEED_INFO": "warning",
    "CONFIRMED": "done",
    "FAILED": "delay",
    "CANCELLED": "neutral",
}
RUNNABLE_TASK_STATUSES = ("READY", "DISPATCHED", "RUNNING")


def cn_to_number(text: str) -> int | None:
    """中文数字转整数（支持"三十""一百二十""两百五"等口语写法）。"""
    if not text:
        return None
    total = 0
    section = 0
    digit = 0
    for char in text:
        if char in CN_DIGITS:
            digit = CN_DIGITS[char]
        elif char in CN_UNITS:
            unit = CN_UNITS[char]
            if unit == 10000:
                total = (total + section + digit) * unit
                section = 0
            else:
                if digit == 0:
                    digit = 1
                section += digit * unit
            digit = 0
        else:
            return None
    return total + section + digit


def normalize_numbers(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        value = cn_to_number(match.group(0))
        return str(value) if value is not None else match.group(0)

    return CN_NUMBER_RE.sub(repl, text)


def normalize_text(text: str) -> str:
    """归一化（AI-017/018/019）：中文数字 → 阿拉伯数字，去噪声词与标点。"""
    normalized = normalize_numbers(text or "")
    for word in NOISE_WORDS:
        normalized = normalized.replace(word, "")
    normalized = normalized.replace("，", " ").replace("。", " ")
    normalized = re.sub(r"[,.;!?、；：:!]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    # 口语量词统一：整/搞=X 完成
    for alias in ("整了", "搞了", "干了", "做了"):
        normalized = normalized.replace(alias, "完成")
    for alias in ("整", "搞", "干", "做"):
        normalized = normalized.replace(alias, "完成")
    normalized = normalized.replace("废了", "报废")
    normalized = re.sub(r"(?<!报)废", "报废", normalized)
    return normalized


class VoiceService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.logs = VoiceLogRepo(session)
        self.configs = VoiceConfigRepo(session)
        self.reports = ReportRepo(session)
        self.numbering = NumberService(session)
        #: 语义理解层的大模型客户端（测试可注入打桩对象）
        self._llm = None

    # ================================================================ 元数据
    async def meta(self) -> dict:
        config = await self.config_view()
        return {
            "enabled": bool(config["enabled"]),
            "asrProvider": config["asrProvider"],
            "asrConfigured": bool(asr_layer.provider_of(config)),
            "asrProviders": [
                {"value": name, "label": label}
                for name, label in asr_layer.PROVIDER_LABELS.items()
            ],
            "confirmRequired": bool(config["confirmRequired"]),
            "maxRounds": config["maxRounds"],
            "degradeAfterFailures": config["degradeAfterFailures"],
            "overQtyRatio": config["overQtyRatio"],
            "modes": list(MODES),
            "modeLabels": MODE_LABELS,
            "anomalyEnabled": bool(config["anomalyEnabled"]),
            "llmIntentEnabled": bool(config["llmIntentEnabled"]),
            "keepAudio": bool(config["keepAudio"]),
            "statusLabels": STATUS_LABELS,
            "statusTones": STATUS_TONES,
            "examples": [
                "三号工序完成三十件，不良两件",
                "打磨做了一百二十个废了三个",
                "工单WO20260101001 精加工 完成 50 件",
                "报工 30 件",
            ],
            "anomalyExamples": [
                "三号机主轴异响，整条线停了",
                "精加工出来的件尺寸偏大",
                "料架上的毛坯不够了",
            ],
            "slots": [
                {"key": "woNo", "label": "工单", "required": False},
                {"key": "processName", "label": "工序", "required": True},
                {"key": "goodQty", "label": "合格数", "required": True},
                {"key": "defectQty", "label": "不良数", "required": False},
            ],
        }

    # ================================================================ 解析
    @transactional
    async def parse(self, payload: Mapping[str, Any]) -> dict:
        raw_text = str(get(payload, "text") or get(payload, "rawText") or "").strip()
        scan_code = str(get(payload, "scanCode") or "").strip()
        reporter = await self._reporter(payload)
        config = await self.config_doc()
        mode = str(get(payload, "mode") or MODE_REPORT).upper()
        if mode not in MODES:
            mode = MODE_REPORT
        if mode == MODE_ANOMALY:
            return await self._parse_anomaly(payload, reporter=reporter, config=config)
        degraded = 0
        warnings: list[str] = []
        no_input = not raw_text and not scan_code
        if no_input:
            # AI-020/AI-021：无 ASR 或识别失败 → 降级为扫码/文本录入
            degraded = 1
            raw_text = ""
            warnings.append("未获取到语音文本，已降级为扫码/手输录入")
        if not config["asrProvider"] and raw_text:
            # 未配置 ASR 时，人工粘贴的文本仍可解析，但不计入语音通道
            degraded = 0

        normalized = normalize_text(raw_text)
        slots, extracted = self._slots(normalized)
        # 语义理解层（AI-011~016）：大模型优先，正则兜底；返工/不良由模型直接判定
        intent_pack = await self._interpret(
            raw_text, mode=MODE_REPORT, reporter=reporter, payload=payload
        )
        intent = intent_pack["intent"]
        warnings.extend(intent_pack["warnings"])
        # 注意：语义层回退到正则属于正常兜底，不算「语音通道降级」，
        # 由 intentSource=RULE 表达，degraded 只表示 ASR/输入通道不可用。
        if intent_pack["source"] == "LLM":
            for key, value in VoiceIntentService.to_slots(intent).items():
                if key == "mode" or value in (None, "", [], {}):
                    continue
                slots[key] = value
            # 「返工 N 个」不是报工合格数：正则的松量词会让 2 个误进 goodQty
            rework_qty = dec(intent.get("reworkQty") or 0)
            if rework_qty > 0 and not intent.get("goodQty") and "返工" in normalized:
                slots.pop("goodQty", None)
                slots["reworkQty"] = float(rework_qty)
                warnings.append(
                    f"「返工 {float(rework_qty):g} 件」判定为返工数量，不计入本次报工合格数"
                )
        # 前端可在澄清后回填工序/工单（AI-015）
        if get(payload, "taskId"):
            extracted["taskId"] = as_int(get(payload, "taskId"), "工序任务")
        if get(payload, "woId"):
            extracted["woId"] = as_int(get(payload, "woId"), "工单")
        if scan_code:
            task_by_code = await self._task_by_code(scan_code)
            if task_by_code is not None:
                extracted["taskId"] = task_by_code.id
                extracted["woId"] = task_by_code.wo_id
                slots["taskId"] = task_by_code.id
                slots["woId"] = task_by_code.wo_id
                slots["scanCode"] = scan_code

        # 工单解析
        wo: WorkOrder | None = None
        wo_candidates: list[dict] = []
        # 语音缺失且扫码也未命中时，不再猜测工单，直接引导扫码（AI-020）
        blind = no_input or (bool(scan_code) and not raw_text
                             and not extracted.get("taskId"))
        if blind:
            pass
        elif extracted.get("taskId"):
            task = await self.tasks_require(int(extracted["taskId"]))
            wo = await self._wo(task.wo_id)
        elif extracted.get("woId"):
            # 澄清回合回填的工单号（AI-015）
            wo = await self._wo(int(extracted["woId"]))
            if wo is not None:
                slots["woId"] = wo.id
                slots["woNo"] = wo.wo_no
            else:
                warnings.append(f"未找到工单 {extracted['woId']}")
        elif slots.get("woNo"):
            wo = await self._wo_by_no(str(slots["woNo"]))
            if wo is None:
                warnings.append(f"未找到工单 {slots['woNo']}，请确认工单号")
        else:
            wo_candidates = await self._recent_work_orders(reporter["id"])
            if len(wo_candidates) == 1:
                wo = await self._wo(int(wo_candidates[0]["id"]))
                slots["woId"] = wo.id
                slots["woNo"] = wo.wo_no
                extracted["woAuto"] = True

        tasks: list[WorkOrderTask] = []
        task: WorkOrderTask | None = None
        task_candidates: list[dict] = []
        if extracted.get("taskId"):
            task = await self.tasks_require(int(extracted["taskId"]))
            tasks = [task]
        elif wo is not None:
            tasks = await self._wo_tasks(wo.id, reporter["id"])
            task, task_candidates = self._match_task(
                tasks, {**slots, **extracted}, normalized)

        # 未指定工单时，按工序号/工序名在全厂在制任务中兜底匹配（AI-012）
        if task is None and not extracted.get("taskId") and not blind:
            auto_task, auto_candidates = await self._task_across_work_orders(
                {**slots, **extracted}, reporter["id"])
            if auto_task is not None:
                task = auto_task
                wo = await self._wo(task.wo_id)
                slots["taskId"] = task.id
                slots["woId"] = task.wo_id
                slots["woNo"] = wo.wo_no if wo is not None else None
                extracted["taskAuto"] = True
                task_candidates = []
            elif auto_candidates:
                task_candidates = auto_candidates

        # 不良项匹配（AI-017）：语音里说到的不良现象直接命中主数据
        defect_options: list[dict] = []
        if task is not None and dec(slots.get("defectQty") or 0) > 0:
            items, catalog = await self._defect_items(payload, slots, normalized)
            defect_options = catalog
            if items:
                slots["defectItems"] = items
                slots["defectItemId"] = items[0]["defectItemId"]
            elif len(defect_options) == 1:
                slots["defectItemId"] = defect_options[0]["defectItemId"]
                slots["defectItems"] = [{
                    "defectItemId": defect_options[0]["defectItemId"],
                    "qty": float(dec(slots.get("defectQty") or 0)),
                }]

        # 缺省补全（AI-014）
        filled: list[str] = []
        if task is not None and not slots.get("goodQty") and not slots.get("reworkQty"):
            remaining = await self._remaining(task)
            if remaining > 0:
                slots["goodQty"] = float(remaining)
                filled.append("goodQty")
        if task is not None and slots.get("defectQty") in (None, ""):
            slots["defectQty"] = 0
            filled.append("defectQty")

        # 防误报（AI-022）
        remaining = await self._remaining(task) if task is not None else None
        if task is not None and slots.get("goodQty"):
            qty = dec(slots["goodQty"])
            if qty <= 0:
                warnings.append("合格数为 0，请确认是否只登记不良")
            if remaining is not None and float(config["overQtyRatio"]) > 0:
                if qty > remaining * dec(config["overQtyRatio"]):
                    warnings.append(
                        f"合格数 {float(qty):g} 超过剩余 {float(remaining):g} 的 "
                        f"{float(config['overQtyRatio']):g} 倍，请复核"
                    )

        # 多义澄清（AI-015）
        questions: list[dict] = []
        status = "PARSED"
        if task is None:
            if task_candidates:
                status = "NEED_INFO"
                questions.append({
                    "field": "taskId",
                    "question": "请选择要报工的工序",
                    "options": task_candidates,
                })
            elif wo_candidates:
                status = "NEED_INFO"
                questions.append({
                    "field": "woId",
                    "question": "请选择要报工的工单",
                    "options": wo_candidates,
                })
            else:
                status = "FAILED"
                questions.append({
                    "field": "scanCode",
                    "question": "未识别到可报工的工序，请扫描任务码或手动选择",
                    "options": [],
                })
        if task is not None and not slots.get("goodQty"):
            status = "NEED_INFO" if status == "PARSED" else status
            questions.append({
                "field": "goodQty",
                "question": "未识别到合格数，请补充",
                "options": [],
            })
        if task is not None and dec(slots.get("defectQty") or 0) > 0 \
                and not slots.get("defectItems"):
            status = "NEED_INFO" if status == "PARSED" else status
            questions.append({
                "field": "defectItems",
                "question": "请确认不良原因",
                "options": defect_options,
            })

        confidence = self._confidence(
            has_wo=wo is not None,
            has_task=task is not None,
            has_qty=bool(slots.get("goodQty")),
            has_defect=slots.get("defectQty") not in (None, ""),
            degraded=bool(degraded),
        )

        rework_view: dict | None = None
        if dec(slots.get("reworkQty") or 0) > 0:
            rework_view = {
                "qty": float(dec(slots["reworkQty"])),
                "judged": True,
                "orders": await self._rework_of_task(task) if task is not None else [],
            }

        result = {
            "mode": mode,
            "modeLabel": MODE_LABELS[mode],
            "intent": intent,
            "intentSource": intent_pack["source"],
            "rework": rework_view,
            "slots": {**slots, **(extracted or {})},
            "rawText": raw_text,
            "normalizedText": normalized,
            "status": status,
            "statusLabel": STATUS_LABELS[status],
            "statusTone": STATUS_TONES[status],
            "confidence": confidence,
            "degraded": bool(degraded),
            "filled": filled,
            "warnings": warnings,
            "questions": questions,
            "wo": self._wo_view(wo) if wo is not None else None,
            "task": self._task_view(task, remaining) if task is not None else None,
            "woCandidates": wo_candidates,
            "taskCandidates": task_candidates,
            "fallback": "SCAN" if status == "FAILED" else None,
            "reporter": reporter,
            "confirmRequired": bool(config["confirmRequired"]),
        }
        log = self.logs.new(
            raw_text=raw_text or None,
            audio_key=get(payload, "audioKey"),
            parse_result=result,
            normalized_text=normalized or None,
            confidence=Decimal(str(confidence)),
            degraded=degraded,
            status=status,
            mode=mode,
            intent=intent,
            asr_provider=get(payload, "asrProvider") or None,
            transcribe_ms=as_int(get(payload, "transcribeMs"), "识别耗时")
            if get(payload, "transcribeMs") else None,
            round_no=int(get(payload, "roundNo", 1) or 1),
            reporter_id=reporter["id"],
            reporter_name=reporter["name"],
            proxy_flag=1 if reporter["proxy"] else 0,
            matched_wo_id=wo.id if wo is not None else None,
            matched_task_id=task.id if task is not None else None,
            duration_ms=as_int(get(payload, "durationMs"), "耗时") if get(payload, "durationMs") else None,
            source=str(get(payload, "source") or "WEB").upper(),
            note=get(payload, "note"),
        )
        self.session.add(log)
        await self.session.flush()
        return {"logId": log.id, **result}

    # ================================================================ 确认落库（AI-016/022）
    @transactional
    async def confirm(self, log_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.logs.require(log_id, message="语音记录不存在")
        if row.status == "CONFIRMED":
            raise AppError(ErrorCode.INVALID_STATE, "该语音记录已确认报工",
                           detail={"reportId": row.report_id})
        if row.status == "CANCELLED":
            raise AppError(ErrorCode.INVALID_STATE, "该语音记录已取消")
        parsed = dict(row.parse_result or {})
        slots = dict(parsed.get("slots") or {})
        raw_task = get(payload, "taskId") or slots.get("taskId") or row.matched_task_id
        if not raw_task:
            raise AppError(
                ErrorCode.INVALID_STATE,
                "该语音记录尚未确定报工工序，请先补充工序后再确认",
                detail={"field": "taskId", "logStatus": row.status},
            )
        task_id = as_int(raw_task, "工序任务")
        task = await self.tasks_require(task_id)
        remaining = await self._remaining(task)
        good_qty = q4(dec(get(payload, "goodQty", slots.get("goodQty", 0))))
        defect_qty = q4(dec(get(payload, "defectQty", slots.get("defectQty", 0) or 0)))
        if good_qty <= 0 and defect_qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "合格数与不良数不能同时为 0")
        if not get(payload, "force") and remaining > 0 and good_qty > remaining * dec("1.5"):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"合格数 {float(good_qty):g} 明显超过剩余 {float(remaining):g}，请复核后再提交",
                detail={"remaining": float(remaining), "requested": float(good_qty)},
            )
        reporter_id = as_int(get(payload, "reporterId") or row.reporter_id, "报工人")
        proxy = 1 if self.employee_id and reporter_id != int(self.employee_id) else int(row.proxy_flag)
        report_payload = {
            "taskId": task_id,
            "goodQty": float(good_qty),
            "defectQty": float(defect_qty),
            "reporterId": reporter_id,
            "clientUuid": f"VOICE-{row.id}",
            "remark": f"语音报工 {row.id}",
            "source": "VOICE",
        }
        defect_items = get(payload, "defectItems") or slots.get("defectItems") or []
        if defect_qty > 0 and not defect_items:
            defect_item_id = get(payload, "defectItemId") or slots.get("defectItemId")
            if defect_item_id:
                defect_items = [{"defectItemId": int(as_int(defect_item_id, "不良项")),
                                 "qty": float(defect_qty)}]
            else:
                raise AppError(
                    ErrorCode.INVALID_STATE,
                    "存在不良数量，请补充不良原因后再确认",
                    detail={"field": "defectItems", "defectQty": float(defect_qty)},
                )
        if defect_items:
            report_payload["defectItems"] = defect_items
        if get(payload, "sopAcknowledged"):
            report_payload["sopAcknowledged"] = True
        if get(payload, "unitId"):
            report_payload["unitId"] = get(payload, "unitId")
        detail = await WorkReportService(self.session).create(report_payload)
        row.status = "CONFIRMED"
        row.report_id = int(detail.get("id")) if detail.get("id") else None
        row.matched_wo_id = task.wo_id
        row.matched_task_id = task.id
        row.proxy_flag = proxy
        row.reporter_id = reporter_id
        slots.update({"goodQty": float(good_qty), "defectQty": float(defect_qty),
                      "taskId": task.id, "woId": task.wo_id})
        row.parse_result = {**parsed, "slots": slots, "confirmedAt": str(dt.datetime.now())}
        if get(payload, "note"):
            row.note = get(payload, "note")
        await self.session.flush()
        return {
            "logId": row.id,
            "status": row.status,
            "reportId": row.report_id,
            "report": detail,
            "proxy": bool(proxy),
        }

    @transactional
    async def cancel(self, log_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.logs.require(log_id, message="语音记录不存在")
        if row.status == "CONFIRMED":
            raise AppError(ErrorCode.INVALID_STATE, "已确认报工的记录不能取消，请走报工冲销")
        row.status = "CANCELLED"
        row.note = get(payload, "note") or row.note
        await self.session.flush()
        return self.detail_view(row)

    # ================================================================ 查询与统计
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.logs.paginate(params)
        return page_payload([self.detail_view(item) for item in result.items],
                            result.total, result.page, result.page_size)

    async def detail(self, log_id: int) -> dict:
        row = await self.logs.require(log_id, message="语音记录不存在")
        return self.detail_view(row)

    async def stats(self, params: Mapping[str, Any]) -> dict:
        start, end = self._range(params)
        stmt = (
            select(VoiceLog)
            .where(
                VoiceLog.tenant_id == self.tenant_id,
                VoiceLog.created_at >= start,
                VoiceLog.created_at <= end,
            )
            .limit(20000)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        total = len(rows)
        by_status: dict[str, int] = {}
        by_day: dict[str, int] = {}
        by_mode: dict[str, int] = {}
        by_category: dict[str, int] = {}
        confidences: list[float] = []
        timings: list[int] = []
        degraded = 0
        confirmed = 0
        knowledge_hits = 0
        anomaly_confirmed = 0
        for row in rows:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            mode = row.mode or MODE_REPORT
            by_mode[mode] = by_mode.get(mode, 0) + 1
            if mode == MODE_ANOMALY:
                parsed = dict(row.parse_result or {})
                category = str((parsed.get("anomaly") or {}).get("category5m1e") or "")
                if category in tax.CATEGORY_5M1E:
                    by_category[category] = by_category.get(category, 0) + 1
                if row.anomaly_call_id:
                    anomaly_confirmed += 1
                if (parsed.get("knowledge") or []) and row.anomaly_call_id:
                    knowledge_hits += 1
            if row.created_at:
                key = row.created_at.strftime("%Y-%m-%d")
                by_day[key] = by_day.get(key, 0) + 1
            if row.confidence is not None:
                confidences.append(float(row.confidence))
            if row.transcribe_ms:
                timings.append(int(row.transcribe_ms))
            if row.degraded:
                degraded += 1
            if row.status == "CONFIRMED":
                confirmed += 1
        report_total = int(
            (await self.session.execute(
                select(func.count(VoiceLog.id)).where(
                    VoiceLog.tenant_id == self.tenant_id,
                    VoiceLog.created_at >= start,
                    VoiceLog.created_at <= end,
                    VoiceLog.report_id.is_not(None),
                )
            )).scalar() or 0
        )
        return {
            "from": start.date(),
            "to": end.date(),
            "total": total,
            "confirmed": confirmed,
            "needInfo": by_status.get("NEED_INFO", 0),
            "failed": by_status.get("FAILED", 0),
            "degraded": degraded,
            "confirmRate": round(confirmed / total, 4) if total else 0,
            "degradeRate": round(degraded / total, 4) if total else 0,
            "avgConfidence": round(sum(confidences) / len(confidences), 4)
            if confidences else None,
            "reportCount": report_total,
            "byStatus": by_status,
            "byDay": [{"date": key, "count": by_day[key]} for key in sorted(by_day)],
            "byMode": by_mode,
            "byCategory5m1e": [
                {"category": key, "label": tax.CATEGORY_LABELS.get(key, key), "count": by_category[key]}
                for key in tax.CATEGORY_5M1E
                if key in by_category
            ],
            "anomalyTotal": by_mode.get(MODE_ANOMALY, 0),
            "anomalyConfirmed": anomaly_confirmed,
            "knowledgeHitRate": round(knowledge_hits / by_mode[MODE_ANOMALY], 4)
            if by_mode.get(MODE_ANOMALY) else 0,
            "asrAvgMs": int(sum(timings) / len(timings)) if timings else None,
        }

    # ================================================================ 配置
    async def config_doc(self) -> dict:
        row = await self.configs.current()
        data = {
            "enabled": True,
            "asrProvider": settings.voice_asr_provider or "",
            "asrEndpoint": "",
            "confirmRequired": bool(settings.voice_confirm_required),
            "maxRounds": int(settings.voice_max_rounds),
            "degradeAfterFailures": int(settings.voice_degrade_after_failures),
            "overQtyRatio": 1.5,
            "aliases": {},
            "note": None,
            "asrDailyQuota": int(settings.voice_asr_daily_quota),
            "asrTimeoutMs": int(settings.voice_asr_timeout * 1000),
            "anomalyEnabled": True,
            "llmIntentEnabled": bool(settings.voice_llm_intent_enabled),
            "keepAudio": bool(settings.voice_keep_audio),
        }
        if row is not None:
            data.update({
                "enabled": bool(row.enabled),
                "asrProvider": row.asr_provider or "",
                "asrEndpoint": row.asr_endpoint or "",
                "confirmRequired": bool(row.confirm_required),
                "maxRounds": int(row.max_rounds or settings.voice_max_rounds),
                "degradeAfterFailures": int(
                    row.degrade_after_failures or settings.voice_degrade_after_failures
                ),
                "overQtyRatio": float(row.over_qty_ratio or 1.5),
                "aliases": row.aliases or {},
                "note": row.note,
                "asrDailyQuota": int(row.asr_daily_quota or 0),
                "asrTimeoutMs": int(row.asr_timeout_ms or settings.voice_asr_timeout * 1000),
                "anomalyEnabled": bool(row.anomaly_enabled),
                "llmIntentEnabled": bool(row.llm_intent_enabled),
                "keepAudio": bool(row.keep_audio),
            })
        return data

    async def config_view(self) -> dict:
        return await self.config_doc()

    @transactional
    async def config_save(self, payload: Mapping[str, Any]) -> dict:
        row = await self.configs.current()
        if row is None:
            row = VoiceConfig(tenant_id=self.tenant_id)
            self.session.add(row)
        if "enabled" in payload:
            row.enabled = 1 if get(payload, "enabled") else 0
        if "asrProvider" in payload:
            name = str(get(payload, "asrProvider") or "").strip().lower()
            name = asr_layer.ALIASES.get(name, name)
            if name not in asr_layer.SUPPORTED:
                raise AppError(
                    ErrorCode.ENUM_INVALID,
                    f"不支持的语音识别通道：{name or '(空)'}",
                    detail={"field": "asrProvider", "supported": list(asr_layer.SUPPORTED)},
                )
            row.asr_provider = name[:32]
        if "asrEndpoint" in payload:
            row.asr_endpoint = get(payload, "asrEndpoint")
        if "confirmRequired" in payload:
            row.confirm_required = 1 if get(payload, "confirmRequired") else 0
        if get(payload, "maxRounds"):
            row.max_rounds = int(num(get(payload, "maxRounds")))
        if get(payload, "degradeAfterFailures") is not None:
            row.degrade_after_failures = int(num(get(payload, "degradeAfterFailures")))
        if get(payload, "overQtyRatio") is not None:
            row.over_qty_ratio = dec(num(get(payload, "overQtyRatio")))
        if "aliases" in payload:
            row.aliases = get(payload, "aliases") or {}
        if "note" in payload:
            row.note = get(payload, "note")
        if "asrDailyQuota" in payload:
            row.asr_daily_quota = int(num(get(payload, "asrDailyQuota")) or 0)
        if "asrTimeoutMs" in payload:
            row.asr_timeout_ms = int(num(get(payload, "asrTimeoutMs")) or 8000)
        if "anomalyEnabled" in payload:
            row.anomaly_enabled = 1 if get(payload, "anomalyEnabled") else 0
        if "llmIntentEnabled" in payload:
            row.llm_intent_enabled = 1 if get(payload, "llmIntentEnabled") else 0
        if "keepAudio" in payload:
            row.keep_audio = 1 if get(payload, "keepAudio") else 0
        await self.session.flush()
        return await self.config_doc()

    # ================================================================ 语音识别（ASR）
    @transactional
    async def transcribe(
        self,
        *,
        audio: bytes,
        fmt: str = "",
        filename: str = "",
        content_type: str = "",
        mode: str = MODE_REPORT,
        source: str = "MOBILE",
    ) -> dict:
        """把一段录音变成文字（AI-011）。

        识别失败**绝不抛错**给前端，统一返回 ``degraded=true`` + ``fallback='TEXT'``，
        让工人直接手输 —— 这是"语音是增强、不是唯一入口"的硬约束。
        """
        config = await self.config_doc()
        mode = str(mode or MODE_REPORT).upper()
        if mode not in MODES:
            mode = MODE_REPORT
        if not audio:
            raise AppError(ErrorCode.FILE_INVALID, "没有收到音频数据")
        if bool(config["enabled"]) is False:
            return self._transcribe_payload(
                asr_layer.degraded_result("语音功能已关闭，请改用手输"), mode=mode)

        quota = int(config.get("asrDailyQuota") or 0)
        if quota and await self._asr_used_today() >= quota:
            return self._transcribe_payload(
                asr_layer.degraded_result("今日语音识别额度已用完，请改用手输"),
                mode=mode,
            )

        provider = asr_layer.provider_of(config)
        if provider is None:
            return self._transcribe_payload(
                asr_layer.degraded_result("未配置语音识别通道，已降级为手输"), mode=mode)

        detected = detect_format(audio, filename=filename, content_type=content_type)
        payload, encoding = await prepare_audio(
            audio, fmt=detected or fmt or "pcm", sample_rate=16000)
        if not payload:
            return self._transcribe_payload(
                asr_layer.degraded_result(
                    "音频格式不支持（缺少 ffmpeg 转码），已降级为手输",
                    code="AUDIO_FORMAT",
                ),
                mode=mode,
            )
        # 只吃裸 PCM 的通道（RTASR）：mp3 直传场景需要再转一次码
        if getattr(provider, "requires_pcm", False) and str(encoding or "") != "raw":
            pcm = await transcode_to_pcm(payload, fmt=detected or fmt or "pcm")
            if not pcm:
                return self._transcribe_payload(
                    asr_layer.degraded_result(
                        "当前语音通道只支持 PCM 音频（缺少 ffmpeg 转码），已降级为手输",
                        code="AUDIO_FORMAT",
                        provider=provider.name,
                    ),
                    mode=mode,
                )
            payload, encoding = pcm, "raw"
        try:
            result = await provider.transcribe(payload, fmt=encoding or "raw")
        except AppError as exc:
            if exc.code not in asr_layer.DEGRADABLE_ASR:
                raise
            result = asr_layer.degraded_result(exc.message, code=str(exc.code),
                                               provider=provider.name)
        out = self._transcribe_payload(result, mode=mode)
        # 音频留痕：默认关闭；只有显式开启且识别成功才落盘
        if bool(config.get("keepAudio")) and bool(settings.voice_keep_audio) \
                and not result.degraded:
            out["audioKey"] = self._store_audio(audio, detected or fmt or "bin")
        return out

    def _transcribe_payload(self, result, *, mode: str) -> dict:
        return {
            "mode": mode,
            "text": result.text,
            "rawText": result.raw_text if result.raw_text is not None else result.text,
            "provider": result.provider,
            "degraded": bool(result.degraded),
            "reason": result.reason,
            "code": result.code,
            "fallback": result.fallback,
            "confidence": result.confidence,
            "durationMs": result.duration_ms,
            "audioKey": None,
        }

    def _store_audio(self, data: bytes, fmt: str) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%d")
        name = f"{uuid.uuid4().hex}.{fmt or 'bin'}"
        target = VOICE_AUDIO_DIR / stamp / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return f"voice/{stamp}/{name}"

    async def _asr_used_today(self) -> int:
        start = dt.datetime.combine(dt.date.today(), dt.time.min)
        stmt = select(func.count(VoiceLog.id)).where(
            VoiceLog.tenant_id == self.tenant_id,
            VoiceLog.created_at >= start,
            VoiceLog.asr_provider.is_not(None),
            VoiceLog.status != "CANCELLED",
        )
        return int((await self.session.execute(stmt)).scalar() or 0)

    # ================================================================ 语义理解
    async def _interpret(
        self, text: str, *, mode: str, reporter: Mapping[str, Any],
        payload: Mapping[str, Any] | None = None,
    ) -> dict:
        """调大模型理解一句话；不可降级的错误照常抛出，其余一律降级。"""
        empty = {"intent": {}, "source": "NONE", "degraded": True, "reason": None,
                 "warnings": []}
        body = (text or "").strip()
        if not body:
            return empty
        config = await self.config_doc()
        if not bool(config.get("llmIntentEnabled")):
            return {"intent": {}, "source": "RULE", "degraded": False, "reason": None,
                    "warnings": []}
        context = await self._intent_context(reporter)
        try:
            pack = await VoiceIntentService(self.session, llm=self._llm).interpret(
                body, mode=mode, context=context)
        except AppError as exc:
            from app.services.voice_intent import DEGRADABLE as _DEGRADABLE

            if exc.code in _DEGRADABLE:
                return {**empty, "source": "RULE", "reason": exc.message,
                        "warnings": [exc.message]}
            raise
        return pack

    async def _intent_context(self, reporter: Mapping[str, Any]) -> dict:
        """给大模型的候选清单 —— 唯一真相来源，防止它编工序名/不良项名。"""
        from app.models.master import Device, Process
        from app.models.org import Team

        reporter_id = reporter.get("id")
        tasks: list[dict] = []
        seen: set[int] = set()
        for wo in (await self._recent_work_orders(reporter_id))[:3]:
            for task in await self._wo_tasks(int(wo["id"]), reporter_id):
                if task.id in seen:
                    continue
                seen.add(task.id)
                tasks.append({
                    "taskId": task.id,
                    "woNo": wo.get("woNo"),
                    "seq": task.seq,
                    "processName": task.process_name_snapshot,
                    "remainingQty": float(await self._remaining(task)),
                })
        process_names = [row["processName"] for row in tasks if row.get("processName")]
        if not process_names:
            rows = list((await self.session.execute(
                select(Process.name).where(
                    Process.tenant_id == self.tenant_id,
                    Process.is_deleted == 0,
                ).limit(40)
            )).scalars().all())
            process_names = [str(item) for item in rows if item]
        devices = list((await self.session.execute(
            select(Device.name).where(
                Device.tenant_id == self.tenant_id,
                Device.is_deleted == 0,
            ).limit(20)
        )).scalars().all())
        teams = list((await self.session.execute(
            select(Team.name).where(
                Team.tenant_id == self.tenant_id,
                Team.is_deleted == 0,
            ).limit(10)
        )).scalars().all())
        return {
            "tasks": tasks[:20],
            "processNames": process_names[:40],
            "defects": await self.defect_catalog(),
            "deviceNames": [str(item) for item in devices if item],
            "teamNames": [str(item) for item in teams if item],
        }

    async def _rework_of_task(self, task: WorkOrderTask | None) -> list[dict]:
        """「返工 N 件」落到返工单域：列出该工序未完成的返工单，不写报工数。"""
        if task is None:
            return []
        from app.models.quality import ReworkOrder

        rows = (await self.session.execute(
            select(ReworkOrder).where(
                ReworkOrder.tenant_id == self.tenant_id,
                ReworkOrder.task_id == task.id,
                ReworkOrder.is_deleted == 0,
                ReworkOrder.status.in_(("PENDING", "IN_PROGRESS")),
            ).order_by(ReworkOrder.id.desc()).limit(5)
        )).scalars().all()
        return [
            {
                "id": row.id,
                "rwNo": row.rw_no,
                "qty": float(dec(row.qty)),
                "doneQty": float(dec(row.done_qty)),
                "status": row.status,
                "defectItemName": row.defect_item_name,
            }
            for row in rows
        ]

    # ================================================================ 报异常（AI-021~023）
    async def _parse_anomaly(
        self, payload: Mapping[str, Any], *, reporter: Mapping[str, Any], config: dict,
    ) -> dict:
        raw_text = str(get(payload, "text") or get(payload, "rawText") or "").strip()
        scan_code = str(get(payload, "scanCode") or "").strip()
        degraded = 0
        warnings: list[str] = []
        if not bool(config.get("anomalyEnabled")):
            raise AppError(ErrorCode.FEATURE_DISABLED, "语音报异常功能已关闭")
        if not raw_text and not scan_code:
            degraded = 1
            warnings.append("未获取到语音文本，已降级为手输描述")

        pack = await self._interpret(
            raw_text, mode=MODE_ANOMALY, reporter=reporter, payload=payload)
        intent = pack["intent"]
        warnings.extend(pack["warnings"])
        # 同 REPORT：规则兜底不算通道降级，用 intentSource 表达
        anomaly = dict(intent.get("anomaly") or {})
        if not anomaly:
            category, hits = tax.classify(raw_text)
            anomaly = {
                "category5m1e": category,
                "symptom": raw_text[:200] or None,
                "keywords": hits or tax.keywords_of(raw_text),
                "level": tax.level_of(raw_text),
                "isLineStop": tax.is_line_stop(raw_text),
                "affectsQty": None,
            }
        category = str(anomaly.get("category5m1e") or tax.classify(raw_text)[0])
        if category not in tax.CATEGORY_5M1E:
            category = tax.classify(raw_text)[0]
        anomaly["category5m1e"] = category
        anomaly["categoryLabel"] = tax.CATEGORY_LABELS.get(category, category)
        anomaly["callType"] = tax.call_type_of(category, raw_text)
        anomaly["callTypeLabel"] = tax.CALL_TYPE_LABELS.get(anomaly["callType"],
                                                            anomaly["callType"])
        keywords = [str(item) for item in (anomaly.get("keywords") or [])][:10]
        anomaly["keywords"] = keywords

        from app.services.anomaly_service import AnomalyAssignService

        helpers = AnomalyAssignService(self.session)
        knowledge = await helpers.knowledge(keywords, category_5m1e=category, limit=3)
        assignee = await helpers.resolve(
            category_5m1e=category,
            call_type=anomaly["callType"],
            level=str(anomaly.get("level") or "L1"),
            process_id=get(payload, "processId"),
            device_id=get(payload, "deviceId"),
            team_id=get(payload, "teamId"),
        )
        sop = await self._sop_for(get(payload, "processId"))

        questions: list[dict] = []
        status = "PARSED" if raw_text else "NEED_INFO"
        if not anomaly.get("symptom"):
            questions.append({"field": "symptom", "question": "请描述异常现象", "options": []})
        if category not in tax.CATEGORY_5M1E:
            status = "NEED_INFO"
            questions.append({
                "field": "category5m1e",
                "question": "请选择异常类别",
                "options": [{"value": key, "label": label}
                            for key, label in tax.CATEGORY_5M1E.items()],
            })
        confidence = round(min(0.95, 0.35 + (0.3 if raw_text else 0)
                               + (0.2 if keywords else 0)
                               + (0.1 if not degraded else 0)), 4)
        result = {
            "mode": MODE_ANOMALY,
            "modeLabel": MODE_LABELS[MODE_ANOMALY],
            "intent": intent,
            "intentSource": pack["source"],
            "rawText": raw_text,
            "normalizedText": normalize_text(raw_text),
            "status": status,
            "statusLabel": STATUS_LABELS[status],
            "statusTone": STATUS_TONES[status],
            "confidence": confidence,
            "degraded": bool(degraded),
            "warnings": warnings,
            "questions": questions,
            "anomaly": anomaly,
            "knowledge": knowledge,
            "assignee": assignee,
            "sop": sop,
            "location": intent.get("location") or {},
            "fallback": "TEXT" if not raw_text else None,
            "reporter": dict(reporter),
            "confirmRequired": True,
        }
        log = self.logs.new(
            raw_text=raw_text or None,
            audio_key=get(payload, "audioKey"),
            parse_result=result,
            normalized_text=normalize_text(raw_text) or None,
            confidence=Decimal(str(confidence)),
            degraded=degraded,
            status=status,
            mode=MODE_ANOMALY,
            intent=intent,
            asr_provider=get(payload, "asrProvider") or None,
            transcribe_ms=as_int(get(payload, "transcribeMs"), "识别耗时")
            if get(payload, "transcribeMs") else None,
            round_no=int(get(payload, "roundNo", 1) or 1),
            reporter_id=reporter["id"],
            reporter_name=reporter["name"],
            proxy_flag=1 if reporter["proxy"] else 0,
            duration_ms=as_int(get(payload, "durationMs"), "耗时")
            if get(payload, "durationMs") else None,
            source=str(get(payload, "source") or "WEB").upper(),
            note=get(payload, "note"),
        )
        self.session.add(log)
        await self.session.flush()
        return {"logId": log.id, **result}

    async def _sop_for(self, process_id: Any) -> dict | None:
        if not process_id:
            return None
        from app.services.sop_service import SopService

        svc = SopService(self.session)
        resolved = await svc.resolve(process_id=int(as_int(process_id, "工序")))
        return resolved if resolved.get("found") else None

    @transactional
    async def anomaly_confirm(self, log_id: int, payload: Mapping[str, Any]) -> dict:
        """把一条语音异常单落成正式的安灯异常（含 5M1E、责任人、知识推荐）。"""
        row = await self.logs.require(log_id, message="语音记录不存在")
        if row.mode != MODE_ANOMALY:
            raise AppError(ErrorCode.INVALID_STATE, "该语音记录不是报异常类型")
        if row.anomaly_call_id:
            raise AppError(ErrorCode.INVALID_STATE, "该语音异常已生成安灯单",
                           detail={"andonId": row.anomaly_call_id})
        if row.status == "CANCELLED":
            raise AppError(ErrorCode.INVALID_STATE, "该语音记录已取消")
        parsed = dict(row.parse_result or {})
        anomaly = dict(parsed.get("anomaly") or {})
        category = str(get(payload, "category5m1e") or anomaly.get("category5m1e") or "")
        if category not in tax.CATEGORY_5M1E:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择异常类别（人机料法测环）",
                           detail={"field": "category5m1e"})
        call_type = str(get(payload, "type") or anomaly.get("callType")
                        or tax.call_type_of(category))
        if call_type not in tax.FROM_CALL_TYPE and call_type not in ("OTHER",):
            call_type = tax.call_type_of(category)
        symptom = str(get(payload, "symptom") or anomaly.get("symptom")
                      or parsed.get("rawText") or "").strip()
        if not symptom:
            raise AppError(ErrorCode.MISSING_PARAM, "请补充异常现象描述",
                           detail={"field": "symptom"})
        knowledge = list(parsed.get("knowledge") or [])
        andon_payload = {
            "type": call_type,
            "level": str(get(payload, "level") or anomaly.get("level") or "L1"),
            "title": str(get(payload, "title")
                         or tax.title_of(symptom, category))[:120],
            "description": symptom,
            "isLineStop": bool(get(payload, "isLineStop", anomaly.get("isLineStop"))),
            "affectQty": get(payload, "affectQty") or anomaly.get("affectsQty"),
            "woId": get(payload, "woId"),
            "taskId": get(payload, "taskId"),
            "processId": get(payload, "processId"),
            "deviceId": get(payload, "deviceId"),
            "teamId": get(payload, "teamId"),
            "photos": get(payload, "photos"),
            "category5m1e": category,
            "workstation": get(payload, "workstation"),
            "symptomKeywords": list(anomaly.get("keywords") or []),
            "knowledgeIds": [item["id"] for item in knowledge if item.get("id")],
            "voiceLogId": row.id,
            "assigneeId": get(payload, "assigneeId"),
            "assigneeName": get(payload, "assigneeName"),
            "note": f"语音报异常 {row.id}",
        }
        if not andon_payload["assigneeId"]:
            assignee = parsed.get("assignee") or {}
            andon_payload["assigneeId"] = assignee.get("userId")
            andon_payload["assigneeName"] = assignee.get("name")
        from app.services.andon_service import AndonService

        andon_svc = AndonService(self.session)
        detail = await andon_svc.create(andon_payload)

        row.anomaly_call_id = int(detail.get("id")) if detail.get("id") else None
        row.status = "CONFIRMED"
        row.parse_result = {**parsed, "anomaly": {**anomaly, "category5m1e": category},
                            "confirmedAt": str(dt.datetime.now())}
        if get(payload, "note"):
            row.note = get(payload, "note")
        await self.session.flush()
        return {
            "logId": row.id,
            "status": row.status,
            "andonId": row.anomaly_call_id,
            "andonNo": detail.get("andonNo"),
            "category5m1e": category,
            "assignee": {
                "userId": andon_payload.get("assigneeId"),
                "name": andon_payload.get("assigneeName"),
            },
            "andon": detail,
        }

    async def knowledge_suggest(self, params: Mapping[str, Any]) -> dict:
        """报异常时边说话边出「历史上这毛病怎么修的」。"""
        from app.services.anomaly_service import AnomalyAssignService

        keywords = get(params, "keywords") or []
        if isinstance(keywords, str):
            keywords = [item.strip() for item in re.split(r"[,，\s]+", keywords) if item.strip()]
        text = str(get(params, "text") or "").strip()
        category = str(get(params, "category5m1e") or "").upper()
        if text and not category:
            category = tax.classify(text)[0]
        merged = [str(item) for item in keywords] or tax.keywords_of(text)
        svc = AnomalyAssignService(self.session)
        items = await svc.knowledge(
            merged, category_5m1e=category, limit=int(num(get(params, "limit")) or 3))
        return {"keywords": merged, "category5m1e": category,
                "categoryLabel": tax.CATEGORY_LABELS.get(category, category),
                "items": items}

    # ================================================================ 内部
    def detail_view(self, row: VoiceLog) -> dict:
        data = serialize_row(row)
        mode = row.mode or MODE_REPORT
        data.update({
            "mode": mode,
            "modeLabel": MODE_LABELS.get(mode, mode),
            "intentSource": "LLM" if row.intent else "RULE",
            "statusLabel": STATUS_LABELS.get(row.status or "", row.status or ""),
            "statusTone": STATUS_TONES.get(row.status or "", "neutral"),
            "degraded": bool(row.degraded),
            "proxyFlag": bool(row.proxy_flag),
            "confidence": float(row.confidence) if row.confidence is not None else None,
        })
        return data

    def _slots(self, normalized: str) -> tuple[dict, dict]:
        """四槽位抽取（AI-013）。"""
        slots: dict[str, Any] = {}
        extracted: dict[str, Any] = {}
        wo_match = WO_RE.search(normalized)
        if wo_match:
            slots["woNo"] = wo_match.group(1).upper()
        defect = DEFECT_RE.search(normalized)
        defect_qty: Decimal | None = dec(defect.group(1)) if defect else None
        body = DEFECT_RE.sub(" ", normalized) if defect else normalized
        qty = None
        match = QTY_RE.search(body)
        if match:
            qty = dec(match.group(1))
        else:
            loose = LOOSE_QTY_RE.search(body)
            if loose:
                qty = dec(loose.group(1))
        if qty is not None:
            slots["goodQty"] = float(qty)
        if defect_qty is not None:
            slots["defectQty"] = float(defect_qty)
        seq = SEQ_RE.search(normalized)
        if seq:
            extracted["seq"] = int(seq.group(1) or seq.group(2))
        op = OP_RE.search(normalized)
        if op:
            extracted["processCode"] = op.group(1).upper().replace(" ", "")
        return slots, extracted

    def _match_task(
        self, tasks: Sequence[WorkOrderTask], slots: Mapping[str, Any], text: str = ""
    ) -> tuple[WorkOrderTask | None, list[dict]]:
        if not tasks:
            return None, []
        hint_seq = slots.get("seq")
        hint_code = slots.get("processCode")
        hint_name = slots.get("processName")
        if not hint_name and text:
            # 工序名命中（中文工序名不参与数字归一化，直接做子串匹配）
            hit = [task for task in tasks
                   if task.process_name_snapshot and task.process_name_snapshot in text]
            if hit:
                hint_name = hit[0].process_name_snapshot
                slots["processName"] = hint_name
        matched = list(tasks)
        if hint_seq:
            matched = [task for task in tasks if int(task.seq) == int(hint_seq)]
        elif hint_code:
            matched = [
                task for task in tasks
                if (task.process_code_snapshot or "").upper().replace(" ", "") == str(hint_code)
            ]
        elif hint_name:
            matched = [
                task for task in tasks
                if str(hint_name) in (task.process_name_snapshot or "")
            ]
        elif len(matched) > 1:
            running = [task for task in matched if task.status == "RUNNING"]
            if len(running) == 1:
                matched = running
        if len(matched) == 1:
            return matched[0], []
        candidates = [self._task_candidate(task) for task in matched[:8]]
        return None, candidates

    def _task_candidate(self, task: WorkOrderTask) -> dict:
        return {
            "taskId": task.id,
            "seq": task.seq,
            "processName": task.process_name_snapshot,
            "status": task.status,
            "planQty": float(dec(task.plan_qty)),
            "goodQty": float(dec(task.good_qty)),
            "defectQty": float(dec(task.defect_qty)),
        }

    def _task_view(self, task: WorkOrderTask, remaining: Decimal | None) -> dict:
        return {
            **self._task_candidate(task),
            "woId": task.wo_id,
            "remainingQty": float(remaining) if remaining is not None else None,
        }

    def _wo_view(self, wo: WorkOrder) -> dict:
        return {
            "id": wo.id,
            "woNo": wo.wo_no,
            "status": wo.status,
            "productId": wo.product_id,
            "productName": wo.product_name,
            "planQty": float(dec(wo.plan_qty)),
        }

    def _confidence(
        self, *, has_wo: bool, has_task: bool, has_qty: bool, has_defect: bool,
        degraded: bool,
    ) -> float:
        score = 0.3
        score += 0.15 if has_wo else 0
        score += 0.25 if has_task else 0
        score += 0.2 if has_qty else 0
        score += 0.05 if has_defect else 0
        score += 0.05 if not degraded else 0
        return round(min(0.99, score), 4)

    async def _defect_items(
        self, payload: Mapping[str, Any], slots: dict, text: str,
    ) -> tuple[list[dict], list[dict]]:
        """返回（已确定的不良明细, 可选不良项）。语音命中不良项名称即自动带出。"""
        given = get(payload, "defectItems") or slots.get("defectItems")
        if given:
            qty = float(dec(slots.get("defectQty") or 0))
            items = []
            for row in given:
                item_id = get(row, "defectItemId") or get(row, "id")
                items.append({
                    "defectItemId": int(as_int(item_id, "不良项")),
                    "qty": float(dec(get(row, "qty") or qty)),
                })
            return items, []
        catalog = await self.defect_catalog()
        hit = [row for row in catalog if row["name"] and row["name"] in text]
        if len(hit) == 1:
            qty = float(dec(slots.get("defectQty") or 0))
            return [{"defectItemId": hit[0]["defectItemId"], "qty": qty}], catalog
        return [], catalog[:8]

    async def defect_catalog(self) -> list[dict]:
        from app.models.master import DefectItem

        stmt = select(DefectItem).where(
            DefectItem.tenant_id == self.tenant_id,
            DefectItem.status == "ACTIVE",
            DefectItem.is_deleted == 0,
        ).order_by(DefectItem.id.asc()).limit(200)
        rows = list((await self.session.execute(stmt)).scalars().all())
        return [{"defectItemId": row.id, "code": row.code, "name": row.name,
                 "category": row.category} for row in rows]

    async def _remaining(self, task: WorkOrderTask) -> Decimal:
        _, counted, _ = await self.reports.counted_sum_by_task(task.id)
        return max(Decimal("0"), dec(task.plan_qty) - dec(counted))

    async def _reporter(self, payload: Mapping[str, Any]) -> dict:
        reporter_id = get(payload, "reporterId") or self.employee_id
        name = get(payload, "reporterName")
        proxy = False
        if not reporter_id:
            raise AppError(ErrorCode.MISSING_PARAM, "请指定报工员工",
                           detail={"field": "reporterId"})
        reporter_id = int(as_int(reporter_id, "报工人"))
        if self.employee_id and reporter_id != int(self.employee_id):
            proxy = True
        if not name:
            from app.models.master import Employee

            employee = (await self.session.execute(
                select(Employee).where(Employee.id == reporter_id).limit(1)
            )).scalars().first()
            name = employee.name if employee is not None else None
        return {"id": reporter_id, "name": name, "proxy": proxy}

    async def tasks_require(self, task_id: int) -> WorkOrderTask:
        task = (await self.session.execute(
            select(WorkOrderTask).where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.id == int(task_id),
            ).limit(1)
        )).scalars().first()
        if task is None:
            raise AppError(ErrorCode.NOT_FOUND, "工序任务不存在")
        return task

    async def _task_by_code(self, code: str) -> WorkOrderTask | None:
        return (await self.session.execute(
            select(WorkOrderTask).where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.qr_code == code,
            ).limit(1)
        )).scalars().first()

    async def _wo(self, wo_id: int) -> WorkOrder | None:
        return (await self.session.execute(
            select(WorkOrder).where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.id == int(wo_id),
            ).limit(1)
        )).scalars().first()

    async def _wo_by_no(self, wo_no: str) -> WorkOrder | None:
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id,
        )
        row = (await self.session.execute(
            stmt.where(WorkOrder.wo_no == wo_no).limit(1)
        )).scalars().first()
        if row is not None:
            return row
        return (await self.session.execute(
            stmt.where(WorkOrder.wo_no.like(f"%{wo_no}")).limit(1)
        )).scalars().first()

    async def _recent_work_orders(self, reporter_id: int | None) -> list[dict]:
        stmt = (
            select(WorkOrder)
            .where(WorkOrder.tenant_id == self.tenant_id, WorkOrder.status == "RUNNING")
            .order_by(WorkOrder.id.desc())
            .limit(10)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        if reporter_id:
            task_stmt = (
                select(WorkOrderTask.wo_id)
                .where(
                    WorkOrderTask.tenant_id == self.tenant_id,
                    WorkOrderTask.assignee_id == int(reporter_id),
                    WorkOrderTask.status.in_(RUNNABLE_TASK_STATUSES),
                )
                .distinct()
            )
            wo_ids = {int(item) for item in
                      (await self.session.execute(task_stmt)).scalars().all()}
            scoped = [row for row in rows if row.id in wo_ids]
            if scoped:
                rows = scoped
        return [self._wo_view(row) for row in rows]

    async def _wo_tasks(self, wo_id: int, reporter_id: int | None) -> list[WorkOrderTask]:
        stmt = (
            select(WorkOrderTask)
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.wo_id == int(wo_id),
                WorkOrderTask.status.in_(RUNNABLE_TASK_STATUSES),
            )
            .order_by(WorkOrderTask.seq.asc())
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        if reporter_id:
            mine = [row for row in rows if row.assignee_id == int(reporter_id)]
            if mine:
                return mine
        return rows

    async def _task_across_work_orders(
        self, slots: dict, reporter_id: int | None,
    ) -> tuple[WorkOrderTask | None, list[dict]]:
        """未识别工单时，用工序号/工序名在全部在制任务中兜底匹配（唯一命中才采用）。"""
        seq = slots.get("seq")
        name = str(slots.get("processName") or "").strip()
        code = str(slots.get("processCode") or "").strip().upper()
        if not seq and not name and not code:
            return None, []
        stmt = (
            select(WorkOrderTask, WorkOrder.wo_no)
            .join(WorkOrder, WorkOrder.id == WorkOrderTask.wo_id)
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.status.in_(RUNNABLE_TASK_STATUSES),
                WorkOrder.status == "RUNNING",
                WorkOrder.is_deleted == 0,
            )
            .order_by(WorkOrderTask.id.desc())
            .limit(300)
        )
        pairs = list((await self.session.execute(stmt)).all())
        if reporter_id:
            mine = [pair for pair in pairs if pair[0].assignee_id == int(reporter_id)]
            if mine:
                pairs = mine
        if seq:
            pairs = [pair for pair in pairs if int(pair[0].seq or 0) == int(seq)]
        if name:
            pairs = [pair for pair in pairs
                     if name in (pair[0].process_name_snapshot or "")]
        if code:
            pairs = [pair for pair in pairs
                     if code in str(pair[0].process_code_snapshot or "").upper()]
        if len(pairs) == 1:
            return pairs[0][0], []
        candidates = [{**self._task_candidate(task), "woNo": wo_no}
                      for task, wo_no in pairs[:8]]
        return None, candidates

    def _range(self, params: Mapping[str, Any]) -> tuple[dt.datetime, dt.datetime]:
        today = dt.date.today()
        start_text = get(params, "startDate") or get(params, "dateStart")
        end_text = get(params, "endDate") or get(params, "dateEnd")
        start = dt.date.fromisoformat(str(start_text)[:10]) if start_text else today - dt.timedelta(days=29)
        end = dt.date.fromisoformat(str(end_text)[:10]) if end_text else today
        if start > end:
            raise AppError(ErrorCode.DATE_RANGE, "开始日期不能晚于结束日期")
        return (
            dt.datetime.combine(start, dt.time.min),
            dt.datetime.combine(end, dt.time.max),
        )


__all__ = ["VoiceService", "normalize_text", "normalize_numbers", "cn_to_number"]
