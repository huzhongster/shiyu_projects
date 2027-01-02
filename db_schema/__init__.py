# -*- coding: utf-8 -*-
"""db_schema —— Agent 自身归档库（``jac_paint_agent``）的表结构单一真相源。

DDL 手写在 ``db_schema/sql/*.sql``，**这是唯一真相源**；Python 侧只负责
「把哪个文件灌进哪个库」。要与 MES 业务库（``jac_paint_mes``）严格区分：

    jac_paint_mes 由 poc_demo_data/sql/01_mysql_ddl.sql 建，**本模块永不触碰**
    jac_paint_agent 本模块建，只放会话/用量/指标缓存

文件 → 表 的映射在 ``_TABLE_FILES``；新增表只需改这一个 dict + 加一个 .sql。

幂等性：全部 ``CREATE TABLE IF NOT EXISTS``，``init_all_tables()`` 可重复调用。
"""
from __future__ import annotations

import itertools
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("jac_s800.db_schema")

SQL_DIR = Path(__file__).resolve().parent / "sql"

# 归档库名（与 config/db_config.json 的 archive_mysql.database 一致）
ARCHIVE_DB = "jac_paint_agent"

#: GaussDB 下的两个命名空间（与 MySQL 的两个库同名，代码里 ``jac_paint_agent.表``
#: 这种跨库限定名在 M 兼容库里自然变成 ``schema.表``，无需改业务代码）
SCHEMA_ARCHIVE = "jac_paint_agent"
SCHEMA_MES = "jac_paint_mes"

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
    # 设备/区域非生产时段窗口（规则/候选/人工确认）+ 生产日历手动覆盖
    "nonprod.sql": (
        "jac_equipment_nonprod_window",
        "jac_production_calendar_override",
    ),
    # 预警工单闭环（涂装域工单 / 操作流水 / 责任人规则 / 区域静默）
    "warning.sql": ("jac_warning_ticket", "jac_warning_action",
                    "jac_warning_owner_rule", "jac_area_silence"),
    # 其他业务域独立预警工单（拧紧 / 供应商 / 整改超期）
    "warning_domains.sql": (
        "jac_tightening_warning_ticket", "jac_tightening_warning_action",
        "jac_supplier_warning_ticket", "jac_supplier_warning_action",
        "jac_rectify_warning_ticket", "jac_rectify_warning_action",
    ),
    # 拧紧场景（读取快照 / 查询审计 / 异常 / 根因关联 / 通知 outbox）
    "tightening.sql": (
        "jac_tightening_identity_snapshot", "jac_tightening_sync_state",
        "jac_tightening_result_snapshot",
        "jac_tightening_program_limit_snapshot", "jac_tightening_query_audit",
        "jac_toolsnet_budget", "jac_tightening_anomaly",
        "jac_tightening_correlation", "jac_tightening_rootcause_analysis",
        "jac_notify_outbox",
    ),
    # 知识库文档与分片（Phase D 上传/解析/检索使用）
    "kb.sql": ("jac_kb_document", "jac_kb_chunk"),
    # 问答附件（Phase 4：上传解析结果的元信息与摘要）
    "attachment.sql": ("jac_attachment",),
    # 统一文件登记与数据库 BLOB 内容（替代上传目录磁盘存储）
    "files.sql": ("jac_file", "jac_file_chunk"),
    "audit.sql": ("jac_audit_anchor", "jac_auth_config_state"),
    "resource.sql": ("jac_resource_quota", "jac_resource_usage"),
    # PFMEA 本体知识库（事实表 / 抽取任务与候选 / 审计 / 图谱同步 outbox）
    "fmea.sql": ("jac_pfmea_record", "jac_fmea_extract_job",
                 "jac_fmea_extract_candidate", "jac_fmea_audit",
                 "jac_fmea_graph_sync"),
    # 供应商质量画像 2.0（算分结果 / 六维明细 / 控制限 / 判异）
    "supplier.sql": ("jac_supplier_scorecard", "jac_supplier_dim_score",
                     "jac_supplier_spc_limit", "jac_supplier_spc_violation"),
    # T1 级供应商质量画像（六维含变更频次/索赔，红黄绿风险等级）
    "supplier_t1.sql": ("jac_supplier_t1_profile",
                        "jac_supplier_t1_change_event", "jac_supplier_t1_claim_event"),
    # 全量供应商五维画像快照（upstream_etl 预计算落库，Web 只读查询）
    "supplier_profile.sql": ("jac_supplier_profile_snapshot",),
    # 例行化检测/评分快照（页面默认读这里，实时检测只在 source=live 时执行）
    "ts_snapshot.sql": ("jac_ts_anomaly_snapshot", "jac_ts_anomaly_segment",
                        "jac_ts_summary_snapshot", "jac_health_score_snapshot"),
    # 视觉检测（批量检测任务 / 单图结果 / 正常异常训练样本）
    "vision.sql": ("jac_vision_task", "jac_vision_image", "jac_vision_sample",
                   "jac_vision_blob"),
    # 账号认证（用户 / 服务端会话 / 图形验证码）
    "auth_accounts.sql": ("jac_user_password_history", "jac_auth_otp",
                          "jac_auth_action_token"),
    "auth.sql": ("jac_user", "jac_user_session", "jac_captcha",
                 "jac_auth_captcha", "jac_auth_device", "jac_auth_session",
                 "jac_auth_global_lock", "jac_auth_remember", "jac_auth_nonce",
                 "jac_auth_throttle", "jac_auth_audit"),
}

