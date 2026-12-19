#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_mysql_ddl.py — 生成 MySQL schema JSON（一次性引导脚本）

数据源：各模块 models 文件中内联的 `CREATE TABLE IF NOT EXISTS` 字符串常量
（目前项目的建表方式：启动时幂等执行，无 alembic）。

产出：skills/mysql-skill/schema/{domain}.json，每张表内嵌原始 DDL（ddl 字段），
供运行时 get_table_ddl() 直读 —— 与 models 内联常量逐字节等价。

用法（项目根目录执行）：
  python db_schema/extract_mysql_ddl.py
  python db_schema/extract_mysql_ddl.py --domain auth --check
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loader import clear_cache  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# 域注册：domain -> (源文件列表, engine, 描述)
# ---------------------------------------------------------------------------

DOMAIN_FILES: Dict[str, Dict[str, Any]] = {
    "auth": {
        "files": ["auth/models.py", "auth/menu_models.py", "auth/permission_models.py"],
        "engine": "mysql",
        "description": "用户/角色/菜单/权限/资产授权/审计（登录鉴权体系）",
    },
    "usage": {
        "files": ["core/usage_store.py"],
        "engine": "mysql",
        "description": "LLM 用量计量与计费（按会话/日的 token 与费用流水）",
    },
    "conversation": {
        "files": ["db_archive.py"],
        "engine": "mysql",
        "description": "对话历史归档（conversation_archive，从 SQLite 热库滚动归档）",
    },
    "device_alarm": {
        "files": ["device_alarm/threshold_models.py"],
        "engine": "mysql",
        "description": "设备指标阈值/阈值状态/报警事件（metrics 阈值监控体系）",
    },
    "quality_control": {
        "files": ["quality_control/quality_models.py"],
        "engine": "mysql",
        "description": "SPC 控制限/过程能力/参数规格/报警事件/设备状态与计算日志",
    },
    "production_scm": {
        "files": ["production_scm/models.py"],
        "engine": "mysql",
        "description": "生产排程与供应链：工单/班次/设备保养/ECN/采购/供应商/交付风险等",
    },
    "ontology": {
        "files": ["ontology_control/ontology_models.py"],
        "engine": "mysql",
        "description": "本体知识库：实体/规则/关系/文档/导入任务",
    },
    "misc": {
        "files": ["skills/_shared/import_seat_devices.py", "tools/daily_alarm_stats.py"],
        "engine": "mysql",
        "description": "杂项：座椅设备台账（seat_device_master）、每日报警统计",
    },
    "device_docs": {
        "files": ["device_management/document_parser.py",
                  "device_management/document_chunk_manager.py"],
        "engine": "sqlite",
        "description": "设备文档解析库（SQLite 本地文件库，不走 MySQL 连接；DDL 仅供阅读）",
    },
    "ai_efficiency": {
        "files": ["ai_efficiency/models.py"],
        "engine": "mysql",
        "description": "AI 人效价值分析（AI 协作的等效节省工时与价值流水）",
        # models.py 通过 skills._shared.db_schema.get_table_ddl() 取 DDL，
        # 源码内无 CREATE TABLE 字面量，故本域 JSON 才是真相源，禁止覆盖为空表。
        "delegated": True,
    },
}

# Excel 导入的 aps_* 表：结构随导入文件动态重建（drop+create），仅登记不管理
APS_EXCEL_TABLES: Dict[str, str] = {
    "aps_sales_orders": "客户订单半年",
    "aps_order_changes": "订单变更记录",
    "aps_bom": "BOM",
    "aps_inventory": "库存",
    "aps_material_intransit": "在途物料表",
    "aps_labor_hours": "人力工时表",
    "aps_line_resources": "产线资源表1",
    "aps_motor_noise_test": "电机噪音检测表",
    "aps_outsourcing": "外协产能表",
    "aps_anomaly_history": "异常情况",
}

CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([\w${}]+)`?\s*\(", re.I
)

# 列定义中的修饰关键字（出现即终止 type token 收集）
MODIFIER_KEYWORDS = {
    "NOT", "NULL", "DEFAULT", "AUTO_INCREMENT", "COMMENT",
    "ON", "UPDATE", "PRIMARY", "UNIQUE", "KEY", "COLLATE", "REFERENCES",
    "CURRENT_TIMESTAMP", "CHARACTER", "SET",
}


# ---------------------------------------------------------------------------
# DDL 语句级解析
# ---------------------------------------------------------------------------

def extract_statements(path: Path) -> List[str]:
    """从 Python 源文件中提取完整 CREATE TABLE 语句文本。"""
    text = path.read_text(encoding="utf-8")
    stmts: List[str] = []
    for m in CREATE_RE.finditer(text):
        # 括号深度扫描找到语句主体结束（i 从开括号之后开始，depth=1）
        depth, i = 1, m.end()
        while i < len(text) and depth > 0:
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == "'" or c == '"':
                # 跳过字符串字面量（COMMENT '...' 里可能有括号）
                quote = c
                i += 1
                while i < len(text) and text[i] != quote:
                    i += 2 if text[i] == "\\" else 1
            i += 1
        body_end = i  # text[body_end-1] == ')'
        # 尾部：ENGINE/CHARSET/COMMENT，直到三引号或语句分号
        tail_end = body_end
        while tail_end < len(text):
            if text.startswith('"""', tail_end) or text.startswith("'''", tail_end):
                break
            if text[tail_end] == ";":
                break
            tail_end += 1
        stmt = text[m.start():tail_end].rstrip().rstrip(";").rstrip()
        stmts.append(stmt)
    return stmts


def resolve_placeholders(stmt: str, source_text: str) -> str:
    """解析 f-string 占位符（如 `{TABLE_NAME}`）为源文件中的常量值。"""
    def _sub(m: re.Match) -> str:
        var = m.group(1)
        vm = re.search(rf'^\s*{var}\s*=\s*["\']([\w]+)["\']', source_text, re.M)
        return vm.group(1) if vm else m.group(0)
    return re.sub(r"\{([A-Z_]+)\}", _sub, stmt)


# ---------------------------------------------------------------------------
# 表级解析：列 / 索引 / 外键
# ---------------------------------------------------------------------------

def split_top_level(body: str) -> List[str]:
    """按顶层逗号切分表体（忽略括号与引号内的逗号）。"""
    parts, buf, depth = [], [], 0
    i = 0
    while i < len(body):
        c = body[i]
        if c == "'" or c == '"':
            quote = c
            buf.append(c)
            i += 1
            while i < len(body) and body[i] != quote:
                buf.append(body[i])
                i += 1
            buf.append(body[i] if i < len(body) else "")
        elif c == "(":
            depth += 1
            buf.append(c)
        elif c == ")":
            depth -= 1
            buf.append(c)
        elif c == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(c)
        i += 1
    if "".join(buf).strip():
        parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _parse_key_columns(rest: str) -> List[str]:
    m = re.search(r"\(([^)]*)\)", rest)
    if not m:
        return []
    cols = []
    for piece in m.group(1).split(","):
        piece = piece.strip()
        cm = re.match(r"(`?\w+`?)", piece)
        if cm:
            cols.append(cm.group(1).strip("`"))
    return cols


