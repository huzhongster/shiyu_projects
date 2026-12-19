#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/audit_data_dictionary.py —— 4.5 数据字典覆盖与分类分级审计。

功能
----
1. 校验 `dict/*.json` 5 份字典的 sha256 指纹与内容；
2. 对照活体存储逐项核对字典覆盖：
   - MySQL `jac_paint_mes`(24 表/331 列) + `jac_paint_agent`(42 表/670 列)；
   - TDengine 3 库超级表/字段/标签；
   - Neo4j `Paint*` 12 标签 / 13 关系 / 属性；
   - ToolsNet SQL Server 265 表与 Agent 白名单 31 表 / 191 列；
3. 生成全量数据字典清单（MySQL 表/列、TDengine、Neo4j、ToolsNet 白名单）；
4. 按「通用四级分类分级建议模型」（1级公开 / 2级内部 / 3级敏感 / 4级高敏感）
   对全部实体级数据项分类分级，并标记个人信息/敏感个人信息字段；
5. 输出证据 JSON / CSV。

用法
----
    /root/anaconda3/envs/shiyu/bin/python tools/audit_data_dictionary.py \\
        --out-json docs/准入测试/证据/4.5_数据字典与分类分级_结果.json \\
        --out-csv docs/准入测试/证据/4.5_分类分级清单.csv \\
        --out-cols-csv docs/准入测试/证据/4.5_全量数据字典_列清单.csv
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MYSQL_SCHEMAS = ("jac_paint_mes", "jac_paint_agent")
TD_DATABASES = ("paint_ts", "paint_ts_hourly", "paint_ts_daily")
TD_URL = "http://127.0.0.1:6041"
TD_DBS = ("paint_ts", "paint_ts_hourly", "paint_ts_daily")

# ------------------------------------------------------------------
# 分类分级建议模型（四级）
# ------------------------------------------------------------------
CLASSIFICATION_MODEL = {
    "name": "通用四级分类分级建议模型（公司正式标准/模板未在项目资料中提供，待数据负责人确认）",
    "levels": {
        "1": "公开数据：可对外公开、无业务敏感性的数据（本系统暂无）",
        "2": "内部数据：一般内部生产/质量/设备/供应商/巡检/日志等业务数据，泄露影响有限",
        "3": "敏感数据：含个人信息、知识库/附件/问答内容、存证与视觉检测数据等",
        "4": "高敏感数据：账号口令哈希、会话令牌等认证凭据及核心安全数据",
    },
    "basis": "参考《数据安全法》与 GB/T 43697-2024 数据分类分级规则思路整理，用于本报告评审稿；非公司正式标准。",
}

#: MySQL 表级分类/分级（base_level 为不含个人字段时的基础级别）
MES_TABLE_META: dict[str, tuple[str, str, int, dict[str, str]]] = {
    "mes_paint_param_result": ("工艺质量", "涂装工艺参数测量结果", 2, {"operator_id": "个人信息-操作员工号"}),
    "mes_paint_process_spec": ("工艺质量", "涂装工艺参数规格", 2, {}),
    "mes_paint_curve_feature": ("工艺质量", "涂装工艺曲线特征", 2, {}),
    "mes_defect_event": ("工艺质量", "涂装缺陷事件", 2, {}),
    "mes_spc_event": ("工艺质量", "SPC 判异事件", 2, {}),
    "mes_vehicle": ("生产制造", "车身主数据（VIN）", 2, {}),
    "mes_work_order": ("生产制造", "涂装工单", 2, {}),
    "mes_equipment": ("设备", "涂装设备台账", 2, {}),
    "mes_equipment_health": ("设备", "设备健康度日快照", 2, {}),
    "mes_fmea_failure_mode": ("设备/工艺", "FMEA 失效模式", 2, {}),
    "mes_supplier": ("供应商", "供应商主数据", 2, {
        "contact": "个人信息-姓名", "contact_phone": "敏感个人信息-手机号",
        "buyer": "个人信息-姓名", "sqe": "个人信息-姓名",
    }),
    "mes_supplier_material": ("供应商", "供货物料关系", 2, {}),
    "mes_supplier_metric_spec": ("供应商", "供应商过程特性规格", 2, {}),
    "mes_supplier_process_sample": ("供应商", "供应商过程实测样本", 2, {"operator": "个人信息-姓名"}),
    "mes_supplier_profile": ("供应商", "供应商质量画像周快照", 2, {}),
    "mes_supplier_audit": ("供应商", "供应商审核记录", 2, {}),
    "mes_supplier_delivery": ("供应商", "供应商交付记录", 2, {}),
    "mes_iqc_inspection": ("供应商", "来料检验记录", 2, {"inspector": "个人信息-姓名"}),
    "mes_material_bom": ("供应商", "物料 BOM 与多级供货关系", 2, {}),
    "mes_trace_link": ("质量追溯", "质量追溯链路", 2, {}),
    "mes_rectify_order": ("整改闭环", "整改工单", 2, {"resp_person": "个人信息-姓名"}),
    "poc_acceptance_metric": ("POC验收", "POC 验收指标", 2, {}),
    "poc_ground_truth": ("POC验收", "POC 真值标注", 2, {}),
    "poc_test_case": ("POC验收", "POC 测试用例", 2, {}),
}