# ── 列迁移（给**已存在**的表补列）──
# MySQL 8 没有 ``ADD COLUMN IF NOT EXISTS``，所以先查 information_schema 再加。
# 格式: (表名, 列名, 列定义)。定义里不能出现连续两个减号（split_sql 会误剥）。
_COLUMN_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("jac_user", "user_uid", "VARCHAR(64) NULL COMMENT '公开随机用户 ID'"),
    ("jac_user", "account_expires_at", "DATETIME NULL COMMENT '账号有效期'"),
    ("jac_user", "must_change_password", "TINYINT NOT NULL DEFAULT 0 COMMENT '必须修改密码'"),
    ("jac_user", "temp_password_expires_at", "DATETIME NULL COMMENT '临时密码有效期'"),
    ("jac_user", "password_changed_at", "DATETIME NULL COMMENT '最近改密时间'"),
    ("jac_user", "password_expires_at", "DATETIME NULL COMMENT '密码过期时间'"),
    ("jac_user", "email", "VARCHAR(128) NULL COMMENT '绑定邮箱'"),
    ("jac_user", "phone", "VARCHAR(32) NULL COMMENT '绑定手机号'"),
    ("jac_user", "feishu_open_id", "VARCHAR(64) NULL COMMENT '飞书 open_id（责任人通知）'"),
    ("jac_user", "dept_name", "VARCHAR(64) NULL COMMENT '所属部门（责任人派单展示与通知）'"),
    ("jac_user", "birthday", "DATE NULL COMMENT '生日'"),
    # 预警工单责任人推荐/备份（2026-12 通知与责任人机制）
    ("jac_warning_ticket", "assignee_dept", "VARCHAR(64) NULL COMMENT '主责人部门快照'"),
    ("jac_warning_ticket", "assign_source", "VARCHAR(24) NOT NULL DEFAULT 'legacy' COMMENT '责任人来源'"),
    ("jac_warning_ticket", "owner_rule_id", "BIGINT NULL COMMENT '推荐命中的责任人规则 ID'"),
    ("jac_warning_ticket", "backup_assignee_uid", "VARCHAR(64) NULL COMMENT '备份责任人 UID'"),
    ("jac_warning_ticket", "backup_assignee_name", "VARCHAR(64) NULL COMMENT '备份责任人姓名快照'"),
    ("jac_area_silence", "domain", "VARCHAR(16) NOT NULL DEFAULT 'paint' COMMENT '预警业务域'"),
    # 统一通知发件箱：多业务、多渠道、租约与取消
    ("jac_notify_outbox", "biz_type", "VARCHAR(32) NOT NULL DEFAULT '' COMMENT '业务类型'"),
    ("jac_notify_outbox", "biz_id", "VARCHAR(64) NOT NULL DEFAULT '' COMMENT '业务对象 ID'"),
    ("jac_notify_outbox", "biz_version", "INT NOT NULL DEFAULT 0 COMMENT '业务版本快照'"),
    ("jac_notify_outbox", "event", "VARCHAR(40) NOT NULL DEFAULT '' COMMENT '通知事件 code'"),
    ("jac_notify_outbox", "recipient_uid", "VARCHAR(64) NULL COMMENT '接收人用户 UID'"),
    ("jac_notify_outbox", "recipient_role", "VARCHAR(24) NULL COMMENT 'primary/backup/old_owner/group'"),
    ("jac_notify_outbox", "severity", "VARCHAR(16) NULL COMMENT 'warning/major/critical'"),
    ("jac_notify_outbox", "template_code", "VARCHAR(64) NOT NULL DEFAULT '' COMMENT '渠道模板标识'"),
    ("jac_notify_outbox", "expire_at", "DATETIME(3) NULL COMMENT '过期时间'"),
    ("jac_notify_outbox", "coalesce_key", "VARCHAR(191) NOT NULL DEFAULT '' COMMENT '聚合键'"),
    ("jac_notify_outbox", "locked_by", "VARCHAR(64) NOT NULL DEFAULT '' COMMENT '租约持有者'"),
    ("jac_notify_outbox", "locked_at", "DATETIME(3) NULL COMMENT '租约时间'"),
    ("jac_notify_outbox", "provider_msg_id", "VARCHAR(128) NOT NULL DEFAULT '' COMMENT '渠道消息 ID'"),
    ("jac_notify_outbox", "fallback_from", "BIGINT NULL COMMENT '降级来源任务 ID'"),
    ("jac_notify_outbox", "cancel_reason", "VARCHAR(64) NULL COMMENT '取消原因'"),
    ("jac_notify_outbox", "cancelled_at", "DATETIME(3) NULL COMMENT '取消时间'"),
    ("jac_attachment", "file_id", "VARCHAR(48) NOT NULL DEFAULT '' COMMENT 'jac_file.file_id'"),
    ("jac_kb_document", "file_id", "VARCHAR(48) NOT NULL DEFAULT '' COMMENT 'jac_file.file_id'"),
    ("jac_report", "file_id", "VARCHAR(48) NOT NULL DEFAULT '' COMMENT 'jac_file.file_id'"),
    ("jac_user", "session_epoch", "BIGINT NOT NULL DEFAULT 0 COMMENT '当前有效会话代次'"),
    ("jac_auth_session", "revoke_reason", "VARCHAR(32) NULL COMMENT '会话吊销原因'"),
    ("jac_auth_throttle", "lock_count", "INT NOT NULL DEFAULT 0 COMMENT '连续锁定次数'"),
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
    ("jac_rectify_ticket", "verify_passed", "TINYINT NULL COMMENT '效果验证是否通过 1/0'"),
    ("jac_rectify_ticket", "verified_at", "DATETIME(3) NULL COMMENT '最近效果验证时间'"),
    ("jac_rectify_ticket", "verified_by", "VARCHAR(64) NULL COMMENT '最近效果验证人'"),
    ("jac_rectify_ticket", "kb_doc_id", "VARCHAR(40) NULL COMMENT '知识库整改案例文档 ID'"),
    ("jac_rectify_ticket", "updated_by", "VARCHAR(64) NULL COMMENT '最近更新人'"),
    ("jac_rectify_ticket", "version", "INT NOT NULL DEFAULT 1 COMMENT '乐观锁版本号'"),
    # 问答附件：消息行上存一份本轮附件的 DTO 快照，重开会话可直接渲染文件卡片
    ("jac_message", "attachments", "JSON NULL COMMENT '本轮附件 DTO 快照'"),
    # 报告/图表产物按消息持久化；历史会话恢复时不依赖“把全线程报告都挂到最后一条”
    ("jac_message", "artifacts", "JSON NULL COMMENT '本轮报告/图表产物'"),
    # 执行过程回放：助手消息行上存一份 trace（步骤 id / 耗时 / 入参 / 返回预览），
    # 历史会话的「执行过程」才不是空的；usage 是本轮 token 用量，elapsed_ms 是总耗时
    ("jac_message", "trace", "JSON NULL COMMENT '执行过程步骤快照'"),
    ("jac_message", "usage", "JSON NULL COMMENT '本轮 token 用量'"),
    ("jac_message", "elapsed_ms", "INT NULL COMMENT '本轮总耗时毫秒'"),
    ("jac_message", "feedback", "TINYINT NULL COMMENT '1 = 有用 0 = 无用 NULL = 未评价'"),
    ("jac_message", "feedback_note", "VARCHAR(255) NULL COMMENT '反馈原因'"),
    # 调用量统计按 path 聚合（services/datahub.py::_call_counts）；建表脚本早期漏了这列，
    # 缺列时查询报 42703 被 except 吞掉 → 调用量面板永远显示 0。
    ("jac_request_log", "path", "VARCHAR(255) NOT NULL DEFAULT '' COMMENT '请求路径'"),
    # 区块链存证台账（jac_evidence 早期只是「本地 SHA-256 占位」，
    # 接入 BaaS 2.3.8 后需要记录 dataId / 区块高度 / 状态机等字段）
    ("jac_evidence", "summary", "VARCHAR(512) NOT NULL DEFAULT '' COMMENT '人读摘要'"),
    ("jac_evidence", "occurred_at", "DATETIME(3) NULL COMMENT '业务事件发生时间'"),
    ("jac_evidence", "encrypt_flag", "TINYINT NOT NULL DEFAULT 0 COMMENT '0 = 明文上链'"),
    ("jac_evidence", "data_id", "VARCHAR(80) NULL COMMENT 'BaaS dataId'"),
    ("jac_evidence", "chain_hash", "VARCHAR(80) NULL COMMENT '链上 dataHash'"),
    ("jac_evidence", "block_number", "BIGINT NULL COMMENT '区块高度'"),
    ("jac_evidence", "chain_time", "DATETIME(3) NULL COMMENT '上链时间'"),
    ("jac_evidence", "account", "VARCHAR(64) NULL COMMENT '上链账户'"),
    ("jac_evidence", "status", "VARCHAR(16) NOT NULL DEFAULT 'local_hash' COMMENT '上链状态'"),
    ("jac_evidence", "attempts", "INT NOT NULL DEFAULT 0 COMMENT '上链尝试次数'"),
    ("jac_evidence", "last_error", "VARCHAR(512) NULL COMMENT '最近一次失败原因'"),
    ("jac_evidence", "batch_id", "VARCHAR(48) NULL COMMENT '批次号'"),
    ("jac_evidence", "verified_at", "DATETIME(3) NULL COMMENT '最近一次链上校验时间'"),
    ("jac_evidence", "verify_result", "VARCHAR(32) NULL COMMENT '校验结论'"),
    # 视觉检测标注图生成失败原因（失败不再静默，前端可提示并触发单图重建）
    ("jac_vision_image", "annotated_error", "VARCHAR(512) NULL COMMENT '标注图生成失败原因'"),
    # 软删表「仅活跃行唯一」辅助生成列：
    # GaussDB M 兼容模式不支持部分索引 WHERE / 表达式索引，因此统一用生成列
    # （活跃行=业务键，软删行=NULL）+ 普通唯一索引（NULL 不参与唯一性）实现。
    ("jac_conversation", "active_thread_id",
     "VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN thread_id ELSE NULL END) STORED "
     "COMMENT '仅活跃行生成 thread_id，软删为 NULL（活跃唯一索引列）'"),
    ("jac_pfmea_record", "active_fm_id",
     "VARCHAR(48) GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN fm_id ELSE NULL END) STORED "
     "COMMENT '仅活跃行生成 fm_id，软删为 NULL（活跃唯一索引列）'"),
)