def parse_statement(stmt: str) -> Dict[str, Any]:
    """解析单条 CREATE TABLE 语句 -> 表定义 dict。"""
    m = CREATE_RE.search(stmt)
    table = m.group(1).strip("`")
    open_paren = m.end() - 1
    depth, i = 1, m.end()
    n = len(stmt)
    while depth > 0 and i < n:
        c = stmt[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c in ("'", '"'):
            quote = c
            i += 1
            while i < n and stmt[i] != quote:
                i += 2 if stmt[i] == "\\" else 1
        i += 1
    body = stmt[open_paren + 1: i - 1]
    tail = stmt[i:]

    columns: List[Dict[str, Any]] = []
    indexes: List[Dict[str, Any]] = []
    foreign_keys: List[Dict[str, Any]] = []

    for part in split_top_level(body):
        flat = " ".join(part.split())
        upper = flat.upper()
        if upper.startswith("PRIMARY KEY"):
            indexes.append({"name": "PRIMARY", "columns": _parse_key_columns(flat),
                            "unique": True, "type": "primary"})
        elif upper.startswith("UNIQUE KEY") or upper.startswith("UNIQUE INDEX"):
            nm = re.search(r"KEY\s+`?(\w+)`?", flat, re.I)
            indexes.append({"name": nm.group(1) if nm else "",
                            "columns": _parse_key_columns(flat),
                            "unique": True, "type": "unique"})
        elif upper.startswith("KEY ") or upper.startswith("INDEX "):
            nm = re.search(r"(?:KEY|INDEX)\s+`?(\w+)`?", flat, re.I)
            indexes.append({"name": nm.group(1) if nm else "",
                            "columns": _parse_key_columns(flat),
                            "unique": False, "type": "normal"})
        elif upper.startswith("CONSTRAINT") or upper.startswith("FOREIGN KEY"):
            fk = {"name": "", "column": "", "ref_table": "", "ref_column": "",
                  "on_delete": "", "on_update": ""}
            nm = re.search(r"CONSTRAINT\s+`?(\w+)`?", flat, re.I)
            fk["name"] = nm.group(1) if nm else ""
            cm = re.search(r"FOREIGN\s+KEY\s*\(`?(\w+)`?\)", flat, re.I)
            fk["column"] = cm.group(1) if cm else ""
            rm = re.search(r"REFERENCES\s+`?(\w+)`?\s*\(`?(\w+)`?\)", flat, re.I)
            if rm:
                fk["ref_table"], fk["ref_column"] = rm.group(1), rm.group(2)
            od = re.search(r"ON\s+DELETE\s+(\w+(?:\s+CASCADE)?)", flat, re.I)
            fk["on_delete"] = od.group(1) if od else ""
            foreign_keys.append(fk)
        else:
            col = _parse_column(flat)
            if col:
                columns.append(col)

    # 单列主键/唯一索引回填列 key 标记（不覆盖已有 PRI；普通 KEY 不标）
    for idx in indexes:
        if idx["type"] not in ("primary", "unique") or len(idx["columns"]) != 1:
            continue
        for col in columns:
            if col["name"] == idx["columns"][0] and col["key"] != "PRI":
                col["key"] = "PRI" if idx["type"] == "primary" else "UNI"

    tdef: Dict[str, Any] = {
        "comment": _table_comment(tail),
        "columns": columns,
        "indexes": indexes,
        "managed": True,
        "ddl": stmt,
    }
    if foreign_keys:
        tdef["foreign_keys"] = foreign_keys
    eng = re.search(r"ENGINE\s*=\s*(\w+)", tail, re.I)
    if eng:
        tdef["engine"] = eng.group(1)
    return {table: tdef}


def _parse_column(flat: str) -> Optional[Dict[str, Any]]:
    m = re.match(r"`?(\w+)`?\s+(.*)$", flat, re.S)
    if not m:
        return None
    name, rest = m.group(1), m.group(2)
    # type：收集到首个修饰关键字为止（覆盖 DECIMAL(10,2) / VARCHAR(255) / INT UNSIGNED）
    tokens = re.findall(r"\w+(?:\([^)]*\))?", rest)
    type_tokens: List[str] = []
    pos = 0
    for tk in tokens:
        head = tk.split("(")[0].upper()
        if head in MODIFIER_KEYWORDS:
            break
        type_tokens.append(tk)
        pos = rest.find(tk, pos) + len(tk)
    col_type = " ".join(type_tokens) or "UNKNOWN"
    after = rest[len(" ".join(type_tokens)):] if type_tokens else rest
    upper = after.upper()

    col: Dict[str, Any] = {"name": name, "type": col_type}
    col["nullable"] = False if re.search(r"NOT\s+NULL", upper) else True
    dm = re.search(r"DEFAULT\s+('(?:[^'\\]|\\.)*'|CURRENT_TIMESTAMP\b|NULL\b|"
                   r"[-+]?[\d.]+|b'\d+')", after, re.I)
    col["default"] = dm.group(1) if dm else None
    if re.search(r"PRIMARY\s+KEY", upper):
        col["key"] = "PRI"
    elif re.search(r"\bUNIQUE\b", upper):
        col["key"] = "UNI"  # 列内联 UNIQUE（如 code VARCHAR(64) NOT NULL UNIQUE）
    else:
        col["key"] = ""
    col["auto_increment"] = "AUTO_INCREMENT" in upper
    extra_bits = []
    if "ON UPDATE CURRENT_TIMESTAMP" in re.sub(r"\s+", " ", upper):
        extra_bits.append("on update CURRENT_TIMESTAMP")
    col["extra"] = " ".join(extra_bits)
    cm = re.search(r"COMMENT\s+'((?:[^'\\]|\\.)*)'", after)
    col["comment"] = cm.group(1).replace("\\'", "'") if cm else ""
    return col


def _table_comment(tail: str) -> str:
    m = re.search(r"COMMENT\s*=\s*'((?:[^'\\]|\\.)*)'", tail, re.I)
    return m.group(1).replace("\\'", "'") if m else ""


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def build_domain(domain: str, cfg: Dict[str, Any], out_dir: Path,
                 check_only: bool = False) -> int:
    tables: Dict[str, Any] = {}
    engine = cfg["engine"]
    for rel in cfg["files"]:
        path = PROJECT_ROOT / rel
        if not path.exists():
            print(f"[WARN] 源文件缺失: {rel}")
            continue
        src = path.read_text(encoding="utf-8")
        for stmt in extract_statements(path):
            stmt = resolve_placeholders(stmt, src)
            tables.update(parse_statement(stmt))

    if engine == "sqlite":
        for t in tables.values():
            t["managed"] = True  # 由项目建表，但在 SQLite 本地文件库
            t["note"] = "SQLite 表（data/ 下本地 .db 文件），不走 MySQL 连接池"

    out = out_dir / f"{domain}.json"

    # 「委派域」：models.py 用 get_table_ddl() 取 DDL，源码里没有 CREATE TABLE 字面量，
    # 解析结果必为空。此时以现有 JSON 为基线合并，避免把手工维护的 ddl 覆盖成 0 张表。
    if cfg.get("delegated"):
        if out.exists():
            try:
                existing = json.loads(out.read_text(encoding="utf-8"))
                base = dict(existing.get("tables") or {})
            except Exception as e:  # noqa: BLE001
                print(f"[WARN] {domain}: 现有 schema 读取失败，忽略基线: {e}")
                base = {}
            base.update(tables)
            tables = base
        elif not tables:
            print(f"[WARN] {domain}: 委派域且无现有 JSON，生成结果将为空（需手工补 DDL）")

    doc: Dict[str, Any] = {
        "domain": domain,
        "engine": engine,
        "description": cfg["description"],
        "tables": tables,
        "_meta": {
            "description": "MySQL schema 真相源。ddl 字段与源码内联常量逐字节等价，"
                           "重构 models 时通过 db_schema.get_table_ddl() 取用。",
            "generated_from": cfg["files"],
        },
    }

    if domain == "misc":
        # 登记动态 Excel 导入表（结构随文件重建，仅文档化）
        doc["tables"].update({
            t: {"comment": f"Excel 导入（sheet: {sheet}），中文列名，结构随导入文件重建",
                "columns": [], "indexes": [], "managed": False,
                "note": "由 import_excel_to_mysql.py 全量 drop+create，勿手工维护"}
            for t, sheet in APS_EXCEL_TABLES.items()
        })

    if check_only:
        print(f"[CHECK] {domain}: {len(tables)} 张表")
        return 0
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    rel = out.resolve().relative_to(PROJECT_ROOT)
    print(f"[OK] {domain}: {len(tables)} 张表 -> {rel}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 MySQL schema JSON")
    ap.add_argument("--out", default="skills/mysql-skill/schema")
    ap.add_argument("--domain", choices=list(DOMAIN_FILES.keys()))
    ap.add_argument("--check", action="store_true", help="只解析打印，不写文件")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    targets = {args.domain: DOMAIN_FILES[args.domain]} if args.domain else DOMAIN_FILES
    for domain, cfg in targets.items():
        build_domain(domain, cfg, out_dir, args.check)
    clear_cache()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
