#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_references.py — 由 schema JSON 生成人读参考文档与 .sql DDL

产物（全部为生成物，勿手工编辑；改 schema JSON 后重跑本脚本）：
  skills/influxdb-skill/reference/schema-{line}.md     各产线数据字典
  skills/mysql-skill/reference/schema-{domain}.md      各业务域表结构文档
  skills/mysql-skill/schema/generated/{domain}.sql     建表 DDL（与源码常量逐字节等价）
  skills/*/schema/_README.md                            目录说明
  <产物>.sha256                                          新鲜度标记（validate_schema 用）

用法（项目根目录执行）：
  python db_schema/gen_references.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loader import (  # noqa: E402
    INFLUX_SCHEMA_DIR,
    MYSQL_DDL_DIR,
    MYSQL_SCHEMA_DIR,
    clear_cache,
    load_all_influx_schemas,
    load_all_mysql_schemas,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INFLUX_REF_DIR = PROJECT_ROOT / "skills/influxdb-skill/reference"
MYSQL_REF_DIR = PROJECT_ROOT / "skills/mysql-skill/reference"

STAMP_NOTE = "<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->"


# ---------------------------------------------------------------------------
# 公共
# ---------------------------------------------------------------------------

def _write(path: Path, text: str, source: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    src_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    own_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    (path.parent / (path.name + ".sha256")).write_text(
        f"{own_hash}  source={src_hash}  "
        f"generated={datetime.now().isoformat(timespec='seconds')}\n",
        encoding="utf-8",
    )


def _cell(v: Any) -> str:
    if v is None or v == "" or v == []:
        return "-"
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    s = str(v).replace("|", "\\|").replace("\n", " ")
    return s


def _field_table(fields: List[Dict[str, Any]], with_class: bool = False,
                  hide_unit: bool = False) -> str:
    head = "| 字段 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |"
    if hide_unit:
        head = "| 字段 | 类型 | 语义 | 聚合 | 含义/备注 |"
    if with_class:
        head = "| 字段 | 类别 | 类型 | 单位 | 语义 | 聚合 | 含义/备注 |"
    sep = "|" + "---|" * (head.count("|") - 1)
    rows = [head, sep]
    for f in fields:
        note = f.get("meaning") or f.get("note") or "-"
        if f.get("example"):
            note += f"（例: {f['example']}）"
        if f.get("expands_to"):
            note += f"；展开: {f['expands_to']}"
        if with_class:
            rows.append(
                f"| `{f['name']}` | {f.get('storage_class', 'field')} "
                f"| {_cell(f.get('type'))} | {_cell(f.get('unit'))} "
                f"| {_cell(f.get('semantics'))} | {_cell(f.get('aggregation'))} "
                f"| {_cell(note)} |"
            )
        elif hide_unit:
            rows.append(
                f"| `{f['name']}` | {_cell(f.get('type'))} "
                f"| {_cell(f.get('semantics'))} | {_cell(f.get('aggregation'))} "
                f"| {_cell(note)} |"
            )
        else:
            rows.append(
                f"| `{f['name']}` | {_cell(f.get('type'))} | {_cell(f.get('unit'))} "
                f"| {_cell(f.get('semantics'))} | {_cell(f.get('aggregation'))} "
                f"| {_cell(note)} |"
            )
    return "\n".join(rows) + "\n"


# ---------------------------------------------------------------------------
# InfluxDB 数据字典
# ---------------------------------------------------------------------------

def gen_influx_doc(line: str, sc: Dict[str, Any]) -> str:
    out: List[str] = [
        STAMP_NOTE,
        f"# {line} 产线 InfluxDB 数据字典",
        "",
        f"- **Bucket**: `{sc['bucket']}`　**保留期**: {sc.get('retention_days')} 天"
        f"　{'（默认 bucket）' if sc.get('default') else ''}",
        f"- **别名**: {', '.join(sc.get('aliases') or []) or '-'}",
        f"- **说明**: {sc.get('description', '')}",
        f"- **measurement 建模**: {sc.get('measurement_model', '')}",
        "",
    ]
    if sc.get("common_fields"):
        out += ["## 通用字段（全 measurement 共有）", "",
                _field_table(sc["common_fields"]), ""]
    out += ["## measurement 一览", "",
            "| measurement | 名称 | 类型 | MQTT topic |", "|---|---|---|---|"]
    for m, d in sc.get("measurements", {}).items():
        out.append(f"| `{m}` | {d.get('name', '')} | {d.get('type') or '-'} "
                   f"| `{d.get('mqtt_topic') or '-'}` |")
    out.append("")
    for m, d in sc.get("measurements", {}).items():
        out += [f"## {m} — {d.get('name', '')}", ""]
        flow = ""
        if d.get("upstream"):
            flow += f"上游: {', '.join(d['upstream'])}　"
        if d.get("downstream"):
            flow += f"下游: {', '.join(d['downstream'])}"
        if flow:
            out += [flow, ""]
        out += ["### tags", "", _field_table(d.get("tags", []), hide_unit=True)]
        out += ["### fields", "", _field_table(d.get("fields", []))]
    fs = sc.get("field_semantics") or {}
    if fs:
        out += ["## 字段语义约定（field_semantics）", "",
                "| 字段 | storage_class | semantics | aggregation | 单位 | 备注 |",
                "|---|---|---|---|---|---|"]
        for name, sem in fs.items():
            out.append(
                f"| `{name}` | {_cell(sem.get('storage_class'))} "
                f"| {_cell(sem.get('semantics'))} | {_cell(sem.get('aggregation'))} "
                f"| {_cell(sem.get('unit'))} | {_cell(sem.get('note'))} |")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# MySQL 表结构文档
# ---------------------------------------------------------------------------

def _key_label(col: Dict[str, Any]) -> str:
    return {"PRI": "🔴PRI", "UNI": "🟡UNI"}.get(col.get("key", ""), "")


def gen_mysql_doc(domain: str, sc: Dict[str, Any]) -> str:
    out: List[str] = [
        STAMP_NOTE,
        f"# MySQL `{domain}` 域表结构",
        "",
        f"- **引擎**: {sc.get('engine', 'mysql')}　**表数**: {len(sc.get('tables', {}))}",
        f"- **说明**: {sc.get('description', '')}",
        "",
        "## 表清单",
        "",
        "| 表 | 说明 | 列数 | 索引 | 管理 |",
        "|---|---|---|---|---|",
    ]
    for t, tdef in sc.get("tables", {}).items():
        idx_n = len(tdef.get("indexes", []))
        out.append(f"| [`{t}`](#{t}) | {_cell(tdef.get('comment'))} "
                   f"| {len(tdef.get('columns', []))} | {idx_n} "
                   f"| {'✅' if tdef.get('managed', True) else '❌仅文档'} |")
    out.append("")
    for t, tdef in sc.get("tables", {}).items():
        out += [f"## {t}", ""]
        if tdef.get("comment"):
            out.append(f"> {tdef['comment']}")
        if tdef.get("note"):
            out.append(f"> ⚠️ {tdef['note']}")
        out.append("")
        cols = tdef.get("columns", [])
        if not cols:
            out += ["（结构动态生成，无固定列。详见 note）", ""]
            continue
        out += ["| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |",
                 "|---|---|---|---|---|---|---|"]
        for c in cols:
            out.append(
                f"| `{c['name']}` | {c['type']} | {'✓' if c.get('nullable') else '✗'} "
                f"| {_key_label(c)} | {_cell(c.get('default'))} "
                f"| {_cell((c.get('extra') or '') + (' auto_increment' if c.get('auto_increment') else ''))} "
                f"| {_cell(c.get('comment'))} |")
        out.append("")
        for idx in tdef.get("indexes", []):
            uniq = "UNIQUE " if idx.get("unique") else ""
            out.append(f"- 索引 `{idx.get('name')}`: {uniq}({', '.join(idx['columns'])})")
        for fk in tdef.get("foreign_keys", []) or []:
            out.append(f"- 外键 `{fk['column']}` → `{fk['ref_table']}.`{fk['ref_column']}`"
                       + (f" ON DELETE {fk['on_delete']}" if fk.get("on_delete") else ""))
        out.append("")
    return "\n".join(out)


def gen_mysql_sql(domain: str, sc: Dict[str, Any]) -> str:
    parts = [
        f"-- 生成物：{domain} 域建表 DDL（与 models 源码常量逐字节等价）",
        f"-- 来源: {', '.join(sc.get('_meta', {}).get('generated_from', []))}",
        f"-- 生成时间: {datetime.now().isoformat(timespec='seconds')}",
        "",
    ]
    for t, tdef in sc.get("tables", {}).items():
        ddl = tdef.get("ddl")
        if not ddl:
            continue
        parts += [f"-- ==== {t} ====", ddl.strip().rstrip(";") + ";", ""]
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# README
# ---------------------------------------------------------------------------

def _influx_readme() -> str:
    parts = [
        "<!-- 生成物说明（可安全编辑本文件） -->\n",
        "# InfluxDB schema 真相源目录\n\n",
        "本目录存放各产线时序库 schema 的 **JSON 真相源**，"
        "是运行时与文档的共同来源。\n\n## 文件\n\n",
    ]
    for name, sc in sorted(load_all_influx_schemas().items()):
        meas = sc.get("measurements", {})
        ids = ", ".join(sorted(meas)[:6]) + (" …" if len(meas) > 6 else "")
        parts.append(
            f"- `{name}.json` — {sc.get('description', '')}"
            f"（{sc['bucket']}，{len(meas)} measurements: {ids}）\n"
        )
    parts.append("""
## 新产线接入

`python db_schema/onboard_line.py influx --line NAME --bucket BUCKET`
直连在线 InfluxDB 自省生成新 JSON（详见 ONBOARDING.md）。

## 维护方式

1. **改结构**：直接编辑对应 JSON（字段含义/备注可直接增补），然后运行
   `python db_schema/gen_references.py` 重新生成 reference/ 下的人读文档。
2. **批量重提取**（topology/md 变更后）：
   `python db_schema/extract_influx_schema.py`
   ⚠️ 会以拓扑+md 为权威覆盖手工增补的 meaning，请先确认 diff。
3. **校验一致性**：`python db_schema/validate_schema.py`

## 运行时加载

```python
import sys; sys.path.insert(0, 'skills/_shared')
from db_schema import load_influx_schema, get_measurement_fields, resolve_bucket
```
""")
    return "".join(parts)


def _mysql_readme() -> str:
    parts = [
        "<!-- 生成物说明（可安全编辑本文件） -->\n",
        "# MySQL schema 真相源目录\n\n",
        "本目录存放各业务域表结构的 **JSON 真相源**，"
        "内嵌与 models 源码常量逐字节等价的 DDL。\n\n## 文件（域）\n\n",
    ]
    for domain, sc in sorted(load_all_mysql_schemas().items()):
        tables = sc.get("tables", {})
        parts.append(
            f"- `{domain}.json` {sc.get('description', '')}（{len(tables)} 表）\n"
        )
    parts.append("""
## 新业务域接入

`python db_schema/onboard_line.py mysql --domain NAME --db DATABASE`
在线自省新库（或 --files models.py 解析源码），详见 ONBOARDING.md。

## 维护方式

1. **改表结构**：改 models 源码 DDL 后运行
   `python db_schema/extract_mysql_ddl.py` 重新提取，再运行
   `python db_schema/gen_references.py` 生成 reference/ 文档与 generated/*.sql。
2. **运行时取 DDL**：
   ```python
   from db_schema import get_table_ddl, get_table_columns
   cursor.execute(get_table_ddl('users'))
   ```
3. **校验**：`python db_schema/validate_schema.py`

## generated/

`generated/{domain}.sql` 为人读/DBA 用建表脚本（生成物，勿手工编辑）。
""")
    return "".join(parts)


def gen_readme() -> None:
    (INFLUX_SCHEMA_DIR / "_README.md").write_text(
        _influx_readme(), encoding="utf-8")
    (MYSQL_SCHEMA_DIR / "_README.md").write_text(
        _mysql_readme(), encoding="utf-8")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    influx = load_all_influx_schemas()
    for line, sc in influx.items():
        _write(INFLUX_REF_DIR / f"schema-{line}.md",
               gen_influx_doc(line, sc), INFLUX_SCHEMA_DIR / f"{line}.json")
        print(f"[OK] influx reference: schema-{line}.md")

    mysql = load_all_mysql_schemas()
    for domain, sc in mysql.items():
        src = MYSQL_SCHEMA_DIR / f"{domain}.json"
        _write(MYSQL_REF_DIR / f"schema-{domain}.md", gen_mysql_doc(domain, sc), src)
        print(f"[OK] mysql reference: schema-{domain}.md")
        _write(MYSQL_DDL_DIR / f"{domain}.sql", gen_mysql_sql(domain, sc), src)
        print(f"[OK] mysql ddl: generated/{domain}.sql")

    gen_readme()
    clear_cache()
    print("[OK] _README.md x2")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