# ── 历史冗余索引清理表（建表后可选执行；不存在则跳过）──
# 记录格式: (表名, 索引名, 保留的替代索引)
_REDUNDANT_INDEXES: tuple[tuple[str, str, str], ...] = (
    # 旧版 tightening 表使用短索引名；新版统一为表名前缀，待新索引存在后清理旧名
    ("jac_tightening_correlation", "jac_tightening_corr_uk_pair",
     "jac_tightening_correlation_uk_pair"),
    ("jac_tightening_correlation", "jac_tightening_corr_idx_case",
     "jac_tightening_correlation_idx_case"),
    ("jac_tightening_correlation", "jac_tightening_corr_idx_anomaly",
     "jac_tightening_correlation_idx_anomaly"),
    ("jac_tightening_rootcause_analysis", "jac_tightening_rca_idx_status",
     "jac_tightening_rootcause_analysis_idx_status"),
    ("jac_tightening_rootcause_analysis", "jac_tightening_rca_idx_serial",
     "jac_tightening_rootcause_analysis_idx_serial"),
    ("jac_tightening_rootcause_analysis", "jac_tightening_rca_idx_updated",
     "jac_tightening_rootcause_analysis_idx_updated"),
)

# ── 软删表「仅活跃行唯一」索引规格 ──
# 格式: (表名, 业务唯一列, 新索引名, 旧严格唯一索引名)
# 软删（is_deleted=1）后可复用同一业务键：
#   * GaussDB M 兼容：生成列 active_<key>（活跃行=key，软删=NULL）+ 普通唯一索引；
#     M 模式不支持 ``CREATE UNIQUE INDEX ... WHERE ...``（也会报语法错），
#     也不支持表达式索引。
#   * MySQL 8.0.13+：等价函数唯一索引
#     ``((CASE WHEN is_deleted = 0 THEN key ELSE NULL END))``（唯一索引允许多个 NULL）
# 启动时由 ``ensure_active_unique_indexes`` 先建新索引、确认存在后才删旧严格索引。
ACTIVE_UNIQUE_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    ("jac_conversation", "thread_id",
     "jac_conversation_uk_thread_active", "jac_conversation_uk_thread_id"),
    ("jac_pfmea_record", "fm_id",
     "jac_pfmea_record_uk_fm_active", "jac_pfmea_record_uk_fm_id"),
)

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


def _dialect_of(conn) -> str:
    """取连接的方言（``mysql`` / ``gaussdb``）。

    ``core.db_driver.DbConnection`` 自带 ``dialect``；测试里的假连接或旧驱动
    则回退到 ``mysql``（保持历史行为）。
    """
    raw = getattr(conn, "dialect", None)
    try:
        from core import db_driver  # noqa: PLC0415

        return db_driver.resolve_dialect(raw)
    except Exception:  # noqa: BLE001 - db_driver 不可用（纯单测）时按 MySQL 处理
        return "mysql"


def _env_flag(name: str, default: str = "") -> str:
    import os  # noqa: PLC0415

    return os.environ.get(name, "") or default


def ensure_database(conn, db_name: str = ARCHIVE_DB) -> bool:
    """确保归档库存在。``conn`` 必须**未选库**（或已连到系统库）。

    * MySQL：查 ``information_schema.SCHEMATA`` → ``CREATE DATABASE ... utf8mb4``。
    * GaussDB：查 ``pg_database`` → ``CREATE DATABASE ... DBCOMPATIBILITY='M'``。
      **必须是 M（MySQL）兼容库**：本项目全部业务 SQL 按 MySQL 语法书写，
      A/PG 兼容库下 ``\\``` 引用、upsert、``LIMIT`` in ``DELETE`` 都会失效。

    Returns:
        True 表示新建，False 表示已存在。
    """
    from core import db_driver  # noqa: PLC0415

    dialect = _dialect_of(conn)
    with conn.cursor() as cur:
        if dialect == db_driver.GAUSS:
            cur.execute("SELECT 1 AS n FROM pg_catalog.pg_database WHERE datname = %s", (db_name,))
        else:
            cur.execute(db_driver.sql_list_schemas(dialect), (db_name,))
        if cur.fetchone():
            return False
        # 库名来自代码常量（非用户输入），但仍做一次白名单校验以防误配
        if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
            raise ValueError(f"非法的库名: {db_name!r}")
        if dialect == db_driver.GAUSS:
            _create_gauss_database(cur, db_name)
        else:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci"
            )
    conn.commit()
    logger.info("已创建归档库 %s", db_name)
    return True


def _create_gauss_database(cur, db_name: str) -> None:
    """建 GaussDB 库（M 兼容），三级回退，最后才报错。

    为什么回退：``TEMPLATE templatem`` 在很多发行版里不存在，直接写死会让
    首次部署失败；而 ``DBCOMPATIBILITY`` 一旦建错（A 兼容）后续所有语句都会
    报奇怪的语法错，比建库失败更难查。所以依次尝试：

    1. ``DBCOMPATIBILITY='M' TEMPLATE=templatem``（推荐，与现有样例一致）
    2. ``DBCOMPATIBILITY='M'``（不指定模板）
    3. 重抛第 1 个异常（带上下文），绝不静默降级到 A 兼容
    """
    attempts = (
        f"CREATE DATABASE {db_name} DBCOMPATIBILITY='M' TEMPLATE=templatem",
        f"CREATE DATABASE {db_name} DBCOMPATIBILITY='M'",
    )
    first_exc: Exception | None = None
    for idx, sql in enumerate(attempts):
        try:
            cur.execute(sql)
            logger.info("已创建 GaussDB 库 %s（M 兼容，第 %d 次尝试）", db_name, idx + 1)
            return
        except Exception as exc:  # noqa: BLE001
            first_exc = first_exc or exc
            logger.warning("建库尝试 %d 失败: %s: %s", idx + 1, type(exc).__name__, exc)
    raise RuntimeError(f"无法创建 M 兼容库 {db_name}（需 DBA 权限/兼容模式）") from first_exc


def ensure_schemas(conn, schemas: tuple[str, ...] | None = None) -> list[str]:
    """在 GaussDB 里确保命名空间存在（MySQL 下是空操作）。

    本项目把 MySQL 的两个库（``jac_paint_mes`` / ``jac_paint_agent``）落进**同一个**
    M 兼容库的两个 schema，这样 ``services/rectify.py`` 里的
    ``jac_paint_agent.jac_rectify_ticket`` 这种跨库限定名无需改代码。

    Returns:
        本次新建的 schema 名列表。
    """
    from core import db_driver  # noqa: PLC0415

    if _dialect_of(conn) != db_driver.GAUSS:
        return []
    names = schemas or (SCHEMA_MES, SCHEMA_ARCHIVE)
    created: list[str] = []
    with conn.cursor() as cur:
        for name in names:
            if not re.fullmatch(r"[A-Za-z0-9_]+", name):
                raise ValueError(f"非法的 schema 名: {name!r}")
            cur.execute("SELECT 1 AS n FROM pg_catalog.pg_namespace WHERE nspname = %s", (name,))
            if cur.fetchone():
                continue
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {name}")
            created.append(name)
    conn.commit()
    if created:
        logger.info("已创建 schema: %s", ", ".join(created))
    return created


