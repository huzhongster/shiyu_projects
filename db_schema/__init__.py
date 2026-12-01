# -*- coding: utf-8 -*-
"""db_schema —— Agent 自身归档库（``jac_agent``）的表结构单一真相源。

DDL 手写在 ``db_schema/sql/*.sql``，**这是唯一真相源**；Python 侧只负责
「把哪个文件灌进哪个库」。要与 MES 业务库（``jac_poc_mes``）严格区分：

    jac_poc_mes   由 poc_demo_data/sql/01_mysql_ddl.sql 建，**本模块永不触碰**
    jac_agent     本模块建，只放会话/用量/指标缓存

文件 → 表 的映射在 ``_TABLE_FILES``；新增表只需改这一个 dict + 加一个 .sql。

幂等性：全部 ``CREATE TABLE IF NOT EXISTS``，``init_all_tables()`` 可重复调用。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("jac_s800.db_schema")

SQL_DIR = Path(__file__).resolve().parent / "sql"

# 归档库名（与 config/db_config.json 的 archive_mysql.database 一致）
ARCHIVE_DB = "jac_agent"

# ── 文件 → 表清单（用于日志与 /health 展示）──
# 顺序即执行顺序；新增表只改这里 + 加一个 .sql 文件即可（幂等，可重复执行）。
_TABLE_FILES: dict[str, tuple[str, ...]] = {
    "archive.sql": ("jac_conversation", "jac_message", "jac_report"),
    "usage.sql": ("jac_llm_usage", "jac_request_log"),
    "quality.sql": ("jac_capability_index", "jac_spc_limits", "jac_spc_violation"),
    # 运行期整改工单（写入侧；mes_rectify_order 只读，与之 UNION 读取）
    "ticket.sql": ("jac_rectify_ticket", "jac_rectify_event"),
    # 运维动作与存证（报警确认 / 供应商预警推送 / SHA-256 存证占位）
    "ops.sql": ("jac_alarm_ack", "jac_supplier_alert", "jac_evidence"),
    # 例行化巡检（计划 / 批次 / 告警实例）
    "inspect.sql": ("jac_inspect_task", "jac_inspect_run", "jac_alarm_event"),
    # 知识库文档与分片（Phase D 上传/解析/检索使用）
    "kb.sql": ("jac_kb_document", "jac_kb_chunk"),
    # 问答附件（Phase 4：上传解析结果的元信息与摘要）
    "attachment.sql": ("jac_attachment",),
    # 供应商质量画像 2.0（算分结果 / 六维明细 / 控制限 / 判异）
    "supplier.sql": ("jac_supplier_scorecard", "jac_supplier_dim_score",
                     "jac_supplier_spc_limit", "jac_supplier_spc_violation"),
    # T1 级供应商质量画像（六维含变更频次/索赔，红黄绿风险等级）
    "supplier_t1.sql": ("jac_supplier_t1_profile",
                        "jac_supplier_t1_change_event", "jac_supplier_t1_claim_event"),
}

# ── 列迁移（给**已存在**的表补列）──
# MySQL 8 没有 ``ADD COLUMN IF NOT EXISTS``，所以先查 information_schema 再加。
# 格式: (表名, 列名, 列定义)。定义里不能出现连续两个减号（split_sql 会误剥）。
_COLUMN_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("jac_supplier_alert", "supplier_code", "VARCHAR(32) DEFAULT NULL COMMENT '供应商编码'"),
    ("jac_supplier_alert", "grade", "VARCHAR(2) DEFAULT NULL COMMENT '画像评级 A/B/C/D/E'"),
    ("jac_supplier_alert", "risk_score", "DECIMAL(6,2) DEFAULT NULL COMMENT '风险分 0-100'"),
    ("jac_supplier_alert", "alarm_level", "VARCHAR(8) DEFAULT NULL COMMENT '红灯/判异/预警'"),
    ("jac_supplier_alert", "rule_code", "VARCHAR(32) DEFAULT NULL COMMENT '触发规则码'"),
    ("jac_supplier_alert", "rule_name", "VARCHAR(64) DEFAULT NULL COMMENT '触发规则中文名'"),
    ("jac_supplier_alert", "dim_code", "VARCHAR(16) DEFAULT NULL COMMENT '所属维度码'"),
    ("jac_supplier_alert", "metric_key", "VARCHAR(32) DEFAULT NULL COMMENT '触发指标键'"),
    ("jac_supplier_alert", "metric_value", "DECIMAL(14,4) DEFAULT NULL COMMENT '指标实际值'"),
    ("jac_supplier_alert", "threshold_value", "DECIMAL(14,4) DEFAULT NULL COMMENT '阈值'"),
    ("jac_supplier_alert", "score_delta", "DECIMAL(6,2) DEFAULT NULL COMMENT '较上快照的分差'"),
    ("jac_supplier_alert", "status", "VARCHAR(16) NOT NULL DEFAULT 'open' COMMENT 'open/acked/dispatched/closed'"),
    ("jac_supplier_alert", "fingerprint", "VARCHAR(48) DEFAULT NULL COMMENT '幂等指纹'"),
    ("jac_supplier_alert", "closed_at", "DATETIME(3) DEFAULT NULL COMMENT '关闭时间'"),
    # 会话软删标记（archive.sql 建表后新增；列表查询按 is_deleted=0 过滤）
    ("jac_conversation", "is_deleted", "TINYINT NOT NULL DEFAULT 0 COMMENT '1 = 软删'"),
    ("jac_rectify_ticket", "supplier_code", "VARCHAR(32) DEFAULT NULL COMMENT '责任供应商'"),
    ("jac_rectify_ticket", "owner_type", "VARCHAR(8) NOT NULL DEFAULT '内部' COMMENT '责任方 内部/供应商'"),
    ("jac_rectify_ticket", "d8_stage", "VARCHAR(4) DEFAULT NULL COMMENT '8D 阶段 D1-D8'"),
    ("jac_rectify_ticket", "d8_due", "DATE DEFAULT NULL COMMENT '8D 计划完成日'"),
    # 问答附件：消息行上存一份本轮附件的 DTO 快照，重开会话可直接渲染文件卡片
    ("jac_message", "attachments", "JSON NULL COMMENT '本轮附件 DTO 快照'"),
)

# ── 历史冗余索引清理表（建表后可选执行；不存在则跳过）──
# 记录格式: (表名, 索引名, 保留的替代索引)
_REDUNDANT_INDEXES: tuple[tuple[str, str, str], ...] = ()

# 语句分隔：按行首分号或独立分号切分，但忽略 ``--`` 注释行内的分号
_STMT_SPLIT = re.compile(r";\s*(?:\r?\n|$)")


def list_sql_files() -> list[Path]:
    """按 ``_TABLE_FILES`` 声明顺序返回 SQL 文件路径（存在性已校验）。"""
    files: list[Path] = []
    for name in _TABLE_FILES:
        p = SQL_DIR / name
        if not p.exists():
            logger.error("缺少 DDL 文件: %s", p)
            continue
        files.append(p)
    return files


def split_sql(text: str) -> list[str]:
    """把 .sql 文件切成可执行语句列表。

    只做最朴素的切分：去掉 ``--`` 行注释后按 ``;`` 断句。
    本项目的 DDL 不含存储过程/触发器，不需要解析器级别的严谨性。
    """
    lines: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("--") or not stripped:
            continue
        # 行尾注释：仅在未被引号包裹时剥离（本 DDL 无字符串内 '--'，简单处理即可）
        if "--" in raw:
            raw = raw.split("--", 1)[0]
        if raw.strip():
            lines.append(raw)
    body = "\n".join(lines)
    return [stmt.strip() for stmt in _STMT_SPLIT.split(body) if stmt.strip()]


def ensure_database(conn, db_name: str = ARCHIVE_DB) -> bool:
    """确保归档库存在。``conn`` 必须**未选库**（或已连到 mysql 系统库）。

    Returns:
        True 表示新建，False 表示已存在。
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
            (db_name,),
        )
        if cur.fetchone():
            return False
        # 库名来自代码常量（非用户输入），但仍做一次白名单校验以防误配
        if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
            raise ValueError(f"非法的库名: {db_name!r}")
        cur.execute(
            f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
            "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci"
        )
    conn.commit()
    logger.info("已创建归档库 %s", db_name)
    return True


