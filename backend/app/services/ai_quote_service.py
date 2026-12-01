"""AI 报价辅助（AI-023~028）：解释、询价单识别、相似产品推荐。

三条铁律（与 ``docs/12`` 一致）：

1. **AI 只做解释与识别，不做决策**。最终价格、成本、审批仍由
   :class:`~app.services.pricing_service.PricingService` 与
   :class:`~app.services.quotation_service.QuotationService` 的规则算出。
2. **必须可降级**。大模型未配置、被关闭、超时、限流时，接口仍然返回 200，
   只是 ``degraded = true`` 且 ``narrative`` 换成规则模板文本，前端可直接展示。
3. **依据可复现**。``explain`` 会把计算依据（取价来源、成本明细、历史价、
   建议价）原样回传并存进 ``Quotation.ai_basis``，事后可复核。
"""

from __future__ import annotations

import datetime as dt
import json
import re
from difflib import SequenceMatcher
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.master import Product
from app.models.quotation import Quotation, QuotationLine
from app.repositories.master_repo import ProductRepo
from app.repositories.quotation_repo import QuotationRepo
from app.services.base import BaseService, ZERO, dec, get, q2, q4
from app.services.pricing_service import PricingService
from app.services.quotation_service import QuotationService, status_label

#: 允许「降级但不报错」的错误码
DEGRADABLE = {
    ErrorCode.FEATURE_DISABLED,
    ErrorCode.EXTERNAL_ERROR,
    ErrorCode.RATE_LIMITED,
}

_SYSTEM = (
    "你是制造业销售报价助手。只能依据用户给出的结构化数据作答，"
    "不得编造客户、价格或成本；金额一律保留两位小数；中文作答，不超过 200 字。"
)


def _pick_quote(payload: Mapping[str, Any] | None) -> bool:
    return bool(get(payload or {}, "quoteId"))


