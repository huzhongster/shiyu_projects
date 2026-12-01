"""报表查询服务。

职责：
1. 统一解析入参（:func:`parse_request`），交给对应 :class:`ReportBuilder` 构建全量行集；
2. 结果缓存（默认 60 秒；``refresh=1`` 绕过缓存，对应 PRD 的 A09「刷新」）；
3. 统一分页、合计行、KPI、图表、元信息组装，输出前端可直用的 envelope。

设计要点：缓存只存**构建结果**（全量行），分页在缓存之外完成，
因此不同分页参数共享同一份缓存。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any, Mapping

from app.core.errors import AppError, ErrorCode
from app.services.base import BaseService
from app.services.reports import catalog as report_catalog
from app.services.reports import get_builder, parse_request, run as run_report
from app.services.reports.common import ReportContext, ReportRequest, ReportResult

DEFAULT_TTL_SECONDS = 60

#: ``(tenant_id, code, fingerprint) -> (expire_ts, result)``
_CACHE: dict[str, tuple[float, ReportResult]] = {}


def _fingerprint(tenant_id: int, code: str, request: ReportRequest) -> str:
    payload = {
        "tid": tenant_id,
        "code": code,
        "from": request.date_from.isoformat(),
        "to": request.date_to.isoformat(),
        "g": request.granularity,
        "dims": request.dimensions,
        "filters": request.filters,
        "sort": [request.sort_field, request.sort_dir],
        "month": request.month,
    }
    raw = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def clear_cache() -> None:
    _CACHE.clear()


class ReportQueryService(BaseService):
    """报表查询统一入口。"""

    ttl_seconds = DEFAULT_TTL_SECONDS

    # ---- 元信息 ---------------------------------------------------------
    @staticmethod
    def catalog() -> list[dict]:
        return report_catalog()

    def supports(self, code: str) -> bool:
        return get_builder(code) is not None

    # ---- 查询 -----------------------------------------------------------
    async def query(self, code: str, params: Mapping[str, Any] | None = None) -> dict:
        code = str(code or "").upper()
        builder = get_builder(code)
        if builder is None:
            raise AppError(ErrorCode.NOT_FOUND, f"未知报表：{code}", detail={"code": code})

        request = parse_request(params)
        fingerprint = _fingerprint(self.tenant_id, code, request)
        now = dt.datetime.now()
        cache_hit = False
        result = None
        if not request.refresh:
            cached = _CACHE.get(fingerprint)
            if cached and cached[0] > now.timestamp():
                cache_hit = True
                result = cached[1]
        if result is None:
            ctx = ReportContext(self.session, request, entity_name=builder.name)
            result = await run_report(code, ctx)
            _CACHE[fingerprint] = (now.timestamp() + self.ttl_seconds, result)

        return self._envelope(code, builder, request, result, now=now, cache_hit=cache_hit)

    async def export_rows(self, code: str, params: Mapping[str, Any] | None = None) -> dict:
        """导出：返回列定义 + **全量**行（不受分页限制）。"""
        code = str(code or "").upper()
        builder = get_builder(code)
        if builder is None:
            raise AppError(ErrorCode.NOT_FOUND, f"未知报表：{code}", detail={"code": code})
        request = parse_request(params)
        ctx = ReportContext(self.session, request, entity_name=builder.name)
        result = await run_report(code, ctx)
        columns = [column.to_dict() for column in result.columns]
        return {
            "code": code,
            "name": builder.name,
            "columns": columns,
            "header": [column["label"] for column in columns],
            "fields": [column["key"] for column in columns],
            "rows": result.rows,
            "total": len(result.rows),
            "summary": result.summary,
            "generatedAt": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
            "fileName": f"{builder.name}_{dt.date.today().isoformat()}",
        }

    # ---- 组装 -----------------------------------------------------------
    def _envelope(
        self,
        code: str,
        builder,
        request: ReportRequest,
        result: ReportResult,
        *,
        now: dt.datetime,
        cache_hit: bool,
    ) -> dict:
        all_rows = result.rows
        total = len(all_rows)
        page = request.page
        page_size = request.page_size
        start = (page - 1) * page_size
        rows = all_rows[start:start + page_size]

        columns = [column.to_dict() for column in result.columns]
        summable = [column.key for column in result.columns if column.summable]
        totals = {
            key: round(sum(float(row.get(key) or 0) for row in all_rows), 4)
            for key in summable
        }

        meta = dict(result.meta or {})
        meta.update({
            "dateFrom": request.date_from.isoformat(),
            "dateTo": request.date_to.isoformat(),
            "granularity": request.granularity,
            "dimensions": request.dimensions,
            "sort": {"field": request.sort_field, "direction": request.sort_dir},
            "pageSizeOptions": [20, 50, 100, 200],
            "cacheTtlSeconds": self.ttl_seconds,
        })

        return {
            "code": code,
            "name": builder.name,
            "group": builder.group,
            "columns": columns,
            "rows": rows,
            "list": rows,
            "total": total,
            "page": page,
            "pageSize": page_size,
            "pageCount": (total + page_size - 1) // page_size if page_size else 0,
            "totals": totals,
            "summary": result.summary,
            "kpis": result.kpis,
            "chart": result.chart,
            "meta": meta,
            "cacheHit": cache_hit,
            "computedAt": now.isoformat(sep=" ", timespec="seconds"),
            "refreshedAt": None if cache_hit else now.isoformat(sep=" ", timespec="seconds"),
        }


__all__ = ["DEFAULT_TTL_SECONDS", "ReportQueryService", "clear_cache"]