def ensure_search_path(conn, schema: str | None = None) -> str:
    """设置并**校验** GaussDB 的 ``search_path``（MySQL 下直接返回空串）。

    为什么必须校验 ``current_schema()``：``SET search_path`` 拼错 schema 名不会
    报错，语句会静默落到 ``public`` —— 建表“成功”、查询“空”，看起来像数据问题。
    回归工具里踩过这个坑（见 docs/多数据库兼容开发规范.md）。
    """
    from core import db_driver  # noqa: PLC0415

    if _dialect_of(conn) != db_driver.GAUSS:
        return ""
    target = schema or _env_flag("JAC_ARCHIVE_DB_SCHEMA") or _env_flag("JAC_DB_SCHEMA") or ARCHIVE_DB
    others = [s for s in (SCHEMA_MES, SCHEMA_ARCHIVE) if s != target]
    path = ", ".join([target, *others, "public"])
    with conn.cursor() as cur:
        cur.execute(f"SET search_path TO {path}")
        cur.execute("SELECT current_schema() AS s")
        row = cur.fetchone() or {}
        actual = row.get("s") if isinstance(row, dict) else (row[0] if row else None)
    conn.commit()
    if actual != target:
        raise RuntimeError(
            f"search_path 未生效：期望 current_schema()={target!r}，实际 {actual!r}"
        )
    return target


_SAVEPOINT_SEQ = itertools.count(1)


def _ddl_begin(conn, enabled: bool) -> str:
    """给单条 DDL 套一个保存点，返回保存点名（不需要时为 ``""``）。

    为什么必须：PG 系（openGauss / GaussDB）里**一条语句失败后整个事务进入
    aborted 状态**，之后所有语句只会报
    ``InFailedSqlTransaction: current transaction is aborted``。
    症状就是一个 ``COMMENT ON`` / ``CREATE INDEX`` 出错后，同文件后面所有
    ``CREATE TABLE`` 全部“失败”，真正的错误被彻底淹没（线上 2026-12-09 现场日志
    supplier.sql / supplier_t1.sql / ts_snapshot.sql 的 ``executed=1 failed=3``
    就是这个串行感染）。MySQL 的 DDL 是隐式提交，没有这个状态，不必处理。
    """
    if not enabled:
        return ""
    name = f"jac_ddl_guard_{next(_SAVEPOINT_SEQ)}"
    with conn.cursor() as cur:
        cur.execute(f"SAVEPOINT {name}")
    return name


def _ddl_ok(conn, name: str) -> None:
    """释放保存点（失败只记 debug：保存点残留不影响后续执行）。"""
    if not name:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:  # noqa: BLE001
        logger.debug("释放 DDL 保存点失败 | %s", name, exc_info=True)


def _ddl_fail(conn, name: str) -> None:
    """回滚到保存点，让事务重新可用；保存点都不可用时退化为整事务回滚。"""
    if not name:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
            cur.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:  # noqa: BLE001
        logger.debug("回滚到 DDL 保存点失败，退化为整事务回滚", exc_info=True)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            logger.debug("整事务回滚也失败", exc_info=True)


_IF_NOT_EXISTS_RE = re.compile(r"\bIF\s+NOT\s+EXISTS\s+", re.I)
_INDEX_STMT_RE = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_\"`.]+)", re.I
)
_ALREADY_EXISTS_MARKS = ("already exists", "duplicate", "已存在", "重复")


def _index_target(sql: str) -> tuple[str, str]:
    """从 ``CREATE INDEX`` 语句取出 ``(schema, index)``；非索引语句返回 ``("", "")``。

    SQL 里的名字可能带引号、可能带 schema 前缀，统一剥掉，避免查目录时对不上。
    """
    m = _INDEX_STMT_RE.search(sql or "")
    if not m:
        return "", ""
    raw = m.group(1).replace('"', "").replace("`", "")
    if "." in raw:
        schema, name = raw.rsplit(".", 1)
        return schema, name
    return "", raw


def _index_exists(conn, schema: str, index_name: str) -> bool | None:
    """GaussDB 下查 ``pg_indexes`` 判断索引是否已经建好。

    Returns:
        ``True``/``False``；目录查询本身不可用（视图缺失、权限不足、参数占位符
        不认等）时返回 ``None``，调用方退回“先试 IF NOT EXISTS，失败再降级”的
        旧路径 —— 宁可多一条失败语句，也不能因为探测失败而中断建表流程。
    """
    sp = _ddl_begin(conn, True)
    try:
        with conn.cursor() as cur:
            if schema:
                cur.execute(
                    "SELECT 1 FROM pg_indexes WHERE schemaname = %s "
                    "AND indexname = %s LIMIT 1",
                    (schema, index_name),
                )
            else:
                # 不写死 current_schema()：search_path 里可能有多个 schema
                cur.execute(
                    "SELECT 1 FROM pg_indexes WHERE indexname = %s "
                    "AND schemaname = ANY (current_schemas(false)) LIMIT 1",
                    (index_name,),
                )
            found = cur.fetchone() is not None
        _ddl_ok(conn, sp)
        return found
    except Exception:  # noqa: BLE001
        _ddl_fail(conn, sp)
        return None


def _exec_post_statement(conn, sql: str, *, gauss: bool, sp: str) -> str:
    """执行 ``COMMENT ON`` / ``CREATE INDEX``，兼容不支持 ``IF NOT EXISTS`` 的版本。

    老版本 openGauss / GaussDB 的 ``CREATE INDEX`` 不认 ``IF NOT EXISTS``，会抛
    ``42601 syntax error``。**每次启动都靠“先报错再降级重试”代价很大**：每个索引
    都要多发一条必然失败的语句、多一次保存点回滚，日志还会被
    ``该库不支持…降级重试`` / ``索引已存在，跳过`` 刷屏（现场 2026-12-09 日志）。
    所以索引语句改成先查目录：

    1. 已存在 → 直接跳过（``debug`` 级日志，正常启动零噪声）；
    2. 不存在 → 用去掉 ``IF NOT EXISTS`` 的语句建一次（该库本来就支持）；
    3. 目录查不了（返回 ``None``）→ 才退回旧的“试错 + 降级”路径。

    Returns:
        仍然有效的保存点名（正常/降级成功），或 ``""``（已跳过或已回滚，调用方
        再 ``_ddl_ok`` 一次是空操作）。
        失败时异常向上抛，事务已被恢复到可用状态。
    """
    if gauss:
        index_schema, index_name = _index_target(sql)
        if index_name:
            existed = _index_exists(conn, index_schema, index_name)
            if existed is True:
                logger.debug("[startup][ddl] 索引已存在，跳过 | %s", index_name)
                return sp
            if existed is False:
                plain = _IF_NOT_EXISTS_RE.sub("", sql, count=1)
                try:
                    with conn.cursor() as cur:
                        cur.execute(plain)
                except Exception as exc:  # noqa: BLE001 - 并发下可能别人刚建好
                    msg = str(exc).lower()
                    _ddl_fail(conn, sp)
                    if any(k in msg for k in _ALREADY_EXISTS_MARKS):
                        logger.debug("[startup][ddl] 索引已存在，跳过 | %s", index_name)
                        return ""
                    raise
                return sp

    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        return sp
    except Exception as exc:  # noqa: BLE001
        can_fallback = bool(gauss and _INDEX_STMT_RE.search(sql or "")
                            and _IF_NOT_EXISTS_RE.search(sql))
        _ddl_fail(conn, sp)
        if not can_fallback:
            raise
        logger.debug(
            "[startup][ddl] 该库不支持 CREATE INDEX IF NOT EXISTS，降级重试 | 原始错误=%s",
            exc,
        )
        retry_sp = _ddl_begin(conn, True)
        plain = _IF_NOT_EXISTS_RE.sub("", sql, count=1)
        try:
            with conn.cursor() as cur:
                cur.execute(plain)
            return retry_sp
        except Exception as exc2:  # noqa: BLE001
            msg = str(exc2).lower()
            _ddl_fail(conn, retry_sp)
            if any(k in msg for k in _ALREADY_EXISTS_MARKS):
                logger.debug("[startup][ddl] 索引已存在，跳过 | %s", plain.split(" ON ")[0])
                return ""
            raise exc2 from exc


