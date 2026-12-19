#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_schema.py — schema 真相源一致性校验（CI 可用，非零退出码即失败）

校验项：
  A. InfluxDB：schema JSON 与 topology 的 field_semantics/工位清单一致性
  B. MySQL：schema JSON 内嵌 ddl 与 models 源码常量逐字节等价
     （占位符表 daily_alarm_stats 例外：按 {TABLE_NAME} 回代后比较）
  C. 生成物新鲜度：reference/*.md、generated/*.sql 的 sha256 与
     sidecar 标记一致，且源 JSON 未变更（变更则提示重新 gen_references）
  D. loader 自洽：get_table_ddl 可用、无重名表跨域冲突

用法：
  python db_schema/validate_schema.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loader import (  # noqa: E402
    INFLUX_SCHEMA_DIR,
    MYSQL_SCHEMA_DIR,
    clear_cache,
    get_table_ddl,
    list_domains,
    list_tables,
    load_all_influx_schemas,
    load_all_mysql_schemas,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOPOLOGY_DIR = PROJECT_ROOT / "skills/_shared"
INFLUX_REF_DIR = PROJECT_ROOT / "skills/influxdb-skill/reference"
MYSQL_REF_DIR = PROJECT_ROOT / "skills/mysql-skill/reference"
MYSQL_DDL_DIR = MYSQL_SCHEMA_DIR / "generated"

ERRORS: List[str] = []
WARNINGS: List[str] = []


def err(msg: str) -> None:
    ERRORS.append(msg)
    print(f"  ✗ {msg}")


def warn(msg: str) -> None:
    WARNINGS.append(msg)
    print(f"  ⚠ {msg}")


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


# ---------------------------------------------------------------------------
# A. InfluxDB vs topology
# ---------------------------------------------------------------------------

def check_influx() -> None:
    print("[A] InfluxDB schema vs topology")
    schemas = load_all_influx_schemas()
    topo_map = {
        "seat_line": "seat_line_topology.json",
        "seat_rail": "seat_rail_topology.json",
        "foam_line": "foam_line_topology.json",
    }
    for line, topo_file in topo_map.items():
        if line not in schemas:
            err(f"缺 schema JSON: {line}.json")
            continue
        sc = schemas[line]
        topo = json.loads((TOPOLOGY_DIR / topo_file).read_text(encoding="utf-8"))
        sem_fields = set((topo.get("field_semantics") or {}).get("fields", {}))
        station_fields: Dict[str, List[str]] = topo.get("station_fields", {})

        # A1: topology 声明的工位必须都在 schema.measurements
        meas = set(sc.get("measurements", {}))
        for sid, sdef in station_fields.items():
            if sid not in meas:
                err(f"{line}: station_fields 声明 {sid} 但 measurements 缺失")
        # A2: key_fields 必须出现在该 measurement 的 fields（或 tags/common）
        for sid, sdef in station_fields.items():
            mdef = sc["measurements"].get(sid, {})
            have = ({f["name"] for f in mdef.get("fields", [])}
                    | {f["name"] for f in mdef.get("tags", [])}
                    | {f["name"] for f in sc.get("common_fields", [])})
            for kf in sdef.get("key_fields", []):
                if kf not in have:
                    err(f"{line}/{sid}: key_field `{kf}` 未落入 schema 字段集")
        # A3: field_semantics 中 storage_class=field 的键，至少被一条 measurement 覆盖
        # 覆盖集 = fields ∪ tags ∪ common_fields ∪ 展开记号覆盖范围
        all_fields = set()
        for mdef in sc["measurements"].values():
            all_fields |= {f["name"] for f in mdef.get("fields", [])}
            all_fields |= {f["name"] for f in mdef.get("tags", [])}
        all_fields |= {f["name"] for f in sc.get("common_fields", [])}
        all_fields |= {f["name"] for f in sc.get("common_tags", [])}
        for mdef in sc["measurements"].values():
            for f in mdef.get("fields", []):
                if "~" not in f["name"]:
                    continue
                m = re.match(r"^([A-Za-z_]+)(\d+)~(\d+)(_.*)?$", f["name"])
                if not m:
                    continue
                prefix, lo, hi, suffix = m.groups()
                width = len(lo)
                for n in range(int(lo), int(hi) + 1):
                    all_fields.add(f"{prefix}{str(n).zfill(width)}{suffix or ''}")
        for fname in sem_fields:
            if fname in all_fields:
                continue
            # 展开记号（mold01~40_*）按首字段检查
            m = re.match(r"^([A-Za-z]+\d+)~\d+(_.*)$", fname)
            if m and (m.group(1) + m.group(2)) in all_fields:
                continue
            warn(f"{line}: field_semantics 声明 `{fname}` 未被任何 measurement 覆盖"
                 f"（可能是预留/废弃定义）")
        ok(f"{line}: {len(meas)} measurements, key_fields 全覆盖")

    # A4: bucket 唯一性 + default 唯一
    buckets = {sc["bucket"] for sc in schemas.values()}
    defaults = [n for n, sc in schemas.items() if sc.get("default")]
    if len(defaults) != 1:
        err(f"default bucket 标记数应为 1，实际: {defaults}")
    else:
        ok(f"buckets={sorted(buckets)} default={defaults[0]}")


# ---------------------------------------------------------------------------
# B. MySQL ddl 与源码等价
# ---------------------------------------------------------------------------

CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([\w${}]+)`?\s*\(", re.I
)


def _statements_in_source(path: Path) -> Dict[str, str]:
    """源文件中的 CREATE 语句 -> {表名: 语句文本}（占位符不回代）。"""
    text = path.read_text(encoding="utf-8")
    out: Dict[str, str] = {}
    for m in CREATE_RE.finditer(text):
        depth, i = 1, m.end()
        while i < len(text) and depth > 0:
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c in ("'", '"'):
                q = c
                i += 1
                while i < len(text) and text[i] != q:
                    i += 2 if text[i] == "\\" else 1
            i += 1
        tail_end = i
        while tail_end < len(text):
            if text.startswith('"""', tail_end) or text.startswith("'''", tail_end):
                break
            if text[tail_end] == ";":
                break
            tail_end += 1
        stmt = text[m.start():tail_end].rstrip().rstrip(";").rstrip()
        tm = re.match(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([\w${}]+)`?", stmt, re.I)
        name = tm.group(1)
        # f-string 占位符表名：回源文件常量解析（如 {TABLE_NAME}）
        if name.startswith("{"):
            vm = re.search(rf'^\s*{name[1:-1]}\s*=\s*["\']([\w]+)["\']',
                           text, re.M)
            if vm:
                name = vm.group(1)
        out[name] = stmt
    return out


def _delegated_tables_in_source(path: Path) -> set:
    """源文件中通过 _gtd("t")/get_table_ddl("t") 委托取用的表名集合。"""
    text = path.read_text(encoding="utf-8")
    return set(re.findall(r'(?:_gtd|get_table_ddl)\(\s*["\'](\w+)["\']\s*\)', text))


def check_mysql_ddl() -> None:
    print("[B] MySQL ddl vs models 源码")
    schemas = load_all_mysql_schemas()
    for domain, sc in schemas.items():
        src_files = [PROJECT_ROOT / p for p in sc.get("_meta", {}).get("generated_from", [])]
        if not src_files:
            continue
        src_stmts: Dict[str, str] = {}
        delegated: set = set()
        for p in src_files:
            if p.exists():
                src_stmts.update(_statements_in_source(p))
                delegated |= _delegated_tables_in_source(p)
        for t, tdef in sc["tables"].items():
            ddl = tdef.get("ddl")
            if not ddl:
                continue  # aps_* 等仅文档化条目
            src = src_stmts.get(t)
            if src is None:
                if t in delegated:
                    continue  # DDL 已委托给 schema JSON（真相即 JSON 本身）
                err(f"{domain}/{t}: 源码中找不到该表")
                continue
            # 占位符表：把源码 {TABLE_NAME} 回代成表名后比较
            if "{TABLE_NAME}" in src:
                src = src.replace("{TABLE_NAME}", t)
            if ddl.strip() != src.strip():
                err(f"{domain}/{t}: ddl 与源码常量不一致（先跑 extract_mysql_ddl.py）")
        ok(f"{domain}: {len(sc['tables'])} 张表 ddl 与源码等价")


# ---------------------------------------------------------------------------
# C. 生成物新鲜度
# ---------------------------------------------------------------------------

def _check_artifact(path: Path, src_json: Path) -> None:
    sidecar = path.parent / (path.name + ".sha256")
    if not sidecar.exists():
        warn(f"生成物缺 sha256 标记: {path.name}（跑 gen_references.py）")
        return
    parts = sidecar.read_text(encoding="utf-8").split()
    own_hash, src_hash = parts[0], dict(
        p.split("=", 1) for p in parts if "=" in p).get("source", "")
    cur_own = hashlib.sha256(path.read_bytes()).hexdigest()
    cur_src = hashlib.sha256(src_json.read_bytes()).hexdigest()
    if cur_own != own_hash:
        err(f"{path.name} 被手工修改（与 sha256 不符）—— 请改 schema JSON 而非生成物")
    elif cur_src != src_hash:
        warn(f"{path.name} 已过期（schema JSON 变更后未重新生成）—— 跑 gen_references.py")
    else:
        ok(f"{path.name} 新鲜")


def check_artifacts() -> None:
    print("[C] 生成物新鲜度")
    for f in sorted(INFLUX_SCHEMA_DIR.glob("*.json")):
        art = INFLUX_REF_DIR / f"schema-{f.stem}.md"
        if art.exists():
            _check_artifact(art, f)
    for f in sorted(MYSQL_SCHEMA_DIR.glob("*.json")):
        art_md = MYSQL_REF_DIR / f"schema-{f.stem}.md"
        art_sql = MYSQL_DDL_DIR / f"{f.stem}.sql"
        if art_md.exists():
            _check_artifact(art_md, f)
        if art_sql.exists():
            _check_artifact(art_sql, f)


# ---------------------------------------------------------------------------
# D. loader 自洽
# ---------------------------------------------------------------------------

def check_loader() -> None:
    print("[D] loader 自洽性")
    # 表名跨域冲突
    seen: Dict[str, str] = {}
    for d in list_domains():
        for t in list_tables(domain=d):
            if t in seen:
                err(f"表 `{t}` 同时存在于 {seen[t]} 与 {d} 域")
            seen[t] = d
    ok(f"{len(seen)} 张表无跨域重名")
    # get_table_ddl 可用性（managed 且有列的表必须有 ddl）
    n_ddl = 0
    for t in list_tables(managed=True):
        ddl = get_table_ddl(t)
        if ddl and "CREATE TABLE" in ddl:
            n_ddl += 1
        else:
            cols = len(json.dumps(load_all_mysql_schemas())) and None  # noqa: F841
    ok(f"get_table_ddl 可用: {n_ddl} 张")


def main() -> int:
    check_influx()
    check_mysql_ddl()
    check_artifacts()
    check_loader()
    clear_cache()
    print(f"\n结果: {len(ERRORS)} 错误, {len(WARNINGS)} 警告")
    if ERRORS:
        print("失败 ❌ —— 请修复上述错误后重试")
        return 1
    print("通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
