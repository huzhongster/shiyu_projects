#!/usr/bin/env python3
"""供应商多维画像计算 CLI（读 ODS 表 + MES 交付表，输出 JSON/CSV，可选落库）。

用法示例：
  python3 profile_compute.py --snapshot 2026-12-25 --days 28
  python3 profile_compute.py --snapshot 2026-12-25 --check-sources --dump-events
  python3 profile_compute.py --supplier-code HW00123 --json-stdout
  python3 profile_compute.py --snapshot 2026-12-25 --persist
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from profile.config import DEFAULT_WEIGHTS_PATH, load_weights, ProfileConfigError  # noqa: E402
from profile.engine import compute_profile  # noqa: E402
from profile.persist import persist_profile  # noqa: E402
from profile.report import write_outputs  # noqa: E402
from profile.sources import load_sources  # noqa: E402
from src.config import ConfigError, load_config  # noqa: E402
from src.db import connect  # noqa: E402

logger = logging.getLogger("upstream_etl.profile")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="供应商多维画像计算（读 upstream_etl ODS 表，只读）")
    p.add_argument("--snapshot", help="快照日期 YYYY-MM-DD，默认今天")
    p.add_argument("--days", type=int, default=None, help="窗口天数，默认取权重配置 window.snapshot_days(28)")
    p.add_argument("--supplier-code", action="append", default=[], help="只算指定供应商（可重复或逗号分隔）")
    p.add_argument("--env", default=None, help="环境名（读取 .env.<env> / .env）")
    p.add_argument("--schema", default=None, help="ODS 表 schema，默认取 src.config")
    p.add_argument("--mes-schema", default=None,
                   help="MES 交付表 schema，默认取 JAC_ETL_DB_MES_SCHEMA（默认 jac_paint_mes）")
    p.add_argument("--weights", default=None, help=f"权重配置路径，默认 {DEFAULT_WEIGHTS_PATH}")
    p.add_argument("--out", default=None, help="输出目录，默认 <upstream_etl>/out/profile")
    p.add_argument("--dump-events", action="store_true", help="额外输出变更/索赔事件明细 CSV")
    p.add_argument("--check-sources", action="store_true", help="额外输出数据源诊断 JSON")
    p.add_argument("--json-stdout", action="store_true", help="把报告 JSON 打印到标准输出")
    p.add_argument("--persist", action="store_true",
                   help="把五维画像结果原子写入 jac_supplier_profile_snapshot（覆盖当日快照）")
    return p.parse_args(argv)


def _split_codes(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values or []:
        for part in str(v).split(","):
            if part.strip():
                out.append(part.strip())
    return out


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args = parse_args(argv)

    try:
        weights = load_weights(args.weights)
    except ProfileConfigError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    snapshot = dt.date.fromisoformat(args.snapshot) if args.snapshot else dt.date.today()
    days = args.days if args.days is not None else int((weights.get("window") or {}).get("snapshot_days") or 28)
    if days <= 0:
        print("[错误] --days 必须大于 0", file=sys.stderr)
        return 2
    end = snapshot
    start = snapshot - dt.timedelta(days=days - 1)

    try:
        cfg = load_config(env=args.env)
        params = cfg.db_params()
    except ConfigError as exc:
        print(f"[错误] 数据库配置不可用：{exc}", file=sys.stderr)
        return 2
    schema = args.schema or params.get("schema") or cfg.schema
    mes_schema = args.mes_schema or getattr(cfg, "mes_schema", None) or "jac_paint_mes"
    delivery_table = (weights.get("profile", {}).get("delivery", {}) or {}).get("table") or "mes_supplier_delivery"
    limits = (weights.get("profile", {}).get("limits") or {})

    logger.info("[画像] snapshot=%s window=%s~%s days=%d schema=%s mes_schema=%s",
                snapshot, start, end, days, schema, mes_schema)

    try:
        conn = connect(params)
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 数据库连接失败：{str(exc)[:300]}", file=sys.stderr)
        return 1

    supplier_filter = _split_codes(args.supplier_code)
    try:
        with conn.cursor() as cur:
            sources = load_sources(
                cur, schema=schema, start=start.isoformat(), end=end.isoformat(),
                delivery_schema=mes_schema, delivery_table=delivery_table, limits=limits,
            )
        # 结束只读事务，避免画像计算期间连接长时间持有事务快照
        conn.commit()

        result = compute_profile(
            sources, weights, snapshot=snapshot, start=start, end=end,
            supplier_filter=supplier_filter,
        )
        out_dir = Path(args.out) if args.out else ROOT_DIR / "out" / "profile"
        paths = write_outputs(result, out_dir, dump_events=args.dump_events, check_sources=args.check_sources)

        report = result["report"]
        for w in report["warnings"]:
            logger.warning("[告警] %s: %s", w["code"], w["message"])
        logger.info("[画像] 供应商数=%d 输出=%s", report["supplier_count"], paths)
        if args.persist:
            try:
                summary = persist_profile(
                    conn, result, schema=schema, snapshot=snapshot,
                    supplier_filter=supplier_filter,
                )
                logger.info("[画像落库] %s", summary)
            except Exception as exc:  # noqa: BLE001
                logger.error("[画像落库失败] %s", exc)
                print(f"[错误] 画像落库失败：{exc}", file=sys.stderr)
                return 1
        if args.json_stdout:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