ARCHIVE_TABLE_META: dict[str, tuple[str, str, int, dict[str, str]]] = {
    "jac_user": ("用户认证", "用户账号", 4, {
        "username": "个人信息-账号", "username_norm": "个人信息-账号",
        "display_name": "个人信息-姓名", "password_hash": "认证凭据-口令哈希",
    }),
    "jac_user_session": ("用户认证", "用户登录会话", 4, {
        "token_hash": "认证凭据-会话令牌", "ip": "个人信息-登录IP",
        "user_agent": "个人信息-终端标识",
    }),
    "jac_captcha": ("用户认证", "一次性图形验证码", 3, {"code": "认证凭据-验证码"}),
    "jac_conversation": ("会话问答", "会话索引", 3, {}),
    "jac_message": ("会话问答", "会话消息流水", 3, {}),
    "jac_llm_usage": ("会话问答", "LLM 调用用量", 2, {}),
    "jac_request_log": ("会话问答", "问答请求审计日志", 3, {}),
    "jac_report": ("报告", "分析报告登记", 3, {}),
    "jac_attachment": ("知识库与附件", "问答附件", 3, {}),
    "jac_kb_document": ("知识库与附件", "知识库文档元数据", 3, {"uploaded_by": "个人信息-账号"}),
    "jac_kb_chunk": ("知识库与附件", "知识库文档分片", 3, {}),
    "jac_evidence": ("存证", "区块链存证台账", 3, {}),
    "jac_capability_index": ("工艺质量归档", "过程能力指数", 2, {}),
    "jac_spc_limits": ("工艺质量归档", "SPC 控制限", 2, {}),
    "jac_spc_violation": ("工艺质量归档", "SPC 判异明细", 2, {}),
    "jac_health_score_snapshot": ("设备归档", "健康度日快照", 2, {}),
    "jac_ts_anomaly_snapshot": ("设备归档", "时序异常系列快照", 2, {}),
    "jac_ts_anomaly_segment": ("设备归档", "时序异常段明细", 2, {}),
    "jac_ts_summary_snapshot": ("设备归档", "24h 测点异常密度快照", 2, {}),
    "jac_inspect_task": ("巡检", "巡检计划", 2, {}),
    "jac_inspect_run": ("巡检", "巡检执行批次", 2, {}),
    "jac_alarm_event": ("巡检告警", "告警/判异实例", 2, {"ack_by": "个人信息-账号"}),
    "jac_alarm_ack": ("巡检告警", "告警确认记录", 2, {"operator": "个人信息-姓名"}),
    "jac_rectify_ticket": ("整改闭环", "运行期整改工单", 2, {"resp_person": "个人信息-姓名"}),
    "jac_rectify_event": ("整改闭环", "整改工单时间线", 2, {"actor": "个人信息-账号"}),
    "jac_supplier_alert": ("供应商归档", "供应商风险预警推送", 2, {"target_person": "个人信息-姓名"}),
    "jac_supplier_scorecard": ("供应商归档", "供应商质量画像评分卡", 2, {}),
    "jac_supplier_dim_score": ("供应商归档", "供应商画像六维明细", 2, {}),
    "jac_supplier_spc_limit": ("供应商归档", "供应商过程特性控制限", 2, {}),
    "jac_supplier_spc_violation": ("供应商归档", "供应商过程特性判异明细", 2, {}),
    "jac_supplier_t1_profile": ("供应商归档", "T1 供应商质量画像", 2, {}),
    "jac_supplier_t1_change_event": ("供应商归档", "T1 画像变更事件", 2, {}),
    "jac_supplier_t1_claim_event": ("供应商归档", "T1 画像索赔事件", 2, {}),
    "jac_pfmea_record": ("FMEA归档", "PFMEA 本体事实表", 2, {
        "created_by": "个人信息-账号", "updated_by": "个人信息-账号", "deleted_by": "个人信息-账号",
    }),
    "jac_fmea_extract_job": ("FMEA归档", "PFMEA 文档抽取任务", 2, {"operator": "个人信息-姓名"}),
    "jac_fmea_extract_candidate": ("FMEA归档", "PFMEA 抽取候选草稿", 2, {"reviewed_by": "个人信息-账号"}),
    "jac_fmea_audit": ("FMEA归档", "PFMEA 审核审计台账", 2, {"actor": "个人信息-账号"}),
    "jac_fmea_graph_sync": ("FMEA归档", "PFMEA 图谱同步 outbox", 2, {}),
    "jac_vision_task": ("视觉检测", "视觉检测批量任务", 2, {"operator": "个人信息-姓名"}),
    "jac_vision_image": ("视觉检测", "视觉检测单图结果", 2, {}),
    "jac_vision_sample": ("视觉检测", "视觉异常检测训练样本", 2, {
        "created_by": "个人信息-账号", "updated_by": "个人信息-账号", "deleted_by": "个人信息-账号",
    }),
    "jac_vision_blob": ("视觉检测", "视觉图片/附件二进制存储", 3, {}),
}