def init_all_tables(conn) -> dict[str, Any]:
    """在当前连接所选库（GaussDB: schema）内执行全部 DDL（幂等）。

    Returns:
        ``{"executed": [表名...], "failed": {表名: 错误}, "statements": n,
        "columns_added": [...], "schemas_created": [...], "namespace": str}``
        单表失败不中断后续（便于部分降级启动）。
    """
    executed: list[str] = []
    failed: dict[str, str] = {}
    total_stmts = 0
    pending_posts: list[tuple[str, str, str]] = []

    # GaussDB：先建 schema 并校验 search_path（MySQL 下两者都是空操作）
    schemas_created = ensure_schemas(conn)
    namespace = ensure_search_path(conn)
    from core import db_driver  # noqa: PLC0415 - 与 config_manager 保持同样的懒导入

    gauss = _dialect_of(conn) == db_driver.GAUSS

    for path in list_sql_files():
        try:
            statements = split_sql(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            failed[path.name] = f"read: {type(exc).__name__}: {exc}"
            logger.exception("[startup][ddl] SQL 文件读取失败 | file=%s", path.name)
            continue
        total_stmts += len(statements)
        file_executed = 0
        file_failed = 0
        logger.info(
            "[startup][ddl] 文件开始 | file=%s statements=%d namespace=%s",
            path.name, len(statements), namespace,
        )
        for stmt in statements:
            # 从语句里猜表名（CREATE TABLE IF NOT EXISTS `x`）
            m = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_]+)`?", stmt, re.I)
            table = m.group(1) if m else path.name
            post: list[str] = []
            if gauss:
                # MySQL 建表语法在 M 兼容库上会被直接拒（ENGINE / 内联 COMMENT /
                # DATETIME(3) …）。清洗只发生在 GaussDB 分支，MySQL 侧原样执行。
                try:
                    stmt, post = sanitize_ddl_for_gauss(stmt)
                except Exception:  # noqa: BLE001 - 清洗失败就当未清洗
                    logger.warning("DDL 清洗失败，按原文执行 | %s", table, exc_info=True)
            try:
                sp = _ddl_begin(conn, gauss)
                try:
                    with conn.cursor() as cur:
                        cur.execute(stmt)
                    _ddl_ok(conn, sp)
                except Exception:
                    _ddl_fail(conn, sp)
                    raise
                executed.append(table)
                file_executed += 1
            except Exception as exc:  # noqa: BLE001
                failed[table] = f"{type(exc).__name__}: {exc}"
                file_failed += 1
                # 光有 traceback 看不到实际执行的 SQL，定位语法错要来回猜
                logger.error("[startup][ddl] 失败语句 | table=%s file=%s\n%s",
                             table, path.name, stmt)
                logger.exception("[startup][ddl] DDL 执行失败 | table=%s file=%s", table, path.name)
                continue
            # 索引/注释延后到 ensure_columns() 之后执行：
            # 旧表同时新增列 + 依赖新列的索引时，必须先补列再建索引，
            # 否则首次启动会因缺列导致索引创建失败（典型：jac_notify_outbox）。
            for extra_stmt in post:
                pending_posts.append((table, path.name, extra_stmt))
        conn.commit()
        logger.info(
            "[startup][ddl] 文件完成 | file=%s executed=%d failed=%d",
            path.name, file_executed, file_failed,
        )

    # 去重但保序
    seen: set[str] = set()
    unique = [t for t in executed if not (t in seen or seen.add(t))]
    # 先给已有旧表补齐所有新增列，再执行索引/注释 post 语句
    added = ensure_columns(conn, namespace=namespace or None)
    if pending_posts:
        logger.info("[startup][ddl] 开始执行索引/注释 | count=%d", len(pending_posts))
        for table, file_name, extra_stmt in pending_posts:
            sp = _ddl_begin(conn, gauss)
            try:
                sp = _exec_post_statement(conn, extra_stmt, gauss=gauss, sp=sp)
                _ddl_ok(conn, sp)
            except Exception:  # noqa: BLE001
                # 附注/索引失败**不会**中断建表流程，但必须打到 warning：
                # 之前记 debug，结果真正的原因（索引语句不被支持）在线上
                # 日志里完全看不见，只剩后面一串 InFailedSqlTransaction。
                logger.warning(
                    "[startup][ddl] 索引/注释执行失败 | table=%s file=%s\n%s",
                    table, file_name, extra_stmt, exc_info=True,
                )
        conn.commit()
    # 软删表条件唯一索引迁移：先建新索引、确认存在后才删旧严格唯一索引。
    active_indexes = ensure_active_unique_indexes(conn, namespace=namespace or None)
    # 会话全局容量锁使用固定单行；用可移植的 INSERT ... SELECT WHERE NOT EXISTS 初始化。
    try:
        sp = _ddl_begin(conn, gauss)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO jac_auth_global_lock (id, updated_at) "
                    "SELECT 1, CURRENT_TIMESTAMP WHERE NOT EXISTS "
                    "(SELECT 1 FROM jac_auth_global_lock WHERE id=1)"
                )
            _ddl_ok(conn, sp)
            conn.commit()
        except Exception:
            _ddl_fail(conn, sp)
            raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("初始化会话容量锁行失败: %s: %s", type(exc).__name__, exc)
    return {"executed": unique, "failed": failed, "statements": total_stmts,
            "columns_added": added, "schemas_created": schemas_created,
            "active_unique_indexes": active_indexes,
            "namespace": namespace}


def _split_comment(ddl: str) -> tuple[str, str | None]:
    """把列定义里的 ``COMMENT '...'`` 拆出来（GaussDB 用 ``COMMENT ON COLUMN``）。"""
    m = re.search(r"\s+COMMENT\s+'((?:[^']|'')*)'\s*$", ddl or "", re.IGNORECASE)
    if not m:
        return (ddl or "").strip(), None
    return (ddl[: m.start()]).strip(), m.group(1).replace("''", "'")


def sanitize_ddl_for_gauss(stmt: str) -> tuple[str, list[str]]:
    """把 ``db_schema/sql/*.sql`` 里的 MySQL 建表语法清洗成 M 兼容库能执行的样子。

    **只在 GaussDB 分支调用**：MySQL 侧必须原样执行，一个字都不能改。

    清洗项（全部来自 ``tools/gaussdb_sql_compat.py`` 的实测结论）：

    =======================================  ==============================
    MySQL 写法                               为什么必须处理
    =======================================  ==============================
    ``) ENGINE=InnoDB DEFAULT CHARSET=...``  表空间/字符集选项，PG 系不认
    ``COLLATE=utf8mb4_general_ci``           同上
    ``COMMENT '...'``（列内联）              PG 系没有内联列注释 → 拆成
                                             ``COMMENT ON COLUMN``
    ``COMMENT='...'``（表选项）              同上 → ``COMMENT ON TABLE``
    ``DATETIME(3)`` / ``DATETIME``           → ``TIMESTAMP(3)`` / ``TIMESTAMP``
    ``TINYINT(1)`` / ``TINYINT``             → ``SMALLINT``
    ``MEDIUMTEXT``/``LONGTEXT``/``TINYTEXT`` → ``TEXT``
    ``DOUBLE``(无 PRECISION)                 → ``DOUBLE PRECISION``
    ``UNSIGNED``                             无对应类型，去掉
    ``ON UPDATE CURRENT_TIMESTAMP(n)``       PG 系不支持
    =======================================  ==============================

    ``AUTO_INCREMENT`` **保留**：M 兼容库原生支持，比 identity 列稳
    （见 ``docs/多数据库兼容开发规范.md``）。

    Args:
        stmt: 一条 ``CREATE TABLE`` 语句。

    Returns:
        ``(清洗后的语句, 需要另行执行的 COMMENT ON 语句列表)``。
    """
    body = stmt.rstrip().rstrip(";")
    extra: list[str] = []

    # 表名：产物要拼 COMMENT ON <schema>.<table>，schema 走 search_path 故省略
    m_name = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_.]+)`?",
                       body, re.IGNORECASE)
    table = (m_name.group(1) if m_name else "").strip("`")

    # ── 表级选项：从最后那个 ")" 之后的尾巴里摘 ──
    tail = re.search(r"\)([^)]*)$", body, re.DOTALL)
    if tail:
        options = tail.group(1)
        m_tbl_comment = re.search(r"\bCOMMENT\s*=?\s*'((?:[^']|'')*)'", options,
                                  re.IGNORECASE)
        if m_tbl_comment and table:
            extra.append(
                f"COMMENT ON TABLE {table} IS "
                f"{_sql_quote(m_tbl_comment.group(1).replace(chr(39) * 2, chr(39)))}"
            )
        body = body[: tail.start()] + ")"

    # ── 列级内联注释：逐行摘（DDL 就是一行一列）──
    lines: list[str] = []
    for line in body.splitlines():
        m_col = re.match(
            r"(\s*`?)([A-Za-z0-9_]+)(`?\s+)(.*?)(\s+COMMENT\s+'((?:[^']|'')*)')(\s*,?\s*)$",
            line, re.IGNORECASE)
        if m_col and table:
            col = m_col.group(2)
            rest = (m_col.group(4) + m_col.group(7)).rstrip()
            if not rest.endswith(","):
                rest += ","
            # 逗号位置要正确：原行以逗号结尾才补逗号
            if not line.rstrip().endswith(","):
                rest = rest.rstrip(",")
            lines.append(f"{m_col.group(1)}{col}{m_col.group(3)}{rest}".rstrip())
            comment = m_col.group(6).replace("''", "'")
            extra.append(f"COMMENT ON COLUMN {table}.{col} IS {_sql_quote(comment)}")
        else:
            lines.append(line)
    body = "\n".join(lines)

    # ── 内联索引定义 → 独立 CREATE INDEX ──
    # MySQL 允许 ``KEY name (cols)`` 写在表体内；PG 系没有这个语法。
    # 全部摘出来单独建，索引名已带表名前缀（PG 的索引名以 schema 为单位唯一），
    # 用 IF NOT EXISTS 保证可重复执行。
    kept: list[str] = []
    for line in body.splitlines():
        m_idx = re.match(
            r"\s*(UNIQUE\s+|FULLTEXT\s+|SPATIAL\s+)?(?:KEY|INDEX)\s+`?([A-Za-z0-9_]+)`?"
            r"\s*\((.*?)\)\s*,?\s*$", line, re.IGNORECASE)
        if m_idx and table:
            kind = (m_idx.group(1) or "").strip().upper()
            name, cols = m_idx.group(2), m_idx.group(3)
            if kind == "FULLTEXT":
                # 全文索引在 PG/GaussDB 里没有等价物（也没有 ngram 解析器），
                # 直接丢弃：相关查询走 LIKE，性能由快照表兜底。
                continue
            prefix = "UNIQUE " if kind == "UNIQUE" else ""
            extra.append(
                f"CREATE {prefix}INDEX IF NOT EXISTS {name} ON {table} ({cols})"
            )
            continue
        kept.append(line)
    body = "\n".join(kept)

    # ── 收尾：去掉孤立的尾逗号 ──
    # MySQL 表体的最后一项通常是 ``KEY xxx (...)``，上面摘走这些行之后，
    # 原来“最后一列 + 逗号”就紧贴 ``)`` 了：
    #     meta JSON NULL,
    #     KEY jac_x_idx (a),      ← 被摘走
    #     UNIQUE KEY jac_x_uk (b) ← 被摘走
    #   )
    # M 兼容库（openGauss/GaussDB）对此直接 ``42601 syntax error at or near ")"``。
    # 实测样本：jac_inspect_run / jac_kb_document / jac_alarm_event 全部命中。
    body = re.sub(r",\s*\)\s*$", ")", body)

    # ── 类型与修饰符映射 ──
    body = _map_gauss_types(body)
    body = re.sub(r"\bUNSIGNED\b", "", body, flags=re.IGNORECASE)
    body = re.sub(r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP\s*(\(\s*\d+\s*\))?", "", body,
                  flags=re.IGNORECASE)
    body = re.sub(r"[ \t]+", " ", body)
    return body.strip(), extra


