"""语音语义理解层（大模型主路径 + 本地正则兜底）。

三件事
------
1. **把口语变成结构化意图**：报工（哪个工序、多少良品、多少不良）或报异常
   （人机料法测环、症状、是否停线）；
2. **消灭「返工 / 不良」这类歧义**：由大模型直接判断这句话说的是返工件数还是
   不良件数，**不弹人工二选一**，只把判断结果交回去；判断依据不足时置
   ``unknowns`` 让确认卡显示"我没听懂这部分"；
3. **把幻觉挡住**：大模型给出的工序名、不良项名、设备/班组名必须命中白名单，
   不命中就丢弃并记一条 warning，绝不写进业务数据。

降级契约与 ``ai_quote_service`` 完全一致：只有 ``FEATURE_DISABLED`` /
``EXTERNAL_ERROR`` / ``RATE_LIMITED`` 允许静默降级，其余 ``AppError`` 照常抛。
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

from app.core.errors import AppError, ErrorCode
from app.services import anomaly_taxonomy as tax
from app.services.base import BaseService, dec, get

#: 允许「降级但不报错」的错误码（与 AI 报价保持一致）
DEGRADABLE = {
    ErrorCode.FEATURE_DISABLED,
    ErrorCode.EXTERNAL_ERROR,
    ErrorCode.RATE_LIMITED,
}

MODES = ("REPORT", "ANOMALY")

_SYSTEM = (
    "你是制造业车间语音报工的理解引擎。用户说一句车间口语，你要输出一个 JSON 对象。"
    "规则：\n"
    "1. 只能使用用户给出的候选清单里的工序名/不良项名/设备名/班组名，清单里没有的不要编；\n"
    "2. 数量一律输出阿拉伯数字；没提到的字段输出 null，不要猜；\n"
    "3. 「返工 N 个」要放在 reworkQty，「不良 N 个 / 报废 N 个」要放在 defectQty，"
    "两者含义不同，请自己判断这句话到底说的是哪一种；两种都提到就都填；\n"
    "4. 报异常时给出 5M1E 分类：MAN 人 / MACHINE 机 / MATERIAL 料 / METHOD 法 / "
    "MEASUREMENT 测 / ENVIRONMENT 环；说话人提到停线、停产、整条线时 isLineStop 为 true；\n"
    "5. 只输出 JSON，不要任何解释、不要代码围栏。\n"
    "输出字段：mode(REPORT|ANOMALY)、woNo、processName、goodQty、defectQty、reworkQty、"
    "defectItems[{name,qty}]、anomaly{category5m1e,symptom,keywords[],level,isLineStop,affectsQty}、"
    "location{processName,deviceName,teamName}、confidence(0~1)、unknowns[]。"
)

#: 数字抽取（LLM 返回字符串时兜底）
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUM_RE.search(str(value))
    return float(match.group(0)) if match else None


def _text(value: Any, limit: int = 128) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] or None


def _match_name(value: str | None, options: Sequence[str]) -> str | None:
    """把大模型给的名称对齐到白名单（精确 → 包含 → 被包含）。"""
    if not value:
        return None
    body = value.strip()
    if not body:
        return None
    for option in options:
        if option and option == body:
            return option
    for option in options:
        if option and (body in option or option in body):
            return option
    return None


class VoiceIntentService(BaseService):
    """语音意图理解（可注入 ``llm`` 便于单测打桩）。"""

    def __init__(self, session, *, llm: Any = None) -> None:
        super().__init__(session)
        self._llm = llm

    @property
    def llm(self):
        if self._llm is None:
            from app.services.llm_client import LlmClient

            self._llm = LlmClient(self.session)
        return self._llm

    # ------------------------------------------------------------------ 入口
    async def interpret(
        self,
        text: str,
        *,
        mode: str = "REPORT",
        context: Mapping[str, Any] | None = None,
    ) -> dict:
        """返回 ``{intent, source, degraded, reason, warnings}``。

        ``source`` 为 ``LLM`` 或 ``RULE``；``degraded=True`` 时 ``intent`` 是本地
        正则兜底的结果，前端应展示"AI 没听懂，已按规则理解"。
        """
        body = (text or "").strip()
        wanted = str(mode or "REPORT").upper()
        if wanted not in MODES:
            wanted = "REPORT"
        context = dict(context or {})
        warnings: list[str] = []
        if not body:
            return {
                "intent": self._empty_intent(wanted),
                "source": "NONE",
                "degraded": True,
                "reason": "没有可理解的文本",
                "warnings": ["未获取到语音文本"],
            }

        plan, degraded, reason = await self._ask_llm(body, wanted=wanted, context=context)
        if plan is None:
            fallback = self._rule_intent(body, wanted=wanted, context=context)
            if degraded:
                # 给工人看的提示必须是人话；底层原因留在 reason 里供排查
                warnings.append("AI 没太听懂这句话，已按规则理解，请核对内容后再确认")
            elif reason:
                warnings.append(reason)
            return {
                "intent": fallback,
                "source": "RULE",
                "degraded": bool(degraded),
                "reason": reason,
                "warnings": warnings,
            }

        intent, extra_warnings = self._validate(plan, body=body, wanted=wanted,
                                                context=context)
        warnings.extend(extra_warnings)
        return {
            "intent": intent,
            "source": "LLM",
            "degraded": False,
            "reason": None,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------ LLM
    async def _ask_llm(
        self, text: str, *, wanted: str, context: Mapping[str, Any]
    ) -> tuple[Mapping[str, Any] | None, bool, str | None]:
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": self._prompt(text, wanted=wanted, context=context)},
        ]
        try:
            plan = await self.llm.chat_json(messages, temperature=0.0, max_tokens=600)
            return (plan if isinstance(plan, Mapping) else None), False, None
        except AppError as exc:
            if exc.code in DEGRADABLE:
                return None, True, exc.message
            raise
        except Exception as exc:  # noqa: BLE001 - 理解层任何异常都不能挡住报工
            return None, True, f"大模型调用失败：{exc.__class__.__name__}"

    def _prompt(self, text: str, *, wanted: str, context: Mapping[str, Any]) -> str:
        tasks = context.get("tasks") or []
        slim_tasks = [
            {
                "taskId": item.get("taskId"),
                "woNo": item.get("woNo"),
                "seq": item.get("seq"),
                "processName": item.get("processName"),
                "remainingQty": item.get("remainingQty"),
            }
            for item in list(tasks)[:20]
        ]
        payload = {
            "mode": wanted,
            "utterance": text,
            "候选任务": slim_tasks,
            "工序名清单": list(context.get("processNames") or [])[:40],
            "不良项清单": [row.get("name") for row in
                            list(context.get("defects") or [])[:40] if row.get("name")],
            "设备名清单": list(context.get("deviceNames") or [])[:20],
            "班组名清单": list(context.get("teamNames") or [])[:10],
        }
        hint = (
            "用户在报异常，重点填 anomaly 与 location。"
            if wanted == "ANOMALY"
            else "用户在报工，重点填 processName / goodQty / defectQty / reworkQty。"
        )
        return (
            hint
            + "\n以下是上下文 JSON，请严格据此理解并输出结果 JSON：\n"
            + json.dumps(payload, ensure_ascii=False, default=str)[:6000]
        )

    # ------------------------------------------------------------------ 校验
    def _validate(
        self, plan: Mapping[str, Any], *, body: str, wanted: str,
        context: Mapping[str, Any],
    ) -> tuple[dict, list[str]]:
        warnings: list[str] = []
        intent = self._empty_intent(wanted)

        mode = str(get(plan, "mode") or wanted).upper()
        intent["mode"] = mode if mode in MODES else wanted

        process_names = [str(item) for item in (context.get("processNames") or []) if item]
        raw_process = _text(get(plan, "processName"))
        if raw_process:
            hit = _match_name(raw_process, process_names)
            if hit:
                intent["processName"] = hit
            else:
                warnings.append(f"AI 识别到的工序「{raw_process}」不在主数据里，已忽略")

        intent["woNo"] = _text(get(plan, "woNo"), 64)
        for key in ("goodQty", "defectQty", "reworkQty", "affectsQty"):
            value = _num(get(plan, key))
            if value is not None and value >= 0:
                if key == "affectsQty":
                    intent["anomaly"]["affectsQty"] = value
                else:
                    intent[key] = value

        # 不良明细：名称必须命中主数据
        defects = list(context.get("defects") or [])
        by_name = {str(row.get("name")): row for row in defects if row.get("name")}
        items: list[dict] = []
        for raw in get(plan, "defectItems") or []:
            name = _text(get(raw, "name"))
            if not name:
                continue
            hit = by_name.get(name) or by_name.get(_match_name(name, list(by_name)) or "")
            if not hit:
                warnings.append(f"AI 识别到的不良项「{name}」不在主数据里，已忽略")
                continue
            qty = _num(get(raw, "qty"))
            items.append({
                "defectItemId": hit.get("defectItemId"),
                "name": hit.get("name"),
                "qty": float(qty) if qty and qty > 0 else None,
            })
        intent["defectItems"] = items

        # 5M1E
        anomaly = get(plan, "anomaly") or {}
        category = str(get(anomaly, "category5m1e") or "").upper()
        if category not in tax.CATEGORY_5M1E:
            guessed, _hits = tax.classify(body)
            if category:
                warnings.append(f"AI 给出的 5M1E 分类「{category}」不合法，已按关键词推断")
            category = guessed
        intent["anomaly"].update({
            "category5m1e": category,
            "symptom": _text(get(anomaly, "symptom") or body, 200),
            "keywords": [str(item) for item in (get(anomaly, "keywords") or [])][:10]
            or tax.keywords_of(body),
            "level": str(get(anomaly, "level") or tax.level_of(body)).upper(),
            "isLineStop": bool(get(anomaly, "isLineStop")) or tax.is_line_stop(body),
        })
        if intent["anomaly"]["level"] not in ("L1", "L2", "L3"):
            intent["anomaly"]["level"] = tax.level_of(body)

        location = get(plan, "location") or {}
        intent["location"] = {
            "processName": intent["processName"],
            "deviceName": _match_name(_text(get(location, "deviceName")),
                                      list(context.get("deviceNames") or [])),
            "teamName": _match_name(_text(get(location, "teamName")),
                                    list(context.get("teamNames") or [])),
        }
        confidence = _num(get(plan, "confidence"))
        intent["confidence"] = round(min(0.99, max(0.0, confidence)), 4) \
            if confidence is not None else 0.6
        intent["unknowns"] = [str(item) for item in (get(plan, "unknowns") or [])][:10]
        return intent, warnings

    # ------------------------------------------------------------------ 规则兜底
    def _rule_intent(
        self, text: str, *, wanted: str, context: Mapping[str, Any]
    ) -> dict:
        intent = self._empty_intent(wanted)
        category, hits = tax.classify(text)
        intent["anomaly"].update({
            "category5m1e": category,
            "symptom": text[:200],
            "keywords": hits or tax.keywords_of(text),
            "level": tax.level_of(text),
            "isLineStop": tax.is_line_stop(text),
        })
        # 返工 / 不良的口语判定：正则兜底时按「报工」理解，但把返工词识别出来
        rework = re.search(r"返工\s*(\d+(?:\.\d+)?)", text)
        if rework:
            intent["reworkQty"] = float(rework.group(1))
        process_names = [str(item) for item in (context.get("processNames") or []) if item]
        for name in process_names:
            if name and name in text:
                intent["processName"] = name
                intent["location"]["processName"] = name
                break
        intent["confidence"] = 0.45
        return intent

    def _empty_intent(self, wanted: str) -> dict:
        return {
            "mode": wanted if wanted in MODES else "REPORT",
            "woNo": None,
            "processName": None,
            "goodQty": None,
            "defectQty": None,
            "reworkQty": None,
            "defectItems": [],
            "anomaly": {
                "category5m1e": None,
                "symptom": None,
                "keywords": [],
                "level": "L1",
                "isLineStop": False,
                "affectsQty": None,
            },
            "location": {"processName": None, "deviceName": None, "teamName": None},
            "confidence": 0.0,
            "unknowns": [],
        }

    # ------------------------------------------------------------------ 投影
    @staticmethod
    def to_slots(intent: Mapping[str, Any]) -> dict:
        """把意图投影成 ``VoiceService`` 的槽位结构（复用既有确认卡）。"""
        slots: dict[str, Any] = {}
        if get(intent, "woNo"):
            slots["woNo"] = get(intent, "woNo")
        if get(intent, "processName"):
            slots["processName"] = get(intent, "processName")
        for key in ("goodQty", "defectQty", "reworkQty"):
            value = get(intent, key)
            if value is not None:
                slots[key] = float(dec(value))
        items = get(intent, "defectItems") or []
        if items:
            qty = slots.get("defectQty")
            projected = []
            for row in items:
                item_qty = get(row, "qty")
                projected.append({
                    "defectItemId": get(row, "defectItemId"),
                    "name": get(row, "name"),
                    "qty": float(item_qty) if item_qty else float(qty or 0),
                })
            slots["defectItems"] = projected
            if projected and projected[0].get("defectItemId"):
                slots["defectItemId"] = projected[0]["defectItemId"]
        if get(intent, "mode"):
            slots["mode"] = get(intent, "mode")
        return slots


__all__ = ["DEGRADABLE", "MODES", "VoiceIntentService"]