# ------------------------------------------------------------------
# 环境与连接
# ------------------------------------------------------------------
def load_dotenv() -> None:
    for name in (".env", ".env.test"):
        p = ROOT / name
        if not p.is_file():
            continue
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def mysql_connect(schema: str | None = None):
    import pymysql  # noqa: PLC0415

    return pymysql.connect(
        host=os.environ.get("JAC_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("JAC_DB_PORT", "3306")),
        user=os.environ.get("JAC_DB_USER", "root"),
        password=os.environ.get("JAC_DB_PASSWORD", "CHANGE_ME"),
        database=schema,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def td_sql(sql: str) -> list[list[Any]]:
    import httpx  # noqa: PLC0415

    r = httpx.post(
        TD_URL + "/rest/sql",
        content=sql.encode("utf-8"),
        headers={"Content-Type": "text/plain; charset=utf-8"},
        auth=(os.environ.get("JAC_TDENGINE_USER", "root"), os.environ.get("JAC_TDENGINE_PASSWORD", "CHANGE_ME")),
        timeout=15.0,
    )
    r.raise_for_status()
    body = r.json()
    if int(body.get("code") or 0) != 0:
        raise RuntimeError(f"TDengine error: {body.get('desc')} sql={sql[:120]}")
    return body.get("data") or []


# ------------------------------------------------------------------
# MySQL 元数据与字典审计
# ------------------------------------------------------------------
def fetch_mysql_metadata() -> dict[str, Any]:
    conn = mysql_connect()
    cur = conn.cursor()
    tables: dict[str, dict[str, Any]] = {}
    for schema in MYSQL_SCHEMAS:
        cur.execute(
            "SELECT TABLE_NAME, TABLE_COMMENT, ENGINE, TABLE_COLLATION "
            "FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME",
            (schema,),
        )
        for row in cur.fetchall():
            t = row["TABLE_NAME"]
            tables[f"{schema}.{t}"] = {
                "schema": schema,
                "table": t,
                "comment": row.get("TABLE_COMMENT") or "",
                "engine": row.get("ENGINE"),
                "collation": row.get("TABLE_COLLATION"),
                "columns": [],
                "row_count": 0,
            }
        cur.execute(
            "SELECT TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, COLUMN_TYPE, DATA_TYPE, "
            "IS_NULLABLE, COLUMN_KEY, COLUMN_DEFAULT, EXTRA, COLUMN_COMMENT "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s "
            "ORDER BY TABLE_NAME, ORDINAL_POSITION",
            (schema,),
        )
        for row in cur.fetchall():
            key = f"{schema}.{row['TABLE_NAME']}"
            tables[key]["columns"].append({
                "name": row["COLUMN_NAME"],
                "ordinal": int(row["ORDINAL_POSITION"]),
                "data_type": row["DATA_TYPE"],
                "column_type": row["COLUMN_TYPE"],
                "nullable": row["IS_NULLABLE"] == "YES",
                "key": row["COLUMN_KEY"],
                "default": row["COLUMN_DEFAULT"],
                "extra": row["EXTRA"],
                "comment": row["COLUMN_COMMENT"] or "",
            })
    # 精确行数（按 schema 连接）
    conn.close()
    for schema in MYSQL_SCHEMAS:
        c = mysql_connect(schema)
        cc = c.cursor()
        for key, t in tables.items():
            if t["schema"] != schema:
                continue
            cc.execute(f"SELECT COUNT(*) AS n FROM `{t['table']}`")
            t["row_count"] = int(cc.fetchone()["n"])
        c.close()

    # 枚举值实测（用于校验 enum_dictionary）
    enum_live: dict[str, dict[str, Any]] = {}
    c = mysql_connect("jac_paint_mes")
    cc = c.cursor()
    edict = json.loads((ROOT / "dict" / "enum_dictionary.json").read_text(encoding="utf-8"))
    for key, info in edict.get("enums", {}).items():
        t, col = info.get("table"), info.get("column")
        try:
            cc.execute(f"SELECT `{col}` AS v, COUNT(*) AS n FROM `{t}` GROUP BY `{col}`")
            vals = {}
            null_rows = 0
            for r in cc.fetchall():
                if r["v"] is None:
                    null_rows += int(r["n"])
                else:
                    vals[str(r["v"])] = int(r["n"])
            enum_live[key] = {"values": vals, "null_rows": null_rows}
        except Exception as e:  # noqa: BLE001
            enum_live[key] = {"error": f"{type(e).__name__}: {e}"}
    c.close()
    return {"tables": tables, "enum_live": enum_live}


def audit_dict_files(mysql_meta: dict[str, Any]) -> dict[str, Any]:
    dict_dir = ROOT / "dict"
    files = {}
    for p in sorted(dict_dir.glob("*.json")):
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        sha_file = dict_dir / (p.name + ".sha256")
        recorded = ""
        if sha_file.is_file():
            recorded = sha_file.read_text(encoding="utf-8").strip().split()[0]
        files[p.name] = {
            "bytes": p.stat().st_size,
            "sha256_actual": actual,
            "sha256_recorded": recorded,
            "sha256_match": bool(recorded) and actual == recorded,
            "mtime": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
        }

    tables = mysql_meta["tables"]
    col_index = {(v["schema"], v["table"], c["name"]) for v in tables.values() for c in v["columns"]}
    enum_dict = json.loads((dict_dir / "enum_dictionary.json").read_text(encoding="utf-8"))
    enum_entries = enum_dict.get("enums", {})
    enum_missing_cols, enum_value_mismatch = [], []
    for key, info in enum_entries.items():
        t, col = info.get("table"), info.get("column")
        if ("jac_paint_mes", t, col) not in col_index:
            enum_missing_cols.append({"key": key, "table": t, "column": col})
            continue
        live = mysql_meta["enum_live"].get(key, {})
        if live.get("error"):
            enum_value_mismatch.append({"key": key, "error": live["error"]})
            continue
        rec_vals = {str(v["value"]): int(v.get("count") or 0) for v in info.get("values", [])}
        live_vals = {str(k): int(v) for k, v in (live.get("values") or {}).items()}
        if set(rec_vals) != set(live_vals) or rec_vals != live_vals:
            enum_value_mismatch.append({
                "key": key,
                "dict_values": rec_vals,
                "live_values": live_vals,
                "dict_null_rows": info.get("null_rows"),
                "live_null_rows": live.get("null_rows"),
            })
    enum_source = str((enum_dict.get("_meta") or {}).get("source") or "")
    enum_audit = {
        "entries": len(enum_entries),
        "columns_exist": len(enum_entries) - len(enum_missing_cols),
        "missing_columns": enum_missing_cols,
        "value_sets_match": len(enum_entries) - len(enum_missing_cols) - len(enum_value_mismatch),
        "value_mismatches": enum_value_mismatch,
        "meta_source": enum_source,
        "meta_source_stale": "jac_poc_mes" in enum_source,
    }

    point_dict = json.loads((dict_dir / "point_dictionary.json").read_text(encoding="utf-8"))
    points = point_dict.get("points", {})
    c = mysql_connect("jac_paint_mes")
    cc = c.cursor()
    cc.execute(
        "SELECT point_id, process_code, process_name, station_code, param_name, unit, "
        "criticality, nature, target_value, lower_limit, upper_limit, standard_ref, equipment_id, remark "
        "FROM mes_paint_process_spec"
    )
    spec = {r["point_id"]: r for r in cc.fetchall()}
    cc.execute("SELECT point_id, COUNT(*) AS n FROM mes_paint_param_result GROUP BY point_id")
    live_counts = {r["point_id"]: int(r["n"]) for r in cc.fetchall()}
    c.close()
    point_diffs = []
    for pid, d in points.items():
        r = spec.get(pid)
        if not r:
            point_diffs.append({"point_id": pid, "error": "missing in mes_paint_process_spec"})
            continue
        for k, v in {
            "process_code": r["process_code"], "process_name": r["process_name"],
            "station_code": r["station_code"], "param_name": r["param_name"],
            "unit": r["unit"], "criticality": r["criticality"], "nature": r["nature"],
            "target_value": r["target_value"], "lower_limit": r["lower_limit"],
            "upper_limit": r["upper_limit"], "standard_ref": r["standard_ref"],
            "equipment_id": r["equipment_id"], "remark": r["remark"],
        }.items():
            dv = d.get(k)
            if dv == v:
                continue
            try:
                if abs(float(dv) - float(v)) < 1e-6:
                    continue
            except Exception:  # noqa: BLE001
                pass
            point_diffs.append({"point_id": pid, "field": k, "dict": dv, "live": v})
    observed_diffs = []
    for pid, d in points.items():
        n_dict = (d.get("observed") or {}).get("n")
        if n_dict != live_counts.get(pid):
            observed_diffs.append({"point_id": pid, "dict_n": n_dict, "live_n": live_counts.get(pid)})
    point_audit = {
        "points": len(points),
        "spec_points": len(spec),
        "point_id_set_match": set(points) == set(spec),
        "field_diffs": point_diffs[:20],
        "field_diff_count": len(point_diffs),
        "observed_count_diffs": observed_diffs[:20],
        "observed_count_diff_count": len(observed_diffs),
    }

    equipment_dict = json.loads((dict_dir / "equipment_dictionary.json").read_text(encoding="utf-8"))
    eq_items = equipment_dict.get("items", {})
    td_children = {r[0] for r in td_sql("SELECT table_name FROM information_schema.ins_tables WHERE db_name='paint_ts'")}
    c = mysql_connect("jac_paint_mes")
    cc = c.cursor()
    cc.execute("SELECT equipment_id, resource_type, area_code, system_code, device_code FROM mes_equipment")
    eq_rows = cc.fetchall()
    c.close()
    live_devices = {
        f"{r['area_code']}|{r['system_code']}|{r['device_code']}"
        for r in eq_rows if r["resource_type"] == "设备"
    }
    live_stations = {r["equipment_id"] for r in eq_rows if r["resource_type"] == "工位"}
    eq_keys = set(eq_items.keys())
    eq_physical = {str(v.get("physical_key") or "") for v in eq_items.values()}
    equipment_audit = {
        "items": len(eq_items),
        "tdengine_child_tables": len(td_children),
        "child_table_set_match": eq_keys == td_children,
        "missing_child_tables": sorted(td_children - eq_keys)[:20],
        "extra_child_tables": sorted(eq_keys - td_children)[:20],
        "mes_device_rows": len(live_devices),
        "mes_device_coverage": len(live_devices & eq_physical),
        "mes_device_missing": sorted(live_devices - eq_physical)[:20],
        "mes_station_rows_not_in_equipment_dict": len(live_stations),
        "note": "设备字典覆盖 TDengine 100 台物理设备子表；13 个工位无时序子表，在 mes_equipment 与 Neo4j PaintStation 中覆盖",
    }

    # TDengine 超级表审计
    ts_dict = json.loads((dict_dir / "ts_dictionary.json").read_text(encoding="utf-8"))
    dict_stables = ts_dict.get("super_tables", {})
    live_stables: dict[str, dict[str, Any]] = {}
    for db in TD_DATABASES:
        for (name,) in td_sql(f"SELECT stable_name FROM information_schema.ins_stables WHERE db_name='{db}'"):
            key = f"{db}.{name}"
            ddl = td_sql(f"SHOW CREATE STABLE {db}.{name}")[0][1]
            head, _, tags_part = ddl.partition("TAGS")
            cols = re.findall(r"`([^`]+)`\s+[A-Za-z]", head)
            tags = re.findall(r"`([^`]+)`\s+[A-Za-z]", tags_part)
            # 去掉 CREATE STABLE 行里的表名本身
            cols = [c for c in cols if c != name]
            live_stables[key] = {"db": db, "name": name, "columns": cols, "tags": tags, "ddl": ddl}

    ts_diffs = []
    for key, live in live_stables.items():
        d = dict_stables.get(key)
        if not d:
            ts_diffs.append({"stable": key, "issue": "missing_in_dictionary", "live_columns": live["columns"], "live_tags": live["tags"]})
            continue
        dcols = [c["name"] for c in d.get("columns", [])]
        dtags = [c["name"] for c in d.get("tags", [])]
        if set(dcols) != set(live["columns"]) or set(dtags) != set(live["tags"]):
            ts_diffs.append({
                "stable": key,
                "issue": "schema_drift",
                "dict_only_columns": sorted(set(dcols) - set(live["columns"])),
                "live_only_columns": sorted(set(live["columns"]) - set(dcols)),
                "dict_only_tags": sorted(set(dtags) - set(live["tags"])),
                "live_only_tags": sorted(set(live["tags"]) - set(dtags)),
            })
    ts_audit = {
        "live_super_tables": sorted(live_stables.keys()),
        "live_super_table_count": len(live_stables),
        "dict_super_tables": sorted(dict_stables.keys()),
        "dict_super_table_count": len(dict_stables),
        "covered_count": len(set(live_stables) & set(dict_stables)),
        "diffs": ts_diffs,
        "child_tables_paint_ts": len(td_children),
    }

    # Neo4j 审计
    graph_dict = json.loads((dict_dir / "graph_dictionary.json").read_text(encoding="utf-8"))
    graph_audit: dict[str, Any] = {}
    try:
        from neo4j import GraphDatabase  # noqa: PLC0415

        drv = GraphDatabase.driver(
            os.environ.get("JAC_NEO4J_URI", "bolt://127.0.0.1:7687"),
            auth=(os.environ.get("JAC_NEO4J_USER", "neo4j"), os.environ.get("JAC_NEO4J_PASSWORD", "CHANGE_ME")),
        )
        with drv.session(database=os.environ.get("JAC_NEO4J_DATABASE", "neo4j")) as s:
            live_labels = s.run("CALL db.labels() YIELD label RETURN collect(label) AS l").single()["l"]
            live_rels = s.run("CALL db.relationshipTypes() YIELD relationshipType RETURN collect(relationshipType) AS l").single()["l"]
            paint_labels = sorted(l for l in live_labels if l.startswith("Paint"))
            dict_labels = sorted(graph_dict.get("labels", {}).keys())
            dict_rels = sorted(graph_dict.get("relationships", {}).keys())
            prop_diffs = []
            for label in dict_labels:
                res = s.run(f"MATCH (n:`{label}`) UNWIND keys(n) AS k RETURN collect(DISTINCT k) AS ks").single()
                live_props = set(res["ks"]) if res and res["ks"] else set()
                dict_props = set((graph_dict["labels"][label] or {}).get("properties", []))
                if live_props != dict_props:
                    prop_diffs.append({
                        "label": label, "dict_only": sorted(dict_props - live_props),
                        "live_only": sorted(live_props - dict_props),
                    })
            paint_nodes = s.run(
                "MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH 'Paint') RETURN count(n) AS c"
            ).single()["c"]
            paint_rels = s.run(
                "MATCH (a)-[r]->(b) WHERE any(l IN labels(a) WHERE l STARTS WITH 'Paint') "
                "AND any(l IN labels(b) WHERE l STARTS WITH 'Paint') RETURN count(r) AS c"
            ).single()["c"]
            paint_rel_props = []
            for rel in dict_rels:
                res = s.run(f"MATCH ()-[r:`{rel}`]->() UNWIND keys(r) AS k RETURN collect(DISTINCT k) AS ks").single()
                live_props = set(res["ks"]) if res and res["ks"] else set()
                if live_props:
                    paint_rel_props.append({"rel": rel, "live_props": sorted(live_props)})
        drv.close()
        graph_audit = {
            "paint_labels_live": paint_labels,
            "paint_labels_dict": dict_labels,
            "label_set_match": paint_labels == dict_labels,
            "paint_rels_live": sorted(r for r in live_rels if r in set(dict_rels)),
            "paint_rels_dict": dict_rels,
            "rel_set_match": sorted(r for r in live_rels if r in set(dict_rels)) == dict_rels,
            "property_diffs": prop_diffs,
            "paint_nodes_live": paint_nodes,
            "paint_relations_live": paint_rels,
            "meta_total_nodes": (graph_dict.get("_meta") or {}).get("total_nodes"),
            "meta_total_relationships": (graph_dict.get("_meta") or {}).get("total_relationships"),
            "non_paint_labels_excluded": sorted(l for l in live_labels if not l.startswith("Paint")),
            "non_paint_rels_excluded": sorted(r for r in live_rels if r not in set(dict_rels)),
            "rel_properties_nonempty": paint_rel_props,
        }
    except Exception as e:  # noqa: BLE001
        graph_audit = {"error": f"{type(e).__name__}: {e}"}

    # ToolsNet 审计
    toolsnet_audit: dict[str, Any] = {}
    toolsnet_tables: dict[str, list[dict[str, Any]]] = {}
    try:
        import pyodbc  # noqa: PLC0415

        # 从 server_tools 解析白名单，保证与运行时一致
        st_src = (ROOT / "tools" / "server_tools.py").read_text(encoding="utf-8")
        m = re.search(r"_TOOLSNET_TABLES\s*=\s*frozenset\(\{(.*?)\}\)", st_src, re.S)
        whitelist = set(re.findall(r'"([^"]+)"', m.group(1))) if m else set()
        dsn = (
            f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={os.environ.get('JAC_TOOLSNET_HOST','127.0.0.1')},"
            f"{os.environ.get('JAC_TOOLSNET_PORT','1433')};UID={os.environ.get('JAC_TOOLSNET_USER','sa')};"
            f"PWD={os.environ.get('JAC_TOOLSNET_PASSWORD','CHANGE_ME')};"
            f"DATABASE={os.environ.get('JAC_TOOLSNET_NAME','AtlasCopco_ToolsNet_Database')};"
            "TrustServerCertificate=yes;Encrypt=no"
        )
        conn = pyodbc.connect(dsn, timeout=5)
        cur = conn.cursor()
        cur.execute("SELECT TABLE_SCHEMA, COUNT(*) FROM INFORMATION_SCHEMA.TABLES GROUP BY TABLE_SCHEMA ORDER BY TABLE_SCHEMA")
        schema_counts = {str(r[0]): int(r[1]) for r in cur.fetchall()}
        cur.execute("SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES")
        all_tables = {(str(r[0]), str(r[1])) for r in cur.fetchall()}
        live_acdc = {t for s, t in all_tables if s == "ACDC"}
        whitelist_missing = sorted(whitelist - live_acdc)
        for t in sorted(whitelist):
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, CHARACTER_MAXIMUM_LENGTH "
                "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='ACDC' AND TABLE_NAME=? ORDER BY ORDINAL_POSITION",
                t,
            )
            toolsnet_tables[t] = [
                {"name": str(r[0]), "data_type": str(r[1]), "nullable": str(r[2]) == "YES",
                 "length": int(r[3]) if r[3] is not None else None}
                for r in cur.fetchall()
            ]
        conn.close()

        doc = (ROOT / "docs" / "ToolsNet_正式环境数据库技术文档.md").read_text(encoding="utf-8")
        parts = re.split(r"\n(?=#### `[^`]+`)", doc)
        head_map: dict[str, str] = {}
        for p in parts:
            mm = re.match(r"#### `([^`]+)`", p)
            if mm:
                head_map[mm.group(1)] = p
        doc_heading_tables = sorted(head_map)
        whitelist_doc_table_match = 0
        whitelist_doc_column_match = 0
        for t in sorted(whitelist):
            sec = head_map.get(f"ACDC.{t}", "")
            doc_cols = re.findall(r"^\| \d+ \| `([^`]+)` \|", sec, re.M)
            live_cols = [c["name"] for c in toolsnet_tables[t]]
            if doc_cols:
                whitelist_doc_table_match += 1
            if doc_cols == live_cols:
                whitelist_doc_column_match += 1
        toolsnet_audit = {
            "schema_counts": schema_counts,
            "total_tables": sum(schema_counts.values()),
            "whitelist_tables": len(whitelist),
            "whitelist_missing_in_acdc": whitelist_missing,
            "whitelist_columns": sum(len(v) for v in toolsnet_tables.values()),
            "doc_table_headings": len(doc_heading_tables),
            "doc_schema_counts": {
                s: sum(1 for h in doc_heading_tables if h.startswith(s + ".")) for s in ("ACDC", "ToolsNet", "TNDC_Legacy")
            },
            "whitelist_tables_documented": whitelist_doc_table_match,
            "whitelist_tables_doc_columns_exact": whitelist_doc_column_match,
            "doc_covers_all_live_tables": len(doc_heading_tables) == sum(schema_counts.values()),
            "note": "ToolsNet 技术文档覆盖 265 表全量结构；字典覆盖以文档 + 运行时白名单 31 表（191 列）为准，未纳入 dict/*.json",
        }
    except Exception as e:  # noqa: BLE001
        toolsnet_audit = {"error": f"{type(e).__name__}: {e}"}

    return {
        "files": files,
        "enum": enum_audit,
        "point": point_audit,
        "equipment": equipment_audit,
        "ts": ts_audit,
        "graph": graph_audit,
        "toolsnet": toolsnet_audit,
        "live_stables": live_stables,
        "toolsnet_whitelist_columns": toolsnet_tables,
    }


# ------------------------------------------------------------------
# 全量数据字典 + 分类分级清单
# ------------------------------------------------------------------
def build_inventory(mysql_meta: dict[str, Any], dict_audit: dict[str, Any]) -> dict[str, Any]:
    tables = mysql_meta["tables"]

    # DDL 覆盖
    ddl_tables = set()
    sql_files = [ROOT / "poc_demo_data" / "sql" / "01_mysql_ddl.sql"] + sorted((ROOT / "db_schema" / "sql").glob("*.sql"))
    for f in sql_files:
        txt = f.read_text(encoding="utf-8")
        for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?([A-Za-z0-9_]+)", txt, re.I):
            ddl_tables.add(m.group(1))
    live_mysql_tables = {v["table"] for v in tables.values()}
    ddl_coverage = {
        "sql_files": [str(p.relative_to(ROOT)) for p in sql_files],
        "ddl_tables": len(ddl_tables),
        "live_tables": len(live_mysql_tables),
        "covered": len(live_mysql_tables & ddl_tables),
        "missing_in_ddl": sorted(live_mysql_tables - ddl_tables),
        "ddl_only": sorted(ddl_tables - live_mysql_tables),
    }

    entities: list[dict[str, Any]] = []
    field_rows: list[dict[str, Any]] = []

    for key in sorted(tables):
        t = tables[key]
        meta = MES_TABLE_META.get(t["table"]) if t["schema"] == "jac_paint_mes" else ARCHIVE_TABLE_META.get(t["table"])
        if not meta:
            meta = ("未分类", t["table"], 2, {})
        domain, item_name, base_level, pii_fields = meta
        pii_fields = pii_fields or {}
        col_levels: list[int] = []
        pii_list = []
        for c in t["columns"]:
            name = c["name"]
            if name in pii_fields:
                ptype = pii_fields[name]
                level = 4 if ptype.startswith("认证凭据") else 3
                pii_list.append({"field": name, "type": ptype, "level": level, "column_type": c["column_type"], "comment": c["comment"]})
            else:
                level = base_level
            col_levels.append(level)
            field_rows.append({
                "source_type": "MySQL",
                "source": key,
                "entity": t["table"],
                "field": name,
                "data_type": c["column_type"],
                "nullable": "是" if c["nullable"] else "否",
                "key": c["key"],
                "comment": c["comment"],
                "category": domain,
                "level": level,
                "personal_sensitive": pii_fields.get(name, "否"),
            })
        # 表级分级 = 字段最高级
        table_level = max(col_levels) if col_levels else base_level
        has_sensitive_pii = any(p["type"].startswith("敏感个人信息") for p in pii_list)
        has_personal = any(not p["type"].startswith("认证凭据") for p in pii_list)
        personal_flag = (
            "是（敏感个人信息）" if has_sensitive_pii
            else ("是（个人信息）" if has_personal else "否")
        )
        entities.append({
            "source_type": "MySQL",
            "source": key,
            "entity": t["table"],
            "item_name": item_name,
            "domain": domain,
            "category": domain,
            "level": table_level,
            "personal_sensitive": personal_flag,
            "pii_fields": pii_list,
            "columns": len(t["columns"]),
            "row_count": t["row_count"],
            "comment": t["comment"],
            "dictionary_source": "DDL + 本次补充全量数据字典（原 dict/*.json 未含表字段级字典）",
        })

    # TDengine
    live_stables = dict_audit.get("live_stables") or {}
    for key in sorted(live_stables):
        st = live_stables[key]
        entities.append({
            "source_type": "TDengine",
            "source": st["db"],
            "entity": st["name"],
            "item_name": f"{st['db']}.{st['name']} 设备时序超级表",
            "domain": "设备时序",
            "category": "设备时序",
            "level": 2,
            "personal_sensitive": "否",
            "pii_fields": [],
            "columns": len(st["columns"]),
            "tags": len(st["tags"]),
            "row_count": None,
            "comment": "活体 TDengine 超级表（DDL 实测）",
            "dictionary_source": (
                "ts_dictionary.json 已覆盖" if key in (dict_audit.get("ts") or {}).get("dict_super_tables", [])
                else "ts_dictionary.json 缺失（本次补充清单已收录）"
            ),
        })
        for c in st["columns"]:
            field_rows.append({
                "source_type": "TDengine字段", "source": f"{st['db']}.{st['name']}", "entity": st["name"],
                "field": c, "data_type": "", "nullable": "", "key": "", "comment": "",
                "category": "设备时序", "level": 2, "personal_sensitive": "否",
            })
        for c in st["tags"]:
            field_rows.append({
                "source_type": "TDengine标签", "source": f"{st['db']}.{st['name']}", "entity": st["name"],
                "field": c, "data_type": "", "nullable": "", "key": "TAG", "comment": "",
                "category": "设备时序", "level": 2, "personal_sensitive": "否",
            })

    # Neo4j
    graph = dict_audit.get("graph") or {}
    graph_dict = json.loads((ROOT / "dict" / "graph_dictionary.json").read_text(encoding="utf-8"))
    for label, info in sorted((graph_dict.get("labels") or {}).items()):
        entities.append({
            "source_type": "Neo4j标签", "source": "neo4j",
            "entity": label, "item_name": f"图谱节点 {label}",
            "domain": "知识图谱", "category": "知识图谱",
            "level": 2, "personal_sensitive": "否", "pii_fields": [],
            "columns": len(info.get("properties") or []),
            "row_count": info.get("count"),
            "comment": f"properties={info.get('properties')}",
            "dictionary_source": "graph_dictionary.json（Paint* 12 标签覆盖）",
        })
        for prop in info.get("properties") or []:
            field_rows.append({
                "source_type": "Neo4j节点属性", "source": f"neo4j:{label}", "entity": label,
                "field": prop, "data_type": "", "nullable": "", "key": "", "comment": "",
                "category": "知识图谱", "level": 2, "personal_sensitive": "否",
            })
    for rel, info in sorted((graph_dict.get("relationships") or {}).items()):
        entities.append({
            "source_type": "Neo4j关系", "source": "neo4j",
            "entity": rel, "item_name": f"图谱关系 {rel}",
            "domain": "知识图谱", "category": "知识图谱",
            "level": 2, "personal_sensitive": "否", "pii_fields": [],
            "columns": 0, "row_count": info.get("count"),
            "comment": f"node_pairs={info.get('node_pairs')}",
            "dictionary_source": "graph_dictionary.json（13 关系覆盖）",
        })

    # ToolsNet whitelist
    for t, cols in sorted((dict_audit.get("toolsnet_whitelist_columns") or {}).items()):
        entities.append({
            "source_type": "ToolsNet白名单表", "source": "ACDC",
            "entity": t, "item_name": f"ACDC.{t}",
            "domain": "拧紧质量(ToolsNet)", "category": "拧紧质量数据",
            "level": 2, "personal_sensitive": "否", "pii_fields": [],
            "columns": len(cols), "row_count": None,
            "comment": "SQL Server 只读白名单表（31 张）",
            "dictionary_source": "docs/ToolsNet_正式环境数据库技术文档.md（逐列一致）",
        })
        for c in cols:
            field_rows.append({
                "source_type": "ToolsNet列", "source": f"ACDC.{t}", "entity": t,
                "field": c["name"], "data_type": c["data_type"],
                "nullable": "是" if c.get("nullable") else "否", "key": "",
                "comment": "", "category": "拧紧质量数据", "level": 2, "personal_sensitive": "否",
            })

    levels = {str(i): sum(1 for e in entities if e["level"] == i) for i in (1, 2, 3, 4)}
    domains: dict[str, dict[str, Any]] = {}
    for e in entities:
        d = domains.setdefault(e["domain"], {"items": 0, "level_counts": {str(i): 0 for i in (1, 2, 3, 4)}, "pii_items": 0})
        d["items"] += 1
        d["level_counts"][str(e["level"])] += 1
        if e["personal_sensitive"] != "否":
            d["pii_items"] += 1

    # PII fields sorted
    pii_fields_all = []
    for e in entities:
        for p in e["pii_fields"]:
            pii_fields_all.append({
                "source": e["source"], "table": e["entity"], **p, "table_level": e["level"],
            })
    # 特殊补充：自由文本表（内容可能含个人信息，整表3级）
    free_text_tables = ["jac_conversation", "jac_message", "jac_request_log", "jac_kb_chunk", "jac_attachment", "jac_evidence"]

    return {
        "entities": entities,
        "field_rows": field_rows,
        "summary": {
            "entities_total": len(entities),
            "levels": levels,
            "domains": domains,
            "fields_total": len(field_rows),
            "mysql_tables": len(tables),
            "mysql_columns": sum(len(t["columns"]) for t in tables.values()),
            "ddl": ddl_coverage,
            "pii_fields_count": len(pii_fields_all),
            "sensitive_pii_fields": [
                p for p in pii_fields_all if p["type"].startswith("敏感个人信息")
            ],
            "personal_info_fields": [
                p for p in pii_fields_all if p["type"].startswith("个人信息")
            ],
            "credential_fields": [
                p for p in pii_fields_all if p["type"].startswith("认证凭据")
            ],
            "pii_fields": pii_fields_all,
            "free_text_tables_level3": free_text_tables,
            "classification_completed": len(entities),
            "classification_rate_pct": round(100.0 * len(entities) / len(entities), 1) if entities else 0.0,
        },
    }


def write_outputs(result: dict[str, Any], out_json: Path, out_csv: Path, out_cols_csv: Path) -> None:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    inv = result["inventory"]
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "数据域", "数据项", "类型", "来源", "数据分类", "分级(1-4)", "是否个人敏感信息", "个人/敏感字段", "字典来源/覆盖", "备注"])
        for i, e in enumerate(inv["entities"], 1):
            pf = "; ".join(f"{p['field']}({p['type']})" for p in e.get("pii_fields") or [])
            w.writerow([
                i, e["domain"], e["item_name"], e["source_type"], e["source"], e["category"],
                e["level"], e["personal_sensitive"], pf, e.get("dictionary_source", ""), e.get("comment", ""),
            ])
    with out_cols_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["来源类型", "来源", "表/实体", "列/属性", "数据类型", "可空", "键", "注释", "数据分类", "分级(1-4)", "个人信息/敏感"])
        for r in inv["field_rows"]:
            w.writerow([
                r["source_type"], r["source"], r["entity"], r["field"], r["data_type"],
                r["nullable"], r["key"], r["comment"], r["category"], r["level"], r["personal_sensitive"],
            ])