#: MySQL 类型/修饰符 → M 兼容库可执行写法（``sanitize_ddl_for_gauss`` 与
#: ``ensure_columns`` 共用，保证「建表」和「补列」两条路走到同一套映射）。
_GAUSS_TYPE_MAP: tuple[tuple[str, str], ...] = (
    (r"\bDATETIME\s*\(\s*3\s*\)", "TIMESTAMP(3)"),
    (r"\bDATETIME\b", "TIMESTAMP"),
    (r"\bTINYINT\s*\(\s*1\s*\)", "SMALLINT"),
    (r"\bTINYINT\b", "SMALLINT"),
    (r"\b(?:MEDIUMTEXT|LONGTEXT|TINYTEXT)\b", "TEXT"),
    (r"\b(?:TINYBLOB|MEDIUMBLOB|LONGBLOB|BLOB)\b", "BYTEA"),
    (r"\bDOUBLE\b(?!\s+PRECISION)", "DOUBLE PRECISION"),
)


def _map_gauss_types(fragment: str) -> str:
    """把一段 SQL（建表体或单列定义）里的 MySQL 类型换成 M 兼容写法。"""
    out = fragment or ""
    for pattern, repl in _GAUSS_TYPE_MAP:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)
    return out


def sanitize_column_ddl_for_gauss(ddl: str) -> str:
    """清洗**单列** DDL（``_COLUMN_MIGRATIONS`` 的列定义片段）供 GaussDB 使用。

    与建表走同一套类型映射：``DATETIME(3)`` → ``TIMESTAMP(3)``、
    ``TINYINT`` → ``SMALLINT`` ……；``COMMENT`` 由调用方拆成
    ``COMMENT ON COLUMN``。不清洗的话 ``ALTER TABLE … ADD COLUMN x DATETIME(3)``
    在 M 兼容库上直接 42601，表现为「启动时静默少了几列」，之后业务查询才 42703。
    """
    return re.sub(r"[ \t]+", " ", _map_gauss_types(ddl)).strip()


