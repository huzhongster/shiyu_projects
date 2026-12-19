# -*- coding: utf-8 -*-
"""
本体知识层管理 — 数据访问层（DAO）
==================================
风格对齐 quality_control/quality_repo.py：
  - 参数化 SQL（%s 占位符）
  - 可写字段白名单（ENTITY_WRITABLE / RULE_WRITABLE / REL_WRITABLE）
  - IntegrityError → conn.rollback() + 返回 {"success": False, "error": ...}
  - 列表查询返回 (rows, total) 元组，DictCursor 读取，ORDER BY ... LIMIT/OFFSET
  - finally 中统一 conn.close()
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

import pymysql
from pymysql.cursors import DictCursor

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.ontology_repo")

# ── 常量白名单 ──
ENTITY_TYPES = (
    "step", "variant", "failure_mode", "cause", "effect",
    "device", "defect", "parameter",
)
ENTITY_STATUSES = ("pending", "confirmed")
ENTITY_SOURCES = ("pfmea", "manual", "import")

RULE_STATUSES = ("pending", "confirmed")

REL_PREDICATES = (
    "causes", "resultsIn", "occursAt", "controlledBy",
    "preventedBy", "detectedBy", "appliesTo",
    "mappedToStation", "mappedToDefect",
)
REL_STATUSES = ("pending", "confirmed")

DOC_STATUSES = ("uploaded", "drafted", "ai_drafted", "confirmed", "failed")
JOB_TYPES = ("parse", "llm_model", "confirm")
JOB_STATUSES = ("running", "success", "failed")

# 可写字段白名单（更新时仅允许这些字段）
ENTITY_WRITABLE = (
    "entity_id", "entity_type", "name", "name_en", "description",
    "properties", "meta", "source", "status", "doc_id",
)
RULE_WRITABLE = (
    "rule_id", "step", "step_id", "cause_id", "cause", "failure_mode_id",
    "failure_mode", "effect_id", "effect", "sev", "occ", "detect",
    "class", "variants", "status", "doc_id",
)
REL_WRITABLE = ("rel_id", "source_id", "target_id", "predicate", "properties", "status", "doc_id")
DOC_WRITABLE = ("doc_id", "file_name", "file_path", "file_type", "status", "draft", "ai_modeling", "error")
JOB_WRITABLE = ("doc_id", "job_type", "status", "detail", "finished_at")


# 各表的 JSON 列（PyMySQL 不会自动解码，读取后需 json.loads）
_JSON_COLUMNS = {
    "ontology_entities": ("properties", "meta"),
    "ontology_rules": ("variants",),
    "ontology_relationships": ("properties",),
    "ontology_documents": ("draft", "ai_modeling"),
    "ontology_import_jobs": ("detail",),
}


def _clean(data: Dict[str, Any], writable: Tuple[str, ...]) -> Dict[str, Any]:
    """仅保留白名单字段，剔除值为 None 的字段，并把 dict/list 值序列化为 JSON 字符串。"""
    out = {}
    for k, v in data.items():
        if k not in writable or v is None:
            continue
        if isinstance(v, (dict, list)):
            out[k] = json.dumps(v, ensure_ascii=False)
        else:
            out[k] = v
    return out


def _hydrate(table: str, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """把 JSON 列从字符串还原为 dict/list（读路径统一调用）。"""
    if not row:
        return row
    for col in _JSON_COLUMNS.get(table, ()):
        v = row.get(col)
        if isinstance(v, str) and v:
            try:
                row[col] = json.loads(v)
            except (ValueError, TypeError):
                pass
    return row


def _hydrate_rows(table: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [_hydrate(table, r) for r in rows]


def _now_sql() -> str:
    return "NOW()"


# ══════════════════════════════════════════════════════════════
# 一、实体 entities
# ══════════════════════════════════════════════════════════════
def create_entity(data: Dict[str, Any]) -> Dict[str, Any]:
    """创建本体实体。唯一键冲突 → IntegrityError → {"success": False}。"""
    d = _clean(data, ENTITY_WRITABLE)
    if not d.get("entity_id") or not d.get("entity_type") or not d.get("name"):
        return {"success": False, "error": "entity_id/entity_type/name 为必填字段"}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            cur.execute(
                f"INSERT INTO ontology_entities ({cols}) VALUES ({ph})",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("创建实体唯一键冲突: %s", e)
        return {"success": False, "error": f"实体 ID 已存在: {d.get('entity_id')}"}
    finally:
        conn.close()


def get_entity(entity_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT * FROM ontology_entities WHERE entity_id=%s", (entity_id,)
            )
            return _hydrate("ontology_entities", cur.fetchone())
    finally:
        conn.close()


def list_entities(
    entity_type: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    source: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询实体。keyword 匹配 name/entity_id/name_en。"""
    where, args = [], []
    if entity_type:
        where.append("entity_type=%s")
        args.append(entity_type)
    if status:
        where.append("status=%s")
        args.append(status)
    if source:
        where.append("source=%s")
        args.append(source)
    if keyword:
        where.append("(name LIKE %s OR entity_id LIKE %s OR name_en LIKE %s)")
        kw = f"%{keyword}%"
        args.extend([kw, kw, kw])
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM ontology_entities {sql_where}", args
            )
            total = cur.fetchone()["c"]
            cur.execute(
                f"SELECT * FROM ontology_entities {sql_where} "
                "ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            rows = _hydrate_rows("ontology_entities", cur.fetchall())
        return rows, total
    finally:
        conn.close()


def update_entity(entity_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """更新实体（仅白名单字段）。存在性校验失败 → 404 语义错误信息。"""
    d = _clean(data, ENTITY_WRITABLE)
    if not d:
        return {"success": False, "error": "没有可更新的字段"}
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_entities WHERE entity_id=%s",
                (entity_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"实体 {entity_id} 不存在"}
            sets = ", ".join(f"`{k}`=%s" for k in d)
            cur.execute(
                f"UPDATE ontology_entities SET {sets} WHERE entity_id=%s",
                tuple(d.values()) + (entity_id,),
            )
        conn.commit()
        return {"success": True, "affected": cur.rowcount}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("更新实体唯一键冲突: %s", e)
        return {"success": False, "error": "更新导致实体 ID 冲突"}
    finally:
        conn.close()


def delete_entity(entity_id: str) -> Dict[str, Any]:
    """删除实体，并返回引用清单（规则/关系中的引用），供前端确认级联删除。"""
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_entities WHERE entity_id=%s",
                (entity_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"实体 {entity_id} 不存在"}
            cur.execute(
                "SELECT rule_id, cause_id, failure_mode_id, effect_id FROM ontology_rules "
                "WHERE cause_id=%s OR failure_mode_id=%s OR effect_id=%s OR step_id=%s",
                (entity_id, entity_id, entity_id, entity_id),
            )
            rule_refs = cur.fetchall()
            cur.execute(
                "SELECT rel_id, source_id, target_id, predicate FROM ontology_relationships "
                "WHERE source_id=%s OR target_id=%s",
                (entity_id, entity_id),
            )
            rel_refs = cur.fetchall()
            cur.execute(
                "DELETE FROM ontology_entities WHERE entity_id=%s", (entity_id,)
            )
        conn.commit()
        return {
            "success": True,
            "deleted": entity_id,
            "referenced_by_rules": rule_refs,
            "referenced_by_relationships": rel_refs,
        }
    finally:
        conn.close()


def count_entities() -> int:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS c FROM ontology_entities")
            return cur.fetchone()["c"]
    finally:
        conn.close()


def upsert_entity(data: Dict[str, Any]) -> Dict[str, Any]:
    """按 entity_id 幂等写入（存在则更新核心字段，不存在则插入）。批量导入用。"""
    d = _clean(data, ENTITY_WRITABLE)
    if not d.get("entity_id"):
        return {"success": False, "error": "entity_id 为必填"}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            updates = ", ".join(
                f"`{k}`=VALUES(`{k}`)" for k in d if k != "entity_id"
            )
            cur.execute(
                f"INSERT INTO ontology_entities ({cols}) VALUES ({ph}) "
                f"ON DUPLICATE KEY UPDATE {updates}",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("upsert 实体失败: %s", e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════
# 二、规则 rules
# ══════════════════════════════════════════════════════════════
def _compute_rpn(d: Dict[str, Any]) -> None:
    """rpn = S×O×D 自动计算；显式传入 rpn 时优先保留。"""
    if "rpn" in d and d["rpn"] is not None:
        return
    s, o, dd = d.get("sev"), d.get("occ"), d.get("detect")
    if all(v is not None for v in (s, o, dd)):
        d["rpn"] = int(s) * int(o) * int(dd)


def create_rule(data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, RULE_WRITABLE)
    if not d.get("rule_id"):
        return {"success": False, "error": "rule_id 为必填字段"}
    _compute_rpn(d)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            cur.execute(
                f"INSERT INTO ontology_rules ({cols}) VALUES ({ph})",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid, "rpn": d.get("rpn")}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("创建规则唯一键冲突: %s", e)
        return {"success": False, "error": f"规则 ID 已存在: {d.get('rule_id')}"}
    finally:
        conn.close()


def get_rule(rule_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT * FROM ontology_rules WHERE rule_id=%s", (rule_id,)
            )
            return _hydrate("ontology_rules", cur.fetchone())
    finally:
        conn.close()


def list_rules(
    step: Optional[str] = None,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    class_: Optional[str] = None,
    min_rpn: Optional[int] = None,
    sort_by: str = "rpn",
    order: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询规则。sort_by 白名单: rpn/sev/occ/detect/id；order: asc/desc。"""
    where, args = [], []
    if step:
        where.append("step=%s")
        args.append(step)
    if status:
        where.append("status=%s")
        args.append(status)
    if class_:
        where.append("class=%s")
        args.append(class_)
    if min_rpn is not None:
        where.append("rpn>=%s")
        args.append(int(min_rpn))
    if keyword:
        where.append("(cause LIKE %s OR failure_mode LIKE %s OR effect LIKE %s)")
        kw = f"%{keyword}%"
        args.extend([kw, kw, kw])
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    sort_col = sort_by if sort_by in ("rpn", "sev", "occ", "detect", "id") else "rpn"
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(f"SELECT COUNT(*) AS c FROM ontology_rules {sql_where}", args)
            total = cur.fetchone()["c"]
            cur.execute(
                f"SELECT * FROM ontology_rules {sql_where} "
                f"ORDER BY {sort_col} {direction} LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            rows = _hydrate_rows("ontology_rules", cur.fetchall())
        return rows, total
    finally:
        conn.close()


def update_rule(rule_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, RULE_WRITABLE)
    if not d:
        return {"success": False, "error": "没有可更新的字段"}
    _compute_rpn(d)
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_rules WHERE rule_id=%s",
                (rule_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"规则 {rule_id} 不存在"}
            sets = ", ".join(f"`{k}`=%s" for k in d)
            cur.execute(
                f"UPDATE ontology_rules SET {sets} WHERE rule_id=%s",
                tuple(d.values()) + (rule_id,),
            )
        conn.commit()
        return {"success": True, "affected": cur.rowcount, "rpn": d.get("rpn")}
    finally:
        conn.close()


def delete_rule(rule_id: str) -> Dict[str, Any]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_rules WHERE rule_id=%s",
                (rule_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"规则 {rule_id} 不存在"}
            cur.execute("DELETE FROM ontology_rules WHERE rule_id=%s", (rule_id,))
        conn.commit()
        return {"success": True, "deleted": rule_id}
    finally:
        conn.close()


def count_rules() -> int:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS c FROM ontology_rules")
            return cur.fetchone()["c"]
    finally:
        conn.close()


def upsert_rule(data: Dict[str, Any]) -> Dict[str, Any]:
    """按 rule_id 幂等写入（批量导入用）。"""
    d = _clean(data, RULE_WRITABLE)
    if not d.get("rule_id"):
        return {"success": False, "error": "rule_id 为必填"}
    _compute_rpn(d)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            updates = ", ".join(f"`{k}`=VALUES(`{k}`)" for k in d if k != "rule_id")
            cur.execute(
                f"INSERT INTO ontology_rules ({cols}) VALUES ({ph}) "
                f"ON DUPLICATE KEY UPDATE {updates}",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("upsert 规则失败: %s", e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════
# 三、关系 relationships
# ══════════════════════════════════════════════════════════════
def create_relationship(data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, REL_WRITABLE)
    if not (d.get("source_id") and d.get("target_id") and d.get("predicate")):
        return {"success": False, "error": "source_id/target_id/predicate 为必填字段"}
    if not d.get("rel_id"):
        d["rel_id"] = f"REL-{d['source_id']}-{d['target_id']}-{len(d['predicate'])}"
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            cur.execute(
                f"INSERT INTO ontology_relationships ({cols}) VALUES ({ph})",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid, "rel_id": d["rel_id"]}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("创建关系唯一键冲突: %s", e)
        return {
            "success": False,
            "error": f"关系已存在: {d.get('source_id')} -{d.get('predicate')}-> {d.get('target_id')}",
        }
    finally:
        conn.close()


def get_relationship(rel_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT * FROM ontology_relationships WHERE rel_id=%s", (rel_id,)
            )
            return _hydrate("ontology_relationships", cur.fetchone())
    finally:
        conn.close()


def list_relationships(
    source_id: Optional[str] = None,
    target_id: Optional[str] = None,
    predicate: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> Tuple[List[Dict[str, Any]], int]:
    where, args = [], []
    if source_id:
        where.append("source_id=%s")
        args.append(source_id)
    if target_id:
        where.append("target_id=%s")
        args.append(target_id)
    if predicate:
        where.append("predicate=%s")
        args.append(predicate)
    if status:
        where.append("status=%s")
        args.append(status)
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM ontology_relationships {sql_where}", args
            )
            total = cur.fetchone()["c"]
            cur.execute(
                f"SELECT * FROM ontology_relationships {sql_where} "
                "ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            rows = _hydrate_rows("ontology_relationships", cur.fetchall())
        return rows, total
    finally:
        conn.close()


def update_relationship(rel_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, REL_WRITABLE)
    if not d:
        return {"success": False, "error": "没有可更新的字段"}
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_relationships WHERE rel_id=%s",
                (rel_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"关系 {rel_id} 不存在"}
            sets = ", ".join(f"`{k}`=%s" for k in d)
            cur.execute(
                f"UPDATE ontology_relationships SET {sets} WHERE rel_id=%s",
                tuple(d.values()) + (rel_id,),
            )
        conn.commit()
        return {"success": True, "affected": cur.rowcount}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("更新关系唯一键冲突: %s", e)
        return {"success": False, "error": "更新导致关系唯一键冲突"}
    finally:
        conn.close()


def delete_relationship(rel_id: str) -> Dict[str, Any]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_relationships WHERE rel_id=%s",
                (rel_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"关系 {rel_id} 不存在"}
            cur.execute("DELETE FROM ontology_relationships WHERE rel_id=%s", (rel_id,))
        conn.commit()
        return {"success": True, "deleted": rel_id}
    finally:
        conn.close()


def count_relationships() -> int:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS c FROM ontology_relationships")
            return cur.fetchone()["c"]
    finally:
        conn.close()


def upsert_relationship(data: Dict[str, Any]) -> Dict[str, Any]:
    """按 (source_id, target_id, predicate) 幂等写入（批量导入用）。"""
    d = _clean(data, REL_WRITABLE)
    if not (d.get("source_id") and d.get("target_id") and d.get("predicate")):
        return {"success": False, "error": "source_id/target_id/predicate 为必填"}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            updates = ", ".join(
                f"`{k}`=VALUES(`{k}`)"
                for k in d
                if k not in ("source_id", "target_id", "predicate")
            )
            cur.execute(
                f"INSERT INTO ontology_relationships ({cols}) VALUES ({ph}) "
                f"ON DUPLICATE KEY UPDATE {updates}",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("upsert 关系失败: %s", e)
        return {"success": False, "error": str(e)}
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════
# 四、导入文档 documents
# ══════════════════════════════════════════════════════════════
def create_document(data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, DOC_WRITABLE)
    if not d.get("doc_id") or not d.get("file_name"):
        return {"success": False, "error": "doc_id/file_name 为必填字段"}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            cur.execute(
                f"INSERT INTO ontology_documents ({cols}) VALUES ({ph})",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    except pymysql.IntegrityError as e:
        conn.rollback()
        logger.warning("创建文档记录唯一键冲突: %s", e)
        return {"success": False, "error": f"文档 ID 已存在: {d.get('doc_id')}"}
    finally:
        conn.close()


def get_document(doc_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT * FROM ontology_documents WHERE doc_id=%s", (doc_id,)
            )
            return _hydrate("ontology_documents", cur.fetchone())
    finally:
        conn.close()


def list_documents(
    status: Optional[str] = None, page: int = 1, page_size: int = 20
) -> Tuple[List[Dict[str, Any]], int]:
    where, args = [], []
    if status:
        where.append("status=%s")
        args.append(status)
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM ontology_documents {sql_where}", args
            )
            total = cur.fetchone()["c"]
            cur.execute(
                f"SELECT doc_id, file_name, file_type, status, error, "
                "JSON_LENGTH(COALESCE(draft,'{}')) AS draft_size, created_at, updated_at "
                f"FROM ontology_documents {sql_where} "
                "ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            rows = cur.fetchall()
        return rows, total
    finally:
        conn.close()


def update_document(doc_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, DOC_WRITABLE)
    if not d:
        return {"success": False, "error": "没有可更新的字段"}
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_documents WHERE doc_id=%s",
                (doc_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"文档 {doc_id} 不存在"}
            sets = ", ".join(f"`{k}`=%s" for k in d)
            cur.execute(
                f"UPDATE ontology_documents SET {sets} WHERE doc_id=%s",
                tuple(d.values()) + (doc_id,),
            )
        conn.commit()
        return {"success": True, "affected": cur.rowcount}
    finally:
        conn.close()


def delete_document(doc_id: str) -> Dict[str, Any]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_documents WHERE doc_id=%s",
                (doc_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"文档 {doc_id} 不存在"}
            cur.execute("DELETE FROM ontology_documents WHERE doc_id=%s", (doc_id,))
        conn.commit()
        return {"success": True, "deleted": doc_id}
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════
# 五、导入任务 jobs
# ══════════════════════════════════════════════════════════════
def create_job(data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, JOB_WRITABLE)
    if not d.get("job_id") or not d.get("job_type"):
        return {"success": False, "error": "job_id/job_type 为必填字段"}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(f"`{k}`" for k in d)
            ph = ", ".join(["%s"] * len(d))
            cur.execute(
                f"INSERT INTO ontology_import_jobs ({cols}) VALUES ({ph})",
                tuple(d.values()),
            )
        conn.commit()
        return {"success": True, "id": cur.lastrowid}
    finally:
        conn.close()


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT * FROM ontology_import_jobs WHERE job_id=%s", (job_id,)
            )
            return _hydrate("ontology_import_jobs", cur.fetchone())
    finally:
        conn.close()


def list_jobs(
    doc_id: Optional[str] = None,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Tuple[List[Dict[str, Any]], int]:
    where, args = [], []
    if doc_id:
        where.append("doc_id=%s")
        args.append(doc_id)
    if job_type:
        where.append("job_type=%s")
        args.append(job_type)
    if status:
        where.append("status=%s")
        args.append(status)
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM ontology_import_jobs {sql_where}", args
            )
            total = cur.fetchone()["c"]
            cur.execute(
                f"SELECT * FROM ontology_import_jobs {sql_where} "
                "ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            rows = _hydrate_rows("ontology_import_jobs", cur.fetchall())
        return rows, total
    finally:
        conn.close()


def update_job(job_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    d = _clean(data, JOB_WRITABLE)
    if not d:
        return {"success": False, "error": "没有可更新的字段"}
    conn = get_connection()
    try:
        with conn.cursor(DictCursor) as cur:
            cur.execute(
                "SELECT COUNT(*) AS c FROM ontology_import_jobs WHERE job_id=%s",
                (job_id,),
            )
            if cur.fetchone()["c"] == 0:
                return {"success": False, "error": f"任务 {job_id} 不存在"}
            sets = ", ".join(f"`{k}`=%s" for k in d)
            if "finished_at" in d and d["finished_at"] == "NOW":
                sets = sets.replace("`finished_at`=%s", "`finished_at`=NOW()")
                d.pop("finished_at")
            cur.execute(
                f"UPDATE ontology_import_jobs SET {sets} WHERE job_id=%s",
                tuple(d.values()) + (job_id,),
            )
        conn.commit()
        return {"success": True, "affected": cur.rowcount}
    finally:
        conn.close()


def finish_job(job_id: str, success: bool, detail: Optional[Dict[str, Any]] = None) -> None:
    """任务结束：置状态 + 完成时间。"""
    update_job(
        job_id,
        {
            "status": "success" if success else "failed",
            "detail": detail or {},
            "finished_at": "NOW",
        },
    )
