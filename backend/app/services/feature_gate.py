"""能力开关门禁（F-PLT-003 / BR-PLT-100..104）。

设计要点：
- **默认开**：库里没有开关行 = 未配置 = 视为开启，保证老租户行为不变；
  只有显式写 ``tenant_feature.enabled = 0`` 才真正关闭。
- 有效状态还受 ``expire_at``（到期即失效）与 ``quota/used``（超额即失效）影响。
- 门禁只放在 **API / 服务入口**，不深入纯领域函数，避免阻断内部工具
  （参见 ``tools/admin_grant.py`` 的教训）。
- 关闭高影响能力必须带审批工单号（BR-PLT-103），由 ``SystemService`` 落留痕。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import get_ctx
from app.core.errors import AppError, ErrorCode
from app.models.platform import IndustryMatrix
from app.models.tenant import TenantFeature

#: 能力目录：编码 -> (名称, 分组, 说明, 依赖的能力)
FEATURE_CATALOG: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    # 基础平台
    "USER_ACCOUNT": ("账号数", "平台", "可启用的子账号数量", ()),
    "SMS": ("短信余量", "平台", "验证码/通知短信条数", ()),
    "PRODUCTION": ("生产管理", "业务", "工单、任务、报工", ()),
    "MASTER_DATA": ("基础数据", "业务", "产品、工艺、BOM 等主数据", ()),
    "STOCK": ("库存管理", "业务", "库存流水、盘点、调拨", ()),
    "PURCHASE": ("采购管理", "业务", "采购申请到入库", ()),
    "SALES": ("销售管理", "业务", "订单到发货", ()),
    "QUALITY": ("质量与设备", "业务", "质检、不良、设备点检", ()),
    "REPORT": ("报表看板", "业务", "报表、看板、大屏", ()),
    "CFG": ("自定义配置", "业务", "编号规则、自定义字段、事件", ()),
    "MOBILE": ("移动端", "终端", "移动端入口", ()),
    "PDA": ("PDA 终端", "终端", "PDA 扫码作业", ()),
    "SCREEN": ("车间大屏", "终端", "大屏投放与令牌", ()),
    "OPEN_API": ("开放 API", "平台", "第三方接口访问", ()),
    # 阶段 B 新增：细分能力（可单独关闭，避免为单个客户改代码）
    "MULTI_UNIT": ("多单位换算", "增强", "产品多单位录入与折算", ()),
    "BATCH": ("批次管理", "增强", "批次号追踪", ()),
    "EXPIRY": ("保质期管理", "增强", "有效期/临期预警", ("BATCH",)),
    "SERIAL": ("序列号管理", "增强", "单件序列号追踪", ("BATCH",)),
    "REWORK": ("返工回路", "增强", "工序返工与返工报工", ()),
    "PARALLEL_ROUTE": ("并行/汇合工序", "增强", "工艺路线并行分支与汇合", ()),
    "PAY_DSL": ("计价公式", "增强", "自定义计件公式（AST 白名单）", ()),
    "FORMULA_BOM": ("配方 BOM", "增强", "按配比自动算料", ("PRODUCTION",)),
    "IMPORT_TEMPLATE": ("模板化导入", "增强", "批量导入与校验报告", ()),
    "CONFIG_PACK": ("配置打包", "增强", "配置资产导出/安装", ("CFG",)),
    "TERM_ALIAS": ("术语别名", "增强", "自定义业务术语文案", ("CFG",)),
    # 报价链 AI 能力（AI-023~028）：关闭后报价仍可用规则引擎完成，仅缺解释/解析
    "AI_QUOTE": ("AI 报价", "增强", "AI 报价解释、询价单识别与相似产品推荐", ("SALES",)),
}

def catalog_items() -> list[dict[str, Any]]:
    return [
        {
            "featureCode": code,
            "name": name,
            "group": group,
            "description": desc,
            "dependsOn": list(deps),
        }
        for code, (name, group, desc, deps) in FEATURE_CATALOG.items()
    ]


def normalize_code(code: str | None) -> str:
    value = (code or "").strip().upper()
    if not value:
        raise AppError(ErrorCode.VALIDATION, "功能编码不能为空")
    return value


async def _rows(session: AsyncSession, tenant_id: int | None) -> dict[str, TenantFeature]:
    tid = tenant_id if tenant_id is not None else get_ctx().tenant_id
    if tid is None:
        return {}
    stmt = select(TenantFeature).where(TenantFeature.tenant_id == tid)
    return {
        (row.feature_code or "").strip().upper(): row
        for row in (await session.execute(stmt)).scalars().all()
    }


def lookup(rows: dict[str, TenantFeature], code: str) -> TenantFeature | None:
    """兼容历史数据：``batch_enabled`` / ``BATCH`` 视为同一个开关。"""

    feature = code.strip().upper()
    for candidate in (feature, f"{feature}_ENABLED"):
        row = rows.get(candidate)
        if row is not None:
            return row
    return None


def _effective(row: TenantFeature | None, *, now: dt.datetime | None = None) -> bool:
    if row is None:
        return True  # 未配置 = 默认开启，保持存量行为
    if not row.enabled:
        return False
    moment = now or dt.datetime.now()
    if row.expire_at is not None and row.expire_at <= moment:
        return False
    if row.quota is not None and int(row.quota) > 0 and int(row.used or 0) > int(row.quota):
        return False
    return True


async def is_enabled(
    session: AsyncSession, code: str, *, tenant_id: int | None = None
) -> bool:
    """判断能力是否开启（含依赖链：任一依赖关闭则本能力视为关闭）。"""

    feature = normalize_code(code)
    rows = await _rows(session, tenant_id)
    if not _effective(lookup(rows, feature)):
        return False
    for dep in FEATURE_CATALOG.get(feature, ("", "", "", ()))[3]:
        if not _effective(lookup(rows, dep)):
            return False
    return True


async def require(
    session: AsyncSession,
    code: str,
    *,
    tenant_id: int | None = None,
    message: str | None = None,
) -> None:
    """能力未开启时抛 ``40307``（前端据此显示「功能未开通」引导页）。"""

    if await is_enabled(session, code, tenant_id=tenant_id):
        return
    feature = normalize_code(code)
    name = FEATURE_CATALOG.get(feature, (feature,))[0]
    raise AppError(
        ErrorCode.FEATURE_DISABLED,
        message or f"「{name}」功能未开通，请联系管理员开启",
        detail={"featureCode": feature},
    )


async def effective_map(
    session: AsyncSession, *, tenant_id: int | None = None
) -> dict[str, bool]:
    rows = await _rows(session, tenant_id)
    result: dict[str, bool] = {}
    for code in FEATURE_CATALOG:
        enabled = _effective(lookup(rows, code))
        if enabled:
            for dep in FEATURE_CATALOG[code][3]:
                if not _effective(lookup(rows, dep)):
                    enabled = False
                    break
        result[code] = enabled
    return result


async def matrix_for(session: AsyncSession, industry_code: str) -> list[IndustryMatrix]:
    stmt = select(IndustryMatrix).where(
        IndustryMatrix.industry_code == industry_code
    ).order_by(IndustryMatrix.sort_no.asc(), IndustryMatrix.id.asc())
    return list((await session.execute(stmt)).scalars().all())