def _sql_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def ensure_columns(conn, namespace: str | None = None) -> list[str]:
    """给已存在的表补 ``_COLUMN_MIGRATIONS`` 里的列（幂等）。

    MySQL 8 没有 ``ADD COLUMN IF NOT EXISTS``，``CREATE TABLE IF NOT EXISTS``
    对老表也不生效，所以列变更只能“先查后 ALTER”。

    GaussDB 额外差异：PG 系不支持内联 ``COMMENT '...'``，所以列注释要拆成
    ``COMMENT ON COLUMN 表.列 IS '...'`` 单独发。

    Returns:
        本次实际新增的 ``表名.列名`` 列表（已在则不计）。
    """
    from core import db_driver  # noqa: PLC0415

    dialect = _dialect_of(conn)
    namespace = (namespace or _env_flag("JAC_ARCHIVE_DB_SCHEMA")
                 or _env_flag("JAC_DB_SCHEMA") or ARCHIVE_DB)
    added: list[str] = []
    gauss = dialect == db_driver.GAUSS
    with conn.cursor() as cur:
        for table, column, ddl in _COLUMN_MIGRATIONS:
            sp = _ddl_begin(conn, gauss)
            try:
                cur.execute(db_driver.sql_table_exists(dialect), (namespace, table))
                row = cur.fetchone() or {}
                if not int(row.get("n") or 0):
                    # 表还没建出来（DDL 失败）：此时补列无意义，跳过而不是报错
                    _ddl_ok(conn, sp)
                    continue
                cur.execute(
                    db_driver.sql_columns(dialect),
                    (namespace, table),
                )
                existing = {str((r or {}).get("name") or "") for r in cur.fetchall()}
                if column in existing:
                    _ddl_ok(conn, sp)
                    continue
                body, comment = _split_comment(ddl)
                if gauss:
                    # 补列也必须做类型映射，否则 DATETIME(3)/TINYINT 会 42601，
                    # 表现为「启动静默少几列」→ 业务查询 42703。
                    body = sanitize_column_ddl_for_gauss(body)
                cur.execute(
                    f"ALTER TABLE {db_driver.quote_ident(table, dialect)} "
                    f"ADD COLUMN {db_driver.quote_ident(column, dialect)} {body}"
                )
                if comment and gauss:
                    cur.execute(
                        f"COMMENT ON COLUMN {db_driver.quote_ident(table, dialect)}."
                        f"{db_driver.quote_ident(column, dialect)} IS {_sql_quote(comment)}"
                    )
                added.append(f"{table}.{column}")
                _ddl_ok(conn, sp)
            except Exception as exc:  # noqa: BLE001
                # 必须回滚到保存点：PG 系一条 ALTER 失败会让事务进入 aborted，
                # 后面每一条都会变成 InFailedSqlTransaction（假失败 + 真错丢失）
                _ddl_fail(conn, sp)
                logger.warning("补列失败 %s.%s: %s: %s", table, column, type(exc).__name__, exc)
        conn.commit()
    if added:
        logger.info("已补列 %d 个: %s", len(added), ", ".join(added))
    return added


def active_key_column(table: str, key_col: str) -> str:
    """软删表「仅活跃行唯一」辅助生成列名：``active_<业务键列>``。"""
    return f"active_{str(key_col).strip().lower()}"


def active_key_column_ddl(table: str, key_col: str) -> str:
    """GaussDB 兼容的生成列定义（仅活跃行生成业务键，软删行为 NULL）。"""
    col = active_key_column(table, key_col)
    length = {
        "jac_conversation": 64,
        "jac_pfmea_record": 48,
    }.get(table, 255)
    return (
        f"VARCHAR({int(length)}) GENERATED ALWAYS AS "
        f"(CASE WHEN is_deleted = 0 THEN {key_col} ELSE NULL END) STORED"
    )


def active_unique_index_sql(
    table: str,
    key_col: str,
    index_name: str,
    dialect: Any = None,
    namespace: str | None = None,
) -> str:
    """生成「仅活跃行唯一」的 ``CREATE UNIQUE INDEX`` 语句（双栈可执行）。

    * GaussDB M 兼容模式不支持部分索引 / 表达式索引，改为生成列
      ``active_<key>``（活跃行=业务键，软删行=NULL）+ 普通唯一索引；
    * MySQL 8.0.13+ 继续使用等价函数唯一索引
      ``((CASE WHEN is_deleted = 0 THEN key ELSE NULL END))``。
    """
    from core import db_driver  # noqa: PLC0415

    d = db_driver.resolve_dialect(dialect)
    if d == db_driver.GAUSS:
        target = db_driver.quote_ident(table, d)
        if namespace:
            target = f"{db_driver.quote_ident(namespace, d)}.{target}"
        return (
            f"CREATE UNIQUE INDEX {db_driver.quote_ident(index_name, d)} "
            f"ON {target} ({db_driver.quote_ident(active_key_column(table, key_col), d)})"
        )
    return (
        f"CREATE UNIQUE INDEX {db_driver.quote_ident(index_name, d)} "
        f"ON {db_driver.quote_ident(table, d)} "
        f"((CASE WHEN is_deleted = 0 THEN {db_driver.quote_ident(key_col, d)} "
        "ELSE NULL END))"
    )


def _ensure_active_generated_column(
    conn, namespace: str, table: str, key_col: str,
) -> bool:
    """GaussDB：确保活跃唯一辅助生成列存在并随生成表达式自动维护。

    老表启动时 ``ensure_columns`` 通常已经补过该列；此处兜底给直接调用
    ``ensure_active_unique_indexes`` 的场景（如单测/修复脚本）。
    """
    from core import db_driver  # noqa: PLC0415

    col = active_key_column(table, key_col)
    with conn.cursor() as cur:
        cur.execute(db_driver.sql_columns(db_driver.GAUSS), (namespace, table))
        existing: set[str] = set()
        for r in cur.fetchall() or []:
            if isinstance(r, dict):
                name = r.get("name")
            elif isinstance(r, (list, tuple)) and r:
                name = r[0]
            else:
                name = ""
            if name:
                existing.add(str(name))
        if col in existing:
            return False
        q_table = f"{db_driver.quote_ident(namespace, db_driver.GAUSS)}." \
                  f"{db_driver.quote_ident(table, db_driver.GAUSS)}"
        cur.execute(
            f"ALTER TABLE {q_table} ADD COLUMN "
            f"{db_driver.quote_ident(col, db_driver.GAUSS)} "
            f"{active_key_column_ddl(table, key_col)}"
        )
    return True


