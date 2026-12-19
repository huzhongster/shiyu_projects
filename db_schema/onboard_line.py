#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""onboard_line.py — 新业务线一键接入工具
========================================

迁移本代码到新业务（新 bucket / 新 topic / 新 MySQL 库表）时，
用本工具一键生成 skills 目录下的 schema JSON + 参考文档：

  ┌─ InfluxDB（时序库）────────────────────────────────────────┐
  │ ① 在线自省：直连 InfluxDB，自动发现 bucket 里的              │
  │    measurement / tag / field 及类型，产出 {line}.json        │
  │    （字段含义/语义留占位，后续人补）                          │
  └─────────────────────────────────────────────────────────────┘
  python db_schema/onboard_line.py influx \\
      --line door_line --bucket door_line_data \\
      --aliases door,车门线 --description "车门装配产线" \\
      --topic-prefix factory2/door

  ┌─ MySQL（业务库）────────────────────────────────────────────┐
  │ ②a 在线自省：连上新业务的 MySQL，SHOW CREATE TABLE           │
  │     逐字节提取 DDL + information_schema 列注释                │
  │ ②b 解析 models：新业务已写好 Python models 文件时直接解析    │
  └─────────────────────────────────────────────────────────────┘
  python db_schema/onboard_line.py mysql \\
      --domain door_business --db door_db            # 在线自省
  python db_schema/onboard_line.py mysql \\
      --domain door_business --files door_business/models.py

  ┌─ 文档再生成 ────────────────────────────────────────────────┐
  │ ③ 重新生成 reference/*.md + generated/*.sql 并跑一致性校验   │
  │   （默认在 influx/mysql 命令后自动执行，也可单独调用）        │
  └─────────────────────────────────────────────────────────────┘
  python db_schema/onboard_line.py docs

连接配置：
  InfluxDB: 环境变量 INFLUXDB_URL / INFLUXDB_TOKEN / INFLUXDB_ORG
            （与 skills/influxdb-skill/scripts/influx_client.py 一致）
  MySQL:    优先复用 core.config_manager（.env），可用
            --host/--port/--user/--password/--db 覆盖

产出后代码侧自动生效（无需改代码）：
  - db_schema.list_lines()/get_line_bucket() 立即可查
  - seat_lines_config.LINE_CONFIG 自动注册新产线（路由 / 阈值 / 统计通用）
  - skills/*/reference/schema-{line|domain}.md 参考文档即刻可读
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))
sys.path.insert(0, str(PKG_DIR.parent))

from loader import INFLUX_SCHEMA_DIR, MYSQL_SCHEMA_DIR, clear_cache  # noqa: E402

