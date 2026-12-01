"""报表引擎冒烟自检。

用法::

    python -m tools.check_reports                 # 全部报表
    python -m tools.check_reports PROD_PROGRESS   # 指定报表
    python -m tools.check_reports --days 30       # 调整默认时间窗口

对每张报表执行一次 ``ReportQueryService.query``，打印行数、KPI、图表与耗时，
用于快速发现 SQL/字段错误（不修改任何数据）。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import time

from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import session_scope
from app.services.report_query import ReportQueryService, clear_cache
from app.services.reports import catalog


async def check(codes: list[str], days: int) -> int:
    today = dt.date.today()
    params = {
        "dateFrom": (today - dt.timedelta(days=days)).isoformat(),
        "dateTo": today.isoformat(),
        "page": 1,
        "pageSize": 20,
        "refresh": 1,
    }
    failures = 0
    async with session_scope() as session:
        service = ReportQueryService(session)
        for item in catalog():
            code = item["code"]
            if codes and code not in codes:
                continue
            started = time.perf_counter()
            try:
                payload = await service.query(code, params)
            except Exception as exc:  # noqa: BLE001 - 自检脚本
                failures += 1
                print(f"  ✗ {code:<18} {type(exc).__name__}: {exc}")
                continue
            cost = (time.perf_counter() - started) * 1000
            kpis = ", ".join(f"{k['label']}={k['value']}{k.get('unit') or ''}"
                             for k in payload["kpis"][:4])
            print(f"  ✓ {code:<18} rows={payload['total']:<5} cols={len(payload['columns']):<3} "
                  f"{cost:6.0f}ms  {kpis}")
            if payload["chart"]:
                series = payload["chart"].get("series") or []
                print(f"    chart: {payload['chart'].get('type')} "
                      f"{len(payload['chart'].get('categories') or [])} 类目 / {len(series)} 序列")
    return failures


async def main_async(args) -> int:
    ctx = RequestContext(tenant_id=1, user_id=1, is_admin=True, permissions={"report:view"})
    token = set_ctx(ctx)
    clear_cache()
    try:
        failures = await check(args.codes, args.days)
    finally:
        reset_ctx(token)
    print("\n全部通过" if not failures else f"\n{failures} 张报表失败")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="报表引擎冒烟自检")
    parser.add_argument("codes", nargs="*", help="报表代码，缺省为全部")
    parser.add_argument("--days", type=int, default=60, help="回溯天数，默认 60")
    args = parser.parse_args()
    args.codes = [code.upper() for code in args.codes]
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
