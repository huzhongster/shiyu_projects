#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从**线上 SQL Server** 生成两份 ``data_dict.json``（153 表版本）。

`docs/HSMES_FengMei_SH_MP表结构信息.html` 只覆盖 92 张历史表，线上已经导入
153 张表。继续用 HTML 生成字典会让守卫拒绝新表、技能/子代理看不到
`Module_*` / `ANMS_*` / `Pack_TestEOL` 之外的新对象。

本工具：

1. 用 ``tools.audit_db_vs_doc.load_db()`` 读取线上真实表/列/主键/自增/可空；
2. 从**现有**字典里按 ``表名 + 列名`` 合并业务注释（新表没有注释就留空）；
3. 同时写入 ``skills/fmg-mes-dict/assets/`` 与 ``subagents/assets/``，并写 sha256；
4. ``--check`` 只校验，不落盘。

用法::

    python tools/build_data_dict_from_db.py
    python tools/build_data_dict_from_db.py --check

只读：只查询 INFORMATION_SCHEMA / sys 元数据，不写数据库。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "skills" / "_shared") not in sys.path:
    sys.path.insert(0, str(ROOT / "skills" / "_shared"))

TARGETS = (
    ROOT / "skills" / "fmg-mes-dict" / "assets" / "data_dict.json",
    ROOT / "subagents" / "assets" / "data_dict.json",
)
STRING_TYPES = {"varchar", "nvarchar", "char", "nchar", "binary", "varbinary"}
DECIMAL_TYPES = {"decimal", "numeric"}
PRECISION_TYPES = {"datetime2", "datetimeoffset", "time"}


def _old_comments() -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """从现有字典读表/列注释；找不到就返回空映射。"""
    table_comments: dict[str, str] = {}
    column_comments: dict[tuple[str, str], str] = {}
    for target in TARGETS:
        if not target.exists():
            continue
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for table in data:
            raw = str(table.get("table") or "").split(".")[-1]
            if not raw:
                continue
            table_comments[raw] = str(table.get("comment") or "")
            for column in table.get("columns") or []:
                column_comments[(raw, str(column.get("name") or "").lower())] = str(
                    column.get("comment") or ""
                )
        break
    return table_comments, column_comments


def _length(column: Any) -> str:
    kind = str(column.sql_type or "").lower()
    if kind in STRING_TYPES:
        value = column.char_len
    elif kind in DECIMAL_TYPES:
        value = column.precision
    elif kind in PRECISION_TYPES:
        value = column.dt_precision
    else:
        value = None
    if value is None:
        return ""
    return str(value)


def build_payload() -> list[dict[str, Any]]:
    from tools.audit_db_vs_doc import load_db

    table_comments, column_comments = _old_comments()
    live = load_db()
    payload: list[dict[str, Any]] = []
    for table_name in sorted(live):
        columns: list[dict[str, Any]] = []
        for column in sorted(live[table_name].values(), key=lambda item: item.ordinal):
            old_comment = column_comments.get((table_name, column.name.lower()), "")
            default = str(column.default or "")
            if default == "<default>":
                default = ""
            columns.append(
                {
                    "no": column.ordinal,
                    "name": column.name,
                    "type": column.sql_type,
                    "len": _length(column),
                    "scale": (
                        str(column.scale)
                        if str(column.sql_type or "").lower() in DECIMAL_TYPES
                        and column.scale is not None
                        else ""
                    ),
                    "pk": bool(column.primary_key),
                    "identity": bool(column.identity),
                    "nullable": bool(column.nullable),
                    "default": default,
                    "comment": old_comment,
                }
            )
        payload.append(
            {
                "table": f"dbo.{table_name}",
                "comment": table_comments.get(table_name, ""),
                "columns": columns,
                "_has_index_section": False,
            }
        )
    return payload


def render(payload: list[dict[str, Any]]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1) + "\n"


def _write(target: Path, text: str) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target.with_suffix(target.suffix + ".sha256").write_text(digest + "\n", encoding="utf-8")
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从线上 SQL Server 生成 153 表数据字典")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)

    payload = build_payload()
    text = render(payload)
    columns = sum(len(table["columns"]) for table in payload)
    print(f"线上结构：{len(payload)} 表 / {columns} 列")
    print(f"sha256：{hashlib.sha256(text.encode('utf-8')).hexdigest()}")

    status = 0
    for target in TARGETS:
        relative = target.relative_to(ROOT)
        if args.check:
            if not target.exists():
                print(f"✗ 缺失 {relative}")
                status = 1
            elif target.read_text(encoding="utf-8") != text:
                print(f"✗ 与线上结构不同步 {relative}")
                status = 1
            else:
                print(f"✓ {relative}")
        else:
            digest = _write(target, text)
            print(f"✓ 已写入 {relative} (+ .sha256，{digest[:12]}…)")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
