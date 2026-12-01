"""生成 / 校验 AI 智能问数的基线 Schema 卡片。

用法::

    python -m tools.build_schema_card            # 重新生成 app/ai/schema_card.json
    python -m tools.build_schema_card --check     # 只校验指纹（CI 门禁用，非 0 退出）
    python -m tools.build_schema_card --no-sample # 不连数据库，枚举只取 overlay 声明
    python -m tools.build_schema_card --report    # 打印卡片摘要

**只在开发机 / CI 运行，绝不在请求路径、应用启动或定时任务里调用。**
本工具要对每张表做 ``SELECT DISTINCT`` 采样，秒级到几十秒。

三层语义来源：

1. ``Base.metadata`` —— 真实列与类型（唯一真相）
2. ``app/ai/semantic/tables.yaml`` —— 中文名、别名、枚举标签、单位、是否有量纲
3. ``app/services/report_def_service.py:FIELD_LABELS`` —— 中文名兜底字典

生成物里写 ``sourceFingerprint = sha256(models 源码 + semantic 源码)``，
CI 用 ``--check`` 重算比对，不一致即说明「模型改了但卡片没重新生成」。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import yaml  # noqa: E402

import app.models  # noqa: F401,E402  —— 触发全部模型注册
from app.ai.schema_card import CARD_PATH  # noqa: E402
from app.ai.semantic.patch import label_of, semantic_of  # noqa: E402
from app.models.base import Base  # noqa: E402
from app.services.report_def_service import FIELD_LABELS  # noqa: E402

SEMANTIC_DIR = BACKEND_DIR / "app" / "ai" / "semantic"
MODELS_DIR = BACKEND_DIR / "app" / "models"

CARD_VERSION = "1.0.0"

#: 采样时跳过的列（无业务含义 / 高基数 / 敏感）
SAMPLE_SKIP = {
    "id", "tenant_id", "created_by", "updated_by", "deleted_by",
    "created_at", "updated_at", "deleted_at", "version", "is_deleted",
    "remark", "note", "address", "image_url", "qr_code", "client_uuid",
    "idempotency_key", "checksum", "photo_urls", "defect_items", "pay_snapshot",
    "pre_task_ids", "detail", "tier_applied",
}

#: 不进卡片的列：租户隔离与审计列由 SQL 守卫自动处理，写进提示词只会浪费 token
FIELD_SKIP = {
    "tenant_id", "is_deleted", "deleted_at", "deleted_by",
    "created_by", "updated_by", "version", "remark",
}

#: 只采这些表名的列（与 overlay 一致），避免扫全库
MAX_ENUM_DISTINCT = 16
MAX_ENUM_LEN = 24


# ---------------------------------------------------------------------------
# 指纹
# ---------------------------------------------------------------------------
def source_fingerprint() -> str:
    """``sha256(models 源码 + semantic 源码)``，卡片与代码是否同步的唯一判据。"""
    digest = hashlib.sha256()
    for folder, patterns in (
        (MODELS_DIR, ("*.py",)),
        (SEMANTIC_DIR, ("*.py", "*.yaml")),
    ):
        for pattern in patterns:
            for path in sorted(folder.glob(pattern)):
                if path.name.startswith("__"):
                    continue
                digest.update(path.name.encode("utf-8"))
                digest.update(path.read_bytes())
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 类型分类
# ---------------------------------------------------------------------------
def _py_type(column) -> str:
    import sqlalchemy as sa

    type_ = column.type
    if isinstance(type_, sa.Boolean):
        return "BOOL"
    if isinstance(type_, sa.DateTime):
        return "DATETIME"
    if isinstance(type_, sa.Date):
        return "DATE"
    if isinstance(type_, sa.Numeric):
        # Numeric(18, 2) = 金额 / Numeric(18, 4) = 数量 / Numeric(18, 6) = 单价
        scale = int(type_.scale or 0)
        return "MONEY" if 0 < scale <= 2 else "NUMBER"
    if isinstance(type_, sa.Float):
        return "NUMBER"
    if isinstance(type_, sa.Integer) or isinstance(type_, sa.BigInteger) or isinstance(
        type_, sa.SmallInteger
    ):
        return "INT"
    if isinstance(type_, sa.JSON):
        return "JSON"
    return "TEXT"


def _semantic(name: str, py_type: str, has_enum: bool, override: str | None) -> str:
    if override:
        return override
    if has_enum:
        return "enum"
    # 标识列：主键、外键、操作人
    if name == "id" or name.endswith(("_id", "_by")):
        return "id"
    if py_type in ("DATE", "DATETIME"):
        return "time"
    # 布尔标记（is_xxx / has_xxx / BOOL 列）只能当维度，聚合没有意义
    if name.startswith(("is_", "has_")) or py_type == "BOOL":
        return "dimension"
    if py_type in ("NUMBER", "MONEY"):
        return "measure"
    if py_type == "INT":
        return "measure"
    return "dimension"


# ---------------------------------------------------------------------------
# 枚举采样
# ---------------------------------------------------------------------------
def _sample_enums(db_path: Path, tables: list[str]) -> dict[tuple[str, str], list[str]]:
    """对低基数字符串列做 ``SELECT DISTINCT``，返回 ``{(table, column): [值...]}``。"""
    if not db_path.exists():
        print(f"[warn] 数据库不存在 {db_path}，跳过枚举采样", file=sys.stderr)
        return {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    sampled: dict[tuple[str, str], list[str]] = {}
    try:
        for table in tables:
            info = con.execute(f"PRAGMA table_info({table})").fetchall()
            for _cid, col, col_type, _notnull, _dflt, _pk in info:
                if col in SAMPLE_SKIP:
                    continue
                if str(col_type or "").upper() not in ("VARCHAR", "TEXT"):
                    continue
                try:
                    rows = con.execute(
                        f"select distinct {col} from {table} where {col} is not null limit ?",
                        (MAX_ENUM_DISTINCT + 1,),
                    ).fetchall()
                except sqlite3.Error:
                    continue
                values = [str(row[0]) for row in rows if row[0] not in (None, "")]
                if not values or len(values) > MAX_ENUM_DISTINCT:
                    continue
                if max(len(value) for value in values) > MAX_ENUM_LEN:
                    continue
                sampled[(table, col)] = sorted(values)
    finally:
        con.close()
    return sampled


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------
def _load_yaml(name: str) -> dict[str, Any]:
    path = SEMANTIC_DIR / name
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _column_names(table: Any) -> list[str]:
    return [column.name for column in table.columns]


def build_card(*, sample: bool = True, db_path: Path | None = None) -> dict[str, Any]:
    tables_yaml = _load_yaml("tables.yaml").get("tables") or {}
    joins_yaml = _load_yaml("joins.yaml").get("joins") or []
    metrics_yaml = _load_yaml("metrics.yaml")

    meta_tables = Base.metadata.tables
    unknown = sorted(name for name in tables_yaml if name not in meta_tables)
    if unknown:
        raise SystemExit(f"[error] tables.yaml 里的表在模型里不存在：{unknown}")

    whitelist = list(tables_yaml.keys())
    sampled = (
        _sample_enums(db_path or (BACKEND_DIR / "dev.db"), whitelist) if sample else {}
    )

    warnings: list[str] = []
    out_tables: list[dict[str, Any]] = []

    for table_name, cfg in tables_yaml.items():
        model_table = meta_tables[table_name]
        actual_columns = set(_column_names(model_table))
        field_cfg: dict[str, dict[str, Any]] = cfg.get("fields") or {}

        missing = sorted(name for name in field_cfg if name not in actual_columns)
        if missing:
            raise SystemExit(f"[error] {table_name} 的 overlay 字段不存在：{missing}")

        fields: list[dict[str, Any]] = []
        for column in model_table.columns:
            name = column.name
            if name in FIELD_SKIP:
                continue  # 租户隔离与审计列由守卫自动处理，进提示词只浪费 token
            override = field_cfg.get(name) or {}
            py_type = _py_type(column)

            declared_enum: dict[str, str] = {
                str(key): str(value) for key, value in (override.get("enum") or {}).items()
            }
            real_values = sampled.get((table_name, name))
            enum_map: dict[str, str] = {}
            if declared_enum:
                enum_map = dict(declared_enum)
                if real_values:
                    unlabeled = [value for value in real_values if value not in declared_enum]
                    unused = [value for value in declared_enum if value not in real_values]
                    if unlabeled:
                        warnings.append(
                            f"{table_name}.{name} 实际值未在 overlay 标注中文：{unlabeled}"
                        )
                    if unused:
                        warnings.append(
                            f"{table_name}.{name} overlay 声明了但库里没有：{unused}"
                        )
            elif real_values:
                enum_map = {value: value for value in real_values}

            has_enum = bool(enum_map)
            semantic = semantic_of(
                table_name, name, _semantic(name, py_type, has_enum, override.get("semantic"))
            )
            if semantic == "id" and has_enum:
                semantic = "enum"

            label = label_of(
                table_name,
                name,
                override.get("label") or FIELD_LABELS.get(name) or name,
            )
            item: dict[str, Any] = {
                "name": name,
                "label": label,
                "type": py_type,
                "semantic": semantic,
            }
            unit = override.get("unit")
            if unit:
                item["unit"] = unit
            if enum_map:
                item["enum"] = enum_map
            aliases = override.get("aliases")
            if aliases:
                item["aliases"] = list(aliases)
            note = override.get("note")
            if note:
                item["note"] = note
            fields.append(item)

        joins = [
            entry
            for entry in joins_yaml
            if table_name in (entry.get("from"), entry.get("to"))
        ]
        joins = [_join_view(table_name, entry) for entry in joins]

        out_tables.append(
            {
                "name": table_name,
                "label": cfg.get("label") or table_name,
                "desc": cfg.get("desc") or "",
                "kind": cfg.get("kind") or "fact",
                "entity": cfg.get("entity"),
                "aliases": list(cfg.get("aliases") or ()),
                "feature": cfg.get("feature"),
                "queryable": bool(cfg.get("queryable", True)),
                "fields": fields,
                "joins": joins,
            }
        )

    metrics = {
        str(key): {
            "label": value.get("label") or key,
            "aliases": list(value.get("aliases") or ()),
            "base": value.get("base"),
            "expr": value.get("expr"),
            "unit": value.get("unit"),
            "note": value.get("note"),
            "needs_counted": bool(value.get("needs_counted", True)),
        }
        for key, value in (metrics_yaml.get("metrics") or {}).items()
    }
    known_tables = set(tables_yaml)
    for key, value in metrics.items():
        if value["base"] not in known_tables:
            warnings.append(f"指标 {key} 的 base 表 {value['base']} 不在可用表里")

    return {
        "version": CARD_VERSION,
        "builtAt": dt.datetime.now().replace(microsecond=0).isoformat(),
        "sourceFingerprint": source_fingerprint(),
        "generator": "tools/build_schema_card.py",
        "sampled": bool(sample),
        "tableCount": len(out_tables),
        "countedPredicate": metrics_yaml.get("counted_predicate") or "",
        "timeColumns": metrics_yaml.get("time_columns") or {},
        "conventions": list(metrics_yaml.get("conventions") or ()),
        "metrics": metrics,
        "tables": out_tables,
        "warnings": warnings,
    }


def _join_view(table_name: str, entry: dict[str, Any]) -> dict[str, Any]:
    other = entry["to"] if entry.get("from") == table_name else entry["from"]
    direction = "出" if entry.get("from") == table_name else "入"
    view = {
        "to": other,
        # 注意：YAML 里键名不能写 ``on``（YAML 1.1 会解析成布尔 True），统一用 ``cond``
        "cond": entry.get("cond"),
        "dir": direction,
    }
    if entry.get("many"):
        view["many"] = True
    if entry.get("hint"):
        view["hint"] = entry["hint"]
    return view


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
def _dump(card: dict[str, Any], path: Path) -> None:
    payload = dict(card)
    warnings = payload.pop("warnings", [])
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    if warnings:
        print(f"[warn] {len(warnings)} 条提示：", file=sys.stderr)
        for line in warnings:
            print(f"   - {line}", file=sys.stderr)


def _report(card: dict[str, Any], path: Path) -> None:
    tables = card["tables"]
    field_total = sum(len(item["fields"]) for item in tables)
    enum_total = sum(
        1 for item in tables for field in item["fields"] if field.get("enum")
    )
    size = path.stat().st_size if path.exists() else 0
    print("Schema 卡片摘要")
    print(f"  版本          : {card['version']}")
    print(f"  指纹          : {card['sourceFingerprint'][:16]}…")
    print(f"  表数          : {len(tables)}")
    print(f"  字段数        : {field_total}")
    print(f"  带枚举字段    : {enum_total}")
    print(f"  指标口径      : {len(card['metrics'])}")
    print(f"  文件大小      : {size / 1024:.1f} KB")
    print("  表清单：")
    for item in tables:
        print(
            f"    - {item['name']:<18} {item['label']:<10} "
            f"{len(item['fields']):>3} 字段 / {len(item['joins'])} 关联"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 AI 智能问数基线 Schema 卡片")
    parser.add_argument("--check", action="store_true", help="只校验指纹，不一致返回非 0")
    parser.add_argument("--no-sample", action="store_true", help="跳过 SELECT DISTINCT 采样")
    parser.add_argument("--report", action="store_true", help="生成后打印摘要")
    parser.add_argument("--out", default=str(CARD_PATH), help="输出路径")
    parser.add_argument("--db", default=str(BACKEND_DIR / "dev.db"), help="采样用数据库")
    args = parser.parse_args(argv)

    out_path = Path(args.out)
    current = source_fingerprint()

    if args.check:
        if not out_path.exists():
            print(f"[fail] 缺少卡片 {out_path}，请先执行 python -m tools.build_schema_card")
            return 2
        stored = json.loads(out_path.read_text(encoding="utf-8")).get("sourceFingerprint")
        if stored != current:
            print(
                "[fail] 卡片与源码不同步：\n"
                f"  卡片指纹 {str(stored)[:16]}…\n"
                f"  源码指纹 {current[:16]}…\n"
                "  请执行 python -m tools.build_schema_card 后提交 schema_card.json"
            )
            return 1
        print(f"[ok] 卡片指纹一致 {current[:16]}…")
        return 0

    card = build_card(sample=not args.no_sample, db_path=Path(args.db))
    _dump(card, out_path)
    print(f"[ok] 已写入 {out_path} （{len(card['tables'])} 表 / {card['tableCount']} 表）")
    if args.report:
        _report(card, out_path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