def init_all_tables(conn) -> dict[str, Any]:
    """在当前连接所选库内执行全部 DDL（幂等）。

    Returns:
        ``{"executed": [表名...], "failed": {表名: 错误}, "statements": n}``
        单表失败不中断后续（便于部分降级启动）。
    """
    executed: list[str] = []
    failed: dict[str, str] = {}
    total_stmts = 0

    for path in list_sql_files():
        try:
            statements = split_sql(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            failed[path.name] = f"read: {type(exc).__name__}: {exc}"
            continue
        total_stmts += len(statements)
        for stmt in statements:
            # 从语句里猜表名（CREATE TABLE IF NOT EXISTS `x`）
            m = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_]+)`?", stmt, re.I)
            table = m.group(1) if m else path.name
            try:
                with conn.cursor() as cur:
                    cur.execute(stmt)
                executed.append(table)
            except Exception as exc:  # noqa: BLE001
                failed[table] = f"{type(exc).__name__}: {exc}"
                logger.error("DDL 执行失败 | %s | %s", table, exc)
        conn.commit()

    # 去重但保序
    seen: set[str] = set()
    unique = [t for t in executed if not (t in seen or seen.add(t))]
    added = ensure_columns(conn)
    return {"executed": unique, "failed": failed, "statements": total_stmts,
            "columns_added": added}


def ensure_columns(conn) -> list[str]:
    """给已存在的表补 ``_COLUMN_MIGRATIONS`` 里的列（幂等）。

    MySQL 8 没有 ``ADD COLUMN IF NOT EXISTS``，``CREATE TABLE IF NOT EXISTS``
    对老表也不生效，所以列变更只能“先查后 ALTER”。

    Returns:
        本次实际新增的 ``表名.列名`` 列表（已在则不计）。
    """
    added: list[str] = []
    with conn.cursor() as cur:
        for table, column, ddl in _COLUMN_MIGRATIONS:
            try:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s",
                    (table, column),
                )
                row = cur.fetchone() or {}
                # 游标可能是 DictCursor（dao.connect）也可能是普通游标，两种都兼容
                n = row.get("n") if isinstance(row, dict) else (row[0] if row else 0)
                if int(n or 0):
                    continue
                cur.execute(f"ALTER TABLE `{table}` ADD COLUMN `{column}` {ddl}")
                added.append(f"{table}.{column}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("补列失败 %s.%s: %s: %s", table, column, type(exc).__name__, exc)
        conn.commit()
    if added:
        logger.info("已补列 %d 个: %s", len(added), ", ".join(added))
    return added


def prune_redundant_indexes(conn) -> list[str]:
    """清理历史冗余索引（当前无条目，保留钩子以便未来迁移）。

    建表只对新表生效；已有表上的重复索引需要显式 DROP。
    每条规则先确认「替代索引存在」再删，避免误删。
    """
    pruned: list[str] = []
    if not _REDUNDANT_INDEXES:
        return pruned
    with conn.cursor() as cur:
        for table, index, replacement in _REDUNDANT_INDEXES:
            try:
                cur.execute(
                    "SELECT COUNT(*) FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME=%s",
                    (table, index),
                )
                if not cur.fetchone()[0]:
                    continue
                cur.execute(
                    "SELECT COUNT(*) FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND INDEX_NAME=%s",
                    (table, replacement),
                )
                if not cur.fetchone()[0]:
                    logger.warning("跳过清理 %s.%s：替代索引 %s 不存在", table, index, replacement)
                    continue
                cur.execute(f"ALTER TABLE `{table}` DROP INDEX `{index}`")
                pruned.append(f"{table}.{index}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("清理冗余索引失败 %s.%s: %s", table, index, exc)
    if pruned:
        conn.commit()
    return pruned


def expected_tables() -> list[str]:
    """本模块声明的全部表名（供 /health 与测试对账）。"""
    return [t for tables in _TABLE_FILES.values() for t in tables]