def ensure_active_unique_indexes(conn, namespace: str | None = None) -> dict[str, Any]:
    """把软删表的严格唯一索引迁移为「仅活跃行唯一」索引（幂等）。

    安全顺序：先创建新索引并确认目录里已存在，才删除旧严格唯一索引。
    新索引创建失败（例如存量有重复活跃行）时只告警、保留旧索引，不阻断启动。

    Returns:
        ``{"created": [...], "dropped": [...], "skipped": [...], "failed": {...}}``
    """
    summary: dict[str, Any] = {"created": [], "dropped": [], "skipped": [], "failed": {}}
    if not ACTIVE_UNIQUE_INDEXES:
        return summary
    from core import db_driver  # noqa: PLC0415

    dialect = _dialect_of(conn)
    gauss = dialect == db_driver.GAUSS
    if not namespace and not gauss:
        # MySQL 的 information_schema 查询需要当前库名；不能写死归档库，
        # 否则测试库/自定义库启动时会把索引建到别的 schema 上。
        try:
            with conn.cursor() as cur:
                cur.execute(db_driver.sql_current_namespace(dialect))
                row = cur.fetchone()
                if isinstance(row, dict):
                    namespace = str(row.get("ns") or row.get("database()") or "")
                elif row:
                    namespace = str(row[0] or "")
        except Exception:  # noqa: BLE001 - 目录探测失败时回退默认库
            logger.debug("[startup][ddl] 读取当前库名失败，回退默认归档库", exc_info=True)
    namespace = (namespace or _env_flag("JAC_ARCHIVE_DB_SCHEMA")
                 or _env_flag("JAC_DB_SCHEMA") or ARCHIVE_DB)

    def _index_exists_error(exc: Exception) -> bool:
        low = str(exc).lower()
        return (
            "already exists" in low
            or "duplicate key name" in low
            or "duplicate index name" in low
            or "已存在" in str(exc)
        )

    def _index_names(cur, table: str) -> set[str]:
        cur.execute(db_driver.sql_index_names(dialect), (namespace, table))
        return {str((row or {}).get("name") or "") for row in cur.fetchall()}

    for table, key_col, new_name, legacy_name in ACTIVE_UNIQUE_INDEXES:
        sp = _ddl_begin(conn, gauss)
        created_now = False
        try:
            if gauss:
                try:
                    added_col = _ensure_active_generated_column(conn, namespace, table, key_col)
                    if added_col:
                        logger.info(
                            "[startup][ddl] 已补活跃唯一生成列 | table=%s column=%s",
                            table, active_key_column(table, key_col),
                        )
                except Exception as exc:  # noqa: BLE001 - 老表无权限/不支持生成列时保留旧索引
                    logger.debug(
                        "[startup][ddl] 活跃唯一生成列检查/补列失败 | table=%s err=%s",
                        table, exc,
                    )
                    raise
            with conn.cursor() as cur:
                try:
                    present: set[str] | None = _index_names(cur, table)
                except Exception:  # noqa: BLE001 - 目录不可查时退化为直接建
                    present = None
                    if gauss:
                        _ddl_fail(conn, sp)
                        sp = _ddl_begin(conn, True)
                    logger.debug(
                        "[startup][ddl] 索引目录查询失败，尝试直接建索引 | table=%s",
                        table, exc_info=True,
                    )
                if present is not None and new_name in present:
                    summary["skipped"].append(f"{table}.{new_name}")
                else:
                    ddl = active_unique_index_sql(
                        table, key_col, new_name, dialect, namespace=namespace,
                    )
                    try:
                        cur.execute(ddl)
                        created_now = True
                    except Exception as exc:  # noqa: BLE001 - 并发下可能别人刚建好
                        if not _index_exists_error(exc):
                            raise
                        logger.debug(
                            "[startup][ddl] 活跃唯一索引已存在，跳过 | %s", new_name,
                        )
            _ddl_ok(conn, sp)
        except Exception as exc:  # noqa: BLE001
            _ddl_fail(conn, sp)
            msg = f"{type(exc).__name__}: {exc}"
            summary["failed"][table] = msg
            logger.warning(
                "[startup][ddl] 创建活跃唯一索引失败（保留旧索引） | table=%s index=%s: %s",
                table, new_name, msg,
            )
            continue
        if created_now:
            summary["created"].append(f"{table}.{new_name}")

        # 确认新索引已存在，否则绝不删除旧严格唯一索引
        verify_sp = _ddl_begin(conn, gauss)
        try:
            with conn.cursor() as cur:
                try:
                    after = _index_names(cur, table)
                    new_ok = new_name in after
                    legacy_there = legacy_name in after
                except Exception:  # noqa: BLE001
                    if not gauss:
                        raise
                    new_ok = _index_exists(conn, namespace, new_name) is True
                    legacy_there = _index_exists(conn, namespace, legacy_name) is True
            _ddl_ok(conn, verify_sp)
        except Exception as exc:  # noqa: BLE001
            _ddl_fail(conn, verify_sp)
            msg = f"verify: {type(exc).__name__}: {exc}"
            summary["failed"][table] = msg
            logger.warning(
                "[startup][ddl] 活跃唯一索引校验失败（保留旧索引） | table=%s index=%s: %s",
                table, new_name, msg,
            )
            continue
        if not new_ok:
            msg = f"新索引 {new_name} 未确认存在，跳过删除旧索引 {legacy_name}"
            summary["failed"][table] = msg
            logger.warning(
                "[startup][ddl] %s | table=%s", msg, table,
            )
            continue
        if not legacy_there:
            continue

        drop_sp = _ddl_begin(conn, gauss)
        try:
            with conn.cursor() as cur:
                if gauss:
                    # PG 系的索引名在 schema 维度唯一，DROP INDEX 不带 ON <table>
                    cur.execute(
                        f"DROP INDEX IF EXISTS {db_driver.quote_ident(namespace, dialect)}."
                        f"{db_driver.quote_ident(legacy_name, dialect)}"
                    )
                else:
                    cur.execute(
                        f"DROP INDEX {db_driver.quote_ident(legacy_name, dialect)} "
                        f"ON {db_driver.quote_ident(table, dialect)}"
                    )
            _ddl_ok(conn, drop_sp)
            summary["dropped"].append(f"{table}.{legacy_name}")
        except Exception as exc:  # noqa: BLE001
            _ddl_fail(conn, drop_sp)
            msg = f"drop legacy: {type(exc).__name__}: {exc}"
            summary["failed"][table] = msg
            logger.warning(
                "[startup][ddl] 删除旧严格唯一索引失败 | table=%s index=%s: %s",
                table, legacy_name, msg,
            )
    try:
        conn.commit()
    except Exception:  # noqa: BLE001 - 假连接/已提交场景不影响结果
        logger.debug("提交活跃唯一索引迁移失败", exc_info=True)
    if summary["created"] or summary["dropped"] or summary["failed"]:
        logger.info(
            "[startup][ddl] 活跃唯一索引迁移 | created=%s dropped=%s skipped=%s failed=%s",
            summary["created"], summary["dropped"], summary["skipped"], summary["failed"],
        )
    return summary


def prune_redundant_indexes(conn, namespace: str | None = None) -> list[str]:
    """清理历史冗余索引（当前无条目，保留钩子以便未来迁移）。

    建表只对新表生效；已有表上的重复索引需要显式 DROP。
    每条规则先确认「替代索引存在」再删，避免误删。
    """
    pruned: list[str] = []
    if not _REDUNDANT_INDEXES:
        return pruned
    from core import db_driver  # noqa: PLC0415

    dialect = _dialect_of(conn)
    if dialect != db_driver.GAUSS:
        # 当前规则针对 GaussDB 表名前缀索引迁移；MySQL 侧保留历史索引名，
        # 且启动建表不会在同一次流程中创建新名索引，因此无需在此清理。
        return pruned
    namespace = (namespace or _env_flag("JAC_ARCHIVE_DB_SCHEMA")
                 or _env_flag("JAC_DB_SCHEMA") or ARCHIVE_DB)
    with conn.cursor() as cur:
        for table, index, replacement in _REDUNDANT_INDEXES:
            try:
                cur.execute(db_driver.sql_index_names(dialect), (namespace, table))
                present = {str((r or {}).get("name") or "") for r in cur.fetchall()}
                if index not in present:
                    continue
                if replacement not in present:
                    logger.warning("跳过清理 %s.%s：替代索引 %s 不存在", table, index, replacement)
                    continue
                if dialect == db_driver.GAUSS:
                    # PG 系的索引名在 schema 维度唯一，DROP INDEX 不带 ON <table>
                    cur.execute(
                        f"DROP INDEX IF EXISTS {db_driver.quote_ident(namespace, dialect)}."
                        f"{db_driver.quote_ident(index, dialect)}"
                    )
                else:
                    cur.execute(
                        f"DROP INDEX {db_driver.quote_ident(index, dialect)} "
                        f"ON {db_driver.quote_ident(table, dialect)}"
                    )
                pruned.append(f"{table}.{index}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("清理冗余索引失败 %s.%s: %s", table, index, exc)
    if pruned:
        conn.commit()
    return pruned


def expected_tables() -> list[str]:
    """本模块声明的全部表名（供 /health 与测试对账）。"""
    return [t for tables in _TABLE_FILES.values() for t in tables]