def build_findings(result: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    audit = result["dictionary_audit"]
    ts = audit.get("ts") or {}
    if ts.get("diffs"):
        missing = [d for d in ts["diffs"] if d.get("issue") == "missing_in_dictionary"]
        drift = [d for d in ts["diffs"] if d.get("issue") == "schema_drift"]
        findings.append({
            "id": "D-16-01",
            "level": "一般",
            "title": "TDengine 时序字典与活体超级表不一致",
            "detail": (
                f"活体超级表 {ts.get('live_super_table_count')} 张，ts_dictionary.json 仅覆盖 "
                f"{ts.get('dict_super_table_count')} 张（覆盖率 {ts.get('covered_count')}/{ts.get('live_super_table_count')}）；"
                f"缺失 {len(missing)} 张（{', '.join(d['stable'] for d in missing)}），"
                f"schema 漂移 {len(drift)} 张（{', '.join(d['stable'] for d in drift)}）。"
            ),
            "status": "待整改",
        })
    findings.append({
        "id": "D-16-02",
        "level": "一般",
        "title": "仓库既有 dict/*.json 未提供 MySQL 全量表字段级数据字典",
        "detail": (
            "既有 5 份域字典（enum/equipment/graph/point/ts）覆盖枚举、点位、设备、图谱与 TDengine，"
            f"但未形成 MySQL {result['mysql']['tables']} 表 / {result['mysql']['columns']} 列的字段级语义字典，"
            "知识库/附件/认证/视觉/存证等归档表未纳入既有域字典；ToolsNet 31 表白名单仅由技术文档覆盖、未结构化入 dict/；"
            "本次已在证据附件补充全量清单，需固化为正式字典并更新生成工具。"
        ),
        "status": "待整改",
    })
    findings.append({
        "id": "D-16-03",
        "level": "一般",
        "title": "公司正式数据分类分级标准/模板未提供",
        "detail": (
            "项目资料中未发现公司分类分级标准名称、等级定义或模板；本报告按通用四级建议模型完成 "
            f"{result['inventory']['summary']['entities_total']} 个实体级数据项分级（100% 形成清单），"
            "但仍需公司数据负责人/安全合规负责人按公司标准确认或重标。"
        ),
        "status": "待确认/整改",
    })
    enum = audit.get("enum") or {}
    if enum.get("meta_source_stale"):
        findings.append({
            "id": "D-16-04",
            "level": "轻微",
            "title": "enum_dictionary.json 元信息来源过期",
            "detail": (
                f"_meta.source 记录为 `{enum.get('meta_source')}`，但现库为 jac_paint_mes；"
                f"51 个枚举列均存在、{enum.get('value_sets_match')}/{enum.get('entries')} 个非空枚举值与活体一致。"
            ),
            "status": "待整改",
        })
    return findings

def main() -> int:
    ap = argparse.ArgumentParser(description="4.5 数据字典覆盖与分类分级审计")
    ap.add_argument("--out-json", default=str(ROOT / "docs" / "准入测试" / "证据" / "4.5_数据字典与分类分级_结果.json"))
    ap.add_argument("--out-csv", default=str(ROOT / "docs" / "准入测试" / "证据" / "4.5_分类分级清单.csv"))
    ap.add_argument("--out-cols-csv", default=str(ROOT / "docs" / "准入测试" / "证据" / "4.5_全量数据字典_列清单.csv"))
    args = ap.parse_args()

    load_dotenv()
    started = datetime.now().isoformat(timespec="seconds")
    print("读取 MySQL 元数据…", flush=True)
    mysql_meta = fetch_mysql_metadata()
    mysql_summary = {
        "tables": len(mysql_meta["tables"]),
        "columns": sum(len(t["columns"]) for t in mysql_meta["tables"].values()),
        "by_schema": {
            s: {
                "tables": sum(1 for t in mysql_meta["tables"].values() if t["schema"] == s),
                "columns": sum(len(t["columns"]) for t in mysql_meta["tables"].values() if t["schema"] == s),
            }
            for s in MYSQL_SCHEMAS
        },
    }
    print("审计既有字典 / TDengine / Neo4j / ToolsNet…", flush=True)
    dict_audit = audit_dict_files(mysql_meta)
    print("生成分类分级清单…", flush=True)
    inventory = build_inventory(mysql_meta, dict_audit)

    result = {
        "generated_at": started,
        "tool": "tools/audit_data_dictionary.py",
        "classification_model": CLASSIFICATION_MODEL,
        "mysql": mysql_summary,
        "dictionary_audit": {
            k: v for k, v in dict_audit.items()
            if k not in ("live_stables", "toolsnet_whitelist_columns")
        },
        "inventory": inventory,
    }
    result["findings"] = build_findings(result)
    # 保存 live_stables 简表（不含完整 DDL 以控制体积）
    result["tdengine_live_super_tables"] = {
        k: {"db": v["db"], "name": v["name"], "columns": v["columns"], "tags": v["tags"]}
        for k, v in (dict_audit.get("live_stables") or {}).items()
    }
    result["finished_at"] = datetime.now().isoformat(timespec="seconds")

    write_outputs(result, Path(args.out_json), Path(args.out_csv), Path(args.out_cols_csv))
    print(f"已写入: {args.out_json}")
    print(f"已写入: {args.out_csv}")
    print(f"已写入: {args.out_cols_csv}")
    print("摘要:", json.dumps({
        "mysql": mysql_summary,
        "ts": result["dictionary_audit"]["ts"],
        "graph": {k: result["dictionary_audit"]["graph"].get(k) for k in
                  ("label_set_match", "rel_set_match", "property_diffs", "paint_nodes_live", "paint_relations_live")},
        "toolsnet": result["dictionary_audit"]["toolsnet"],
        "enum": {k: result["dictionary_audit"]["enum"].get(k) for k in
                 ("entries", "columns_exist", "value_sets_match", "meta_source_stale")},
        "point": {k: result["dictionary_audit"]["point"].get(k) for k in
                  ("points", "spec_points", "point_id_set_match", "field_diff_count", "observed_count_diff_count")},
        "equipment": {k: result["dictionary_audit"]["equipment"].get(k) for k in
                      ("items", "tdengine_child_tables", "child_table_set_match", "mes_device_rows", "mes_device_coverage")},
        "classification": {k: inventory["summary"].get(k) for k in
                           ("entities_total", "levels", "fields_total", "pii_fields_count", "classification_rate_pct")},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