class AiQuoteService(BaseService):
    """AI 报价辅助（全部接口可降级）。"""

    def __init__(self, session, *, llm: Any = None) -> None:
        super().__init__(session)
        self.quotes = QuotationRepo(session)
        self.products = ProductRepo(session)
        self.pricing = PricingService(session)
        self.quotations = QuotationService(session)
        self._llm = llm

    @property
    def llm(self):
        if self._llm is None:
            from app.services.llm_client import LlmClient

            self._llm = LlmClient(self.session)
        return self._llm

    # ================================================================== 解释
    async def explain(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """报价解释（AI-023 / AI-024）：把规则算出的依据翻译成一段人话。

        传 ``quoteId`` 解释整单；传 ``productId`` 解释单行询价试算。
        """
        payload = dict(payload or {})
        quote_id = get(payload, "quoteId")
        if quote_id:
            basis = await self._basis_from_quote(int(quote_id))
        else:
            basis = await self._basis_from_preview(payload)

        narrative, degraded, reason = await self._narrate(
            self._explain_messages(basis), fallback=self._explain_fallback(basis)
        )
        basis["narrative"] = narrative
        basis["degraded"] = degraded
        if reason:
            basis["degradedReason"] = reason
        basis["generatedAt"] = dt.datetime.now().isoformat(timespec="seconds")

        if quote_id:
            quote = await self.quotes.require(int(quote_id), message="报价单不存在")
            quote.ai_basis = basis
            await self.session.flush()
        return basis

    async def _basis_from_quote(self, quote_id: int) -> dict[str, Any]:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        data = await self.quotations.detail(quote.id)
        basis: dict[str, Any] = {
            "scope": "QUOTE",
            "quoteId": quote.id,
            "quoteNo": quote.quote_no,
            "customerName": quote.customer_name,
            "status": quote.status,
            "statusLabel": status_label(quote.status),
            "validUntil": quote.valid_until.isoformat() if quote.valid_until else None,
            "totalAmount": str(q2(quote.total_amount)),
            "costTotal": str(q2(quote.cost_total)),
            "grossMargin": str(q4(quote.gross_margin)),
            "priceSource": quote.price_source,
            "advice": data.get("advice") or {},
            "lines": [
                {
                    "seq": line.get("seq"),
                    "productName": line.get("productName"),
                    "qty": line.get("qty"),
                    "unitName": line.get("unitName"),
                    "price": line.get("price"),
                    "amount": line.get("amount"),
                    "costAmount": line.get("costAmount"),
                    "grossMargin": line.get("grossMargin"),
                    "priceFromList": bool(line.get("priceListId")),
                    "costBreakdown": [
                        {
                            "category": row.get("category"),
                            "itemName": row.get("itemName"),
                            "amount": row.get("amount"),
                            "source": row.get("source"),
                        }
                        for row in (line.get("costLines") or [])
                    ],
                    "priceRefs": [
                        {"refNo": row.get("refNo"), "refPrice": row.get("refPrice"),
                         "refDate": row.get("refDate")}
                        for row in (line.get("priceRefs") or [])
                    ],
                }
                for line in (data.get("lines") or [])
            ],
        }
        return basis

    async def _basis_from_preview(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        preview = await self.quotations.quote_preview(payload)
        basis = {
            "scope": "PREVIEW",
            "productId": preview["productId"],
            "productName": preview["productName"],
            "qty": preview["qty"],
            "price": preview["price"],
            "priceSource": (preview.get("resolve") or {}).get("source"),
            "priceListCode": (preview.get("resolve") or {}).get("priceListCode"),
            "cost": preview.get("cost"),
            "advice": preview.get("advice"),
            "history": [
                {"refNo": row.get("refNo"), "refPrice": row.get("refPrice"),
                 "refDate": row.get("refDate"), "customerName": row.get("customerName")}
                for row in (preview.get("history") or [])[:5]
            ],
        }
        return basis

    def _explain_messages(self, basis: Mapping[str, Any]) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": "请根据以下报价依据，说明报价是怎么算出来的、"
                "毛利率是否合理、有哪些风险点。\n"
                + json.dumps(basis, ensure_ascii=False, default=str)[:6000],
            },
        ]

    def _explain_fallback(self, basis: Mapping[str, Any]) -> str:
        """规则模板文本：大模型不可用时也能给出可读解释。"""
        if basis.get("scope") == "PREVIEW":
            cost = basis.get("cost") or {}
            advice = basis.get("advice") or {}
            return (
                f"报价 {basis.get('price')} 元/单位，成本构成：材料 {cost.get('materialTotal')}、"
                f"人工 {cost.get('laborTotal')}、外协 {cost.get('outsourceTotal')}、"
                f"包装 {cost.get('packTotal')}、制造费用 {cost.get('overheadTotal')}，"
                f"合计 {cost.get('total')}。当前毛利率 {advice.get('grossMargin')}，"
                f"保底价 {advice.get('floorPrice')}；参考历史成交价 {advice.get('historyMin')}"
                f"~{advice.get('historyMax')}（{advice.get('historyCount')} 条）。"
                f"价格来源：{basis.get('priceSource') or '手工填写'}。"
            )
        advice = basis.get("advice") or {}
        parts = [
            f"报价单 {basis.get('quoteNo')} 合计 {basis.get('totalAmount')} 元，"
            f"测算成本 {basis.get('costTotal')} 元，整单毛利率 {basis.get('grossMargin')}。"
        ]
        if advice.get("belowFloor"):
            parts.append(
                f"已低于保底价 {advice.get('floorPrice')}，差额 {advice.get('gapToFloor')}，"
                "建议上调价格或补充成本依据后再提交。"
            )
        else:
            parts.append(f"高于保底价 {advice.get('floorPrice')}，价格处于可接受区间。")
        lines = basis.get("lines") or []
        if lines:
            worst = min(lines, key=lambda row: dec(row.get("grossMargin")))
            parts.append(
                f"共 {len(lines)} 行明细，毛利率最低的是第 {worst.get('seq')} 行"
                f"（{worst.get('productName')}，{worst.get('grossMargin')}），建议重点复核。"
            )
        if basis.get("validUntil"):
            parts.append(f"有效期至 {basis.get('validUntil')}，过期后需重新出价。")
        return "".join(parts)

    # ================================================================== 询价单识别
    _QTY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(个|件|台|套|只|支|pcs|PCS|Pcs)?")

    async def parse_inquiry(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """询价单文本/OCR 结果 → 结构化明细（AI-025）。

        降级策略：不调用大模型，用「行切分 + 数量正则 + 产品名模糊匹配」
        给出候选行，``degraded = true`` 但依然可用，前端可人工修正。
        """
        payload = dict(payload or {})
        text = str(get(payload, "text") or get(payload, "content") or "").strip()
        if not text:
            raise AppError(ErrorCode.VALIDATION, "询价内容不能为空")
        customer_id = get(payload, "customerId")

        messages = [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": "把下面这段客户询价内容解析成 JSON："
                '{"customerName":字符串,"lines":[{"productName":字符串,"spec":字符串,'
                '"qty":数字,"unitName":字符串,"remark":字符串}]}。'
                "只输出 JSON。\n\n" + text[:4000],
            },
        ]
        plan, degraded, reason = await self._json_or_none(messages)
        lines: list[dict[str, Any]] = []
        if isinstance(plan, Mapping) and plan.get("lines"):
            for item in plan["lines"][:50]:
                if not isinstance(item, Mapping):
                    continue
                lines.append(
                    {
                        "productName": str(get(item, "productName") or "").strip(),
                        "spec": get(item, "spec"),
                        "qty": str(q4(get(item, "qty", 0) or 0)),
                        "unitName": get(item, "unitName"),
                        "remark": get(item, "remark"),
                        "raw": text[:200],
                    }
                )
        else:
            degraded = True
            reason = reason or "大模型不可用，已用规则解析"
            lines = await self._rule_parse(text)

        # 为每行匹配候选物料
        for line in lines:
            line["candidates"] = await self._match_products(
                line.get("productName") or "", line.get("spec"), limit=3
            )
            best = line["candidates"][0] if line["candidates"] else None
            line["matchedProductId"] = best["productId"] if best else None
            line["matchScore"] = best["score"] if best else "0.0000"
            if best and dec(best["score"]) >= Decimal("0.8"):
                quote = await self.pricing.resolve_price(
                    product_id=best["productId"],
                    customer_id=int(customer_id) if customer_id else None,
                    qty=dec(line["qty"]) or Decimal("1"),
                )
                line["suggestPrice"] = quote["price"]
                line["priceSource"] = quote["source"]

        result: dict[str, Any] = {
            "customerName": (plan or {}).get("customerName") if isinstance(plan, Mapping) else None,
            "lines": lines,
            "degraded": degraded,
            "parsedAt": dt.datetime.now().isoformat(timespec="seconds"),
        }
        if reason:
            result["degradedReason"] = reason
        return result

    async def _rule_parse(self, text: str) -> list[dict[str, Any]]:
        """无 AI 时的兜底解析：按换行/分号切分，抽数量与名称。"""
        chunks: list[str] = []
        for raw in re.split(r"[\n\r;；]+", text):
            chunk = raw.strip()
            if not chunk:
                continue
            if len(chunk) > 120:
                chunk = chunk[:120]
            chunks.append(chunk)
        lines: list[dict[str, Any]] = []
        for chunk in chunks[:30]:
            qty = Decimal("0")
            unit = None
            match = None
            for match in self._QTY_RE.finditer(chunk):
                qty = dec(match.group(1))
                unit = match.group(2)
            name = chunk
            if match is not None:
                name = (chunk[: match.start()] + chunk[match.end():]).strip(" ，,、:：-")
            name = re.sub(r"^\d+[).、]\s*", "", name).strip()
            if not name and qty <= 0:
                continue
            lines.append(
                {
                    "productName": name,
                    "spec": None,
                    "qty": str(q4(qty)),
                    "unitName": unit,
                    "remark": "规则解析，请人工确认",
                    "raw": chunk,
                }
            )
        return lines

    # ================================================================== 相似产品
    async def _match_products(
        self, name: str, spec: Any = None, *, limit: int = 3
    ) -> list[dict[str, Any]]:
        """把询价行文本匹配到候选物料（规则解析兜底时也要给客户可选项）。"""
        keyword = " ".join(
            part for part in (str(name or "").strip(), str(spec or "").strip()) if part
        )
        if not keyword:
            return []
        rows = list(
            (
                await self.session.execute(
                    self.products.query().where(Product.status == "ACTIVE").limit(500)
                )
            ).scalars().all()
        )
        scored: list[dict[str, Any]] = []
        for row in rows:
            score, reasons = self._score_product(row, keyword, None)
            if score < 0.35:
                continue
            scored.append(
                {
                    "productId": row.id,
                    "productCode": row.code,
                    "productName": row.name,
                    "spec": row.spec,
                    "unitName": row.unit_name,
                    "score": str(q4(score)),
                    "reasons": reasons,
                }
            )
        scored.sort(key=lambda item: dec(item["score"]), reverse=True)
        return scored[:limit]

    async def similar_products(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """相似产品推荐（AI-026）：文本相似度为主，历史报价/同客户成交加权。

        该能力**不依赖大模型**，所以永不降级；大模型可用时额外给一句推荐理由。
        """
        payload = dict(payload or {})
        keyword = str(get(payload, "keyword") or get(payload, "text") or "").strip()
        product_id = get(payload, "productId")
        category = get(payload, "category")
        limit = max(1, min(int(get(payload, "limit", 5) or 5), 20))

        source: Product | None = None
        if product_id:
            source = await self.products.get_by_id(int(product_id))
            if source is None:
                raise AppError(ErrorCode.NOT_FOUND, "物料不存在")
            keyword = keyword or f"{source.name} {source.spec or ''}"
            category = category or source.category

        stmt = self.products.query().where(Product.status == "ACTIVE")
        if category:
            stmt = stmt.where(Product.category == category)
        rows = list((await self.session.execute(stmt.limit(500))).scalars().all())

        scored: list[dict[str, Any]] = []
        for row in rows:
            if source is not None and row.id == source.id:
                continue
            score, reasons = self._score_product(row, keyword, source)
            if score <= 0:
                continue
            scored.append(
                {
                    "productId": row.id,
                    "productCode": row.code,
                    "productName": row.name,
                    "spec": row.spec,
                    "category": row.category,
                    "unitName": row.unit_name,
                    "standardCost": str(q4(row.standard_cost)),
                    "score": str(q4(score)),
                    "reasons": reasons,
                }
            )
        scored.sort(key=lambda item: dec(item["score"]), reverse=True)
        picked = scored[:limit]

        customer_id = get(payload, "customerId")
        for item in picked:
            history = await self.pricing.history_prices(
                item["productId"],
                customer_id=int(customer_id) if customer_id else None,
                limit=3,
            )
            item["recentPrices"] = [
                {"refPrice": row["refPrice"], "refDate": row.get("refDate"),
                 "customerName": row.get("customerName")}
                for row in history
            ]
        reason_text = ""
        if picked:
            reason_text = await self._narrate_short(picked, keyword)
        return {
            "keyword": keyword,
            "category": category,
            "items": picked,
            "narrative": reason_text,
            "degraded": not bool(reason_text),
        }

    @staticmethod
    def _score_product(
        row: Product, keyword: str, source: Product | None
    ) -> tuple[float, list[str]]:
        reasons: list[str] = []
        name_ratio = SequenceMatcher(None, keyword or "", row.name or "").ratio()
        spec_ratio = SequenceMatcher(None, keyword or "", row.spec or "").ratio()
        code_hit = 1.0 if keyword and keyword.lower() in (row.code or "").lower() else 0.0
        score = 0.45 * name_ratio + 0.2 * spec_ratio + 0.15 * code_hit
        if source is not None:
            if row.category == source.category:
                score += 0.12
                reasons.append("同产品大类")
            if (row.unit_id or 0) == (source.unit_id or 0):
                score += 0.05
                reasons.append("同计量单位")
        if name_ratio >= 0.6:
            reasons.append(f"名称相似度 {name_ratio * 100:.0f}%")
        if code_hit:
            reasons.append("编码包含关键字")
        return min(score, 1.0), reasons

    async def _narrate_short(self, picked: Sequence[Mapping[str, Any]], keyword: str) -> str:
        messages = [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": f"客户询问「{keyword}」。以下是系统检索到的相似历史产品："
                + json.dumps([{k: v for k, v in row.items() if k != "recentPrices"}
                              for row in picked], ensure_ascii=False, default=str)[:3000]
                + "。请用一句话推荐其中最值得报价的一个，并说明理由。",
            },
        ]
        text, degraded, _ = await self._narrate(messages, fallback="")
        if degraded:
            return ""
        return text

    # ================================================================== LLM 调用与降级
    async def _narrate(
        self, messages: Sequence[Mapping[str, Any]], *, fallback: str
    ) -> tuple[str, bool, str | None]:
        try:
            reply = await self.llm.chat(messages, temperature=0.3, max_tokens=600)
            text = (reply.content or "").strip()
            if text:
                return text, False, None
            return fallback, True, "大模型返回空内容"
        except AppError as exc:
            if exc.code in DEGRADABLE:
                return fallback, True, exc.message
            raise
        except Exception as exc:  # noqa: BLE001 - 任何上游异常都不应拖垮报价
            return fallback, True, f"大模型调用失败：{exc.__class__.__name__}"

    async def _json_or_none(
        self, messages: Sequence[Mapping[str, Any]]
    ) -> tuple[Mapping[str, Any] | None, bool, str | None]:
        try:
            plan = await self.llm.chat_json(messages, temperature=0.0)
            return (plan if isinstance(plan, Mapping) else None), False, None
        except AppError as exc:
            if exc.code in DEGRADABLE:
                return None, True, exc.message
            raise
        except Exception as exc:  # noqa: BLE001
            return None, True, f"大模型调用失败：{exc.__class__.__name__}"


__all__ = ["AiQuoteService"]
