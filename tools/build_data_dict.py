#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 HTML 表结构文档生成 data_dict.json（单一事实来源）。

背景
----
`docs/HSMES_FengMei_SH_MP表结构信息.html` 是唯一权威来源。技能侧
(`skills/fmg-mes-dict/assets/`) 与子代理侧 (`subagents/assets/`) 各存一份
副本，过去没有任何机制保证它们与 HTML 同源。本工具把两份副本从同一份解析
结果生成，并写出 sha256 边车，供 `check_skills.py` 与测试断言。

用法
----
    python3 tools/build_data_dict.py --legacy-html           # 从 HTML 生成 92 表历史字典
    python3 tools/build_data_dict.py --legacy-html --check   # 只校验，不落盘

**线上 153 表字典请用** ``python3 tools/build_data_dict_from_db.py``。本脚本只覆盖
历史 HTML 的 92 表；默认拒绝写入，避免把线上字典降级回 92 表。

输出格式（与历史副本逐字节兼容）
--------------------------------
    [
      {
        "table": "dbo.Basic_CustomFormConfig",
        "comment": "用户表单列配置",
        "columns": [
          {"no": 1, "name": "ID", "type": "bigint", "len": "",
           "scale": "", "pk": true, "identity": false,
           "nullable": false, "default": "", "comment": "ID"}
        ],
        "_has_index_section": false
      }
    ]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.sqlserver_mirror import parse_dictionary  # noqa: E402

DEFAULT_HTML = ROOT / "docs" / "HSMES_FengMei_SH_MP表结构信息.html"
TARGETS = (
    ROOT / "skills" / "fmg-mes-dict" / "assets" / "data_dict.json",
    ROOT / "subagents" / "assets" / "data_dict.json",
)
EXPECTED_TABLES = 92
EXPECTED_COLUMNS = 1869


def build(html: Path) -> list[dict]:
    """把 HTML 表结构解析为 data_dict.json 的等价结构。"""
    tables = parse_dictionary(html)
    payload: list[dict] = []
    for table in tables:
        columns = []
        for column in table.columns:
            columns.append(
                {
                    "no": column.ordinal,
                    "name": column.name,
                    "type": column.sql_type,
                    # 历史副本用 "-1" 表示 MAX，此处保持一致以免破坏消费方。
                    "len": "" if column.length is None else str(column.length),
                    "scale": "" if column.scale is None else str(column.scale),
                    "pk": bool(column.primary_key),
                    "identity": bool(column.identity),
                    "nullable": bool(column.nullable),
                    "default": column.default,
                    "comment": column.description,
                }
            )
        payload.append(
            {
                "table": f"dbo.{table.name}",
                "comment": table.description,
                "columns": columns,
                "_has_index_section": False,
            }
        )
    column_total = sum(len(t["columns"]) for t in payload)
    if len(payload) != EXPECTED_TABLES or column_total != EXPECTED_COLUMNS:
        raise ValueError(
            f"字典规模异常：{len(payload)} 表 / {column_total} 列，"
            f"期望 {EXPECTED_TABLES} / {EXPECTED_COLUMNS}"
        )
    return payload


def render(payload: list[dict]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(target: Path, text: str) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sidecar = target.with_suffix(target.suffix + ".sha256")
    sidecar.write_text(digest + "\n", encoding="utf-8")
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--html", type=Path, default=DEFAULT_HTML)
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    parser.add_argument(
        "--legacy-html",
        action="store_true",
        help="确认用 92 表历史 HTML 覆盖字典（仅离线演练，线上请用 build_data_dict_from_db.py）",
    )
    args = parser.parse_args(argv)
    if not args.legacy_html:
        print("拒绝写入：HTML 字典只有 92 表，线上已 153 表。")
        print("请运行 python tools/build_data_dict_from_db.py [--check]")
        return 2

    payload = build(args.html)
    text = render(payload)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    print(f"解析：{len(payload)} 表 / "
          f"{sum(len(t['columns']) for t in payload)} 列")
    print(f"sha256：{digest}")

    status = 0
    for target in TARGETS:
        rel = target.relative_to(ROOT)
        if args.check:
            if not target.exists():
                print(f"✗ 缺失 {rel}")
                status = 1
            elif target.read_text(encoding="utf-8") != text:
                print(f"✗ 与 HTML 不同源 {rel}")
                status = 1
            else:
                print(f"✓ {rel}")
        else:
            write(target, text)
            print(f"✓ 已写入 {rel} (+ .sha256)")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
