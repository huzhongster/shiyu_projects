#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量灌库 —— 把 ``data/`` 下多个 CSV 逐个交给单文件灌库脚本。

**不重复实现任何字段拼装 / 写库逻辑**：每个文件都调用
``ingest_csv_to_tsdb.main()``，与单文件灌库走完全相同的代码路径
（同样的编码探测、坏行审计、无效值策略、InfluxDB sink 与统计口径）。

典型用法::

    # 默认：按文件名顺序灌入 data/_select*.csv
    set -a && . ./.env && set +a
    python3 mqtt_project/ingest_csv_batch.py

    # 透传单文件脚本的全部参数（--sink / --batch / --limit / --devices ...）
    python3 mqtt_project/ingest_csv_batch.py --sink dry-run --limit 1000
    python3 mqtt_project/ingest_csv_batch.py --sink influx --batch 5000

    # 只灌某几天的文件（glob 相对工程根）
    python3 mqtt_project/ingest_csv_batch.py --pattern 'data/_select*080[2-5]*.csv'

    # 某个文件失败即停止
    python3 mqtt_project/ingest_csv_batch.py --fail-fast

设计要点
--------
* 幂等：同一 series + 同一时间戳为覆盖语义，重跑不会产生重复点。
* 可审计：每个文件的统计写到 ``tmp/ingest_stats_<tag>.json``，
  批量汇总写到 ``tmp/ingest_batch_summary.json``。
* 参数透传：本脚本只识别 ``--pattern`` / ``--fail-fast`` /
  ``--summary-out``，其余参数原样交给 ``ingest_csv_to_tsdb``。
"""

from __future__ import annotations

import argparse
import glob
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ingest_csv_to_tsdb as single                          # noqa: E402
from paths import Paths                                      # noqa: E402
from ts_common import load_json, now_utc8_text, save_json, setup_logging  # noqa: E402

LOG = setup_logging("INFO")

COUNTER_KEYS = ("read", "valid", "written", "skipped", "invalidMarker",
                "duplicate", "badRow", "writeFailed")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = Paths()
    ap = argparse.ArgumentParser(
        description="批量灌库：逐个复用 ingest_csv_to_tsdb 的 CSV → 时序库流程",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--pattern", default=str(p.data / "_select*.csv"),
                    help="源 CSV glob（相对路径按工程根解析）；可被 shell 引号包住")
    ap.add_argument("--fail-fast", action="store_true",
                    help="任一文件返回码非 0 时立即停止")
    ap.add_argument("--summary-out", default=None,
                    help="批量汇总 JSON（默认 tmp/ingest_batch_summary.json）")
    # 其余参数（--sink/--batch/--limit/...）原样透传给单文件脚本
    args, passthrough = ap.parse_known_args(argv)
    args.passthrough = passthrough
    args.project_root = p.root
    return args


def resolve_files(pattern: str, root: Path) -> List[Path]:
    pattern_path = Path(pattern).expanduser()
    if not pattern_path.is_absolute():
        pattern_path = root / pattern_path
    files = [Path(x) for x in glob.glob(str(pattern_path))]
    return sorted(p.resolve() for p in files if p.is_file())


def file_tag(path: Path, index: int) -> str:
    """从 ``..._202611060847_0802.csv`` 取出 ``0802`` 作为统计文件后缀。"""
    tail = path.stem.rsplit("_", 1)[-1].strip()
    return tail or f"part{index:02d}"


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    paths = Paths(args.project_root).ensure()

    files = resolve_files(args.pattern, paths.root)
    if not files:
        LOG.error("没有匹配到文件：%s", args.pattern)
        return 2

    LOG.info("=" * 70)
    LOG.info("批量灌库：%d 个文件", len(files))
    for f in files:
        LOG.info("  · %s", f)
    if args.passthrough:
        LOG.info("透传参数：%s", " ".join(args.passthrough))
    LOG.info("=" * 70)

    results: List[Dict[str, Any]] = []
    totals = {k: 0 for k in COUNTER_KEYS}
    totals["elapsedSeconds"] = 0.0
    failures = 0

    for index, csv_path in enumerate(files, start=1):
        tag = file_tag(csv_path, index)
        stats_path = paths.tmp / f"ingest_stats_{tag}.json"
        ingest_argv = [
            *args.passthrough,
            "--input", str(csv_path),
            # 追加在最后，覆盖透传里可能出现的同名参数
            "--stats-out", str(stats_path),
        ]

        LOG.info("[%d/%d] %s → %s", index, len(files), csv_path.name, stats_path.name)
        rc = single.main(ingest_argv)

        stats = load_json(stats_path, default={}) or {}
        counters = {k: int((stats.get("counters") or {}).get(k, 0) or 0)
                    for k in COUNTER_KEYS}
        elapsed = float((stats.get("performance") or {}).get("elapsedSeconds", 0) or 0)
        for k in COUNTER_KEYS:
            totals[k] += counters[k]
        totals["elapsedSeconds"] += elapsed

        if rc != 0:
            failures += 1
            LOG.warning("  ⚠ %s 返回码 %d（badRow/writeFailed 非 0 或中断）", csv_path.name, rc)

        results.append({
            "file": str(csv_path),
            "tag": tag,
            "returnCode": rc,
            "counters": counters,
            "elapsedSeconds": round(elapsed, 3),
            "statsFile": str(stats_path),
        })

        if rc != 0 and args.fail_fast:
            LOG.error("--fail-fast 生效，停止后续 %d 个文件", len(files) - index)
            break

    summary_out = Path(args.summary_out) if args.summary_out else (
        paths.tmp / "ingest_batch_summary.json")
    summary = {
        "_meta": {
            "generatedBy": "mqtt_project/ingest_csv_batch.py",
            "finishedAt": now_utc8_text(),
            "pattern": args.pattern,
            "fileCount": len(files),
            "processed": len(results),
            "failures": failures,
            "passthroughArgs": args.passthrough,
        },
        "totals": {
            **totals,
            "elapsedSeconds": round(totals["elapsedSeconds"], 3),
        },
        "files": results,
    }
    save_json(summary_out, summary)

    print()
    print("=" * 78)
    print("批量灌库汇总")
    print("=" * 78)
    print(f"  {'文件':<12s} {'读取':>10s} {'有效':>10s} {'写入':>10s} "
          f"{'跳过':>8s} {'坏行':>6s} {'失败':>6s} {'rc':>4s}")
    for r in results:
        c = r["counters"]
        print(f"  {r['tag']:<12s} {c['read']:>10,} {c['valid']:>10,} {c['written']:>10,} "
              f"{c['skipped']:>8,} {c['badRow']:>6,} {c['writeFailed']:>6,} "
              f"{r['returnCode']:>4d}")
    print("-" * 78)
    print(f"  {'合计':<12s} {totals['read']:>10,} {totals['valid']:>10,} "
          f"{totals['written']:>10,} {totals['skipped']:>8,} "
          f"{totals['badRow']:>6,} {totals['writeFailed']:>6,}")
    print(f"  耗时            : {totals['elapsedSeconds']:.2f} 秒")
    print(f"  批量汇总已写入  : {summary_out}")
    print("=" * 78)

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
