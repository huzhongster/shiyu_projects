# -*- coding: utf-8 -*-
"""tools.server_tools — 主 Agent 自定义工具集与 CUSTOM_TOOLS 清单。

原为 server.py 内联的 12 个 @tool（P1-4 抽取），实现逐行搬运。
其中 execute_sqls 的输出目录以 PROJECT_ROOT 为基准（项目根/log/output），
不再依赖 server.py 所在层级。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from langchain_core.tools import tool
from langgraph.types import interrupt

from core.paths import PROJECT_ROOT, SKILL_BASE_DIR

logger = logging.getLogger("deepagent_plc")

# ============================================================
# 自定义工具
# ============================================================

@tool
def analyze_date(date_str: str) -> str:
    """对指定日期的 PLC 产线日志执行报警根因分析。

    该工具会：
    1. 在 data/Log/ 目录下查找对应日期的日志文件
    2. 运行 skills/root-cause-analysis/scripts/extract_alarm_events.py 脚本分析日志
    3. 返回结构化根因分析结论（包含事件时间线、根因、传导链条、处理建议）

    Args:
        date_str: 要分析的日志日期，格式 YYYY-MM-DD，如 '2026-02-19'

    Returns:
        根因分析结论报告（Markdown 格式文本）
    """
    from tools.alarm_tools import analyze_date as _analyze_date

    logger.info("[analyze_date] 工具被调用 | date=%s", date_str)
    t0 = time.monotonic()
    try:
        result = _analyze_date(date_str)
        elapsed = time.monotonic() - t0
        logger.info("[analyze_date] 分析完成 | date=%s elapsed=%.2fs result_len=%d", date_str, elapsed, len(result))
        return result
    except Exception:
        elapsed = time.monotonic() - t0
        logger.exception("[analyze_date] 分析失败 | date=%s elapsed=%.2fs", date_str, elapsed)
        raise



@tool
def execute_sqls(payload: str) -> str:
    """Execute SQL statements against MySQL and export results to CSV files.

    Payload can be either a single SQL string or a JSON string with format:
    {"sqls": [{"table":"testdb.production_cycles","sql":"SELECT ..."}, ...]}

    Returns a JSON string with file paths of generated CSVs.
    """
    import pymysql
    import csv
    import json as _json

    logger.info("[execute_sqls] called")
    try:
        data = payload
        # if payload is JSON, try to parse
        try:
            parsed = _json.loads(payload)
        except Exception:
            parsed = None

        if isinstance(parsed, dict) and parsed.get("sqls"):
            sqls = parsed.get("sqls")
        elif isinstance(parsed, list):
            sqls = parsed
        else:
            # single SQL string
            sqls = [{"table": "query", "sql": payload}]

        # DB config（统一由 core.config_manager 管理）
        from core.config_manager import get_db_config, get_connection as _get_conn

        db_cfg = get_db_config()

        conn = _get_conn()
        cur = conn.cursor()

        out_files = []
        out_dir = Path(__file__).resolve().parent.parent / "log" / "output"
        out_dir.mkdir(parents=True, exist_ok=True)

        for entry in sqls:
            table = entry.get("table") if isinstance(entry, dict) else None
            sql = entry.get("sql") if isinstance(entry, dict) else entry
            if not sql:
                continue
            cur.execute(sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
            fname = f"sql_result_{uuid.uuid4().hex[:8]}_{(table or 'query')}.csv"
            fpath = out_dir / fname
            with open(fpath, "w", encoding="utf-8", newline='') as f:
                writer = csv.writer(f)
                if cols:
                    writer.writerow(cols)
                for r in rows:
                    writer.writerow(list(r))
                # 返回虚拟路径（相对于仓库根），避免模型拿到绝对路径后再次用虚拟后端读取失败。
                try:
                    repo_root = Path(__file__).resolve().parent.parent.resolve()
                    virt = "/" + fpath.resolve().relative_to(repo_root).as_posix()
                except Exception:
                    virt = str(fpath)
                out_files.append(virt)

        cur.close()
        conn.close()

        result = {"result": True, "files": out_files}
        return _json.dumps(result, ensure_ascii=False)

    except Exception as e:
        logger.exception("[execute_sqls] failed: %s", e)
        return _json.dumps({"result": False, "error": str(e)})


@tool
def run_company_analysis(company: str, analysis_type: str = "", excel_path: str = "") -> str:
    """运行指定客户公司的故障/设备数据分析脚本，返回 Markdown 报告。

    这是所有客户公司专项分析的统一入口，取代原先的
    run_fault_analysis（安道拓）与 run_haili_analysis（海力）两个工具。
    Agent 不需要手动执行 shell 命令或 subprocess——直接调用本工具即可。

    Args:
        company: 客户公司标识，'adient'（安道拓）或 'haili'（海力）；
                 也接受中文关键词 '安道拓' / '海力'。
        analysis_type: 分析维度代号。
                      安道拓：L0(全维度/默认)、L1(工位深度)、L2(报警关联)、
                              L3(时间模式)、L4(可靠性MTBF/MTTR)、L5(报警分类帕累托)、L6(PLC深度)。
                      海力：H0(全维度/默认)、H1(壳体压销)、H2(整机氦检)、H3(出荷电机噪音)、
                            H4(停机分级)、H5(质量缺陷)、H6(参数关联)。
                      留空则使用该公司默认全维度分析。
        excel_path: Excel 数据文件路径，留空则使用该公司默认数据。

    Returns:
        Markdown 格式的完整分析报告文本
    """
    from tools.company_analysis import run_company_analysis as _run_company

    logger.info("[run_company_analysis] 工具被调用 | company=%s type=%s excel=%s", company, analysis_type, excel_path)
    t0 = time.monotonic()
    try:
        result = _run_company(company, analysis_type, excel_path)
        elapsed = time.monotonic() - t0
        logger.info("[run_company_analysis] 分析完成 | company=%s type=%s elapsed=%.2fs result_len=%d", company, analysis_type, elapsed, len(result))
        return result
    except Exception:
        elapsed = time.monotonic() - t0
        logger.exception("[run_company_analysis] 分析失败 | company=%s type=%s elapsed=%.2fs", company, analysis_type, elapsed)
        raise


@tool
def finalize_capacity_report(md_path: str) -> str:
    """将产能效益分析的 Markdown 报告转换为 PDF 并返回下载路径。

    该工具会：
    1. 验证 Markdown 文件是否存在
    2. 调用 skills/capacity-analysis/scripts/md2pdf.py 将 MD 转换为 PDF
    3. 返回 JSON 结构（包含 md/pdf 路径），服务端会自动生成 /download 下载链接

    Args:
        md_path: Markdown 报告文件的路径，如 'data/capacity_analysis_report_20260531.md'

    Returns:
        JSON 字符串：{"result": true, "md": "...", "pdf": "..."}
    """
    from tools.capacity_tools import finalize_capacity_report as _finalize

    logger.info("[finalize_capacity_report] 工具被调用 | md_path=%s", md_path)
    t0 = time.monotonic()
    try:
        result = _finalize(md_path)
        elapsed = time.monotonic() - t0
        logger.info("[finalize_capacity_report] 转换完成 | md_path=%s elapsed=%.2fs", md_path, elapsed)
        return result
    except Exception:
        elapsed = time.monotonic() - t0
        logger.exception("[finalize_capacity_report] 转换失败 | md_path=%s elapsed=%.2fs", md_path, elapsed)
        raise


@tool
def run_aps_stage(
    stage: str,
    customer: str,
    start: str = "",
    end: str = "",
    date: str = "",
    auto_confirm: bool = False,
) -> str:
    """运行 APS 智能排产的某个阶段，返回结果摘要（含产物路径）。

    这是 5 个 APS 排产技能的统一入口，覆盖闭环流水线的各环节。
    脚本自动完成「取数 → 引擎计算 → 写标准 JSON 产物」，Agent 无需手动跑 shell。
    技能间通过 log/output/aps/ 下的产物 JSON 串联，需按闭环顺序依次调用。

    安全机制：plan（计划优化）和 reschedule（动态重排）两个阶段会触发 HITL 人工确认，
    因为二者直接影响生产排产决策。forecast/capacity_load/risk 为只读分析，无需确认。

    Args:
        stage: 阶段码，取值：
               'forecast'(中长期需求预测)、'capacity_load'(产能负荷仿真)、
               'plan'(多约束计划优化，需确认)、'risk'(计划冲突风险检测)、
               'reschedule'(动态滚动重排，需确认)。
        customer: 客户标识或中文关键词（见 APS_REGISTRY，如 '座椅'/'结构件'）。
        start: 时间范围起始 YYYY-MM-DD。forecast/plan/risk/reschedule 必填。
        end: 时间范围结束 YYYY-MM-DD。
        date: 产物业务日期 YYYYMMDD，留空为今天（用于跨阶段对齐产物）。
        auto_confirm: 设为 True 可跳过人工确认（仅限自动化调度场景，前端对话不建议）。

    Returns:
        Markdown 格式的结果摘要，含产物虚拟路径与关键指标。
    """
    from tools.aps_tools import run_aps_stage as _run_aps

    logger.info("[run_aps_stage] 工具被调用 | stage=%s customer=%s auto_confirm=%s", stage, customer, auto_confirm)
    t0 = time.monotonic()
    try:
        result = _run_aps(stage, customer, start, end, date)
        elapsed = time.monotonic() - t0
        logger.info("[run_aps_stage] 完成 | stage=%s customer=%s elapsed=%.2fs", stage, customer, elapsed)
    except Exception:
        elapsed = time.monotonic() - t0
        logger.exception("[run_aps_stage] 失败 | stage=%s customer=%s elapsed=%.2fs", stage, customer, elapsed)
        raise

    # ── HITL 人工确认：plan / reschedule 阶段需确认后才视为"采纳"──
    _hitl_stages = {"plan": "生产计划优化方案", "reschedule": "动态重排方案"}
    if stage in _hitl_stages and not auto_confirm:
        stage_label = _hitl_stages[stage]
        # 截取结果摘要前 2000 字符供预览
        preview = result[:2000] + ("\n...(已截断)" if len(result) > 2000 else "")
        human_decision = interrupt({
            "question": f"{stage_label}已生成（客户: {customer}）。\n\n请确认是否采纳该方案并生效？",
            "tool": "run_aps_stage",
            "action": f"confirm_{stage}",
            "args": {
                "stage": stage,
                "customer": customer,
                "start": start,
                "end": end,
            },
            "preview": preview,
            "options": ["approve", "reject"],
        })

        action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
        if action == "reject":
            reason = human_decision.get("reason", "用户拒绝采纳") if isinstance(human_decision, dict) else "用户拒绝采纳"
            logger.info("[run_aps_stage] %s 方案被拒绝 | stage=%s customer=%s reason=%s", stage_label, stage, customer, reason)
            return (
                f"## ⚠️ {stage_label}已生成但未采纳\n\n"
                f"方案已按请求生成完毕，但人工审核决定**拒绝采纳**。\n"
                f"拒绝原因: {reason}\n\n"
                f"---\n\n"
                f"### 生成的方案概要（未生效）\n\n{preview}\n\n"
                f"> 💡 如需修改参数重新生成，请再次发起请求。"
            )
        # approve: 正常返回结果，标注"已采纳"
        return f"## ✅ {stage_label}已采纳并生效\n\n{result}"

    return result


@tool
def delete_influxdb_bucket(bucket_name: str) -> str:
    """删除 InfluxDB 的某个 Bucket（包含其中所有数据，不可恢复）。

    ⚠️ 高危操作：删除前会检查 Bucket 是否存在，并列出其包含的 measurement，
    然后需要人工确认才能执行真正的删除。

    Args:
        bucket_name: 要删除的 InfluxDB Bucket 名称

    Returns:
        操作结果描述文本
    """
    import subprocess

    logger.info("[delete_influxdb_bucket] 工具被调用 | bucket=%s", bucket_name)
    t0 = time.monotonic()

    scripts_dir = SKILL_BASE_DIR / "influxdb-skill" / "scripts"
    manage_script = str(scripts_dir / "manage_bucket.py")
    python_bin = sys.executable

    # ── 阶段 1: 检查 Bucket 是否存在并获取信息 ──
    try:
        result_get = subprocess.run(
            [python_bin, manage_script, "get", "--name", bucket_name],
            capture_output=True, text=True, cwd=str(scripts_dir), timeout=15,
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
        )
    except subprocess.TimeoutExpired:
        return "❌ 查询 Bucket 超时，请稍后重试"
    except Exception as e:
        return f"❌ 查询 Bucket 失败: {e}"

    if result_get.returncode != 0 or "未找到 Bucket" in result_get.stdout:
        return f"❌ Bucket '{bucket_name}' 不存在或查询失败:\n{result_get.stdout}"

    bucket_info = result_get.stdout.strip()

    # ── 阶段 2: Human-in-the-Loop 中断，等待人工确认 ──
    human_decision = interrupt({
        "question": f"确认删除 InfluxDB Bucket '{bucket_name}'？\n\n⚠️ 删除操作不可恢复，该 Bucket 中的所有时序数据将被永久清除！",
        "tool": "delete_influxdb_bucket",
        "action": "delete_bucket",
        "args": {
            "bucket_name": bucket_name,
        },
        "bucket_info": bucket_info,
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)

    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝操作") if isinstance(human_decision, dict) else "用户拒绝操作"
        logger.info("[delete_influxdb_bucket] 操作被拒绝 | bucket=%s reason=%s", bucket_name, reason)
        return f"❌ 已取消删除 Bucket '{bucket_name}'。原因: {reason}"

    # ── 阶段 3: 执行删除 ──
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消删除"

    try:
        result_delete = subprocess.run(
            [python_bin, manage_script, "delete", "--name", bucket_name, "--yes"],
            capture_output=True, text=True, cwd=str(scripts_dir), timeout=30,
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
        )
    except subprocess.TimeoutExpired:
        return f"❌ 删除 Bucket '{bucket_name}' 超时，请检查后重试"
    except Exception as e:
        return f"❌ 删除 Bucket '{bucket_name}' 失败: {e}"

    elapsed = time.monotonic() - t0
    if result_delete.returncode == 0:
        logger.info("[delete_influxdb_bucket] 删除成功 | bucket=%s elapsed=%.2fs", bucket_name, elapsed)
        return f"✅ 已成功删除 InfluxDB Bucket: '{bucket_name}'\n\n删除前状态:\n{bucket_info}"
    else:
        return f"❌ 删除 Bucket '{bucket_name}' 失败:\n{result_delete.stdout}\n{result_delete.stderr}"


# ── HITL 工具：MySQL 删除数据（DELETE / TRUNCATE）──

@tool
def mysql_delete_data(db: str, table: str, where_clause: str = "", truncate: bool = False) -> str:
    """在 MySQL 数据库中执行 DELETE 或 TRUNCATE 操作，需人工确认。

    ⚠️ 高危操作：删除前会统计受影响行数，展示 SQL 语句，然后需要人工确认。
    TRUNCATE 清空全表会要求确认表名。

    Args:
        db: 数据库名，如 'testdb'
        table: 表名，如 'oee_downtime_events'
        where_clause: DELETE 的 WHERE 条件（不含 WHERE 关键字），如 "log_date < '2025-01-01'"
        truncate: 是否执行 TRUNCATE（清空全表），设为 True 时忽略 where_clause

    Returns:
        操作结果描述文本
    """
    import pymysql

    logger.info("[mysql_delete_data] 工具被调用 | db=%s table=%s truncate=%s where=%s", db, table, truncate, where_clause[:50] if where_clause else "")
    t0 = time.monotonic()

    # 简单防注入校验
    _safe_id = lambda s: s if all(c not in "'\";`\\" for c in s) else None
    if not _safe_id(db) or not _safe_id(table):
        return "❌ 数据库名或表名包含非法字符，操作被拒绝"

    from core.config_manager import get_connection as _get_conn
    conn = _get_conn()
    cur = conn.cursor()

    try:
        # ── 阶段 1: 统计影响行数 ──
        if truncate:
            cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
            affected = cur.fetchone()[0]
            sql_display = f"TRUNCATE TABLE `{db}`.`{table}`"
            operation_desc = "清空全表 (TRUNCATE)"
        else:
            if not where_clause or not where_clause.strip():
                return "❌ DELETE 操作必须提供 where_clause 条件。如需清空全表请设置 truncate=True"
            where = where_clause.strip()
            cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}` WHERE {where}")
            affected = cur.fetchone()[0]
            sql_display = f"DELETE FROM `{db}`.`{table}` WHERE {where}"
            operation_desc = "条件删除 (DELETE)"
    except Exception as e:
        cur.close()
        conn.close()
        return f"❌ 统计影响行数失败: {e}"
    finally:
        pass  # conn 在阶段 3 还需使用

    if affected == 0:
        cur.close()
        conn.close()
        return f"ℹ️ 没有匹配的数据行，无需删除 (`{db}`.`{table}`)"

    # ── 阶段 2: HITL 中断 ──
    interrupt_msg = (
        f"⚠️⚠️ 即将清空表 `{db}`.`{table}` 的全部 {affected} 行数据！此操作不可恢复。"
        if truncate else
        f"即将从 `{db}`.`{table}` 删除 {affected} 行数据。"
    )
    human_decision = interrupt({
        "question": f"确认执行 MySQL {operation_desc}？\n\n{interrupt_msg}\n\nSQL: {sql_display}",
        "tool": "mysql_delete_data",
        "action": "delete" if not truncate else "truncate",
        "args": {
            "db": db,
            "table": table,
            "where_clause": where_clause if not truncate else "",
            "truncate": truncate,
        },
        "sql": sql_display,
        "affected_rows": affected,
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝操作") if isinstance(human_decision, dict) else "用户拒绝操作"
        cur.close()
        conn.close()
        logger.info("[mysql_delete_data] 操作被拒绝 | db=%s table=%s reason=%s", db, table, reason)
        return f"❌ 已取消 {operation_desc} `{db}`.`{table}`。原因: {reason}"
    if action != "approve":
        cur.close()
        conn.close()
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 3: 执行 ──
    try:
        if truncate:
            cur.execute(f"TRUNCATE TABLE `{db}`.`{table}`")
        else:
            cur.execute(f"DELETE FROM `{db}`.`{table}` WHERE {where_clause.strip()}")
        conn.commit()
        elapsed = time.monotonic() - t0
        logger.info("[mysql_delete_data] 删除成功 | db=%s table=%s affected=%d elapsed=%.2fs", db, table, affected, elapsed)
        return f"✅ 已成功 {operation_desc} `{db}`.`{table}`，影响 {affected} 行"
    except Exception as e:
        conn.rollback()
        return f"❌ {operation_desc}失败: {e}"
    finally:
        cur.close()
        conn.close()


# ── HITL 工具：MySQL 写入数据（INSERT / UPDATE）──

@tool
def mysql_write_data(
    db: str,
    table: str,
    operation: str,
    data: str = "",
    sql: str = "",
) -> str:
    """在 MySQL 数据库中执行 INSERT 或 UPDATE 操作，需人工确认。

    支持三种模式：
    1. operation='insert' + data='{"col1":"val1","col2":123}' → 单条 INSERT
    2. operation='update' + data='{"set":{"col":1},"where":"id=5"}' → 条件 UPDATE
    3. operation='exec' + sql='INSERT/UPDATE 语句' → 直接执行 SQL（需人工确认）

    Args:
        db: 数据库名
        table: 表名
        operation: 操作类型 'insert' / 'update' / 'exec'
        data: JSON 字符串，insert 时是列值映射，update 时是 {"set":{...}, "where":"..."}
        sql: operation='exec' 时的完整 SQL 语句

    Returns:
        操作结果描述文本
    """
    import pymysql
    import json as _json

    logger.info("[mysql_write_data] 工具被调用 | db=%s table=%s operation=%s", db, table, operation)
    t0 = time.monotonic()

    _safe_id = lambda s: s if all(c not in "'\";`\\" for c in s) else None
    if not _safe_id(db) or not _safe_id(table):
        return "❌ 数据库名或表名包含非法字符，操作被拒绝"

    # 构建 SQL 与描述
    sql_display = ""
    row_estimate = 0
    if operation == "exec":
        sql_display = sql.strip()
        first_word = sql_display.split()[0].upper() if sql_display else ""
        if first_word not in ("INSERT", "UPDATE", "REPLACE"):
            return f"❌ exec 模式只允许 INSERT/UPDATE/REPLACE 语句，收到 '{first_word}'"
        operation_desc = f"直接执行 SQL ({first_word})"
        row_estimate = -1
    elif operation == "insert":
        try:
            row_data = _json.loads(data) if isinstance(data, str) else data
        except _json.JSONDecodeError:
            return "❌ data 不是有效的 JSON"
        if not isinstance(row_data, dict):
            return "❌ insert 的 data 必须是 JSON 对象"
        cols = list(row_data.keys())
        vals = list(row_data.values())
        col_names = ", ".join(f"`{_safe_id(c)}`" for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        sql_display = f"INSERT INTO `{db}`.`{table}` ({col_names}) VALUES ({placeholders})"
        operation_desc = "插入数据 (INSERT)"
        row_estimate = 1
    elif operation == "update":
        try:
            update_data = _json.loads(data) if isinstance(data, str) else data
        except _json.JSONDecodeError:
            return "❌ data 不是有效的 JSON"
        if not isinstance(update_data, dict) or "set" not in update_data or "where" not in update_data:
            return "❌ update 的 data 必须包含 'set' 和 'where' 键"
        set_clause = ", ".join(f"`{_safe_id(k)}`=%s" for k in update_data["set"])
        sql_display = f"UPDATE `{db}`.`{table}` SET {set_clause} WHERE {update_data['where']}"
        operation_desc = "更新数据 (UPDATE)"
        row_estimate = -1
    else:
        return f"❌ 不支持的 operation: {operation}，请使用 insert/update/exec"

    # ── 阶段 1: 预览与中断 ──
    human_decision = interrupt({
        "question": f"确认执行 MySQL {operation_desc}？\n\n目标: `{db}`.`{table}`\n预估影响: {'1 行' if row_estimate == 1 else '未知行数' if row_estimate < 0 else f'{row_estimate} 行'}\n\nSQL: {sql_display}",
        "tool": "mysql_write_data",
        "action": f"mysql_{operation}",
        "args": {
            "db": db,
            "table": table,
            "operation": operation,
            "data": data if operation != "exec" else "",
            "sql": sql if operation == "exec" else "",
        },
        "sql": sql_display,
        "row_estimate": row_estimate,
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝操作") if isinstance(human_decision, dict) else "用户拒绝操作"
        return f"❌ 已取消 {operation_desc} `{db}`.`{table}`。原因: {reason}"
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 2: 执行 ──
    from core.config_manager import get_connection as _get_conn
    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            if operation == "insert":
                row_data2 = _json.loads(data) if isinstance(data, str) else data
                cur.execute(sql_display, list(row_data2.values()))
                affected = cur.rowcount
            elif operation == "update":
                update_data2 = _json.loads(data) if isinstance(data, str) else data
                set_vals = list(update_data2["set"].values())
                cur.execute(sql_display, set_vals)
                affected = cur.rowcount
            else:
                cur.execute(sql_display)
                affected = cur.rowcount
        conn.commit()
        elapsed = time.monotonic() - t0
        return f"✅ 已成功 {operation_desc} `{db}`.`{table}`，影响 {affected} 行"
    except Exception as e:
        conn.rollback()
        return f"❌ {operation_desc}失败: {e}"
    finally:
        conn.close()


# ── HITL 工具：InfluxDB 删除数据 ──

@tool
def influxdb_delete_data(
    bucket: str,
    measurement: str = "",
    start: str = "",
    stop: str = "",
    predicate: str = "",
) -> str:
    """删除 InfluxDB Bucket 中的数据（按 measurement + 时间范围 + tag 过滤），需人工确认。

    ⚠️ 删除操作不可恢复。删除前会展示精确的时间范围和 predicate 条件供审查。

    Args:
        bucket: Bucket 名称，如 'shiyu'
        measurement: 测量名称，如 'temperature'
        start: 起始时间 RFC3339，如 '2026-01-01T00:00:00Z'
        stop: 结束时间 RFC3339，如 '2026-12-31T00:00:00Z'
        predicate: 完整 predicate 过滤条件（优先级最高），如 '_measurement="temp" AND location="room1"'

    Returns:
        操作结果描述文本
    """
    import subprocess

    logger.info("[influxdb_delete_data] 工具被调用 | bucket=%s measurement=%s", bucket, measurement)
    t0 = time.monotonic()

    if not predicate and not measurement:
        return "❌ 必须提供 measurement 或 predicate 参数"

    if not start:
        start = "1970-01-01T00:00:00Z"
    if not stop:
        stop = "2100-01-01T00:00:00Z"

    scripts_dir = SKILL_BASE_DIR / "influxdb-skill" / "scripts"
    delete_script = str(scripts_dir / "delete_data.py")
    python_bin = sys.executable

    # 构建实际 predicate 用于展示
    display_predicate = predicate or f'_measurement="{measurement}"'

    # ── 阶段 1: HITL 中断 ──
    human_decision = interrupt({
        "question": (
            f"确认删除 InfluxDB 数据？\n\n"
            f"⚠️ 删除操作不可恢复，将永久清除匹配的数据！\n\n"
            f"Bucket: {bucket}\n"
            f"时间范围: {start} ~ {stop}\n"
            f"过滤条件: {display_predicate}"
        ),
        "tool": "influxdb_delete_data",
        "action": "delete_influx_data",
        "args": {
            "bucket": bucket,
            "measurement": measurement,
            "start": start,
            "stop": stop,
            "predicate": predicate,
        },
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝操作") if isinstance(human_decision, dict) else "用户拒绝操作"
        return f"❌ 已取消删除 InfluxDB 数据。原因: {reason}"
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 2: 执行 ──
    cmd = [
        python_bin, delete_script,
        "--bucket", bucket,
        "--start", start,
        "--stop", stop,
        "--yes",
    ]
    if predicate:
        cmd.extend(["--predicate", predicate])
    elif measurement:
        cmd.extend(["--measurement", measurement])

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(scripts_dir), timeout=60,
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
        )
    except subprocess.TimeoutExpired:
        return "❌ 删除 InfluxDB 数据超时，请检查后重试"
    except Exception as e:
        return f"❌ 删除 InfluxDB 数据失败: {e}"

    elapsed = time.monotonic() - t0
    if result.returncode == 0:
        logger.info("[influxdb_delete_data] 删除成功 | bucket=%s elapsed=%.2fs", bucket, elapsed)
        return f"✅ 已成功删除 InfluxDB 数据:\n{result.stdout}"
    else:
        return f"❌ 删除 InfluxDB 数据失败:\n{result.stdout}\n{result.stderr}"


# ── HITL 工具：InfluxDB 写入数据 ──

@tool
def influxdb_write_data(
    bucket: str,
    measurement: str,
    fields: str,
    tags: str = "",
    line_data: str = "",
) -> str:
    """向 InfluxDB Bucket 写入数据，需人工确认。

    支持两种模式：
    1. Point 模式：指定 measurement + tags + fields（单条）
    2. Line Protocol 模式：直接提供 Line Protocol 字符串（可批量多行，用 ; 或换行分隔）

    Args:
        bucket: Bucket 名称
        measurement: 测量名称（Point 模式）
        fields: 字段键值对，格式 "k1=v1,k2=v2"，如 "value=23.5,battery=98"
        tags: 标签键值对（可选），格式 "k1=v1,k2=v2"
        line_data: Line Protocol 字符串（若提供则走 Line Protocol 模式，忽略 measurement/fields/tags）

    Returns:
        操作结果描述文本
    """
    import subprocess

    logger.info("[influxdb_write_data] 工具被调用 | bucket=%s measurement=%s", bucket, measurement)
    t0 = time.monotonic()

    scripts_dir = SKILL_BASE_DIR / "influxdb-skill" / "scripts"
    write_script = str(scripts_dir / "write_data.py")
    python_bin = sys.executable

    # 构建命令
    if line_data:
        cmd = [python_bin, write_script, "line", "--bucket", bucket, "--data", line_data]
        mode_desc = f"Line Protocol 批量写入到 bucket '{bucket}'"
        data_preview = line_data[:500] + ("..." if len(line_data) > 500 else "")
    else:
        cmd = [
            python_bin, write_script, "point",
            "--bucket", bucket,
            "--measurement", measurement,
            "--fields", fields,
        ]
        if tags:
            cmd.extend(["--tags", tags])
        mode_desc = f"写入 1 条到 {bucket}/{measurement}"
        data_preview = f"tags={tags or '(无)'}, fields={fields}"

    # ── 阶段 1: HITL 中断 ──
    human_decision = interrupt({
        "question": f"确认向 InfluxDB 写入数据？\n\n{mode_desc}\n数据预览: {data_preview}",
        "tool": "influxdb_write_data",
        "action": "write_influx_data",
        "args": {
            "bucket": bucket,
            "measurement": measurement if not line_data else "(line protocol)",
            "fields": fields,
            "tags": tags,
            "line_data": line_data,
        },
        "data_preview": data_preview,
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝操作") if isinstance(human_decision, dict) else "用户拒绝操作"
        return f"❌ 已取消写入 InfluxDB。原因: {reason}"
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 2: 执行 ──
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, cwd=str(scripts_dir), timeout=30,
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
        )
    except subprocess.TimeoutExpired:
        return "❌ 写入 InfluxDB 超时，请检查后重试"
    except Exception as e:
        return f"❌ 写入 InfluxDB 失败: {e}"

    elapsed = time.monotonic() - t0
    if result.returncode == 0:
        logger.info("[influxdb_write_data] 写入成功 | bucket=%s elapsed=%.2fs", bucket, elapsed)
        return f"✅ 已成功写入 InfluxDB:\n{result.stdout}"
    else:
        return f"❌ 写入 InfluxDB 失败:\n{result.stdout}\n{result.stderr}"


# ── HITL 工具：发送告警通知（短信/邮件/Webhook）──

@tool
def send_alert_notification(
    level: str,
    title: str,
    message: str,
) -> str:
    """发送产线告警通知（短信/邮件/Webhook），需人工确认。

    ⚠️ 此操作会向真实收件人发送消息，发送前需预览并确认。
    支持四级告警：warning / major / severe / critical，按配置路由到不同渠道。

    Args:
        level: 告警级别，取值 warning / major / severe / critical
        title: 告警标题，如 'ST03 停线 105% 节拍'
        message: 告警正文，详细描述告警情况

    Returns:
        发送结果描述文本
    """
    from tools.notify_service import send_alert as _send_alert

    logger.info("[send_alert_notification] 工具被调用 | level=%s title=%s", level, title)
    t0 = time.monotonic()

    valid_levels = {"warning", "major", "severe", "critical"}
    if level not in valid_levels:
        return f"❌ 无效的告警级别: {level}，请使用 {' / '.join(valid_levels)}"

    # ── 阶段 1: HITL 中断 ──
    human_decision = interrupt({
        "question": f"确认发送 {level.upper()} 级别告警通知？\n\n标题: {title}\n正文: {message[:300]}{'...' if len(message) > 300 else ''}",
        "tool": "send_alert_notification",
        "action": "send_alert",
        "args": {
            "level": level,
            "title": title,
            "message": message,
        },
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝发送") if isinstance(human_decision, dict) else "用户拒绝发送"
        return f"❌ 已取消发送告警通知。原因: {reason}"
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 2: 发送 ──
    try:
        result = _send_alert({
            "level": level,
            "title": title,
            "message": message,
        })
        elapsed = time.monotonic() - t0
        if result.get("sent"):
            logger.info("[send_alert_notification] 发送成功 | level=%s elapsed=%.2fs", level, elapsed)
            return f"✅ 告警通知已发送 (级别: {level})\n渠道结果: {result.get('channels', {})}"
        elif result.get("throttled"):
            return "ℹ️ 告警通知被节流跳过（近期已发送过同类通知）"
        else:
            return f"⚠️ 告警通知发送失败: {result.get('channels', {})}"
    except Exception as e:
        return f"❌ 告警通知发送异常: {e}"


# ── HITL 工具：动态脚本执行 ──

@tool
def execute_dynamic_script(
    script_content: str,
    description: str,
    language: str = "python",
) -> str:
    """执行动态生成的脚本（Python/Shell），需人工确认。

    ⚠️ 此工具用于执行 LLM 动态生成的代码。执行前会展示完整脚本内容供审查，
    确认后以独立进程运行。脚本在项目根目录的临时文件上下文中执行。

    Args:
        script_content: 脚本的完整源代码
        description: 脚本用途描述（一句话说明脚本做什么）
        language: 脚本语言，'python' 或 'shell'(bash)

    Returns:
        脚本执行输出（stdout + stderr）
    """
    import subprocess
    import tempfile

    logger.info("[execute_dynamic_script] 工具被调用 | desc=%s lang=%s len=%d", description, language, len(script_content))
    t0 = time.monotonic()

    if language not in ("python", "shell"):
        return f"❌ 不支持的语言: {language}，请使用 'python' 或 'shell'"

    # 截断展示（interrupt payload 不宜过大）
    preview = script_content[:3000] + ("\n...(脚本过长已截断，共 {} 字符)".format(len(script_content)) if len(script_content) > 3000 else "")

    # ── 阶段 1: HITL 中断 ──
    human_decision = interrupt({
        "question": f"确认执行动态生成的 {language.upper()} 脚本？\n\n用途: {description}\n\n⚠️ 请仔细审查以下脚本内容：\n\n```{language}\n{preview}\n```",
        "tool": "execute_dynamic_script",
        "action": "execute_script",
        "args": {
            "description": description,
            "language": language,
            "script_content_length": len(script_content),
        },
        "script_preview": preview,
        "options": ["approve", "reject"],
    })

    action = human_decision.get("action", "reject") if isinstance(human_decision, dict) else str(human_decision)
    if action == "reject":
        reason = human_decision.get("reason", "用户拒绝执行") if isinstance(human_decision, dict) else "用户拒绝执行"
        return f"❌ 已取消执行脚本。原因: {reason}"
    if action != "approve":
        return f"❌ 未知操作: {action}，已取消"

    # ── 阶段 2: 写入临时文件并执行 ──
    suffix = ".py" if language == "python" else ".sh"
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=suffix, delete=False,
            dir=str(PROJECT_ROOT / "data"), encoding="utf-8",
        ) as tmp:
            tmp.write(script_content)
            tmp_path = tmp.name

        python_bin = sys.executable
        if language == "python":
            cmd = [python_bin, tmp_path]
        else:
            cmd = ["/bin/bash", tmp_path]

        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)},
        )

        # 清理临时文件
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

        elapsed = time.monotonic() - t0
        output = result.stdout + ("\n" + result.stderr if result.stderr else "")
        status = "成功" if result.returncode == 0 else f"失败 (退出码 {result.returncode})"
        logger.info("[execute_dynamic_script] 执行%s | desc=%s elapsed=%.2fs", status, description, elapsed)
        return (
            f"{'✅' if result.returncode == 0 else '❌'} 脚本执行{status}\n\n"
            f"```\n{output[:5000]}{'...(输出过长已截断)' if len(output) > 5000 else ''}\n```"
        )
    except subprocess.TimeoutExpired:
        return "❌ 脚本执行超时（120 秒），已终止"
    except Exception as e:
        return f"❌ 脚本执行异常: {e}"


CUSTOM_TOOLS = [
    analyze_date,
    execute_sqls,
    finalize_capacity_report,
    run_company_analysis,
    run_aps_stage,
    delete_influxdb_bucket,
    mysql_delete_data,
    mysql_write_data,
    influxdb_delete_data,
    influxdb_write_data,
    send_alert_notification,
    execute_dynamic_script,
]

