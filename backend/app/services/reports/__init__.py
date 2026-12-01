"""报表构建器注册表。

新增报表只需：实现 ``code/name/group/build`` 三件套并在此登记。
"""

from __future__ import annotations

from app.services.reports.common import (
    Column,
    Lookups,
    ReportBuilder,
    ReportContext,
    ReportRequest,
    ReportResult,
    as_bool,
    as_ids,
    as_list,
    bucket_label,
    bucket_start,
    fnum,
    iter_buckets,
    parse_request,
    pct,
    safe_div,
)
from app.services.reports.employee import EmployeePerfReport
from app.services.reports.finance import (
    ApAgingReport,
    ArAgingReport,
    CustomerStatementReport,
    OrderMarginReport,
)
from app.services.reports.production import (
    OutputStatsReport,
    ProdProgressReport,
    WipReport,
    WoSummaryReport,
)
from app.services.reports.quality import DefectAnalysisReport, QualityCostReport
from app.services.reports.stock import InvAgingReport, InvStockReport
from app.services.reports.wage import WageSheetReport

_BUILDERS: tuple[ReportBuilder, ...] = (
    ProdProgressReport(),
    OutputStatsReport(),
    WoSummaryReport(),
    WipReport(),
    DefectAnalysisReport(),
    QualityCostReport(),
    EmployeePerfReport(),
    WageSheetReport(),
    InvStockReport(),
    InvAgingReport(),
    OrderMarginReport(),
    ArAgingReport(),
    ApAgingReport(),
    CustomerStatementReport(),
)

REGISTRY: dict[str, ReportBuilder] = {builder.code: builder for builder in _BUILDERS}


def get_builder(code: str) -> ReportBuilder | None:
    return REGISTRY.get(str(code or "").upper())


def catalog() -> list[dict]:
    return [
        {"code": b.code, "name": b.name, "group": b.group}
        for b in _BUILDERS
    ]


async def run(code: str, ctx: ReportContext) -> ReportResult:
    builder = get_builder(code)
    if builder is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.NOT_FOUND, f"未知报表：{code}", detail={"code": code})
    return await builder.build(ctx)


__all__ = [
    "REGISTRY",
    "Column",
    "Lookups",
    "ReportBuilder",
    "ReportContext",
    "ReportRequest",
    "ReportResult",
    "as_bool",
    "as_ids",
    "as_list",
    "bucket_label",
    "bucket_start",
    "catalog",
    "fnum",
    "get_builder",
    "iter_buckets",
    "parse_request",
    "pct",
    "run",
    "safe_div",
]