GEN_REFS = PKG_DIR / "gen_references.py"
VALIDATOR = PKG_DIR / "validate_schema.py"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _meta(source: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    m = {
        "generated_by": "onboard_line.py",
        "source": source,
        "generated_at": _now(),
        "note": "由新业务接入工具生成；字段含义/语义为占位，请人工补充后"
                "重新运行 gen_references.py 刷新文档。",
    }
    if extra:
        m.update(extra)
    return m


# ════════════════════════════════════════════════════════════════
# InfluxDB 在线自省
# ════════════════════════════════════════════════════════════════

def _influx_env(name: str, fallback: str = "") -> str:
    """env 优先；未设置时回退到 influx_client.py 的内置默认值（同款约定）。"""
    import os
    val = os.getenv(name)
    if val:
        return val
    scripts_dir = (
        PROJECT_ROOT / "skills" / "influxdb-skill" / "scripts"
    )
    sys.path.insert(0, str(scripts_dir))
    try:
        import influx_client  # noqa: PLC0415 — 复用其默认配置
        return str(getattr(influx_client, name, "") or fallback)
    except Exception:  # noqa: BLE001
        return fallback


def _influx_conn():
    """按 influx_client.py 同款 env 约定创建客户端。"""
    try:
        from influxdb_client import InfluxDBClient
    except ImportError:
        sys.exit("缺少依赖 influxdb-client：pip install influxdb-client")
    client = InfluxDBClient(
        url=_influx_env("INFLUXDB_URL", "http://localhost:8086"),
        token=_influx_env("INFLUXDB_TOKEN"),
        org=_influx_env("INFLUXDB_ORG", "shiyu"),
        timeout=int(_influx_env("INFLUXDB_TIMEOUT", "60000")),
    )
    if not client.health().status == "pass":
        sys.exit("InfluxDB 健康检查未通过（检查 INFLUXDB_URL/TOKEN）")
    return client


def _flux_tables(client, flux: str) -> List[Dict[str, Any]]:
    """执行 Flux，返回 records 的字典列表。"""
    out: List[Dict[str, Any]] = []
    for table in client.query_api().query(flux):
        for rec in table.records:
            out.append(dict(rec.values))
    return out


def _py_type(v: Any) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    return "string"


def _schema_query(client, fn: str, args: Dict[str, str], start: str):
    """执行 schema.* 查询；老版本 Flux（如 2.1.x）无 start 参数时自动降级重试。"""
    base = (
        'import "influxdata/influxdb/schema"\n'
        f'schema.{fn}('
        + ", ".join(f'{k}: "{v}"' for k, v in args.items())
    )
    try:
        return _flux_tables(client, base + f', start: {start})')
    except Exception:  # noqa: BLE001 — 老版本 Flux 无 start 参数
        return _flux_tables(client, base + ")")


def introspect_bucket_live(bucket: str, start: str,
                           client) -> Dict[str, Any]:
    """自省一个 bucket：measurements + 每 measurement 的 tags/fields/类型。"""
    mlist = [r["_value"] for r in _schema_query(
        client, "measurements", {"bucket": bucket}, start,
    )]
    mlist = sorted({m for m in mlist if m})

    tag_sets: Dict[str, List[str]] = {}
    field_types: Dict[str, Dict[str, str]] = {}
    for mid in mlist:
        keys = [r["_value"] for r in _schema_query(
            client, "measurementTagKeys",
            {"bucket": bucket, "measurement": mid}, start,
        )]
        tag_sets[mid] = sorted({k for k in keys if k and not k.startswith("_")})
        fkeys = [r["_value"] for r in _schema_query(
            client, "measurementFieldKeys",
            {"bucket": bucket, "measurement": mid}, start,
        )]
        fkeys = sorted({k for k in fkeys if k})
        # 类型推断：first() + pivot 取一行样本
        types: Dict[str, str] = {}
        if fkeys:
            cols = ", ".join(f'"{k}"' for k in fkeys)
            rows = _flux_tables(
                client,
                f'from(bucket: "{bucket}")\n'
                f'  |> range(start: {start})\n'
                f'  |> filter(fn: (r) => r._measurement == "{mid}")\n'
                f'  |> first()\n'
                f'  |> pivot(rowKey:["_time"], columnKey: ["_field"], '
                f'valueColumn: "_value")\n'
                f'  |> keep(columns: [{cols}])\n'
                f'  |> limit(n: 1)\n',
            )
            if rows:
                for k in fkeys:
                    if k in rows[0]:
                        types[k] = _py_type(rows[0][k])
        field_types[mid] = {k: types.get(k, "unknown") for k in fkeys}

    # 公共 tag = 所有 measurement 的交集（按出现频次排序保持稳定）
    common: Optional[set] = None
    for keys in tag_sets.values():
        common = set(keys) if common is None else (common & set(keys))
    common_tags = sorted(common or set())

    try:
        b = client.buckets_api().find_bucket_by_name(bucket)
        retention_days = 0 if not b.retention_rules else int(
            (b.retention_rules[0].retention_period_seconds or 0) // 86400
        )
    except Exception:  # noqa: BLE001
        retention_days = 0

    return {
        "measurements": {
            mid: {
                "tags": [t for t in tag_sets[mid]],
                "fields": field_types[mid],
            }
            for mid in mlist
        },
        "common_tags": common_tags,
        "retention_days": retention_days,
    }


def build_live_line_schema(
    line: str, bucket: str, args: argparse.Namespace,
) -> Dict[str, Any]:
    client = _influx_conn()
    try:
        info = introspect_bucket_live(bucket, args.start, client)
    finally:
        client.close()

    placeholder = {
        "semantics": "instant",
        "aggregation": "last",
        "meaning": "（待补充：新业务接入自动发现）",
    }
    measurements: Dict[str, Any] = {}
    for mid, minfo in info["measurements"].items():
        tags = [
            {"name": t, "storage_class": "tag", "type": "string", **placeholder}
            for t in minfo["tags"]
        ]
        fields = [
            {"name": f, "storage_class": "field", "type": t, **placeholder}
            for f, t in minfo["fields"].items()
        ]
        m: Dict[str, Any] = {
            "name": mid,
            "type": "device",
            "tags": tags,
            "fields": fields,
        }
        if args.topic_prefix:
            m["mqtt_topic"] = f"{args.topic_prefix.rstrip('/')}/{mid}"
        measurements[mid] = m

    schema: Dict[str, Any] = {
        "line": line,
        "bucket": bucket,
        "aliases": [a.strip() for a in args.aliases.split(",") if a.strip()],
        "default": False,  # 唯一 default 由存量 seat_line 占据（validator A4）
        "retention_days": info["retention_days"],
        "description": args.description or f"{line}（自动接入）",
        "common_tags": info["common_tags"],
        "common_fields": [],
        "field_semantics": {},
        "measurements": measurements,
        "_meta": _meta(
            "live-introspection",
            {"bucket": bucket, "start": args.start,
             "topic_prefix": args.topic_prefix or ""},
        ),
    }
    return schema


# ════════════════════════════════════════════════════════════════
# MySQL：在线自省 或 models 解析
# ════════════════════════════════════════════════════════════════

def _mysql_conn(args: argparse.Namespace):
    """返回 (conn, database)。

    连接参数以项目 .env（core.config_manager）打底，CLI 参数逐项覆盖；
    --db 未指定时用项目默认库。
    """
    import pymysql
    host = user = password = None
    port = 0
    database = args.db or None
    try:
        sys.path.insert(0, str(PROJECT_ROOT))
        from core.config_manager import get_db_config
        cfg = get_db_config()
        host = getattr(cfg, "host", None)
        port = getattr(cfg, "port", 0) or 0
        user = getattr(cfg, "user", None)
        password = getattr(cfg, "password", None)
        database = database or getattr(cfg, "database", None)
    except Exception:  # noqa: BLE001 — 独立部署时无项目配置
        pass
    host = args.host or host or "localhost"
    port = args.port or port or 3306
    user = args.user or user or "root"
    password = args.password if args.password != "" else (password or "")
    if not database:
        sys.exit("mysql 在线自省需要 --db DATABASE（或项目默认配置里有库名）")
    conn = pymysql.connect(
        host=host, port=int(port), user=user, password=password,
        database=database, charset="utf8mb4",
    )
    return conn, database


_MYSQL_TYPE_RE = re.compile(r"^(\w+)")


def _norm_mysql_type(t: str) -> str:
    """information_schema COLUMN_TYPE → schema JSON 惯用短类型。

    varchar(64) → varchar；bigint unsigned → bigint；decimal(10,2) → decimal
    """
    m = _MYSQL_TYPE_RE.match((t or "").strip())
    return m.group(1).lower() if m else (t or "").lower()


def introspect_mysql(database: str, tables: Optional[List[str]],
                     conn) -> Dict[str, Any]:
    cur = conn.cursor()
    cur.execute(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'", (database,))
    all_tables = sorted(r[0] for r in cur.fetchall())
    targets = tables or all_tables

    result: Dict[str, Any] = {}
    for t in targets:
        if t not in all_tables:
            sys.exit(f"表 {t!r} 不在库 {database} 中（现有: {all_tables}）")
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, "
            "       EXTRA, COLUMN_COMMENT, COLUMN_KEY "
            "FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
            "ORDER BY ORDINAL_POSITION", (database, t))
        columns = []
        for (name, ctype, nullable, default, extra, comment, key) in cur.fetchall():
            columns.append({
                "name": name,
                "type": _norm_mysql_type(ctype),
                "raw_type": ctype,
                "nullable": nullable == "YES",
                "key": key or "",
                "default": default,
                "extra": extra or "",
                "comment": comment or "",
            })
        cur.execute(f"SHOW CREATE TABLE `{t}`")
        ddl = cur.fetchone()[1]
        cur.execute(
            "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME, SEQ_IN_INDEX "
            "FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
            "ORDER BY INDEX_NAME, SEQ_IN_INDEX", (database, t))
        idx: Dict[str, Dict[str, Any]] = {}
        for (iname, non_unique, col, _seq) in cur.fetchall():
            d = idx.setdefault(iname, {
                "name": iname, "unique": not non_unique, "columns": [],
            })
            d["columns"].append(col)
        cur.execute(
            "SELECT TABLE_COMMENT FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (database, t))
        result[t] = {
            "comment": (cur.fetchone()[0] or ""),
            "columns": columns,
            "indexes": list(idx.values()),
            "foreign_keys": [],
            "managed": True,
            "ddl": ddl,
        }
    cur.close()
    return result


def cmd_mysql(args: argparse.Namespace) -> int:
    domain = args.domain
    if args.files:
        # 模式 b：解析 Python models 文件（复用 extract_mysql_ddl 的解析器）
        sys.path.insert(0, str(PROJECT_ROOT))
        import extract_mysql_ddl as ex
        cfg = {
            "files": [p.strip() for p in args.files.split(",") if p.strip()],
            "engine": "mysql",
            "description": args.description or f"{domain}（新业务接入）",
        }
        ex.build_domain(domain, cfg, Path(args.out or MYSQL_SCHEMA_DIR), False)
    else:
        conn, database = _mysql_conn(args)
        try:
            tables = ([t.strip() for t in args.tables.split(",")]
                      if args.tables else None)
            db_tables = introspect_mysql(database, tables, conn)
        finally:
            conn.close()
        schema = {
            "domain": domain,
            "engine": "mysql",
            "description": args.description or f"{domain}（新业务在线自省）",
            "tables": db_tables,
            "_meta": _meta("live-mysql", {"database": database}),
        }
        out = Path(args.out or MYSQL_SCHEMA_DIR)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{domain}.json").write_text(
            json.dumps(schema, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[OK] mysql 域 {domain}: {len(db_tables)} 张表 (库 {database})")
    clear_cache()
    return 0 if args.no_docs else run_docs()


def cmd_influx(args: argparse.Namespace) -> int:
    line = args.line
    schema = build_live_line_schema(line, args.bucket, args)
    out = Path(args.out or INFLUX_SCHEMA_DIR)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{line}.json").write_text(
        json.dumps(schema, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    n_tags = len(schema["common_tags"])
    print(f"[OK] influx 产线 {line}: bucket={schema['bucket']} "
          f"measurements={len(schema['measurements'])} common_tags={n_tags} "
          f"retention={schema['retention_days']}d")
    clear_cache()
    return 0 if args.no_docs else run_docs()


def run_docs() -> int:
    """重新生成参考文档 + 一致性校验（gen_references → validate_schema）。"""
    for script in (GEN_REFS, VALIDATOR):
        rc = subprocess.call([sys.executable, str(script)])
        if rc != 0:
            print(f"\n[FAIL] {script.name} 退出码 {rc} —— 请按上面输出修复")
            return rc
    print("\n[DONE] schema JSON + 参考文档已全部再生成并通过校验 ✅")
    return 0


def cmd_docs(_: argparse.Namespace) -> int:
    return run_docs()


# ════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════

def main() -> int:
    ap = argparse.ArgumentParser(
        description="新业务线一键接入：schema 提取 → JSON → 参考文档 → 校验",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("连接配置")[0],
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("influx", help="从在线 InfluxDB 自省新产线")
    p1.add_argument("--line", required=True, help="schema 名（如 door_line）")
    p1.add_argument("--bucket", required=True, help="InfluxDB bucket 名")
    p1.add_argument("--aliases", default="", help="逗号分隔别名（中文/英文）")
    p1.add_argument("--description", default="", help="产线描述")
    p1.add_argument("--topic-prefix", default="",
                    help="MQTT topic 前缀（如 factory2/door）")
    p1.add_argument("--start", default="-365d",
                    help="自省时间窗（Flux range，默认 -365d）")
    p1.add_argument("--out", default="", help="输出目录（默认 schema 真相源）")
    p1.add_argument("--no-docs", action="store_true", help="只写 JSON 不再生成文档")
    p1.set_defaults(func=cmd_influx)

    p2 = sub.add_parser("mysql", help="MySQL 域：在线自省 或 解析 models")
    p2.add_argument("--domain", required=True, help="业务域名（如 door_business）")
    p2.add_argument("--files", default="",
                    help="模式 b：Python models 文件（逗号分隔，相对项目根）")
    p2.add_argument("--tables", default="", help="在线模式：只取这些表（逗号分隔）")
    p2.add_argument("--db", default="", help="在线模式：目标数据库")
    p2.add_argument("--host", default="", help="覆盖 MySQL host")
    p2.add_argument("--port", type=int, default=0, help="覆盖 MySQL port")
    p2.add_argument("--user", default="", help="覆盖 MySQL user")
    p2.add_argument("--password", default="", help="覆盖 MySQL password")
    p2.add_argument("--description", default="", help="域描述")
    p2.add_argument("--out", default="", help="输出目录（默认 schema 真相源）")
    p2.add_argument("--no-docs", action="store_true")
    p2.set_defaults(func=cmd_mysql)

    p3 = sub.add_parser("docs", help="重新生成参考文档 + 一致性校验")
    p3.set_defaults(func=cmd_docs)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
