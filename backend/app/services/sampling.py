"""抽样方案与 AQL 判定（QM-003，GB/T 2828.1 / ISO 2859-1）。

设计说明
--------
GB/T 2828.1 的「样本量字码 → 样本量 → Ac/Re」是两张手工表：字码表只有 15 行，
可以原样内置；但主表（16 个样本量 × 40 个 AQL）共 640 格，手工抄录极易出错，
且真实表格里大量单元格是「箭头」而非数值。

因此本模块：

* **字码表**原样内置（`LOT_RANGES` / `SAMPLE_SIZES`）；
* **Ac 值**按 AQL 的统计定义反解 —— AQL 是「接收概率不低于 95% 的质量水平」，
  即取最小的 ``Ac`` 使 ``P(X ≤ Ac | λ = n × AQL%) ≥ 0.95``（泊松近似，与主表在
  常用区间的数值一致，且对 n / AQL 单调，不会出现抄表错误）；
* ``Ac > 21`` 时按标准惯例截断为 21 并打 ``capped`` 标记（标准主表最大为 21，
  再大应改用更大的 AQL 或更小的样本量）。

对外只需要三个东西：`build_plan()`（查表 + 反解，返回一份可落库的抽样计划）、
`judge()`（按 Ac 判定批次）和 `SamplingService`（抽样方案 CRUD 与试算）。
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.quality import Inspection, SamplingPlan
from app.repositories.qc_repo import SamplingPlanRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, as_int, dec, get, q4

#: 一般检验水平（GB/T 2828.1 表 1）
LEVELS = ("I", "II", "III", "AQL", "FULL", "FIXED")
LEVEL_LABELS = {
    "I": "一般检验水平 I（放宽）",
    "II": "一般检验水平 II（默认）",
    "III": "一般检验水平 III（加严）",
    "AQL": "按 AQL 优先（II 水平）",
    "FULL": "全检",
    "FIXED": "固定抽样数",
}
#: 常用 AQL 值（%）
STD_AQLS = (0.65, 1.0, 1.5, 2.5, 4.0, 6.5)
#: 主表可接受的最大判定数
MAX_AC = 21
#: 接收概率下限（AQL 的定义）
ACCEPT_PROBABILITY = 0.95

#: 批量区间 → 三个一般检验水平的样本量字码
LOT_RANGES: tuple[tuple[int, int | None, str, str, str], ...] = (
    (2, 8, "A", "A", "B"),
    (9, 15, "A", "B", "C"),
    (16, 25, "B", "C", "D"),
    (26, 50, "C", "D", "E"),
    (51, 90, "C", "E", "F"),
    (91, 150, "D", "F", "G"),
    (151, 280, "E", "G", "H"),
    (281, 500, "F", "H", "J"),
    (501, 1200, "G", "J", "K"),
    (1201, 3200, "H", "K", "L"),
    (3201, 10000, "J", "L", "M"),
    (10001, 35000, "K", "M", "N"),
    (35001, 150000, "L", "N", "P"),
    (150001, 500000, "M", "P", "Q"),
    (500001, None, "N", "Q", "R"),
)

#: 字码 → 样本量
SAMPLE_SIZES: dict[str, int] = {
    "A": 2, "B": 3, "C": 5, "D": 8, "E": 13, "F": 20, "G": 32, "H": 50,
    "J": 80, "K": 125, "L": 200, "M": 315, "N": 500, "P": 800, "Q": 1250, "R": 2000,
}

LEVEL_LABELS_FULL = {
    **LEVEL_LABELS,
    "NONE": "未设抽样",
}


# --------------------------------------------------------------------------- 数学
def _poisson_cdf(k: int, lam: float) -> float:
    """P(X ≤ k)，泊松分布。"""
    if lam <= 0:
        return 1.0
    term = math.exp(-lam)
    total = term
    for i in range(1, k + 1):
        term *= lam / i
        total += term
    return min(total, 1.0)


def acceptance_number(sample_size: int, aql: float, *, cap: int = MAX_AC) -> tuple[int, bool]:
    """按 AQL 定义反解判定数：返回 ``(Ac, 是否被截断)``。"""
    if sample_size <= 0 or aql <= 0:
        return 0, False
    lam = sample_size * aql / 100.0
    if lam <= 0:
        return 0, False
    # λ 很小时 P(X=0) 已 ≥95%，Ac 直接为 0
    if _poisson_cdf(0, lam) >= ACCEPT_PROBABILITY:
        return 0, False
    for k in range(1, 200):
        if _poisson_cdf(k, lam) >= ACCEPT_PROBABILITY:
            return (k, False) if k <= cap else (cap, True)
    return cap, True


# --------------------------------------------------------------------------- 查表
def code_letter(lot_size: int, level: str = "II") -> str | None:
    """按批量与检验水平取样本量字码；批量 < 2 或全检时返回 ``None``。"""
    level = (level or "II").upper()
    if level in ("FULL", "FIXED") or lot_size < 2:
        return None
    index = {"I": 2, "II": 3, "III": 4}.get(level, 3)
    for row in LOT_RANGES:
        low, high = row[0], row[1]
        if lot_size >= low and (high is None or lot_size <= high):
            return row[index - 1]
    return None


def build_plan(
    lot_size: Any,
    *,
    level: str = "II",
    aql: Any = 1.0,
    fixed_sample_size: int | None = None,
    max_sample_size: int | None = None,
) -> dict:
    """生成一份抽样计划（纯计算，不落库）。

    返回：``{level, levelLabel, aql, codeLetter, sampleSize, ac, re, mode,
    fullInspection, capped, lotSize}``。
    """
    lot = int(dec(lot_size) or 0)
    rate = dec(aql if aql is not None else 1.0)
    if rate < 0:
        raise AppError(ErrorCode.VALIDATION, "AQL 不能为负数", detail={"field": "aql"})
    # AQL 以百分数表达（1.0 表示 1.0%），泊松参数 λ = n × AQL%
    rate = q4(min(rate, Decimal("100")))
    lv = (level or "II").upper()
    if lv not in LEVELS:
        raise AppError(ErrorCode.ENUM_INVALID, f"抽样水平 {level} 不合法", detail={"field": "level"})

    mode = lv
    letter = code_letter(lot, lv)
    full = False
    capped = False

    if lv == "FULL":
        sample_size = max(lot, 0)
        ac, re_ = 0, 1
        full = True
    elif lv == "FIXED":
        sample_size = int(fixed_sample_size or 0)
        if sample_size <= 0:
            raise AppError(
                ErrorCode.VALIDATION,
                "固定抽样数必须大于 0",
                detail={"field": "fixedSampleSize"},
            )
        sample_size = min(sample_size, lot) if lot else sample_size
        ac, capped = acceptance_number(sample_size, float(rate))
        re_ = ac + 1
    else:
        sample_size = SAMPLE_SIZES.get(letter or "", 0)
        if sample_size <= 0:
            # 批量太小（<2）走全检
            sample_size, full = max(lot, 0), True
            ac, re_ = 0, 1
        else:
            if max_sample_size and sample_size > int(max_sample_size):
                sample_size = int(max_sample_size)
            if lot and sample_size >= lot:
                sample_size, full = lot, True
                ac, re_ = 0, 1
            else:
                ac, capped = acceptance_number(sample_size, float(rate))
                re_ = ac + 1

    return {
        "level": lv,
        "levelLabel": LEVEL_LABELS.get(lv),
        "aql": str(rate),
        "codeLetter": letter,
        "sampleSize": int(sample_size),
        "ac": int(ac),
        "re": int(re_),
        "mode": mode,
        "fullInspection": full,
        "capped": capped,
        "lotSize": lot,
    }


def judge(defect_qty: Any, ac: int) -> str:
    """按判定数给出 ``PASS`` / ``FAIL``。"""
    return "PASS" if dec(defect_qty) <= dec(ac) else "FAIL"


def key_item_failed(items: Any) -> bool:
    """检验项里是否有「关键项（CTQ）不合格」。"""
    if not isinstance(items, (list, tuple)):
        return False
    for item in items:
        if not isinstance(item, Mapping):
            continue
        is_key = item.get("isKey") or item.get("is_key")
        result = str(item.get("result") or "").upper()
        if is_key in (1, True, "1", "true", "True") and result in ("FAIL", "NG", "UNQUALIFIED"):
            return True
    return False


# --------------------------------------------------------------------------- 服务
class SamplingService(BaseService):
    """抽样方案维护与试算（QM-003）。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.plans = SamplingPlanRepo(session)

    # ---------------------------------------------------------------- 查询
    async def plan_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.plans.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        for item in items:
            item["levelLabel"] = LEVEL_LABELS.get(item.get("level") or "")
        return page_payload(items, result.total, result.page, result.page_size)

    async def plan_detail(self, plan_id: int) -> dict:
        row = await self.plans.require(plan_id, message="抽样方案不存在")
        data = serialize_row(row)
        data["levelLabel"] = LEVEL_LABELS.get(data.get("level") or "")
        return data

    async def default_plan(self, *, scope: str = "GENERAL", product_id: int | None = None) -> dict | None:
        """取生效中的默认方案：产品专属优先 → 环节专属 → GENERAL 兜底。"""
        scope = (scope or "GENERAL").upper()
        for want_scope, want_product in (
            (scope, product_id),
            (scope, None),
            ("GENERAL", product_id),
            ("GENERAL", None),
        ):
            stmt = select(SamplingPlan).where(
                SamplingPlan.tenant_id == self.tenant_id,
                SamplingPlan.is_deleted == 0,
                SamplingPlan.status == "ACTIVE",
                SamplingPlan.scope == want_scope,
            )
            if want_product:
                stmt = stmt.where(SamplingPlan.product_id == want_product)
            else:
                stmt = stmt.where(SamplingPlan.product_id.is_(None))
            stmt = stmt.order_by(SamplingPlan.is_default.desc(), SamplingPlan.id.asc()).limit(1)
            row = (await self.session.execute(stmt)).scalars().first()
            if row is not None:
                data = serialize_row(row)
                data["levelLabel"] = LEVEL_LABELS.get(data.get("level") or "")
                return data
        return None

    # ---------------------------------------------------------------- 写入
    @transactional
    async def create_plan(self, payload: Mapping[str, Any]) -> dict:
        code = str(get(payload, "code") or "").strip()
        name = str(get(payload, "name") or "").strip()
        if not code or not name:
            raise AppError(ErrorCode.MISSING_PARAM, "方案编码与名称必填")
        exists = await self.plans.find_all(code=code, limit=1)
        if exists:
            raise AppError(ErrorCode.VALIDATION, f"抽样方案编码 {code} 已存在")
        row = SamplingPlan(
            tenant_id=self.tenant_id,
            code=code,
            name=name,
            scope=str(get(payload, "scope") or "GENERAL").upper(),
            level=str(get(payload, "level") or "II").upper(),
            aql=q4(get(payload, "aql") or 1.0),
            aql_critical=q4(get(payload, "aqlCritical")) if get(payload, "aqlCritical") not in (None, "") else None,
            fixed_sample_size=as_int(get(payload, "fixedSampleSize")) if get(payload, "fixedSampleSize") else None,
            max_sample_size=as_int(get(payload, "maxSampleSize")) if get(payload, "maxSampleSize") else None,
            product_id=get(payload, "productId"),
            product_category=get(payload, "productCategory"),
            is_default=1 if get(payload, "isDefault") else 0,
            status=str(get(payload, "status") or "ACTIVE").upper(),
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        if row.level not in LEVELS:
            raise AppError(ErrorCode.ENUM_INVALID, "抽样水平不合法", detail={"field": "level"})
        self.session.add(row)
        await self.session.flush()
        if row.is_default:
            await self._clear_default(row)
        return serialize_row(row)

    @transactional
    async def update_plan(self, plan_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.plans.require(plan_id, message="抽样方案不存在")
        for field, column in (
            ("name", "name"),
            ("scope", "scope"),
            ("productCategory", "product_category"),
            ("note", "note"),
            ("status", "status"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, str(value).upper() if field in ("scope", "status") else value)
        for field, column in (
            ("aql", "aql"),
            ("aqlCritical", "aql_critical"),
        ):
            value = get(payload, field)
            if value not in (None, ""):
                setattr(row, column, q4(value))
        for field, column in (
            ("fixedSampleSize", "fixed_sample_size"),
            ("maxSampleSize", "max_sample_size"),
            ("productId", "product_id"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, as_int(value) if value != "" else None)
        if get(payload, "level") is not None:
            level = str(get(payload, "level")).upper()
            if level not in LEVELS:
                raise AppError(ErrorCode.ENUM_INVALID, "抽样水平不合法", detail={"field": "level"})
            row.level = level
        if get(payload, "isDefault") is not None:
            row.is_default = 1 if get(payload, "isDefault") else 0
            if row.is_default:
                await self._clear_default(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_plan(self, plan_id: int) -> dict:
        row = await self.plans.require(plan_id, message="抽样方案不存在")
        await self.plans.soft_delete(row)
        return {"success": True, "id": plan_id}

    async def _clear_default(self, row: SamplingPlan) -> None:
        stmt = select(SamplingPlan).where(
            SamplingPlan.tenant_id == self.tenant_id,
            SamplingPlan.id != row.id,
            SamplingPlan.is_deleted == 0,
            SamplingPlan.is_default == 1,
            SamplingPlan.scope == row.scope,
        )
        for other in (await self.session.execute(stmt)).scalars().all():
            other.is_default = 0

    # ---------------------------------------------------------------- 试算
    async def preview(self, payload: Mapping[str, Any]) -> dict:
        """按批量试算抽样数，不落库；供前端「抽样试算」面板使用。"""
        lot = get(payload, "lotSize") or get(payload, "lot_size") or 0
        plan_row: dict | None = None
        plan_id = get(payload, "samplingPlanId") or get(payload, "planId")
        if plan_id:
            plan_row = await self.plan_detail(as_int(plan_id, "抽样方案"))
        elif get(payload, "autoPlan") is not False:
            plan_row = await self.default_plan(
                scope=str(get(payload, "scope") or "GENERAL").upper(),
                product_id=get(payload, "productId"),
            )

        level = str(get(payload, "level") or (plan_row or {}).get("level") or "II").upper()
        aql = get(payload, "aql")
        if aql in (None, ""):
            aql = (plan_row or {}).get("aql") or 1.0
        plan = build_plan(
            lot,
            level=level,
            aql=aql,
            fixed_sample_size=as_int(get(payload, "fixedSampleSize") or (plan_row or {}).get("fixedSampleSize") or 0) or None,
            max_sample_size=as_int(get(payload, "maxSampleSize") or (plan_row or {}).get("maxSampleSize") or 0) or None,
        )
        plan["planId"] = (plan_row or {}).get("id")
        plan["planCode"] = (plan_row or {}).get("code")
        plan["planName"] = (plan_row or {}).get("name")
        plan["source"] = "PLAN" if plan_row else "INLINE"
        plan["re"] = plan["ac"] + 1
        return plan

    async def resolve(self, payload: Mapping[str, Any], *, scope: str = "GENERAL") -> dict | None:
        """给检验单用的解析入口：未要求抽样时返回 ``None``。"""
        wanted = bool(
            get(payload, "useSampling")
            or get(payload, "samplingPlanId")
            or get(payload, "samplingLevel")
            or get(payload, "lotSize")
        )
        if not wanted:
            return None
        return await self.preview({**dict(payload), "scope": get(payload, "scope") or scope})


def inspection_sampling_summary(row: Inspection) -> dict:
    """把检验单上的抽样字段整理成前端可直接展示的结构。"""
    return {
        "lotSize": str(dec(row.lot_size)),
        "samplingPlanId": row.sampling_plan_id,
        "samplingLevel": row.sampling_level,
        "samplingLevelLabel": LEVEL_LABELS_FULL.get(row.sampling_level or "", None),
        "aql": str(row.aql) if row.aql is not None else None,
        "sampleSize": row.sample_size,
        "ac": row.ac,
        "re": row.re,
        "judgementSource": row.judgement_source,
        "gateScope": row.gate_scope,
        "keyFailed": bool(row.key_failed),
        "concessionId": row.concession_id,
        "gateOverrideReason": row.gate_override_reason,
    }


__all__ = [
    "LEVELS",
    "LEVEL_LABELS",
    "STD_AQLS",
    "LOT_RANGES",
    "SAMPLE_SIZES",
    "acceptance_number",
    "build_plan",
    "code_letter",
    "inspection_sampling_summary",
    "judge",
    "key_item_failed",
    "SamplingService",
]
