# -*- coding: utf-8 -*-
"""质量层 DAO —— ``cc_capability_index`` / ``cc_spc_limits`` / 规范限。

表结构见 ``db_schema/sql/quality.sql``（DDL 是唯一真相源）；本模块只做读写。

命名对照（源项目 → 长城）
--------------------------
============================  ================================
源项目                         本项目
============================  ================================
``process_capability_index``   ``cc_capability_index``
``spc_control_limits``         ``cc_spc_limits``
``spc_xbar_r_limits``          「并入 ``cc_spc_limits.chart_type='xbar-r'``」
``device_parameter_specifications``  「不落库 → ``conf/cc_spec_limits.json``」
``metric_field``               ``param``（响应里保留 ``metric_field`` 别名）
``bucket`` = 产线桶             ``bucket`` = ``changcheng_line_ts``（单产线）
============================  ================================

规范限 CRUD **不在这里重新实现**，全部委托 :mod:`skills/_shared/cc_specs.py`
（文件级原子写 + 排它锁）。本文件里的 ``*_specification`` 函数只是把
「源项目的 MySQL DAO 签名」翻译成「文件后端」，这样迁移来的路由/子代理
不用改调用方式。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.paths import ensure_skill_path

logger = logging.getLogger("quality_control.quality_repo")

#: 单产线时序桶名（与 ``dict/ts_mapping.json`` 一致）
BUCKET = "changcheng_line_ts"

#: 能力指数类型
INDEX_TYPES = ("CPK", "CMK")

#: 阶段
PHASES = ("production", "commissioning")

#: ``cc_capability_index`` 可写列
CAP_COLS = (
    "device_id", "param", "bucket", "index_type", "phase",
    "cpk_value", "cp_value", "cpu_value", "cpl_value",
    "cm_value", "cmk_value",
    "mean_value", "sigma_value", "sigma_short", "sigma_long",
    "sigma_method", "lsl", "usl", "target", "sample_size",
    "capability_level", "spec_source", "profile",
    "window_start", "window_end", "material_batch", "operator_id",
    "source", "calculated_at",
)

#: ``cc_spc_limits`` 可写列
SPC_COLS = (
    "device_id", "param", "bucket", "chart_type",
    "cl", "ucl", "lcl", "ucl_2sigma", "lcl_2sigma",
    "sigma_value", "sigma_method", "subgroup_size",
    "sample_size", "raw_count", "removed_count", "profile",
    "window_start", "window_end", "calculated_at",
)


# ---------------------------------------------------------------------------
# 连接
# ---------------------------------------------------------------------------
def _conn():
    """取得一个 pymysql 连接（默认元组游标；调用方负责 close）。"""
    from core.config_manager import get_connection

    return get_connection()


def _fetch_all(sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    import pymysql

    conn = _conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall() or [])
    finally:
        conn.close()


def _fetch_one(sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _fetch_all(sql, params)
    return rows[0] if rows else None


def _execute(sql: str, params: Sequence[Any] = ()) -> Tuple[int, Optional[int]]:
    """执行写语句并提交，返回 ``(rowcount, lastrowid)``。"""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            affected = cur.rowcount
            last_id = cur.lastrowid
        conn.commit()
        return affected, last_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _str(v: Any) -> Optional[str]:
    s = str(v).strip() if v is not None else ""
    return s or None


def _alias(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """给行补上源项目字段名别名（``metric_field`` / ``cpk_value`` 等）。"""
    if not row:
        return row
    row = dict(row)
    row.setdefault("metric_field", row.get("param"))
    if "sample_size" not in row and "n" in row:
        row["sample_size"] = row.get("n")
    for k in ("cpk_value", "cp_value", "sigma_value", "mean_value"):
        if row.get(k) is not None:
            row[k] = _num(row[k])
    return row


# ---------------------------------------------------------------------------
# 建表钩子
# ---------------------------------------------------------------------------
def init_quality_tables() -> Dict[str, Any]:
    """``core.app_lifecycle`` 的可选补丁钩子。

    DDL 已经由 ``db_schema.init_all_tables()`` 统一执行过，这里只做**幂等复核**：
    确认两张质量表存在，缺失就补建。任何异常都记录后返回，不阻断启动。
    """
    out: Dict[str, Any] = {"ok": False, "tables": [], "created": [], "error": None}
    try:
        from db_schema import get_table_ddl, init_all_tables

        exist = _fetch_all(
            "SELECT table_name AS t FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name IN (%s, %s)",
            ("cc_capability_index", "cc_spc_limits"),
        )
        present = {r["t"] for r in exist}
        out["tables"] = sorted(present)
        missing = [t for t in ("cc_capability_index", "cc_spc_limits") if t not in present]
        if not missing:
            out["ok"] = True
            return out

        conn = _conn()
        try:
            ddl = get_table_ddl()
            with conn.cursor() as cur:
                for name in missing:
                    stmt = ddl.get(name)
                    if not stmt:
                        logger.warning("质量表 DDL 缺失，无法补建 | %s", name)
                        continue
                    cur.execute(stmt)
                    out["created"].append(name)
            conn.commit()
        finally:
            conn.close()
        out["ok"] = True
        logger.info("质量表补建完成 | %s", out["created"])
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        logger.error("质量表初始化失败（服务继续启动）| %s", out["error"])
    return out


# ---------------------------------------------------------------------------
# cc_capability_index
# ---------------------------------------------------------------------------
def save_capability_index(data: Dict[str, Any]) -> int:
    """插入一条能力指数快照，返回自增 id。"""
    row = {c: data.get(c) for c in CAP_COLS if c in data}
    # DDL 里这些列是 NOT NULL DEFAULT：显式插入 None 会绕过 DEFAULT 报 1048，
    # 所以用 falsy 判断而不是 setdefault（key 存在但值为 None 时 setdefault 无效）。
    row["bucket"] = row.get("bucket") or BUCKET
    row["phase"] = row.get("phase") or "production"
    row["index_type"] = (row.get("index_type") or "CPK").upper()
    if not row.get("device_id") or not row.get("param"):
        raise ValueError("device_id 与 param 必填")
    if not row.get("calculated_at"):
        from datetime import datetime

        row["calculated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cols = [c for c in CAP_COLS if c in row]
    sql = (f"INSERT INTO cc_capability_index ({', '.join(cols)}) "
           f"VALUES ({', '.join(['%s'] * len(cols))})")
    _, rid = _execute(sql, [row[c] for c in cols])
    logger.info("能力指数落库 | %s/%s %s id=%s", row["device_id"], row["param"],
                row.get("index_type"), rid)
    return int(rid or 0)


def get_latest_capability_index(device_id: str, param: str, *,
                               index_type: str = "CPK",
                               phase: Optional[str] = None,
                               bucket: Optional[str] = None
                               ) -> Optional[Dict[str, Any]]:
    """取最新一条能力指数快照。"""
    sql = ("SELECT * FROM cc_capability_index WHERE device_id=%s AND param=%s "
           "AND index_type=%s")
    args: List[Any] = [device_id, param, (index_type or "CPK").upper()]
    if phase:
        sql += " AND phase=%s"
        args.append(phase)
    if bucket:
        sql += " AND bucket=%s"
        args.append(bucket)
    sql += " ORDER BY calculated_at DESC, id DESC LIMIT 1"
    return _alias(_fetch_one(sql, args))


def list_capability_trend(device_id: str, param: str, *,
                          index_type: str = "CPK",
                          phase: Optional[str] = None,
                          start: Optional[str] = None,
                          end: Optional[str] = None,
                          limit: int = 90,
                          bucket: Optional[str] = None
                          ) -> List[Dict[str, Any]]:
    """能力指数趋势（**按计算时间升序**返回，方便前端直接画折线）。"""
    sql = ("SELECT * FROM cc_capability_index WHERE device_id=%s AND param=%s "
           "AND index_type=%s")
    args: List[Any] = [device_id, param, (index_type or "CPK").upper()]
    if phase:
        sql += " AND phase=%s"
        args.append(phase)
    if bucket:
        sql += " AND bucket=%s"
        args.append(bucket)
    if start:
        sql += " AND calculated_at >= %s"
        args.append(start)
    if end:
        sql += " AND calculated_at <= %s"
        args.append(end)
    sql += " ORDER BY calculated_at DESC, id DESC LIMIT %s"
    args.append(max(1, min(int(limit or 90), 1000)))
    rows = _fetch_all(sql, args)
    rows.reverse()  # 降序取最近 N 条 → 反转成升序
    return [_alias(r) for r in rows]


def list_capability_dashboard(*, bucket: Optional[str] = None,
                              index_type: str = "CPK",
                              phase: Optional[str] = None,
                              device_id: Optional[str] = None
                              ) -> List[Dict[str, Any]]:
    """看板：每个 ``(device_id, param)`` 只取最新一条快照。"""
    it = (index_type or "CPK").upper()
    sub = ("SELECT MAX(id) AS mid FROM cc_capability_index "
           "WHERE index_type=%s")
    args: List[Any] = [it]
    if bucket:
        sub += " AND bucket=%s"
        args.append(bucket)
    if phase:
        sub += " AND phase=%s"
        args.append(phase)
    if device_id:
        sub += " AND device_id=%s"
        args.append(device_id)
    sub += " GROUP BY device_id, param"

    sql = (f"SELECT c.* FROM cc_capability_index c "
           f"JOIN ({sub}) t ON c.id = t.mid "
           f"ORDER BY c.device_id, c.param")
    return [_alias(r) for r in _fetch_all(sql, args)]


def count_capability_index(**filters: Any) -> int:
    """计数（测试与验收用）。"""
    sql = "SELECT COUNT(*) AS n FROM cc_capability_index WHERE 1=1"
    args: List[Any] = []
    for k in ("device_id", "param", "index_type", "phase"):
        if filters.get(k):
            sql += f" AND {k}=%s"
            args.append(filters[k])
    row = _fetch_one(sql, args)
    return int((row or {}).get("n") or 0)


# ---------------------------------------------------------------------------
# cc_spc_limits
# ---------------------------------------------------------------------------
def save_spc_control_limit(data: Dict[str, Any]) -> int:
    """插入一条控制限快照，返回自增 id。"""
    row = {c: data.get(c) for c in SPC_COLS if c in data}
    # 同上：NOT NULL DEFAULT 列不能用 None 显式插入
    row["bucket"] = row.get("bucket") or BUCKET
    row["chart_type"] = row.get("chart_type") or "individual"
    if not row.get("device_id") or not row.get("param"):
        raise ValueError("device_id 与 param 必填")
    if not row.get("calculated_at"):
        from datetime import datetime

        row["calculated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cols = [c for c in SPC_COLS if c in row]
    sql = (f"INSERT INTO cc_spc_limits ({', '.join(cols)}) "
           f"VALUES ({', '.join(['%s'] * len(cols))})")
    _, rid = _execute(sql, [row[c] for c in cols])
    return int(rid or 0)


def get_latest_spc_control_limit(device_id: str, param: str, *,
                                 bucket: Optional[str] = None,
                                 chart_type: Optional[str] = None
                                 ) -> Optional[Dict[str, Any]]:
    """取最新一条控制限。"""
    sql = "SELECT * FROM cc_spc_limits WHERE device_id=%s AND param=%s"
    args: List[Any] = [device_id, param]
    if bucket:
        sql += " AND bucket=%s"
        args.append(bucket)
    if chart_type:
        sql += " AND chart_type=%s"
        args.append(chart_type)
    sql += " ORDER BY calculated_at DESC, id DESC LIMIT 1"
    return _alias(_fetch_one(sql, args))


def list_spc_control_limits(device_id: str, param: str, *,
                            bucket: Optional[str] = None,
                            chart_type: Optional[str] = None,
                            limit: int = 30) -> List[Dict[str, Any]]:
    """控制限历史（按计算时间降序，最新在前）。"""
    sql = "SELECT * FROM cc_spc_limits WHERE device_id=%s AND param=%s"
    args: List[Any] = [device_id, param]
    if bucket:
        sql += " AND bucket=%s"
        args.append(bucket)
    if chart_type:
        sql += " AND chart_type=%s"
        args.append(chart_type)
    sql += " ORDER BY calculated_at DESC, id DESC LIMIT %s"
    args.append(max(1, min(int(limit or 30), 500)))
    return [_alias(r) for r in _fetch_all(sql, args)]


# ---------------------------------------------------------------------------
# 规范限（委托 cc_specs.py，文件后端）
# ---------------------------------------------------------------------------
def _specs():
    ensure_skill_path()
    import cc_specs  # type: ignore

    return cc_specs


def list_specifications(*, device_id: Optional[str] = None,
                        metric_field: Optional[str] = None,
                        bucket: Optional[str] = None,
                        enabled_only: bool = False,
                        keyword: Optional[str] = None,
                        page: int = 1, page_size: int = 50
                        ) -> Tuple[List[Dict[str, Any]], int]:
    """分页列出规范限。``bucket`` 仅为签名兼容（单产线）。"""
    data = _specs().list_specs(device_id=device_id, enabled_only=enabled_only,
                               keyword=keyword)
    items = data["items"]
    if metric_field:
        mf = str(metric_field).strip().upper()
        items = [it for it in items if str(it.get("param") or "").upper() == mf]
    total = len(items)
    page = max(1, int(page or 1))
    size = max(1, min(int(page_size or 50), 500))
    return items[(page - 1) * size: page * size], total


def get_specification(device_id: str, metric_field: str,
                      bucket: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """取一条规范限的**原始配置**（不含字典回落）。"""
    return _specs().get(device_id, metric_field)


def get_specification_for_calc(device_id: str, metric_field: str,
                               bucket: Optional[str] = None) -> Dict[str, Any]:
    """计算引擎用：带字典回落的完整解析结果（见 ``cc_specs.resolve``）。"""
    return _specs().resolve(device_id, metric_field)


def create_specification(data: Dict[str, Any]) -> Dict[str, Any]:
    """新建规范限。重复键 → ``{"success": False, "error": ...}``（对齐源项目语义）。"""
    dev = data.get("device_id") or data.get("deviceId")
    par = data.get("metric_field") or data.get("param") or data.get("paramCode")
    if not dev or not par:
        return {"success": False, "error": "device_id 与 metric_field 必填"}
    if _specs().get(dev, par) is not None:
        return {"success": False, "error": f"规范限已存在：{dev}|{par}，请用 PUT 更新"}
    payload = {k: data[k] for k in _specs().WRITABLE if k in data}
    payload.setdefault("requiresReview", False)
    try:
        return _specs().upsert(dev, par, payload, actor=data.get("updatedBy"))
    except ValueError as exc:
        return {"success": False, "error": str(exc)}


def update_specification(device_id: str, metric_field: str,
                         data: Dict[str, Any]) -> Dict[str, Any]:
    """局部更新规范限（未传的字段保持原值）。"""
    if _specs().get(device_id, metric_field) is None:
        return {"success": False, "error": f"规范限不存在：{device_id}|{metric_field}"}
    payload = {k: data[k] for k in _specs().WRITABLE if k in data}
    try:
        return _specs().upsert(device_id, metric_field, payload,
                               actor=data.get("updatedBy"))
    except ValueError as exc:
        return {"success": False, "error": str(exc)}


def delete_specification(device_id: str, metric_field: str,
                         bucket: Optional[str] = None) -> Dict[str, Any]:
    """删除规范限（幂等）。"""
    return _specs().delete(device_id, metric_field)


def list_enabled_specs(bucket: Optional[str] = None) -> List[Dict[str, Any]]:
    """全部启用的规范限（批量计算 CPK 用）。"""
    return _specs().list_specs(enabled_only=True)["items"]


def spec_meta() -> Dict[str, Any]:
    """规范限配置元信息。"""
    return _specs().meta()


# ---------------------------------------------------------------------------
# 自述
# ---------------------------------------------------------------------------
def describe_storage() -> Dict[str, Any]:
    """质量层存储自述（``/api/quality/overview`` 用）。"""
    out: Dict[str, Any] = {"bucket": BUCKET, "tables": {}, "specs": {}}
    try:
        for t in ("cc_capability_index", "cc_spc_limits"):
            row = _fetch_one(f"SELECT COUNT(*) AS n FROM {t}")
            out["tables"][t] = int((row or {}).get("n") or 0)
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    try:
        out["specs"] = {"count": spec_meta().get("count")}
    except Exception as exc:  # noqa: BLE001
        out["specs"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


__all__ = [
    "BUCKET", "INDEX_TYPES", "PHASES", "CAP_COLS", "SPC_COLS",
    "init_quality_tables",
    "save_capability_index", "get_latest_capability_index",
    "list_capability_trend", "list_capability_dashboard", "count_capability_index",
    "save_spc_control_limit", "get_latest_spc_control_limit",
    "list_spc_control_limits",
    "list_specifications", "get_specification", "get_specification_for_calc",
    "create_specification", "update_specification", "delete_specification",
    "list_enabled_specs", "spec_meta", "describe_storage",
]
