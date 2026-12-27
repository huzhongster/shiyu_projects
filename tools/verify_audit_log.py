#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验防篡改安全审计日志的 HMAC 哈希链和锚点。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", help="审计日志目录（默认 JAC_AUDIT_LOG_DIR）")
    parser.add_argument("--start", help="UTC 起始日 YYYY-MM-DD")
    parser.add_argument("--end", help="UTC 结束日 YYYY-MM-DD")
    parser.add_argument("--key", help="HMAC 密钥（默认 JAC_LOG_HMAC_KEY）")
    args = parser.parse_args()
    if args.dir:
        os.environ["JAC_AUDIT_LOG_DIR"] = args.dir
    if args.key:
        os.environ["JAC_LOG_HMAC_KEY"] = args.key
    from core import audit_log

    day = lambda s: s.replace("-", "") if s else None  # noqa: E731
    result = audit_log.verify(start_day=day(args.start), end_day=day(args.end))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
