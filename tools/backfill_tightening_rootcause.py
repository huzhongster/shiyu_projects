#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/backfill_tightening_rootcause.py —— 拧紧根因分析队列预热/运维脚本。

用法（显式指定环境，与其他工具一致）::

    JAC_ENV=test /root/anaconda3/bin/python tools/backfill_tightening_rootcause.py --enqueue
    JAC_ENV=test /root/anaconda3/bin/python tools/backfill_tightening_rootcause.py --status
    JAC_ENV=test /root/anaconda3/bin/python tools/backfill_tightening_rootcause.py --run 5

``--enqueue`` 把所有 active 拧紧异常幂等加入后台队列；``--run [N]`` 同步消费
（使用真实 LLM，供演示预热/排障）；``--status`` 查看队列统计与未完成项。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="拧紧判异根因分析后台队列预热工具")
    parser.add_argument("--enqueue", action="store_true", help="把所有 active 异常幂等加入队列")
    parser.add_argument("--status", action="store_true", help="查看队列统计与未完成项")
    parser.add_argument("--run", nargs="?", const=1, type=int, default=0,
                        help="同步消费最多 N 条任务（默认 1；会调用真实 LLM）")
    parser.add_argument("--limit", type=int, default=200, help="--enqueue 最大扫描异常数，默认 200")
    args = parser.parse_args()

    from services import tightening_rootcause_worker as worker

    out: dict = {}
    if args.enqueue or (not args.status and not args.run):
        out["backfill"] = worker.backfill_active(limit=max(1, args.limit))
    if args.run:
        rounds = []
        for _ in range(max(1, args.run)):
            res = worker.process_pending(limit=1)
            rounds.append(res)
            if not res.get("processed"):
                break
        out["run"] = {
            "rounds": len(rounds),
            "processed": sum(int(r.get("processed") or 0) for r in rounds),
            "ready": sum(int(r.get("ready") or 0) for r in rounds),
            "failed": sum(int(r.get("failed") or 0) for r in rounds),
            "details": [d for r in rounds for d in (r.get("details") or [])],
        }
    if args.status or not args.run:
        out["queue"] = worker.queue_stats()
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
