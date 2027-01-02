#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GaussDB / openGauss MySQL 语法兼容性回归测试集。

用法（在能访问 GaussDB 的机器上直接跑，**不依赖本项目任何模块**）::

    python gaussdb_sql_compat.py --host 10.120.35.2 --port 8000 \\
        --user root --password '***' --md report.md --json report.json

    python gaussdb_sql_compat.py --list          # 只列用例
    python gaussdb_sql_compat.py --dry-run       # 不连库，校验用例结构
    python gaussdb_sql_compat.py --selftest      # 自检改写建议函数
    python gaussdb_sql_compat.py --suite mes     # 只跑 MES 业务库
    python gaussdb_sql_compat.py --emit-portable-ddl ./out   # 导出可移植 DDL

连接与建库方式（与运维提供的样例一致）：

    conn = psycopg2.connect(host=..., port=..., user=..., password=..., dbname="postgres")
    conn.autocommit = True
    CREATE DATABASE m_test_db DBCOMPATIBILITY = 'M' TEMPLATE = templatem;

即：连 ``postgres`` 默认库 → 新建一个 **M（MySQL）兼容模式** 的测试库 →
在测试库里原样执行本项目的 **86 张表 DDL**（MES 业务库 24 张 + Agent 归档库 62 张）
与应用层 SQL → 统计通过/不通过比例 → 结束时删除测试库（``--keep-db`` 可保留）。

两库如何落库：MySQL 的「库名.表名」在 GaussDB 里只能靠 **schema** 承载，所以
测试库内会建 ``jac_paint_mes`` / ``jac_paint_agent`` 两个同名 schema，表按归属
建进各自的 schema，``services/rectify.py`` 那种 ``jac_paint_agent.xxx`` 限定名
才能原样执行（否则测出来的"不兼容"是测试脚手架造成的假阳性）。

判定口径（``status`` / ``substatus`` 两级）:
    PASS              语句执行成功
    PASS/idempotent   幂等路径（列已存在则跳过），执行成功
    PASS/auto_fixed   原 DDL 失败但可机械修复（如索引改名）后建成
    PASS/expected_fail  ``expect="FAIL"`` 的用例按预期报错 → **确认不兼容**（也是通过）
    FAIL/syntax       语法或特性不支持（真结论）
    FAIL/naming       索引/约束名冲突（可机械修复：改 ``<表>_<索引>``）
    FAIL/namespace    跨库限定名 / schema 不存在（需改代码或部署）
    FAIL/data         用例自身数据不成立（测试缺陷，**不计入分母**，理应 0）
    FAIL/unexpected_pass  expect="FAIL" 却执行成功：兼容清单可以划掉这一条
    FAIL/unexpected_fail  expect="FAIL" 但报的错不是语法类（如 42P01）→ 结论不可采信
    SKIP              依赖的表没建成功（DDL 不兼容且影子表也建不出来）
    ENV               权限 / 认证 / 库不存在等环境问题，**不计入分母**

主比例 = PASS / (PASS + FAIL − FAIL/data)。``SKIP``/``ENV``/``FAIL/data`` 单列，
避免测试脚手架自身的缺陷污染兼容性结论。

用例形态：
  * 单语句 —— ``sql`` + ``params``；
  * 多步 —— ``steps``（``[(SQL, 参数)]``，最后一步的result交给 ``check`` 校验）；
  * ``expect="FAIL"`` —— 把"这条 MySQL 写法就是不成立"钉成回归项；
  * ``rowcount_min`` —— 断言影响行数（MySQL upsert 更新返回 2、PG 恒为 1，
    业务代码不能拿它判断插入还是更新）。
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Sequence

#: 用例里代表"本条用例所属 schema"的占位符（元数据查询用）。
#: MySQL 里 ``TABLE_SCHEMA`` 等于库名，GaussDB 里等于 schema 名 —— 两者
#: 只有同名时才相等，所以这里不能直接填测试库名，否则测的就不是真实语义。
SCHEMA_SENTINEL = "%SCHEMA%"

#: 兼容旧名（历史用例/脚本里叫 TEST_DB_SENTINEL）
TEST_DB_SENTINEL = SCHEMA_SENTINEL

# ═══════════════════════════════════════════════════════════════════════════
# 0. 默认连接参数（可用 CLI / 环境变量覆盖）
# ═══════════════════════════════════════════════════════════════════════════

DEFAULT_HOST = os.environ.get("JAC_GAUSSDB_HOST", "10.120.35.2")
DEFAULT_PORT = int(os.environ.get("JAC_GAUSSDB_PORT", "8000"))
DEFAULT_USER = os.environ.get("JAC_GAUSSDB_USER", "root")
# 测试环境口令；生产环境请用 --password 或 JAC_GAUSSDB_PASSWORD，不要入库明文
DEFAULT_PASSWORD = os.environ.get("JAC_GAUSSDB_PASSWORD", "Jqjt@2024")
DEFAULT_ADMIN_DB = os.environ.get("JAC_GAUSSDB_ADMIN_DB", "postgres")
DEFAULT_TEST_DB = os.environ.get("JAC_GAUSSDB_TEST_DB", "m_test_db")
DEFAULT_STATEMENT_TIMEOUT_MS = int(os.environ.get("JAC_GAUSSDB_TIMEOUT_MS", "30000"))

#: 每次运行给字符串参数加的随机后缀，防止 --reuse-db 时撞唯一键
RID = "CMP" + datetime.now().strftime("%H%M%S")


# ═══════════════════════════════════════════════════════════════════════════
# 1. 驱动加载（psycopg2 → openGauss gaussdb → 明确报错）
# ═══════════════════════════════════════════════════════════════════════════


class DriverUnavailable(RuntimeError):
    pass


def load_driver() -> tuple[str, Any]:
    """返回 ``(名字, 模块)``。两者 API 都是 psycopg2 风格（``%s`` 占位符）。"""
    try:  # 首选：与运维样例完全一致的 psycopg2
        import psycopg2  # type: ignore

        return "psycopg2", psycopg2
    except Exception:  # noqa: BLE001 - 没装就继续找下一个
        pass
    try:  # 次选：openGauss 官方 Python 驱动（模块名 gaussdb）
        import gaussdb  # type: ignore

        return "gaussdb", gaussdb
    except Exception:  # noqa: BLE001
        pass
    raise DriverUnavailable(
        "未找到可用的数据库驱动。请安装 psycopg2（pip install psycopg2-binary）"
        "或 openGauss 官方驱动 gaussdb。"
    )


# ═══════════════════════════════════════════════════════════════════════════
# 2. 用例模型
# ═══════════════════════════════════════════════════════════════════════════


@dataclass
class Case:
    """一条回归用例。

    Attributes:
        cid: 稳定 ID（``ddl_01`` / ``up_03`` …），报告里用它定位。
        category: 分类，见 ``CATEGORY_ORDER``。
        title: 中文简述。
        source: 出处 ``文件:行号``，失败时可直接回代码看。
        sql: 原样 SQL（MySQL 写法，**不做任何改写**）。
        params: 绑定参数；``None`` 表示无参数执行。
        needs: 依赖的表名；没建成功则本用例 SKIP。
        table: 仅 DDL 用例使用——本语句创建的表名，用于登记建表状态。
        check: 可选的语义校验（接收 ``(columns, rows)``，返回 None 或错误说明）。
        note: 额外说明（例如"已裁剪列，保留原构造"）。
    """

    cid: str
    category: str
    title: str
    source: str
    sql: str = ""
    params: Sequence[Any] | None = None
    needs: tuple[str, ...] = ()
    table: str | None = None
    check: Callable[[Sequence[str], Sequence[Sequence[Any]]], str | None] | None = None
    note: str = ""
    #: ``check`` 失败时归到哪个子类（默认 namespace：多为语义/限定名不一致）
    fail_kind: str = ""
    #: 本条用例的"库"归属；元数据查询里 ``SCHEMA_SENTINEL`` 会被替换成它
    schema: str = "jac_paint_agent"
    #: 期望结果。``"PASS"`` = 必须执行成功；``"FAIL"`` = **必须失败**，用于把
    #: "这条写法在 M 兼容库里就是不成立"钉成回归项（``IF()`` /
    #: ``INSERT IGNORE`` / ``ALTER COLUMN … RESTART WITH``）。
    #: 只有失败 SQLSTATE 属于语法/特性类才判 ``PASS/expected_fail``；
    #: 执行成功反而记 ``FAIL/unexpected_pass``（说明兼容清单可以划掉一条，
    #: 但报告必须提醒人不要"因为报红就以为坏了"）。
    expect: str = "PASS"
    #: 多步场景：依次执行的 ``(SQL, 参数)`` 序列，最后一步若返回结果集则交给
    #: ``check`` 校验。给出后 ``sql`` / ``params`` 不再使用（``--dry-run`` 逐条校验）。
    steps: tuple[tuple[str, Sequence[Any] | None], ...] = ()
    #: 最后一步执行后要求 ``rowcount >= n``：MySQL 的 upsert 命中更新时返回 2，
    #: GaussDB/PG 恒为 1，用它钉住"不要拿 rowcount 判断插入还是更新"。
    rowcount_min: int = 0


@dataclass
class Result:
    cid: str
    category: str
    title: str
    source: str
    status: str  # PASS / FAIL / SKIP / ENV
    substatus: str = ""  # syntax/naming/namespace/data | idempotent/auto_fixed
    elapsed_ms: int = 0
    sqlstate: str = ""
    error: str = ""
    suggestion: str = ""
    note: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.cid,
            "category": self.category,
            "title": self.title,
            "source": self.source,
            "status": self.status,
            "substatus": self.substatus,
            "elapsedMs": self.elapsed_ms,
            "sqlstate": self.sqlstate,
            "error": self.error,
            "suggestion": self.suggestion,
            "note": self.note,
            "detail": self.detail,
        }


#: 报告里的分类展示顺序（执行顺序也按这个来，DDL 必须先行）
CATEGORY_ORDER = (
    "ddl_table",
    "ddl_alter",
    "identifier",
    "upsert",
    "insert_ignore",
    "datetime",
    "aggregate",
    "function",
    "pagination",
    "json",
    "metadata",
    "mes_query",
    "misc",
    "compat_probe",
)

CATEGORY_LABEL = {
    "ddl_table": "建表 DDL",
    "ddl_alter": "补列 ALTER",
    "identifier": "标识符/反引号/限定名",
    "upsert": "ON DUPLICATE KEY UPDATE",
    "insert_ignore": "INSERT IGNORE / REPLACE",
    "datetime": "日期时间与 INTERVAL",
    "aggregate": "聚合与布尔表达式",
    "function": "MySQL 专有函数",
    "pagination": "分页与子查询计数",
    "json": "JSON 列读写",
    "metadata": "元数据查询",
    "mes_query": "MES 业务库查询",
    "misc": "其他（DELETE LIMIT 等）",
    "compat_probe": "现场待验证（方言改写后）",
}

#: suite → 用例过滤。归档库用例只碰 jac_* 表，MES 用例会碰 mes_* 表。
SUITE_CHOICES = ("all", "archive", "mes")

#: 依赖表全部属于 MES 业务库的分类/用例，用 --suite 过滤时据此归堆
MES_TABLE_PREFIX = "mes_"


# ═══════════════════════════════════════════════════════════════════════════
# 3. DDL 原文（与真实 .sql 逐字一致，由 /tmp/gen_ddl_block.py 生成）
#
#    本项目有**两个 MySQL 库**：
#        jac_paint_mes    MES 业务库（24 张表，poc_demo_data/sql/01_mysql_ddl.sql）
#        jac_paint_agent  Agent 归档库（62 张表，db_schema/sql/*.sql）
#    代码里存在 ``jac_paint_agent.jac_rectify_ticket`` 这类**跨库限定名**。
#    GaussDB 不支持跨 database 引用，只能靠 schema 承载 → 测试库里建两个同名
#    schema，把表按归属建进去，这样限定名能原样执行（结论才有意义）。
# ═══════════════════════════════════════════════════════════════════════════

#: MySQL 库名 → GaussDB schema 名（故意同名，代码零改动）
SCHEMA_MES = "jac_paint_mes"
SCHEMA_ARCHIVE = "jac_paint_agent"

#: 软删表「仅活跃行唯一」索引规格：(表名, 业务唯一列, 新索引名, 旧严格唯一索引名)
#: GaussDB 用部分唯一索引 ``... (key) WHERE is_deleted = 0``；旧严格唯一索引会在
#: 新索引确认存在后被清理。兼容工具不依赖项目模块，故这里自带一份规格。
ACTIVE_UNIQUE_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    ("jac_conversation", "thread_id",
     "jac_conversation_uk_thread_active", "jac_conversation_uk_thread_id"),
    ("jac_pfmea_record", "fm_id",
     "jac_pfmea_record_uk_fm_active", "jac_pfmea_record_uk_fm_id"),
)
ACTIVE_UNIQUE_SPEC_BY_TABLE: dict[str, tuple[str, str, str]] = {
    table: (key_col, new_name, legacy_name)
    for table, key_col, new_name, legacy_name in ACTIVE_UNIQUE_INDEXES
}
ACTIVE_UNIQUE_KEY_NAMES: frozenset[str] = frozenset(
    name.lower()
    for _table, _col, new_name, legacy_name in ACTIVE_UNIQUE_INDEXES
    for name in (new_name, legacy_name)
)

ARCHIVE_DDL: list[tuple[str, str, str]] = [
    # (表名, 来源文件:行号, CREATE TABLE 语句原文)
    (
        "jac_conversation",
        "db_schema/sql/archive.sql:14",
        """CREATE TABLE IF NOT EXISTS jac_conversation (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id     VARCHAR(64)  NOT NULL COMMENT 'LangGraph thread_id（UUID）',
  title         VARCHAR(255) NOT NULL DEFAULT '' COMMENT '首轮问题截断，可由用户改名',
  message_count INT          NOT NULL DEFAULT 0,
  turn_count    INT          NOT NULL DEFAULT 0,
  last_status   VARCHAR(16)  NOT NULL DEFAULT 'ok' COMMENT 'ok / error / running',
  is_deleted    TINYINT      NOT NULL DEFAULT 0 COMMENT '1 = 软删（列表不展示，消息保留）',
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  KEY jac_conversation_idx_updated_at (updated_at),
  KEY jac_conversation_idx_deleted_updated (is_deleted, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话索引（一个 thread 一行）';""",
    ),
    (
        "jac_message",
        "db_schema/sql/archive.sql:29",
        """CREATE TABLE IF NOT EXISTS jac_message (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id   VARCHAR(64) NOT NULL,
  role        VARCHAR(16) NOT NULL COMMENT 'user / assistant / system / tool',
  content     MEDIUMTEXT  NULL,
  tool_calls  JSON        NULL COMMENT '本轮工具调用精简记录',
  subagents   JSON        NULL COMMENT '本轮触发的子 Agent 名称',
  attachments JSON        NULL COMMENT '本轮附件 DTO 快照',
  artifacts   JSON        NULL COMMENT '本轮报告/图表产物（kind=md/chart）',
  trace       JSON        NULL COMMENT '执行过程步骤快照',
  `usage`     JSON        NULL COMMENT '本轮 token 用量（usage 是 MySQL 保留字，必须反引号）',
  elapsed_ms  INT         NULL COMMENT '本轮总耗时毫秒',
  feedback    TINYINT     NULL COMMENT '1 = 有用 0 = 无用 NULL = 未评价',
  feedback_note VARCHAR(255) NULL COMMENT '反馈原因',
  created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_message_idx_thread_created (thread_id, created_at),
  KEY jac_message_idx_role (role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话消息流水';""",
    ),
    (
        "jac_report",
        "db_schema/sql/archive.sql:48",
        """CREATE TABLE IF NOT EXISTS jac_report (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id  VARCHAR(64)  NOT NULL,
  title      VARCHAR(255) NOT NULL DEFAULT '',
  md_path    VARCHAR(512) NOT NULL COMMENT '相对项目根，如 log/output/<tid>/xxx.md',
  html_path  VARCHAR(512) NULL,
  bytes      BIGINT       NOT NULL DEFAULT 0,
  created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_report_idx_thread (thread_id),
  KEY jac_report_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='finalize_report 落盘登记';""",
    ),
    (
        "jac_llm_usage",
        "db_schema/sql/usage.sql:8",
        """CREATE TABLE IF NOT EXISTS jac_llm_usage (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id         VARCHAR(64)  NOT NULL,
  request_id        VARCHAR(64)  NULL COMMENT '一次 /chat 请求内多次 LLM 调用共享',
  model             VARCHAR(64)  NOT NULL,
  prompt_tokens     INT          NOT NULL DEFAULT 0,
  completion_tokens INT          NOT NULL DEFAULT 0,
  total_tokens      INT          NOT NULL DEFAULT 0,
  cached_tokens     INT          NOT NULL DEFAULT 0,
  latency_ms        INT          NOT NULL DEFAULT 0,
  finish_reason     VARCHAR(32)  NULL,
  created_at        DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_llm_usage_idx_thread (thread_id),
  KEY jac_llm_usage_idx_request (request_id),
  KEY jac_llm_usage_idx_created (created_at),
  KEY jac_llm_usage_idx_model_created (model, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LLM 单次调用用量';""",
    ),
    (
        "jac_request_log",
        "db_schema/sql/usage.sql:26",
        """CREATE TABLE IF NOT EXISTS jac_request_log (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id     VARCHAR(64)  NOT NULL,
  request_id    VARCHAR(64)  NOT NULL,
  path          VARCHAR(255) NOT NULL DEFAULT '' COMMENT '请求路径（按路径统计调用量）',
  question      TEXT         NULL COMMENT '用户原始问题（截断 2000 字）',
  answer_chars  INT          NOT NULL DEFAULT 0,
  tool_calls    INT          NOT NULL DEFAULT 0,
  skill_reads   INT          NOT NULL DEFAULT 0 COMMENT 'read_file("/skills/...") 次数',
  subagents     JSON         NULL COMMENT '本轮触发的子 Agent 名与次数',
  duration_ms   INT          NOT NULL DEFAULT 0,
  status        VARCHAR(16)  NOT NULL DEFAULT 'ok' COMMENT 'ok / error / abort',
  error         VARCHAR(512) NULL,
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_request_log_uk_request_id (request_id),
  KEY jac_request_log_idx_thread_created (thread_id, created_at),
  KEY jac_request_log_idx_status (status),
  KEY jac_request_log_idx_path (path)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次 /chat 请求的审计行';""",
    ),
    (
        "jac_capability_index",
        "db_schema/sql/quality.sql:15",
        """CREATE TABLE IF NOT EXISTS jac_capability_index (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id      VARCHAR(16)   NOT NULL COMMENT '涂装参数点 ID，如 MQ-03',
  param_name    VARCHAR(32)   NOT NULL DEFAULT 'torque' COMMENT 'torque / angle',
  index_type    VARCHAR(8)    NOT NULL COMMENT 'CP / CPK / PP / PPK',
  value         DECIMAL(10,4) NULL,
  mean_value    DECIMAL(12,4) NULL,
  sigma         DECIMAL(12,6) NULL COMMENT 'CPK 用组内 σ(Rbar/d2)，PPK 用总体 σ',
  lsl           DECIMAL(12,4) NULL COMMENT '来自 mes_process_route.lower_torque',
  usl           DECIMAL(12,4) NULL COMMENT '来自 mes_process_route.upper_torque',
  target        DECIMAL(12,4) NULL,
  sample_n      INT           NOT NULL DEFAULT 0 COMMENT '参与计算的样本数（去重后）',
  excluded_n    INT           NOT NULL DEFAULT 0 COMMENT '被排除的样本数（返拧/待机/异常）',
  window_start  DATETIME(3)   NULL,
  window_stop   DATETIME(3)   NULL,
  verdict       VARCHAR(16)   NOT NULL DEFAULT 'unknown' COMMENT 'excellent/good/marginal/poor/unknown',
  spec_source   VARCHAR(64)   NOT NULL DEFAULT 'mes_process_route' COMMENT '规格限来源，便于审计',
  computed_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_capability_index_uk_point_param_type_window (point_id, param_name, index_type, window_start, window_stop),
  KEY jac_capability_index_idx_point (point_id),
  KEY jac_capability_index_idx_computed (computed_at),
  KEY jac_capability_index_idx_verdict (verdict)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='过程能力指数（Cpk/Ppk）计算结果';""",
    ),
    (
        "jac_spc_limits",
        "db_schema/sql/quality.sql:39",
        """CREATE TABLE IF NOT EXISTS jac_spc_limits (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id     VARCHAR(16)   NOT NULL,
  param_name   VARCHAR(32)   NOT NULL DEFAULT 'torque',
  chart_type   VARCHAR(8)    NOT NULL DEFAULT 'XBAR' COMMENT 'XBAR / R / S / I-MR',
  cl           DECIMAL(12,4) NULL COMMENT '中心线',
  ucl          DECIMAL(12,4) NULL,
  lcl          DECIMAL(12,4) NULL,
  rbar         DECIMAL(12,4) NULL,
  sigma        DECIMAL(12,6) NULL,
  k_sigma      DECIMAL(4,2)  NOT NULL DEFAULT 3.00 COMMENT '控制限倍数，默认 3σ',
  sample_n     INT           NOT NULL DEFAULT 0,
  subgroup_n   INT           NOT NULL DEFAULT 5 COMMENT '子组大小',
  window_start DATETIME(3)   NULL,
  window_stop  DATETIME(3)   NULL,
  is_locked    TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=现场确认过的固定控制限，重算不覆盖',
  computed_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_spc_limits_uk_point_chart (point_id, param_name, chart_type),
  KEY jac_spc_limits_idx_point (point_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='SPC 控制限（可锁定为固定控制限）';""",
    ),
    (
        "jac_spc_violation",
        "db_schema/sql/quality.sql:60",
        """CREATE TABLE IF NOT EXISTS jac_spc_violation (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id     VARCHAR(16)  NOT NULL,
  param_name   VARCHAR(32)  NOT NULL DEFAULT 'torque',
  rule_code    VARCHAR(8)   NOT NULL COMMENT 'R1..R8（Nelson 八条判异）',
  rule_name    VARCHAR(64)  NOT NULL DEFAULT '',
  occurred_at  DATETIME(3)  NOT NULL COMMENT '触发点的时间',
  sample_value DECIMAL(12,4) NULL,
  severity     VARCHAR(16)  NOT NULL DEFAULT 'warn' COMMENT 'warn / alarm',
  detail       VARCHAR(512) NULL,
  detected_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_spc_violation_idx_point_time (point_id, occurred_at),
  KEY jac_spc_violation_idx_rule (rule_code),
  KEY jac_spc_violation_idx_detected (detected_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='SPC 判异命中明细（可重复扫描，按 point+time+rule 幂等）';""",
    ),
    (
        "jac_rectify_ticket",
        "db_schema/sql/ticket.sql:18",
        """CREATE TABLE IF NOT EXISTS jac_rectify_ticket (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  rw_no         VARCHAR(32)   NOT NULL COMMENT '工单号，续接两表 MAX + 1，如 RW009',
  source        VARCHAR(32)   NOT NULL DEFAULT '缺陷' COMMENT 'SPC判异 / 缺陷 / 预测维护',
  problem_desc  VARCHAR(1024) NOT NULL DEFAULT '' COMMENT '问题描述',
  resp_dept     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '责任部门',
  resp_person   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '责任人',
  create_time   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  measure       VARCHAR(1024) NULL COMMENT '整改措施',
  plan_finish   DATETIME(3)   NULL COMMENT '计划完成时间',
  actual_finish DATETIME(3)   NULL COMMENT '实际完成时间',
  status        VARCHAR(16)   NOT NULL DEFAULT '进行中' COMMENT '待分派/进行中/待验证/已闭环/已挂起',
  verify_result VARCHAR(512)  NULL COMMENT '验证结论（cpk/nok_rate 前后对比摘要）',
  feedback_kb   VARCHAR(8)    NOT NULL DEFAULT '否' COMMENT '是否回流知识库：是/否',
  link_type     VARCHAR(16)   NULL COMMENT '关联对象类型：alarm / spc / trace / equipment / supplier_alert',
  link_ref      VARCHAR(64)   NULL COMMENT '关联对象 ID',
  thread_id     VARCHAR(64)   NULL COMMENT '产生该工单的对话 thread_id（人工建单为空）',
  supplier_code VARCHAR(32)   NULL COMMENT '责任供应商',
  owner_type    VARCHAR(8)    NOT NULL DEFAULT '内部' COMMENT '责任方 内部/供应商',
  d8_stage      VARCHAR(4)    NULL COMMENT '8D 阶段 D1-D8',
  d8_due        DATE          NULL COMMENT '8D 计划完成日',
  verify_passed TINYINT       NULL COMMENT '效果验证是否通过：1/0，NULL 未验证',
  verified_at   DATETIME(3)   NULL COMMENT '最近效果验证时间',
  verified_by   VARCHAR(64)   NULL COMMENT '最近效果验证人',
  kb_doc_id     VARCHAR(40)   NULL COMMENT '知识库整改案例文档 ID',
  updated_by    VARCHAR(64)   NULL COMMENT '最近更新人',
  version       INT           NOT NULL DEFAULT 1 COMMENT '乐观锁版本号',
  updated_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_rectify_ticket_uk_rw_no (rw_no),
  KEY jac_rectify_ticket_idx_status (status),
  KEY jac_rectify_ticket_idx_created (create_time),
  KEY jac_rectify_ticket_idx_thread (thread_id),
  KEY jac_rectify_ticket_idx_link (link_type, link_ref),
  KEY jac_rectify_ticket_idx_supplier (supplier_code),
  KEY jac_rectify_ticket_idx_d8 (d8_stage)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运行期整改工单（可写）';""",
    ),
    (
        "jac_rectify_event",
        "db_schema/sql/ticket.sql:43",
        """CREATE TABLE IF NOT EXISTS jac_rectify_event (
  id        BIGINT AUTO_INCREMENT PRIMARY KEY,
  rw_no     VARCHAR(32)   NOT NULL COMMENT '工单号',
  at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  action    VARCHAR(16)   NOT NULL COMMENT 'created/assigned/feedback/verified/closed/updated',
  actor     VARCHAR(64)   NULL COMMENT '操作人',
  note      VARCHAR(1024) NULL COMMENT '说明（反馈内容 / 验证结论 / 变更字段）',
  payload   JSON          NULL COMMENT '结构化附加信息（前后对比数值等）',
  KEY jac_rectify_event_idx_rw_at (rw_no, at),
  KEY jac_rectify_event_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='整改工单时间线';""",
    ),
    (
        "jac_alarm_ack",
        "db_schema/sql/ops.sql:10",
        """CREATE TABLE IF NOT EXISTS jac_alarm_ack (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  alarm_id   VARCHAR(64)  NOT NULL COMMENT '与 /alarm/list 的 id 一致（ALM-<spcId> 等）',
  operator   VARCHAR(64)  NULL COMMENT '确认人',
  note       VARCHAR(512) NULL COMMENT '确认说明',
  mute_until DATETIME(3)  NULL COMMENT '静默至（期间不再推送）',
  acked_at   DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_alarm_ack_uk_alarm_id (alarm_id),
  KEY jac_alarm_ack_idx_acked (acked_at),
  KEY jac_alarm_ack_idx_mute (mute_until)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报警确认/静默';""",
    ),
    (
        "jac_supplier_alert",
        "db_schema/sql/ops.sql:22",
        """CREATE TABLE IF NOT EXISTS jac_supplier_alert (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  alert_id      VARCHAR(64)   NOT NULL COMMENT '业务键，如 SAL-20261109-NBJG',
  target_dept   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '推送目标部门（质量/采购）',
  target_person VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '推送目标责任人',
  supplier_code VARCHAR(32)   NOT NULL DEFAULT '',
  supplier_name VARCHAR(128)  NOT NULL DEFAULT '',
  title         VARCHAR(255)  NOT NULL DEFAULT '',
  content       VARCHAR(2048) NOT NULL DEFAULT '' COMMENT '预警正文（含触发指标与阈值）',
  level         VARCHAR(8)    NOT NULL DEFAULT '中' COMMENT '高/中/低',
  action_rw     VARCHAR(32)   NULL COMMENT '联动生成的整改工单号',
  snapshot_date DATE          NULL COMMENT '来源 mes_supplier_profile.snapshot_date',
  pushed_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_alert_uk_alert_id (alert_id),
  KEY jac_supplier_alert_idx_supplier (supplier_code),
  KEY jac_supplier_alert_idx_level_time (level, pushed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商风险预警推送（docx 1.4.5.1）';""",
    ),
    (
        "jac_evidence",
        "db_schema/sql/ops.sql:43",
        """CREATE TABLE IF NOT EXISTS jac_evidence (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  kind          VARCHAR(16)  NOT NULL COMMENT 'trace / spc / rca / rectify / supplier / inspect / ts / report',
  ref_id        VARCHAR(64)  NOT NULL COMMENT '被存证对象的业务 ID',
  summary       VARCHAR(512) NOT NULL DEFAULT '' COMMENT '人读摘要（列表展示用）',
  occurred_at   DATETIME(3)  NULL COMMENT '业务事件发生时间（非上链时间）',
  sha256        CHAR(64)     NOT NULL COMMENT '规范化 JSON 的 SHA-256',
  payload       MEDIUMTEXT   NULL COMMENT '被存证内容（规范化 JSON，便于复算哈希）',
  mode          VARCHAR(16)  NOT NULL DEFAULT 'local_hash' COMMENT 'local_hash / mock / baas',
  encrypt_flag  TINYINT      NOT NULL DEFAULT 0 COMMENT '0 = 明文上链（本期唯一取值）',
  data_id       VARCHAR(80)  NULL COMMENT 'BaaS 返回的 dataId（0x 前缀），查询/校验的唯一凭据',
  chain_hash    VARCHAR(80)  NULL COMMENT 'BaaS 返回的 dataHash / hash（0x 前缀）',
  block_number  BIGINT       NULL COMMENT '区块高度',
  chain_time    DATETIME(3)  NULL COMMENT '上链时间（链上秒级时间戳换算）',
  account       VARCHAR(64)  NULL COMMENT '上链账户',
  status        VARCHAR(16)  NOT NULL DEFAULT 'local_hash' COMMENT 'local_hash / pending / chained / failed / verified / mismatch',
  attempts      INT          NOT NULL DEFAULT 0 COMMENT '上链尝试次数',
  last_error    VARCHAR(512) NULL COMMENT '最近一次失败原因（已脱敏）',
  batch_id      VARCHAR(48)  NULL COMMENT '同一批次上链的批次号',
  verified_at   DATETIME(3)  NULL COMMENT '最近一次链上校验时间',
  verify_result VARCHAR(32)  NULL COMMENT '校验结论：ok / detail_mismatch / not_on_chain / hash_mismatch',
  chained_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '台账首次登记时间',
  UNIQUE KEY jac_evidence_uk_kind_ref (kind, ref_id),
  KEY jac_evidence_idx_chained (chained_at),
  KEY jac_evidence_idx_status (status, occurred_at),
  KEY jac_evidence_idx_data_id (data_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='区块链存证台账（docx 1.4.3.2）';""",
    ),
    (
        "jac_inspect_task",
        "db_schema/sql/inspect.sql:20",
        """CREATE TABLE IF NOT EXISTS jac_inspect_task (
  id             BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id        VARCHAR(32)   NOT NULL COMMENT '业务键，如 INS-SPC-5M',
  kind           VARCHAR(16)   NOT NULL COMMENT 'spc / cpk / equipment / rectify / supplier',
  name           VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '中文名，前端直接展示',
  cron           VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '标准 5 段 cron，时区 Asia/Shanghai',
  enabled        TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '1=参与调度，0=暂停',
  params         JSON          NULL COMMENT '阈值/窗口/点位范围，缺省见 conf/inspect_plans.json',
  last_run_at    DATETIME(3)   NULL COMMENT '最近一次执行开始时间',
  last_status    VARCHAR(16)   NOT NULL DEFAULT '' COMMENT 'ok / failed / skipped',
  last_ms        INT           NOT NULL DEFAULT 0 COMMENT '最近一次耗时(ms)',
  last_hits      INT           NOT NULL DEFAULT 0 COMMENT '最近一次命中条数',
  last_watermark DATETIME(3)   NULL COMMENT '增量水位线：只扫描 ts 大于该值的样本',
  updated_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_inspect_task_uk_task_id (task_id),
  KEY jac_inspect_task_idx_enabled (enabled),
  KEY jac_inspect_task_idx_kind (kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='巡检计划（调度真源，前端可改 cron/enabled/params）';""",
    ),
    (
        "jac_inspect_run",
        "db_schema/sql/inspect.sql:39",
        """CREATE TABLE IF NOT EXISTS jac_inspect_run (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  run_id       VARCHAR(48)  NOT NULL COMMENT '批次号，如 RUN-20261115T0930-SPC',
  task_id      VARCHAR(32)  NOT NULL,
  kind         VARCHAR(16)  NOT NULL,
  trigger_mode VARCHAR(8)   NOT NULL DEFAULT 'cron' COMMENT 'cron / manual / backfill',
  scheduled_at DATETIME(3)  NOT NULL COMMENT '本次执行所属时间槽（必须按 cron 粒度对齐）',
  started_at   DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  finished_at  DATETIME(3)  NULL,
  duration_ms  INT          NOT NULL DEFAULT 0,
  status       VARCHAR(16)  NOT NULL DEFAULT 'running' COMMENT 'running / ok / failed / skipped',
  scanned      INT          NOT NULL DEFAULT 0 COMMENT '扫描样本量',
  hits         INT          NOT NULL DEFAULT 0 COMMENT '命中条数（含重复出现）',
  new_hits     INT          NOT NULL DEFAULT 0 COMMENT '本轮新增告警实例数',
  error_text   VARCHAR(512) NULL,
  meta         JSON         NULL COMMENT '各点位扫描明细/水位线前后值等',
  UNIQUE KEY jac_inspect_run_uk_task_slot (task_id, scheduled_at),
  KEY jac_inspect_run_idx_started (started_at),
  KEY jac_inspect_run_idx_task_started (task_id, started_at),
  KEY jac_inspect_run_idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='巡检批次（幂等键 task_id + scheduled_at，多 worker 不重复执行）';""",
    ),
    (
        "jac_alarm_event",
        "db_schema/sql/inspect.sql:61",
        """CREATE TABLE IF NOT EXISTS jac_alarm_event (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  alarm_id      VARCHAR(64)   NOT NULL COMMENT '对外单号，如 ALM-SPC-1a2b3c4d5e',
  fingerprint   CHAR(40)      NOT NULL COMMENT 'kind|subject|rule|window_bucket 的 SHA1，去重根',
  kind          VARCHAR(16)   NOT NULL COMMENT 'spc / cpk / equipment / rectify / supplier',
  level         VARCHAR(8)    NOT NULL DEFAULT '预警' COMMENT '红灯 / 判异 / 预警（与既有三档一致）',
  source        VARCHAR(32)   NOT NULL DEFAULT '' COMMENT 'SPC判异 / 能力不足 / 预测维护 / 整改超期 / 供应商风险',
  subject       VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '点位 / 设备号 / 工单号 / 供应商代码',
  title         VARCHAR(255)  NOT NULL DEFAULT '',
  detail        VARCHAR(1024) NOT NULL DEFAULT '' COMMENT '触发指标与阈值的人类可读说明',
  rule_code     VARCHAR(32)   NOT NULL DEFAULT '' COMMENT 'R1..R8；供应商 SPC 用带前缀的 SUP-SPC-R1',
  rule_name     VARCHAR(64)   NOT NULL DEFAULT '',
  metric        VARCHAR(32)   NOT NULL DEFAULT '' COMMENT 'torque / cpk / health_score / overdue_days',
  value         DECIMAL(12,4) NULL COMMENT '实测值',
  threshold     DECIMAL(12,4) NULL COMMENT '触发阈值',
  first_seen_at DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  last_seen_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  occur_count   INT           NOT NULL DEFAULT 1 COMMENT '累计出现轮次',
  miss_count    INT           NOT NULL DEFAULT 0 COMMENT '连续未命中轮次（用于自动恢复）',
  status        VARCHAR(16)   NOT NULL DEFAULT '待处理' COMMENT '待处理 / 已确认 / 已静默 / 已派单 / 已闭环',
  ack_by        VARCHAR(64)   NULL,
  ack_note      VARCHAR(512)  NULL,
  ack_at        DATETIME(3)   NULL,
  mute_until    DATETIME(3)   NULL COMMENT '静默截止时间，期间不再推送',
  rw_no         VARCHAR(32)   NULL COMMENT '关联整改工单号',
  closed_at     DATETIME(3)   NULL,
  run_id        VARCHAR(48)   NULL COMMENT '最近一次命中它的批次号',
  payload       JSON          NULL COMMENT '原始判异/扫描上下文',
  UNIQUE KEY jac_alarm_event_uk_alarm_id (alarm_id),
  UNIQUE KEY jac_alarm_event_uk_fingerprint (fingerprint),
  KEY jac_alarm_event_idx_status_level (status, level, last_seen_at),
  KEY jac_alarm_event_idx_subject (subject),
  KEY jac_alarm_event_idx_kind_seen (kind, last_seen_at),
  KEY jac_alarm_event_idx_mute (mute_until)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='告警/判异实例（巡检产出，可确认静默派单关闭）';""",
    ),
    (
        "jac_kb_document",
        "db_schema/sql/kb.sql:16",
        """CREATE TABLE IF NOT EXISTS jac_kb_document (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  doc_id       VARCHAR(40)   NOT NULL COMMENT '业务 ID，如 KB-20261112-0001',
  title        VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '文档标题（缺省取文件名）',
  doc_type     VARCHAR(16)   NOT NULL DEFAULT 'md' COMMENT 'md / html / pdf / docx / txt',
  category     VARCHAR(64)   NOT NULL DEFAULT '未分类' COMMENT '工艺规范/失效案例/整改案例/标准作业/供应商资料',
  version      VARCHAR(32)   NOT NULL DEFAULT 'v1' COMMENT '版本号，同 title 多版本共存',
  sha256       CHAR(64)      NOT NULL COMMENT '文件内容哈希（幂等键）',
  bytes        BIGINT        NOT NULL DEFAULT 0,
  stored_path  VARCHAR(512)  NOT NULL COMMENT '相对项目根，如 data/kb/<doc_id>.md',
  parse_status VARCHAR(16)   NOT NULL DEFAULT 'pending' COMMENT 'pending/parsed/chunked/failed/unsupported',
  parse_msg    VARCHAR(512)  NULL COMMENT '解析失败或降级原因',
  chunk_count  INT           NOT NULL DEFAULT 0,
  uploaded_by  VARCHAR(64)   NULL,
  uploaded_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  parsed_at    DATETIME(3)   NULL,
  UNIQUE KEY jac_kb_document_uk_doc_id (doc_id),
  KEY jac_kb_document_idx_sha (sha256),
  KEY jac_kb_document_idx_category (category),
  KEY jac_kb_document_idx_uploaded (uploaded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识库文档元数据（docx 1.5.2.1）';""",
    ),
    (
        "jac_kb_chunk",
        "db_schema/sql/kb.sql:38",
        """CREATE TABLE IF NOT EXISTS jac_kb_chunk (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  doc_id       VARCHAR(40)   NOT NULL,
  seq          INT           NOT NULL COMMENT '片序（从 1 起，同文档内唯一）',
  section_path VARCHAR(512)  NOT NULL DEFAULT '' COMMENT '章节层级，如 "1. 涂装工艺 > 1.2 面漆色差"',
  content      MEDIUMTEXT    NOT NULL COMMENT '分片正文（默认 500-1000 字）',
  chars        INT           NOT NULL DEFAULT 0 COMMENT '正文字符数（用于检索排序与前端展示）',
  embedding    JSON          NULL COMMENT '向量占位（本期不写入，mode=vector 返回 501）',
  created_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_kb_chunk_uk_doc_seq (doc_id, seq),
  KEY jac_kb_chunk_idx_doc (doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识库分片（docx 1.5.2.3）';""",
    ),
    (
        "jac_pfmea_record",
        "db_schema/sql/fmea.sql:16",
        """CREATE TABLE IF NOT EXISTS jac_pfmea_record (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  fm_id           VARCHAR(48)   NOT NULL COMMENT '业务 ID，如 FM001 / FM-M-XXXX',
  origin          VARCHAR(16)   NOT NULL DEFAULT 'manual' COMMENT 'mes / manual / extract',
  process_name    VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '工序',
  equipment_id    VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '设备/工位编码',
  failure_mode    VARCHAR(512)  NOT NULL DEFAULT '' COMMENT '失效模式',
  failure_cause   VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '失效原因',
  dim_category    VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '四维：工况层/运维层/参数层/硬件层',
  effect          VARCHAR(512)  NOT NULL DEFAULT '' COMMENT '失效影响',
  effect_target   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '影响对象：安全/质量/交付/设备',
  severity_s      INT           NOT NULL DEFAULT 0 COMMENT '严重度 1-10',
  occurrence_o    INT           NOT NULL DEFAULT 0 COMMENT '发生度 1-10',
  detection_d     INT           NOT NULL DEFAULT 0 COMMENT '探测度 1-10',
  rpn             INT           NOT NULL DEFAULT 0 COMMENT 'S x O x D',
  detect_method   VARCHAR(512)  NOT NULL DEFAULT '' COMMENT '检测方法',
  control_measure VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '控制措施',
  history_freq    INT           NOT NULL DEFAULT 0 COMMENT '历史发生频次',
  source_doc_id   VARCHAR(40)   DEFAULT NULL COMMENT '来源文档 ID',
  source_chunk_id BIGINT        DEFAULT NULL COMMENT '来源分片 ID',
  source_excerpt  TEXT          NULL COMMENT '来源原文摘录',
  confidence      DECIMAL(5,4)  DEFAULT NULL COMMENT '抽取置信度 0-1',
  is_deleted      TINYINT       NOT NULL DEFAULT 0 COMMENT '1 = 软删',
  version         INT           NOT NULL DEFAULT 1 COMMENT '乐观版本号',
  created_by      VARCHAR(64)   DEFAULT NULL,
  updated_by      VARCHAR(64)   DEFAULT NULL,
  created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  deleted_by      VARCHAR(64)   DEFAULT NULL,
  deleted_at      DATETIME(3)   DEFAULT NULL,
  KEY jac_pfmea_record_idx_deleted (is_deleted),
  KEY jac_pfmea_record_idx_process (process_name),
  KEY jac_pfmea_record_idx_equipment (equipment_id),
  KEY jac_pfmea_record_idx_dim (dim_category),
  KEY jac_pfmea_record_idx_rpn (rpn),
  KEY jac_pfmea_record_idx_origin (origin)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 本体事实表（覆盖 MES 基线）';""",
    ),
    (
        "jac_fmea_extract_job",
        "db_schema/sql/fmea.sql:58",
        """CREATE TABLE IF NOT EXISTS jac_fmea_extract_job (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  job_id          VARCHAR(48)  NOT NULL COMMENT '对外任务 ID（exj-xxxxxxxx）',
  doc_id          VARCHAR(40)  NOT NULL COMMENT '来源文档 ID',
  status          VARCHAR(16)  NOT NULL DEFAULT 'queued' COMMENT 'queued/running/review_ready/failed/cancelled',
  chunk_total     INT          NOT NULL DEFAULT 0,
  chunk_done      INT          NOT NULL DEFAULT 0,
  candidate_count INT          NOT NULL DEFAULT 0,
  error           VARCHAR(512) NULL,
  operator        VARCHAR(64)  NULL,
  created_at      DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at      DATETIME(3)  NULL,
  finished_at     DATETIME(3)  NULL,
  UNIQUE KEY jac_fmea_extract_job_uk_job_id (job_id),
  KEY jac_fmea_extract_job_idx_doc (doc_id),
  KEY jac_fmea_extract_job_idx_status (status),
  KEY jac_fmea_extract_job_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 文档抽取任务';""",
    ),
    (
        "jac_fmea_extract_candidate",
        "db_schema/sql/fmea.sql:80",
        """CREATE TABLE IF NOT EXISTS jac_fmea_extract_candidate (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  candidate_id     VARCHAR(48)   NOT NULL COMMENT '对外候选 ID（cand-xxxxxxxx）',
  job_id           VARCHAR(48)   NOT NULL,
  doc_id           VARCHAR(40)   NOT NULL,
  chunk_id         BIGINT        DEFAULT NULL,
  chunk_seq        INT           NOT NULL DEFAULT 0,
  process_name     VARCHAR(128)  NOT NULL DEFAULT '',
  equipment_id     VARCHAR(64)   NOT NULL DEFAULT '',
  failure_mode     VARCHAR(512)  NOT NULL DEFAULT '',
  failure_cause    VARCHAR(1000) NOT NULL DEFAULT '',
  dim_category     VARCHAR(32)   NOT NULL DEFAULT '',
  effect           VARCHAR(512)  NOT NULL DEFAULT '',
  effect_target    VARCHAR(64)   NOT NULL DEFAULT '',
  severity_s       INT           NOT NULL DEFAULT 0,
  occurrence_o     INT           NOT NULL DEFAULT 0,
  detection_d      INT           NOT NULL DEFAULT 0,
  rpn              INT           NOT NULL DEFAULT 0,
  detect_method    VARCHAR(512)  NOT NULL DEFAULT '',
  control_measure  VARCHAR(1000) NOT NULL DEFAULT '',
  history_freq     INT           NOT NULL DEFAULT 0,
  source_excerpt   TEXT          NULL,
  confidence       DECIMAL(5,4)  DEFAULT NULL,
  normalized_key   VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '归一化去重键',
  suggested_action VARCHAR(16)   NOT NULL DEFAULT 'create' COMMENT 'create/update/duplicate',
  matched_fm_id    VARCHAR(48)   DEFAULT NULL COMMENT '匹配到的既有失效模式',
  status           VARCHAR(16)   NOT NULL DEFAULT 'pending_review' COMMENT 'pending_review/approved/rejected/merged',
  review_note      VARCHAR(512)  NULL,
  reviewed_by      VARCHAR(64)   NULL,
  reviewed_at      DATETIME(3)   NULL,
  created_fm_id    VARCHAR(48)   DEFAULT NULL COMMENT '审核通过后写入的 fm_id',
  created_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_fmea_extract_candidate_uk_candidate_id (candidate_id),
  KEY jac_fmea_extract_candidate_idx_job (job_id),
  KEY jac_fmea_extract_candidate_idx_doc (doc_id),
  KEY jac_fmea_extract_candidate_idx_status (status),
  KEY jac_fmea_extract_candidate_idx_key (normalized_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 抽取候选草稿（待人工审核）';""",
    ),
    (
        "jac_fmea_audit",
        "db_schema/sql/fmea.sql:124",
        """CREATE TABLE IF NOT EXISTS jac_fmea_audit (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  audit_id    VARCHAR(48)  NOT NULL COMMENT '对外审计 ID（aud-xxxxxxxx）',
  entity_type VARCHAR(24)  NOT NULL COMMENT 'pfmea/candidate/extract_job/document',
  entity_id   VARCHAR(64)  NOT NULL,
  action      VARCHAR(32)  NOT NULL COMMENT 'create/update/delete/restore/approve/reject/upload/extract',
  before_json JSON         NULL,
  after_json  JSON         NULL,
  actor       VARCHAR(64)  NOT NULL DEFAULT 'anonymous',
  role        VARCHAR(32)  NOT NULL DEFAULT 'anonymous',
  source      VARCHAR(32)  NOT NULL DEFAULT 'api' COMMENT 'api/manual/extract/system',
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_fmea_audit_uk_audit_id (audit_id),
  KEY jac_fmea_audit_idx_entity (entity_type, entity_id),
  KEY jac_fmea_audit_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 增删改与审核审计台账';""",
    ),
    (
        "jac_fmea_graph_sync",
        "db_schema/sql/fmea.sql:143",
        """CREATE TABLE IF NOT EXISTS jac_fmea_graph_sync (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  fm_id       VARCHAR(48)  NOT NULL,
  desired_op  VARCHAR(16)  NOT NULL DEFAULT 'upsert' COMMENT 'upsert/delete',
  status      VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT 'pending/running/done/failed',
  attempts    INT          NOT NULL DEFAULT 0,
  last_error  VARCHAR(512) NULL,
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  synced_at   DATETIME(3)  NULL,
  UNIQUE KEY jac_fmea_graph_sync_uk_fm_id (fm_id),
  KEY jac_fmea_graph_sync_idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 到 Neo4j 的同步 outbox';""",
    ),
    (
        "jac_attachment",
        "db_schema/sql/attachment.sql:15",
        """CREATE TABLE IF NOT EXISTS jac_attachment (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  attachment_id VARCHAR(40)  NOT NULL COMMENT '对外 ID（att-xxxxxxxx）',
  thread_id     VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '所属会话',
  kind          VARCHAR(16)  NOT NULL DEFAULT 'document' COMMENT 'image / document',
  filename      VARCHAR(255) NOT NULL DEFAULT '' COMMENT '原始文件名（已清洗）',
  ext           VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '小写后缀，含点',
  mime          VARCHAR(128) NOT NULL DEFAULT '',
  bytes         BIGINT       NOT NULL DEFAULT 0,
  sha256        CHAR(64)     NOT NULL DEFAULT '',
  stored_path   VARCHAR(512) NOT NULL DEFAULT '' COMMENT '相对项目根，如 data/uploads/<tid>/<aid>__x.xlsx',
  status        VARCHAR(16)  NOT NULL DEFAULT 'ready' COMMENT 'ready / failed',
  parse_format  VARCHAR(32)  NOT NULL DEFAULT '' COMMENT 'text / markdown / csv / json / docx / xlsx / pdf / image',
  pages         INT          NOT NULL DEFAULT 0,
  sheets        INT          NOT NULL DEFAULT 0,
  `rows`        INT          NOT NULL DEFAULT 0,
  chars         INT          NOT NULL DEFAULT 0,
  summary       MEDIUMTEXT   NULL COMMENT '内联进 Prompt 的解析摘要',
  mm_text       MEDIUMTEXT   NULL COMMENT '图片的多模态理解结果',
  error         VARCHAR(512) NULL COMMENT '解析失败原因',
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_attachment_uk_attachment_id (attachment_id),
  KEY jac_attachment_idx_thread_created (thread_id, created_at),
  KEY jac_attachment_idx_sha (sha256),
  KEY jac_attachment_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='问答附件（上传后解析，随会话分轮内联）';""",
    ),
    (
        "jac_supplier_scorecard",
        "db_schema/sql/supplier.sql:27",
        """CREATE TABLE IF NOT EXISTS jac_supplier_scorecard (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date    DATE          NOT NULL COMMENT '快照日（MES 画像周期，周快照）',
  supplier_code    VARCHAR(32)   NOT NULL,
  supplier_name    VARCHAR(128)  NOT NULL DEFAULT '',
  level_code       VARCHAR(8)    NOT NULL DEFAULT '' COMMENT 'T1 / T2 / T3',
  access_level     VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '战略 / 优选 / 合格 / 观察 / 淘汰',
  total_score      DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '六维加权总分 0-100',
  own_score        DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '本家自身分（不含穿透）',
  child_score_avg  DECIMAL(6,2)  NULL COMMENT '直接下级平均分，无下级为 NULL',
  penetration_score DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '穿透后有效分 0.75*自身+0.25*下级',
  grade            VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label      VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  risk_level       VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低，由评级派生',
  risk_score       DECIMAL(6,2)  NOT NULL DEFAULT 100 COMMENT '风险分 0-100，越高越紧急',
  veto_flag        TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=触发一票否决',
  veto_reason      VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '否决原因（人可读）',
  open_red_cnt     INT           NOT NULL DEFAULT 0 COMMENT '未关闭红灯数',
  metrics          JSON          NULL COMMENT '参与算分的指标原值，便于复算与审计',
  engine_version   VARCHAR(16)   NOT NULL DEFAULT '1.0' COMMENT '评分配置版本，配置改了要能看出来',
  computed_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_scorecard_uk_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_scorecard_idx_risk (risk_level, risk_score),
  KEY jac_supplier_scorecard_idx_grade (grade),
  KEY jac_supplier_scorecard_idx_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商质量画像算分结果（每快照每供应商一行，可重复复算覆盖）';""",
    ),
    (
        "jac_supplier_dim_score",
        "db_schema/sql/supplier.sql:54",
        """CREATE TABLE IF NOT EXISTS jac_supplier_dim_score (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  scorecard_id  BIGINT       NOT NULL COMMENT 'jac_supplier_scorecard.id',
  snapshot_date DATE         NOT NULL,
  supplier_code VARCHAR(32)  NOT NULL,
  dim_code      VARCHAR(16)  NOT NULL COMMENT 'incoming / process / delivery / impact / rectify / system',
  dim_name      VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '来料质量 / 过程能力 / 交付表现 / 异常影响 / 整改闭环 / 体系准入',
  weight        DECIMAL(5,2) NOT NULL DEFAULT 0 COMMENT '维度权重（百分比）',
  score         DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '维度得分 0-100（指标缺失时按剩余权重归一）',
  contribution  DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '对总分的贡献 = score * weight / 100',
  indicators    JSON         NULL COMMENT '指标明细：key/name/unit/value/score/weight',
  UNIQUE KEY jac_supplier_dim_score_uk_card_dim (scorecard_id, dim_code),
  KEY jac_supplier_dim_score_idx_snapshot_dim (snapshot_date, dim_code),
  KEY jac_supplier_dim_score_idx_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商画像六维明细（删卡同时删维，见 services/supplier_score.py）';""",
    ),
    (
        "jac_supplier_spc_limit",
        "db_schema/sql/supplier.sql:70",
        """CREATE TABLE IF NOT EXISTS jac_supplier_spc_limit (
  id             BIGINT AUTO_INCREMENT PRIMARY KEY,
  supplier_code  VARCHAR(32)   NOT NULL,
  material_no    VARCHAR(64)   NOT NULL,
  metric_code    VARCHAR(32)   NOT NULL,
  chart_type     VARCHAR(16)   NOT NULL DEFAULT 'I-MR' COMMENT 'I-MR / XBAR-R / P / U',
  lsl            DECIMAL(12,4) NULL COMMENT '规格下限（来自 mes_supplier_metric_spec）',
  usl            DECIMAL(12,4) NULL,
  target         DECIMAL(12,4) NULL,
  cl             DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '中心线（基线均值）',
  ucl            DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '控制上限',
  lcl            DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '控制下限',
  sigma          DECIMAL(12,6) NOT NULL DEFAULT 0 COMMENT '过程标准差（组内或整体，见 sigma_method）',
  sigma_method   VARCHAR(16)   NOT NULL DEFAULT 'overall' COMMENT 'within=MR均值/d2，overall=样本标准差',
  subgroup_n     INT           NOT NULL DEFAULT 1 COMMENT '子组大小，I-MR 为 1',
  baseline_start DATE          NOT NULL COMMENT '基线窗口起（含）',
  baseline_end   DATE          NOT NULL COMMENT '基线窗口止（含）',
  sample_n       INT           NOT NULL DEFAULT 0 COMMENT '基线样本点数',
  is_locked      TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=已冻结，存在未关闭判异时不重算',
  locked_at      DATETIME(3)   NULL,
  updated_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_spc_limit_uk_sup_mat_metric (supplier_code, material_no, metric_code),
  KEY jac_supplier_spc_limit_idx_locked (is_locked),
  KEY jac_supplier_spc_limit_idx_supplier (supplier_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商过程特性控制限（基线冻结，避免限界跟着异常点一起漂）';""",
    ),
    (
        "jac_supplier_spc_violation",
        "db_schema/sql/supplier.sql:96",
        """CREATE TABLE IF NOT EXISTS jac_supplier_spc_violation (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  violation_id  VARCHAR(48)   NOT NULL COMMENT '指纹幂等键，如 SV-热点串',
  supplier_code VARCHAR(32)   NOT NULL,
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  metric_code   VARCHAR(32)   NOT NULL DEFAULT '',
  batch_no      VARCHAR(64)   NOT NULL DEFAULT '',
  chart_type    VARCHAR(16)   NOT NULL DEFAULT 'I-MR',
  rule_code     VARCHAR(8)    NOT NULL DEFAULT 'R1' COMMENT 'Nelson R1..R8',
  rule_name     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '判异规则中文名',
  occurred_at   DATETIME      NOT NULL COMMENT '越限点时刻',
  actual_value  DECIMAL(14,4) NOT NULL DEFAULT 0,
  cl            DECIMAL(12,4) NOT NULL DEFAULT 0,
  ucl           DECIMAL(12,4) NOT NULL DEFAULT 0,
  lcl           DECIMAL(12,4) NOT NULL DEFAULT 0,
  alarm_level   VARCHAR(8)    NOT NULL DEFAULT '判异' COMMENT '红灯 / 判异 / 预警',
  status        VARCHAR(16)   NOT NULL DEFAULT 'open' COMMENT 'open / acked / dispatched / closed',
  alarm_id      VARCHAR(48)   NOT NULL DEFAULT '' COMMENT '派单后关联 jac_alarm_event.alarm_id',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_spc_violation_uk_violation (violation_id),
  KEY jac_supplier_spc_violation_idx_supplier_time (supplier_code, occurred_at),
  KEY jac_supplier_spc_violation_idx_status (status),
  KEY jac_supplier_spc_violation_idx_level (alarm_level, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商过程特性判异明细（R1..R8，指纹幂等，可确认/派单/关闭）';""",
    ),
    (
        "jac_supplier_t1_profile",
        "db_schema/sql/supplier_t1.sql:16",
        """CREATE TABLE IF NOT EXISTS jac_supplier_t1_profile (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date   DATE          NOT NULL COMMENT '快照日（28 天窗口的截止日）',
  supplier_code   VARCHAR(32)   NOT NULL,
  supplier_name   VARCHAR(128)  NOT NULL DEFAULT '',
  level_code      VARCHAR(8)    NOT NULL DEFAULT 'T1' COMMENT '画像只覆盖 T1 级',
  total_score     DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '六维加权总分 0-100',
  grade           VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label     VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  band            VARCHAR(8)    NOT NULL DEFAULT '绿' COMMENT '红 / 黄 / 绿 风险等级（A,B 绿 C 黄 D,E 红，一票否决强制红）',
  risk_level      VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低，继承既有 scorecard 口径，不被 band 覆盖',
  risk_score      DECIMAL(6,2)  NOT NULL DEFAULT 100 COMMENT '风险分 0-100，越高越紧急',
  veto_flag       TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1 = 触发一票否决',
  veto_reason     VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '否决原因（人可读）',
  dims            JSON          NULL COMMENT '六维明细：code/name/weight/score/contribution/indicators',
  metrics         JSON          NULL COMMENT '参与算分的指标原值，便于复算与审计',
  engine_version  VARCHAR(16)   NOT NULL DEFAULT '1.0' COMMENT '评分配置版本',
  computed_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_profile_uk_t1_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_t1_profile_idx_t1_band (band),
  KEY jac_supplier_t1_profile_idx_t1_level (level_code),
  KEY jac_supplier_t1_profile_idx_t1_risk (risk_level, risk_score),
  KEY jac_supplier_t1_profile_idx_t1_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 供应商质量画像（六维含变更频次与索赔，红黄绿分级）';""",
    ),
    (
        "jac_supplier_t1_change_event",
        "db_schema/sql/supplier_t1.sql:41",
        """CREATE TABLE IF NOT EXISTS jac_supplier_t1_change_event (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date DATE          NOT NULL,
  supplier_code VARCHAR(32)   NOT NULL,
  event_no      VARCHAR(64)   NOT NULL COMMENT '幂等指纹（来源 + 单号）',
  source        VARCHAR(24)   NOT NULL DEFAULT 'iqc' COMMENT 'iqc = 让步接收批次 / rectify = 工程变更整改单',
  ref_no        VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '批次号或整改单号',
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  material_name VARCHAR(128)  NOT NULL DEFAULT '',
  occurred_on   DATE          NULL COMMENT '发生日期',
  qty           DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '数量（不合格件数，未知为 0）',
  reason        VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '变更原因 / 处置说明',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_change_event_uk_t1_change (snapshot_date, supplier_code, event_no),
  KEY jac_supplier_t1_change_event_idx_t1_change_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 画像变更事件明细（复算覆盖，同一指纹只留一行）';""",
    ),
    (
        "jac_supplier_t1_claim_event",
        "db_schema/sql/supplier_t1.sql:58",
        """CREATE TABLE IF NOT EXISTS jac_supplier_t1_claim_event (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date DATE          NOT NULL,
  supplier_code VARCHAR(32)   NOT NULL,
  event_no      VARCHAR(64)   NOT NULL COMMENT '幂等指纹（批次号 + 物料 + 缺陷等级）',
  batch_no      VARCHAR(64)   NOT NULL DEFAULT '',
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  material_name VARCHAR(128)  NOT NULL DEFAULT '',
  defect_level  VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '致命 / 严重 / 轻微',
  defect_qty    DECIMAL(14,2) NOT NULL DEFAULT 0,
  unit_amount   DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '单件索赔金额（元）',
  amount        DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '索赔金额（元）',
  occurred_on   DATE          NULL COMMENT '检验日期',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_claim_event_uk_t1_claim (snapshot_date, supplier_code, event_no),
  KEY jac_supplier_t1_claim_event_idx_t1_claim_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 画像索赔事件明细（退货批次 x 缺陷等级单价）';""",
    ),
    (
        "jac_supplier_profile_snapshot",
        "db_schema/sql/supplier_profile.sql:15",
        """CREATE TABLE IF NOT EXISTS jac_supplier_profile_snapshot (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date      DATE          NOT NULL COMMENT '快照日（画像窗口截止日）',
  supplier_code      VARCHAR(64)   NOT NULL COMMENT '归一后的供应商编码',
  supplier_name      VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '供应商/公司名称（用于搜索）',
  total_score        DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '五维加权总分 0-100',
  grade              VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label        VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  risk_level         VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低',
  missing_dims       VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '缺失维度 code，逗号分隔',
  incoming_score     DECIMAL(6,2)  NULL COMMENT '来料合格率维度得分',
  process_score      DECIMAL(6,2)  NULL COMMENT '过程能力维度得分',
  delivery_score     DECIMAL(6,2)  NULL COMMENT '交付履约维度得分',
  rectify_score      DECIMAL(6,2)  NULL COMMENT '整改及时率维度得分',
  change_claim_score DECIMAL(6,2)  NULL COMMENT '变更与索赔（change + claim 合并）维度得分',
  dims_json          TEXT          NULL COMMENT '五维明细 JSON：code/name/weight/score/contribution/missing/indicators',
  metrics_json       TEXT          NULL COMMENT '参与算分的原始指标 JSON',
  warnings_json      TEXT          NULL COMMENT '画像告警 JSON 数组',
  window_start       DATE          NULL COMMENT '统计窗口起',
  window_end         DATE          NULL COMMENT '统计窗口止',
  weights_version    VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '权重配置版本',
  source_counts_json TEXT          NULL COMMENT '数据源行数 JSON',
  computed_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '画像计算时间',
  UNIQUE KEY jac_supplier_profile_snapshot_uk_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_profile_snapshot_idx_name (supplier_name),
  KEY jac_supplier_profile_snapshot_idx_code (supplier_code),
  KEY jac_supplier_profile_snapshot_idx_risk (risk_level, total_score)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='全量供应商五维质量画像快照（upstream_etl 预计算落库）';""",
    ),
    (
        "jac_ts_anomaly_snapshot",
        "db_schema/sql/ts_snapshot.sql:15",
        """CREATE TABLE IF NOT EXISTS jac_ts_anomaly_snapshot (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_key      CHAR(40)      NOT NULL COMMENT '窗口/系列/方法/版本指纹',
  run_id            VARCHAR(48)   NULL COMMENT 'jac_inspect_run.run_id',
  snapshot_at       DATETIME(3)   NOT NULL COMMENT '本轮快照所属时间槽',
  snapshot_kind     VARCHAR(16)   NOT NULL DEFAULT 'ts_snapshot' COMMENT 'ts_snapshot',
  source            VARCHAR(16)   NOT NULL DEFAULT 'cron' COMMENT 'cron / manual / backfill',
  entity            VARCHAR(96)   NOT NULL COMMENT 'TDengine 子表名 tbname',
  uid               VARCHAR(160)  NOT NULL COMMENT '区域/系统/设备 uid',
  device_code       VARCHAR(64)   NULL,
  device_name       VARCHAR(128)  NULL,
  area_name         VARCHAR(64)   NULL,
  param             VARCHAR(32)   NOT NULL COMMENT 'TDengine 列名',
  metric_code       VARCHAR(16)   NOT NULL DEFAULT '',
  unit              VARCHAR(16)   NULL,
  methods_key       VARCHAR(128)  NOT NULL COMMENT '排序后的方法 CSV',
  run_state         TINYINT       NULL,
  granularity       VARCHAR(8)    NOT NULL DEFAULT 'raw',
  window_start      DATETIME(3)   NOT NULL,
  window_stop       DATETIME(3)   NOT NULL,
  window_start_ms   BIGINT        NOT NULL,
  window_stop_ms    BIGINT        NOT NULL,
  data_end          DATETIME(3)   NULL COMMENT 'TDengine 最后样本',
  data_end_run      DATETIME(3)   NULL COMMENT 'TDengine 最后运行样本',
  verdict           VARCHAR(16)   NOT NULL DEFAULT 'unknown',
  insufficient      TINYINT(1)    NOT NULL DEFAULT 0,
  sample_n          INT           NOT NULL DEFAULT 0,
  counts            JSON          NULL,
  summary           JSON          NULL,
  baseline          JSON          NULL,
  detectors         JSON          NULL,
  notes             VARCHAR(512)  NULL,
  algorithm_version VARCHAR(16)   NOT NULL DEFAULT 'ts-v1',
  rules_version     VARCHAR(16)   NOT NULL DEFAULT '',
  rules_hash        CHAR(64)      NULL,
  generated_at      DATETIME(3)   NOT NULL,
  written_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_ts_anomaly_snapshot_uk_ts_snapshot_key (snapshot_key),
  KEY jac_ts_anomaly_snapshot_idx_ts_entity_param (entity, param, window_stop),
  KEY jac_ts_anomaly_snapshot_idx_ts_snapshot_at (snapshot_at),
  KEY jac_ts_anomaly_snapshot_idx_ts_run (run_id),
  KEY jac_ts_anomaly_snapshot_idx_ts_verdict (verdict, window_stop)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备时序检测系列快照（正常系列也落行）';""",
    ),
    (
        "jac_ts_anomaly_segment",
        "db_schema/sql/ts_snapshot.sql:59",
        """CREATE TABLE IF NOT EXISTS jac_ts_anomaly_segment (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  segment_key   CHAR(40)      NOT NULL,
  snapshot_key  CHAR(40)      NOT NULL,
  run_id        VARCHAR(48)   NULL,
  entity        VARCHAR(96)   NOT NULL,
  uid           VARCHAR(160)  NOT NULL,
  param         VARCHAR(32)   NOT NULL,
  metric_code   VARCHAR(16)   NOT NULL DEFAULT '',
  rule_code     VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name     VARCHAR(64)   NOT NULL DEFAULT '',
  segment_type  VARCHAR(24)   NOT NULL,
  level         VARCHAR(8)    NOT NULL DEFAULT '预警',
  start_at      DATETIME(3)   NOT NULL,
  end_at        DATETIME(3)   NOT NULL,
  start_ms      BIGINT        NOT NULL,
  end_ms        BIGINT        NOT NULL,
  duration_min  DECIMAL(10,2) NULL,
  n             INT           NOT NULL DEFAULT 0,
  peak          DECIMAL(14,4) NULL,
  mean          DECIMAL(14,4) NULL,
  sigma         DECIMAL(14,4) NULL,
  detail        VARCHAR(512)  NULL,
  payload       JSON          NULL,
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_ts_anomaly_segment_uk_ts_segment_key (segment_key),
  KEY jac_ts_anomaly_segment_idx_ts_seg_snapshot (snapshot_key),
  KEY jac_ts_anomaly_segment_idx_ts_seg_entity (entity, param, start_at),
  KEY jac_ts_anomaly_segment_idx_ts_seg_level (level, start_at),
  KEY jac_ts_anomaly_segment_idx_ts_seg_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备时序异常段/野值点明细';""",
    ),
    (
        "jac_ts_summary_snapshot",
        "db_schema/sql/ts_snapshot.sql:91",
        """CREATE TABLE IF NOT EXISTS jac_ts_summary_snapshot (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_key      CHAR(40)      NOT NULL,
  run_id            VARCHAR(48)   NULL,
  snapshot_at       DATETIME(3)   NOT NULL,
  hours             INT           NOT NULL DEFAULT 24,
  window_start      DATETIME(3)   NOT NULL,
  window_stop       DATETIME(3)   NOT NULL,
  data_end          DATETIME(3)   NULL,
  data_end_run      DATETIME(3)   NULL,
  methods_key       VARCHAR(128)  NOT NULL DEFAULT 'limit',
  algorithm_version VARCHAR(16)   NOT NULL DEFAULT 'ts-v1',
  rules_version     VARCHAR(16)   NOT NULL DEFAULT '',
  payload           JSON          NOT NULL,
  generated_at      DATETIME(3)   NOT NULL,
  written_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_ts_summary_snapshot_uk_ts_summary_key (snapshot_key),
  KEY jac_ts_summary_snapshot_idx_ts_summary_at (snapshot_at),
  KEY jac_ts_summary_snapshot_idx_ts_summary_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PdM 24h 测点异常密度快照';""",
    ),
    (
        "jac_health_score_snapshot",
        "db_schema/sql/ts_snapshot.sql:112",
        """CREATE TABLE IF NOT EXISTS jac_health_score_snapshot (
  id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date        DATE          NOT NULL,
  equipment_id         VARCHAR(160)  NOT NULL,
  health_score         DECIMAL(5,1)  NULL,
  score_margin         DECIMAL(5,1)  NULL,
  score_trend          DECIMAL(5,1)  NULL,
  score_window         DECIMAL(5,1)  NULL,
  score_legacy         DECIMAL(5,1)  NULL,
  score_version        VARCHAR(16)   NOT NULL DEFAULT 'health-v1',
  degrade_metric       VARCHAR(32)   NULL,
  current_value        DECIMAL(12,4) NULL,
  threshold_value      DECIMAL(12,4) NULL,
  failure_window       VARCHAR(64)   NULL,
  maintain_window      VARCHAR(64)   NULL,
  root_cause_cat       VARCHAR(32)   NULL,
  confidence           DECIMAL(4,2)  NULL,
  breakdown            JSON          NULL,
  source_snapshot_date DATE          NULL,
  source               VARCHAR(16)   NOT NULL DEFAULT 'mes',
  run_id               VARCHAR(48)   NULL,
  computed_at          DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_health_score_snapshot_uk_health_snapshot (equipment_id, snapshot_date, score_version),
  KEY jac_health_score_snapshot_idx_health_date_score (snapshot_date, health_score),
  KEY jac_health_score_snapshot_idx_health_equipment (equipment_id, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备健康度 health-v1 日快照归档';""",
    ),
    (
        "jac_vision_task",
        "db_schema/sql/vision.sql:12",
        """CREATE TABLE IF NOT EXISTS jac_vision_task (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id       VARCHAR(48)   NOT NULL COMMENT '任务编号 VT-YYYYMMDD-NNNN',
  status        VARCHAR(16)   NOT NULL DEFAULT 'queued' COMMENT 'queued/running/completed/partial/failed/cancelled',
  total         INT           NOT NULL DEFAULT 0 COMMENT '图片总数',
  done          INT           NOT NULL DEFAULT 0 COMMENT '已处理数',
  ok_count      INT           NOT NULL DEFAULT 0 COMMENT '判定 OK 数',
  ng_count      INT           NOT NULL DEFAULT 0 COMMENT '判定 NG 数',
  failed_count  INT           NOT NULL DEFAULT 0 COMMENT '失败数',
  threshold     DECIMAL(5,4)  NOT NULL DEFAULT 0.5000 COMMENT '置信度阈值',
  operator      VARCHAR(64)   NULL COMMENT '操作人',
  error         VARCHAR(512)  NULL COMMENT '任务级错误信息',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at    DATETIME(3)   NULL,
  finished_at   DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_task_uk_task_id (task_id),
  KEY jac_vision_task_idx_status (status),
  KEY jac_vision_task_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测批量任务';""",
    ),
    (
        "jac_vision_image",
        "db_schema/sql/vision.sql:34",
        """CREATE TABLE IF NOT EXISTS jac_vision_image (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  image_id        VARCHAR(48)   NOT NULL COMMENT '图片记录编号',
  task_id         VARCHAR(48)   NOT NULL COMMENT '所属任务编号',
  seq             INT           NOT NULL DEFAULT 0 COMMENT '任务内序号',
  filename        VARCHAR(255)  NOT NULL COMMENT '原始文件名',
  stored_path     VARCHAR(512)  NOT NULL COMMENT '原图相对项目根路径',
  annotated_path  VARCHAR(512)  NULL COMMENT '标注图相对项目根路径',
  annotated_error VARCHAR(512)  NULL COMMENT '标注图生成失败原因',
  sha256          CHAR(64)      NULL COMMENT '原图 SHA-256',
  bytes           BIGINT        NOT NULL DEFAULT 0 COMMENT '文件字节数',
  width           INT           NULL COMMENT '图片宽',
  height          INT           NULL COMMENT '图片高',
  status          VARCHAR(16)   NOT NULL DEFAULT 'queued' COMMENT 'queued/running/success/failed',
  verdict         VARCHAR(8)    NULL COMMENT 'OK / NG',
  boxes_json      JSON          NULL COMMENT '检测框列表',
  box_count       INT           NOT NULL DEFAULT 0 COMMENT '检测框数',
  max_score       DECIMAL(6,4)  NULL COMMENT '最高置信度',
  labels          VARCHAR(512)  NULL COMMENT '标签 CSV',
  cost_ms         INT           NULL COMMENT '推理耗时毫秒',
  error           VARCHAR(512)  NULL COMMENT '单图错误信息',
  created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  finished_at     DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_image_uk_image_id (image_id),
  KEY jac_vision_image_idx_task (task_id, seq),
  KEY jac_vision_image_idx_status (status),
  KEY jac_vision_image_idx_verdict (verdict)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测单图结果';""",
    ),
    (
        "jac_vision_sample",
        "db_schema/sql/vision.sql:62",
        """CREATE TABLE IF NOT EXISTS jac_vision_sample (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  sample_id        VARCHAR(48)   NOT NULL COMMENT '样本编号',
  sample_type      VARCHAR(8)    NOT NULL COMMENT 'normal / abnormal',
  label            VARCHAR(128)  NULL COMMENT '缺陷或类别标签',
  filename         VARCHAR(255)  NOT NULL COMMENT '原始文件名',
  stored_path      VARCHAR(512)  NOT NULL COMMENT '图片相对项目根路径',
  annotation_path  VARCHAR(512)  NULL COMMENT '标注文件相对项目根路径',
  annotation_json  JSON          NULL COMMENT '归一化后的标注框',
  box_count        INT           NOT NULL DEFAULT 0 COMMENT '标注框数',
  labels           VARCHAR(512)  NULL COMMENT '标签 CSV',
  sha256           CHAR(64)      NULL COMMENT '图片 SHA-256',
  bytes            BIGINT        NOT NULL DEFAULT 0 COMMENT '图片字节数',
  width            INT           NULL COMMENT '图片宽',
  height           INT           NULL COMMENT '图片高',
  batch_id         VARCHAR(48)   NULL COMMENT '上传批次号',
  source           VARCHAR(32)   NOT NULL DEFAULT 'upload' COMMENT '来源',
  remark           VARCHAR(512)  NULL COMMENT '备注',
  is_deleted       TINYINT       NOT NULL DEFAULT 0 COMMENT '1 = 软删',
  version          INT           NOT NULL DEFAULT 1 COMMENT '乐观版本号',
  created_by       VARCHAR(64)   NULL,
  updated_by       VARCHAR(64)   NULL,
  created_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  deleted_by       VARCHAR(64)   NULL,
  deleted_at       DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_sample_uk_sample_id (sample_id),
  KEY jac_vision_sample_idx_type_deleted (sample_type, is_deleted),
  KEY jac_vision_sample_idx_label (label),
  KEY jac_vision_sample_idx_batch (batch_id),
  KEY jac_vision_sample_idx_created (created_at),
  KEY jac_vision_sample_idx_sha256 (sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉异常检测训练样本';""",
    ),
    (
        "jac_vision_blob",
        "db_schema/sql/vision.sql:94",
        """CREATE TABLE IF NOT EXISTS jac_vision_blob (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  owner_type  VARCHAR(16)   NOT NULL COMMENT '归属类型：task_image / sample',
  owner_id    VARCHAR(48)   NOT NULL COMMENT '归属编号：image_id 或 sample_id',
  kind        VARCHAR(16)   NOT NULL COMMENT '内容类型：original/annotated/image/annotation',
  mime        VARCHAR(64)   NOT NULL DEFAULT 'application/octet-stream' COMMENT 'MIME 类型',
  bytes       BIGINT        NOT NULL DEFAULT 0 COMMENT '内容字节数',
  sha256      CHAR(64)      NULL COMMENT '内容 SHA-256',
  data        LONGBLOB      NOT NULL COMMENT '二进制内容（GaussDB 为 BYTEA）',
  created_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_vision_blob_uk_owner_kind (owner_type, owner_id, kind),
  KEY jac_vision_blob_idx_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测图片/附件二进制存储';""",
    ),
    (
        "jac_equipment_nonprod_window",
        "db_schema/sql/nonprod.sql:4",
        """CREATE TABLE IF NOT EXISTS jac_equipment_nonprod_window (
  id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
  scope                VARCHAR(16)  NOT NULL DEFAULT 'device' COMMENT 'device / area',
  equipment_id         VARCHAR(160) NOT NULL DEFAULT '' COMMENT '设备 uid；scope=area 时可为空',
  area_name            VARCHAR(128) NOT NULL DEFAULT '' COMMENT '区域名',
  line_name            VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '产线名',
  window_start_at      DATETIME(3)  NOT NULL,
  window_end_at        DATETIME(3)  NOT NULL,
  source               VARCHAR(16)  NOT NULL DEFAULT 'manual' COMMENT 'rule / manual / ai_candidate',
  reason_code          VARCHAR(32)  NOT NULL DEFAULT 'non_production' COMMENT 'planned_stop / maintenance / non_production / other',
  confidence           DECIMAL(5,4) NULL COMMENT '置信度 0-1（规则/特征评分）',
  features_json        JSON         NULL COMMENT '结构化特征证据（名称/取值/阈值/贡献）',
  evidence_json        JSON         NULL COMMENT '原始证据快照',
  status               VARCHAR(16)  NOT NULL DEFAULT 'open' COMMENT 'open / confirmed / rejected / expired / revoked',
  model_version        VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '候选规则/模型版本',
  silence_id           BIGINT       NULL COMMENT '关联的 jac_area_silence.id（区域级确认时）',
  reviewed_by_uid      VARCHAR(64)  NULL,
  reviewed_by_name     VARCHAR(64)  NULL,
  reviewed_at          DATETIME(3)  NULL,
  created_at           DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at           DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_equipment_nonprod_window_uk_window (scope, equipment_id, window_start_at, window_end_at, source),
  KEY jac_equipment_nonprod_window_idx_status_start (status, window_start_at),
  KEY jac_equipment_nonprod_window_idx_equip_status (equipment_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备级/区域级非生产时段窗口（规则兜底、AI候选与人工确认）';""",
    ),
    (
        "jac_production_calendar_override",
        "db_schema/sql/nonprod.sql:31",
        """CREATE TABLE IF NOT EXISTS jac_production_calendar_override (
  id                   BIGINT AUTO_INCREMENT PRIMARY KEY,
  day                  DATE          NOT NULL COMMENT '业务日期（Asia/Shanghai 自然日）',
  scope                VARCHAR(16)   NOT NULL DEFAULT 'global' COMMENT 'global / line / area / device',
  target_key           VARCHAR(160)  NOT NULL DEFAULT '*' COMMENT '规范化目标：* / line_name / area_name / equipment_id',
  line_name            VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '产线名（scope=line 时必填）',
  area_name            VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '区域名（scope=area 时必填）',
  equipment_id         VARCHAR(160)  NOT NULL DEFAULT '' COMMENT '设备 uid（scope=device 时必填）',
  production_day       TINYINT       NOT NULL DEFAULT 1 COMMENT '1=生产日，0=非生产日',
  reason_code          VARCHAR(32)   NOT NULL DEFAULT 'manual_adjust' COMMENT 'planned_stop / maintenance / manual_adjust / production / other',
  note                 VARCHAR(500)  NULL,
  status               VARCHAR(16)   NOT NULL DEFAULT 'active' COMMENT 'active / revoked',
  source               VARCHAR(16)   NOT NULL DEFAULT 'manual',
  request_id           VARCHAR(80)   NULL,
  created_by_uid       VARCHAR(64)   NULL,
  created_by_name      VARCHAR(64)   NULL,
  updated_by_uid       VARCHAR(64)   NULL,
  updated_by_name      VARCHAR(64)   NULL,
  created_at           DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at           DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  revoked_by_uid       VARCHAR(64)   NULL,
  revoked_by_name      VARCHAR(64)   NULL,
  revoked_at           DATETIME(3)   NULL,
  revoke_reason        VARCHAR(300)  NULL,
  UNIQUE KEY jac_production_calendar_override_uk_day_scope_target (day, scope, target_key),
  KEY jac_production_calendar_override_idx_day_status (day, status),
  KEY jac_production_calendar_override_idx_scope_target_status (scope, target_key, status),
  KEY jac_production_calendar_override_idx_request (request_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='生产日历手动覆盖（按日指定生产日/非生产日，支持全厂/产线/区域/设备）';""",
    ),
    (
        "jac_warning_ticket",
        "db_schema/sql/warning.sql:12",
        """CREATE TABLE IF NOT EXISTS jac_warning_ticket (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_no         VARCHAR(32)   NOT NULL COMMENT '预警工单号',
  alarm_id          VARCHAR(64)   NOT NULL COMMENT '来源检测信号 ID',
  alarm_fingerprint CHAR(40)      NOT NULL DEFAULT '' COMMENT '来源信号指纹',
  kind              VARCHAR(24)   NOT NULL DEFAULT '' COMMENT '信号类型',
  level             VARCHAR(8)    NOT NULL DEFAULT '预警' COMMENT '红灯 / 判异 / 预警',
  source            VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '来源文案',
  title             VARCHAR(255)  NOT NULL DEFAULT '',
  detail            VARCHAR(1024) NOT NULL DEFAULT '',
  rule_code         VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name         VARCHAR(64)   NOT NULL DEFAULT '',
  device_code       VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '设备号 / 点位设备',
  device_name       VARCHAR(128)  NOT NULL DEFAULT '',
  area_name         VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '区域快照',
  entity            VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '测点实体',
  point_key         VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '点位键',
  param             VARCHAR(64)   NOT NULL DEFAULT '',
  metric            VARCHAR(64)   NOT NULL DEFAULT '',
  value             DECIMAL(16,4) NULL,
  threshold         DECIMAL(16,4) NULL,
  occurred_at       DATETIME(3)   NULL COMMENT '发生时间',
  window_start_at   DATETIME(3)   NULL COMMENT '异常时段开始',
  window_end_at     DATETIME(3)   NULL COMMENT '异常时段结束',
  signal_recovered_at DATETIME(3) NULL COMMENT '信号恢复时间（不代表工单闭环）',
  status            VARCHAR(16)   NOT NULL DEFAULT '待处理' COMMENT '待处理 / 处理中 / 已派单 / 已闭环',
  assignee_uid      VARCHAR(64)   NULL COMMENT '处理人稳定 UID',
  assignee_name     VARCHAR(64)   NULL COMMENT '处理人姓名快照',
  assignee_dept     VARCHAR(64)   NULL COMMENT '主责人部门快照',
  assign_source     VARCHAR(24)   NOT NULL DEFAULT 'legacy' COMMENT 'claim/dispatch_manual/dispatch_recommended/reassign/returned/legacy',
  owner_rule_id     BIGINT        NULL COMMENT '推荐命中的责任人规则 ID',
  backup_assignee_uid  VARCHAR(64) NULL COMMENT '备份责任人 UID',
  backup_assignee_name VARCHAR(64) NULL COMMENT '备份责任人姓名快照',
  claimed_at        DATETIME(3)   NULL,
  handle_due_at     DATETIME(3)   NULL COMMENT '处理时限；超时自动退回',
  return_count      INT           NOT NULL DEFAULT 0 COMMENT '超时退回次数',
  last_return_at    DATETIME(3)   NULL,
  rw_no             VARCHAR(32)   NULL COMMENT '关联整改工单号',
  dispatched_by     VARCHAR(64)   NULL,
  dispatched_at     DATETIME(3)   NULL,
  close_type        VARCHAR(16)   NULL COMMENT '已处置 / 误报',
  close_reason_code VARCHAR(64)   NULL,
  close_note        VARCHAR(1024) NULL,
  closed_by_uid     VARCHAR(64)   NULL,
  closed_by_name    VARCHAR(64)   NULL,
  closed_at         DATETIME(3)   NULL,
  is_legacy         TINYINT       NOT NULL DEFAULT 0 COMMENT '历史回填数据',
  suppressed_silence_id BIGINT    NULL COMMENT '区域静默抑制来源',
  suppressed_at     DATETIME(3)   NULL,
  payload           JSON          NULL COMMENT '证据与原始信号快照',
  version           INT           NOT NULL DEFAULT 1 COMMENT '乐观锁版本号',
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_warning_ticket_uk_no (ticket_no),
  UNIQUE KEY jac_warning_ticket_uk_alarm (alarm_id),
  KEY jac_warning_ticket_idx_due (status, handle_due_at),
  KEY jac_warning_ticket_idx_area (area_name, status),
  KEY jac_warning_ticket_idx_assignee (assignee_uid, status),
  KEY jac_warning_ticket_idx_device (device_code, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单（人工处置唯一写模型）';""",
    ),
    (
        "jac_warning_action",
        "db_schema/sql/warning.sql:73",
        """CREATE TABLE IF NOT EXISTS jac_warning_action (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_id          BIGINT        NOT NULL,
  action             VARCHAR(24)   NOT NULL COMMENT 'created/confirmed/dispatched/closed/reopened/returned/reassigned/suppressed/unsuppressed',
  from_status        VARCHAR(16)   NOT NULL DEFAULT '',
  to_status          VARCHAR(16)   NOT NULL DEFAULT '',
  actor_uid          VARCHAR(64)   NULL,
  actor_name         VARCHAR(64)   NULL,
  at                 DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  reason_code        VARCHAR(64)   NULL,
  note               VARCHAR(1024) NULL,
  request_id         VARCHAR(80)   NOT NULL COMMENT '幂等键',
  related_action_id  BIGINT        NULL COMMENT '回撤指向原闭环动作',
  voided_by_action_id BIGINT       NULL COMMENT '闭环被哪次回撤作废',
  snapshot           JSON          NULL,
  UNIQUE KEY jac_warning_action_uk_request (ticket_id, request_id),
  KEY jac_warning_action_idx_ticket_at (ticket_id, at),
  KEY jac_warning_action_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单操作流水（只追加）';""",
    ),
    (
        "jac_warning_owner_rule",
        "db_schema/sql/warning.sql:93",
        """CREATE TABLE IF NOT EXISTS jac_warning_owner_rule (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  rule_name         VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '规则名称',
  area_name         VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '匹配区域；空串不限',
  device_code       VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '匹配设备；空串不限',
  kind              VARCHAR(24)   NOT NULL DEFAULT '' COMMENT '匹配异常类型；空串不限',
  level             VARCHAR(8)    NOT NULL DEFAULT '' COMMENT '匹配等级；空串不限',
  primary_uid       VARCHAR(64)   NOT NULL COMMENT '推荐主责人 UID',
  backup_uid        VARCHAR(64)   NULL COMMENT '推荐备份人 UID',
  escalation_group  VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '升级组键',
  priority          INT           NOT NULL DEFAULT 0 COMMENT '同层级优先级，大者优先',
  enabled           TINYINT       NOT NULL DEFAULT 1 COMMENT '是否启用',
  effective_from    DATETIME(3)   NULL COMMENT '生效开始时间',
  effective_to      DATETIME(3)   NULL COMMENT '生效结束时间',
  version           INT           NOT NULL DEFAULT 1 COMMENT '乐观锁版本号',
  created_by_uid    VARCHAR(64)   NULL,
  created_by_name   VARCHAR(64)   NULL,
  updated_by_uid    VARCHAR(64)   NULL,
  updated_by_name   VARCHAR(64)   NULL,
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  KEY jac_warning_owner_rule_idx_scope (enabled, area_name, device_code, kind, level),
  KEY jac_warning_owner_rule_idx_priority (priority)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单责任人推荐规则（只推荐不自动派单）';""",
    ),
    (
        "jac_area_silence",
        "db_schema/sql/warning.sql:118",
        """CREATE TABLE IF NOT EXISTS jac_area_silence (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  domain            VARCHAR(16)   NOT NULL DEFAULT 'paint' COMMENT 'paint / tightening',
  area_name         VARCHAR(128)  NOT NULL COMMENT '设备台账区域名',
  start_at          DATETIME(3)   NOT NULL,
  end_at            DATETIME(3)   NOT NULL,
  reason_code       VARCHAR(32)   NOT NULL DEFAULT '' COMMENT 'planned_stop/maintenance/model_change/other',
  note              VARCHAR(1024) NULL,
  source            VARCHAR(16)   NOT NULL DEFAULT 'manual' COMMENT 'manual / ai_candidate',
  status            VARCHAR(16)   NOT NULL DEFAULT 'active' COMMENT 'active / revoked / expired',
  created_by_uid    VARCHAR(64)   NULL,
  created_by_name   VARCHAR(64)   NULL,
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  revoked_by_uid    VARCHAR(64)   NULL,
  revoked_by_name   VARCHAR(64)   NULL,
  revoked_at        DATETIME(3)   NULL,
  restore_suppressed TINYINT      NOT NULL DEFAULT 0,
  request_id        VARCHAR(80)   NOT NULL,
  UNIQUE KEY jac_area_silence_uk_request (request_id),
  KEY jac_area_silence_idx_area (area_name, status, start_at, end_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='区域不生产静默窗口';""",
    ),
    (
        "jac_tightening_warning_ticket",
        "db_schema/sql/warning_domains.sql:8",
        """CREATE TABLE IF NOT EXISTS jac_tightening_warning_ticket (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_no         VARCHAR(32)   NOT NULL COMMENT '预警工单号',
  alarm_id          VARCHAR(64)   NOT NULL COMMENT '来源检测信号 ID',
  alarm_fingerprint CHAR(40)      NOT NULL DEFAULT '' COMMENT '来源信号指纹',
  kind              VARCHAR(24)   NOT NULL DEFAULT '' COMMENT '信号类型',
  level             VARCHAR(8)    NOT NULL DEFAULT '预警' COMMENT '红灯 / 判异 / 预警',
  source            VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '来源文案',
  title             VARCHAR(255)  NOT NULL DEFAULT '',
  detail            VARCHAR(1024) NOT NULL DEFAULT '',
  rule_code         VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name         VARCHAR(64)   NOT NULL DEFAULT '',
  device_code       VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '设备号 / 点位设备',
  device_name       VARCHAR(128)  NOT NULL DEFAULT '',
  area_name         VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '区域快照',
  entity            VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '测点实体',
  point_key         VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '点位键',
  param             VARCHAR(64)   NOT NULL DEFAULT '',
  metric            VARCHAR(64)   NOT NULL DEFAULT '',
  value             DECIMAL(16,4) NULL,
  threshold         DECIMAL(16,4) NULL,
  occurred_at       DATETIME(3)   NULL COMMENT '发生时间',
  window_start_at   DATETIME(3)   NULL COMMENT '异常时段开始',
  window_end_at     DATETIME(3)   NULL COMMENT '异常时段结束',
  signal_recovered_at DATETIME(3) NULL COMMENT '信号恢复时间',
  status            VARCHAR(16)   NOT NULL DEFAULT '待处理' COMMENT '待处理 / 处理中 / 已派单 / 已闭环',
  assignee_uid      VARCHAR(64)   NULL COMMENT '处理人稳定 UID',
  assignee_name     VARCHAR(64)   NULL COMMENT '处理人姓名快照',
  assignee_dept     VARCHAR(64)   NULL COMMENT '主责人部门快照',
  assign_source     VARCHAR(24)   NOT NULL DEFAULT 'legacy' COMMENT '责任人来源',
  owner_rule_id     BIGINT        NULL COMMENT '推荐命中的责任人规则 ID',
  backup_assignee_uid  VARCHAR(64) NULL COMMENT '备份责任人 UID',
  backup_assignee_name VARCHAR(64) NULL COMMENT '备份责任人姓名快照',
  claimed_at        DATETIME(3)   NULL,
  handle_due_at     DATETIME(3)   NULL COMMENT '处理时限',
  return_count      INT           NOT NULL DEFAULT 0 COMMENT '超时退回次数',
  last_return_at    DATETIME(3)   NULL,
  rw_no             VARCHAR(32)   NULL COMMENT '关联整改工单号',
  dispatched_by     VARCHAR(64)   NULL,
  dispatched_at     DATETIME(3)   NULL,
  close_type        VARCHAR(16)   NULL COMMENT '已处置 / 误报',
  close_reason_code VARCHAR(64)   NULL,
  close_note        VARCHAR(1024) NULL,
  closed_by_uid     VARCHAR(64)   NULL,
  closed_by_name    VARCHAR(64)   NULL,
  closed_at         DATETIME(3)   NULL,
  is_legacy         TINYINT       NOT NULL DEFAULT 0 COMMENT '历史回填数据',
  suppressed_silence_id BIGINT    NULL,
  suppressed_at     DATETIME(3)   NULL,
  payload           JSON          NULL COMMENT '证据与原始信号快照',
  version           INT           NOT NULL DEFAULT 1 COMMENT '乐观锁版本号',
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_tightening_warning_ticket_uk_no (ticket_no),
  UNIQUE KEY jac_tightening_warning_ticket_uk_alarm (alarm_id),
  KEY jac_tightening_warning_ticket_idx_due (status, handle_due_at),
  KEY jac_tightening_warning_ticket_idx_area (area_name, status),
  KEY jac_tightening_warning_ticket_idx_assignee (assignee_uid, status),
  KEY jac_tightening_warning_ticket_idx_device (device_code, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='车门拧紧判异预警工单';""",
    ),
    (
        "jac_tightening_warning_action",
        "db_schema/sql/warning_domains.sql:69",
        """CREATE TABLE IF NOT EXISTS jac_tightening_warning_action (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_id          BIGINT        NOT NULL,
  action             VARCHAR(24)   NOT NULL,
  from_status        VARCHAR(16)   NOT NULL DEFAULT '',
  to_status          VARCHAR(16)   NOT NULL DEFAULT '',
  actor_uid          VARCHAR(64)   NULL,
  actor_name         VARCHAR(64)   NULL,
  at                 DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  reason_code        VARCHAR(64)   NULL,
  note               VARCHAR(1024) NULL,
  request_id         VARCHAR(80)   NOT NULL,
  related_action_id  BIGINT        NULL,
  voided_by_action_id BIGINT       NULL,
  snapshot           JSON          NULL,
  UNIQUE KEY jac_tightening_warning_action_uk_request (ticket_id, request_id),
  KEY jac_tightening_warning_action_idx_ticket_at (ticket_id, at),
  KEY jac_tightening_warning_action_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='车门拧紧预警工单操作流水';""",
    ),
    (
        "jac_supplier_warning_ticket",
        "db_schema/sql/warning_domains.sql:89",
        """CREATE TABLE IF NOT EXISTS jac_supplier_warning_ticket (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_no         VARCHAR(32)   NOT NULL COMMENT '预警工单号',
  alarm_id          VARCHAR(64)   NOT NULL COMMENT '来源检测信号 ID',
  alarm_fingerprint CHAR(40)      NOT NULL DEFAULT '' COMMENT '来源信号指纹',
  kind              VARCHAR(24)   NOT NULL DEFAULT '' COMMENT '信号类型',
  level             VARCHAR(8)    NOT NULL DEFAULT '预警' COMMENT '红灯 / 判异 / 预警',
  source            VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '来源文案',
  title             VARCHAR(255)  NOT NULL DEFAULT '',
  detail            VARCHAR(1024) NOT NULL DEFAULT '',
  rule_code         VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name         VARCHAR(64)   NOT NULL DEFAULT '',
  device_code       VARCHAR(128)  NOT NULL DEFAULT '',
  device_name       VARCHAR(128)  NOT NULL DEFAULT '',
  area_name         VARCHAR(128)  NOT NULL DEFAULT '',
  entity            VARCHAR(128)  NOT NULL DEFAULT '',
  point_key         VARCHAR(128)  NOT NULL DEFAULT '',
  param             VARCHAR(64)   NOT NULL DEFAULT '',
  metric            VARCHAR(64)   NOT NULL DEFAULT '',
  value             DECIMAL(16,4) NULL,
  threshold         DECIMAL(16,4) NULL,
  occurred_at       DATETIME(3)   NULL,
  window_start_at   DATETIME(3)   NULL,
  window_end_at     DATETIME(3)   NULL,
  signal_recovered_at DATETIME(3) NULL,
  status            VARCHAR(16)   NOT NULL DEFAULT '待处理',
  assignee_uid      VARCHAR(64)   NULL,
  assignee_name     VARCHAR(64)   NULL,
  assignee_dept     VARCHAR(64)   NULL,
  assign_source     VARCHAR(24)   NOT NULL DEFAULT 'legacy',
  owner_rule_id     BIGINT        NULL,
  backup_assignee_uid  VARCHAR(64) NULL,
  backup_assignee_name VARCHAR(64) NULL,
  claimed_at        DATETIME(3)   NULL,
  handle_due_at     DATETIME(3)   NULL,
  return_count      INT           NOT NULL DEFAULT 0,
  last_return_at    DATETIME(3)   NULL,
  rw_no             VARCHAR(32)   NULL,
  dispatched_by     VARCHAR(64)   NULL,
  dispatched_at     DATETIME(3)   NULL,
  close_type        VARCHAR(16)   NULL,
  close_reason_code VARCHAR(64)   NULL,
  close_note        VARCHAR(1024) NULL,
  closed_by_uid     VARCHAR(64)   NULL,
  closed_by_name    VARCHAR(64)   NULL,
  closed_at         DATETIME(3)   NULL,
  is_legacy         TINYINT       NOT NULL DEFAULT 0,
  suppressed_silence_id BIGINT    NULL,
  suppressed_at     DATETIME(3)   NULL,
  payload           JSON          NULL,
  version           INT           NOT NULL DEFAULT 1,
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_warning_ticket_uk_no (ticket_no),
  UNIQUE KEY jac_supplier_warning_ticket_uk_alarm (alarm_id),
  KEY jac_supplier_warning_ticket_idx_due (status, handle_due_at),
  KEY jac_supplier_warning_ticket_idx_area (area_name, status),
  KEY jac_supplier_warning_ticket_idx_assignee (assignee_uid, status),
  KEY jac_supplier_warning_ticket_idx_device (device_code, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商质量预警工单';""",
    ),
    (
        "jac_supplier_warning_action",
        "db_schema/sql/warning_domains.sql:150",
        """CREATE TABLE IF NOT EXISTS jac_supplier_warning_action (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_id          BIGINT        NOT NULL,
  action             VARCHAR(24)   NOT NULL,
  from_status        VARCHAR(16)   NOT NULL DEFAULT '',
  to_status          VARCHAR(16)   NOT NULL DEFAULT '',
  actor_uid          VARCHAR(64)   NULL,
  actor_name         VARCHAR(64)   NULL,
  at                 DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  reason_code        VARCHAR(64)   NULL,
  note               VARCHAR(1024) NULL,
  request_id         VARCHAR(80)   NOT NULL,
  related_action_id  BIGINT        NULL,
  voided_by_action_id BIGINT       NULL,
  snapshot           JSON          NULL,
  UNIQUE KEY jac_supplier_warning_action_uk_request (ticket_id, request_id),
  KEY jac_supplier_warning_action_idx_ticket_at (ticket_id, at),
  KEY jac_supplier_warning_action_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商质量预警工单操作流水';""",
    ),
    (
        "jac_rectify_warning_ticket",
        "db_schema/sql/warning_domains.sql:170",
        """CREATE TABLE IF NOT EXISTS jac_rectify_warning_ticket (
  id                BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_no         VARCHAR(32)   NOT NULL COMMENT '预警工单号',
  alarm_id          VARCHAR(64)   NOT NULL COMMENT '来源检测信号 ID',
  alarm_fingerprint CHAR(40)      NOT NULL DEFAULT '' COMMENT '来源信号指纹',
  kind              VARCHAR(24)   NOT NULL DEFAULT '' COMMENT '信号类型',
  level             VARCHAR(8)    NOT NULL DEFAULT '预警' COMMENT '红灯 / 判异 / 预警',
  source            VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '来源文案',
  title             VARCHAR(255)  NOT NULL DEFAULT '',
  detail            VARCHAR(1024) NOT NULL DEFAULT '',
  rule_code         VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name         VARCHAR(64)   NOT NULL DEFAULT '',
  device_code       VARCHAR(128)  NOT NULL DEFAULT '',
  device_name       VARCHAR(128)  NOT NULL DEFAULT '',
  area_name         VARCHAR(128)  NOT NULL DEFAULT '',
  entity            VARCHAR(128)  NOT NULL DEFAULT '',
  point_key         VARCHAR(128)  NOT NULL DEFAULT '',
  param             VARCHAR(64)   NOT NULL DEFAULT '',
  metric            VARCHAR(64)   NOT NULL DEFAULT '',
  value             DECIMAL(16,4) NULL,
  threshold         DECIMAL(16,4) NULL,
  occurred_at       DATETIME(3)   NULL,
  window_start_at   DATETIME(3)   NULL,
  window_end_at     DATETIME(3)   NULL,
  signal_recovered_at DATETIME(3) NULL,
  status            VARCHAR(16)   NOT NULL DEFAULT '待处理',
  assignee_uid      VARCHAR(64)   NULL,
  assignee_name     VARCHAR(64)   NULL,
  assignee_dept     VARCHAR(64)   NULL,
  assign_source     VARCHAR(24)   NOT NULL DEFAULT 'legacy',
  owner_rule_id     BIGINT        NULL,
  backup_assignee_uid  VARCHAR(64) NULL,
  backup_assignee_name VARCHAR(64) NULL,
  claimed_at        DATETIME(3)   NULL,
  handle_due_at     DATETIME(3)   NULL,
  return_count      INT           NOT NULL DEFAULT 0,
  last_return_at    DATETIME(3)   NULL,
  rw_no             VARCHAR(32)   NULL,
  dispatched_by     VARCHAR(64)   NULL,
  dispatched_at     DATETIME(3)   NULL,
  close_type        VARCHAR(16)   NULL,
  close_reason_code VARCHAR(64)   NULL,
  close_note        VARCHAR(1024) NULL,
  closed_by_uid     VARCHAR(64)   NULL,
  closed_by_name    VARCHAR(64)   NULL,
  closed_at         DATETIME(3)   NULL,
  is_legacy         TINYINT       NOT NULL DEFAULT 0,
  suppressed_silence_id BIGINT    NULL,
  suppressed_at     DATETIME(3)   NULL,
  payload           JSON          NULL,
  version           INT           NOT NULL DEFAULT 1,
  created_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_rectify_warning_ticket_uk_no (ticket_no),
  UNIQUE KEY jac_rectify_warning_ticket_uk_alarm (alarm_id),
  KEY jac_rectify_warning_ticket_idx_due (status, handle_due_at),
  KEY jac_rectify_warning_ticket_idx_area (area_name, status),
  KEY jac_rectify_warning_ticket_idx_assignee (assignee_uid, status),
  KEY jac_rectify_warning_ticket_idx_device (device_code, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='整改超期预警工单';""",
    ),
    (
        "jac_rectify_warning_action",
        "db_schema/sql/warning_domains.sql:231",
        """CREATE TABLE IF NOT EXISTS jac_rectify_warning_action (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  ticket_id          BIGINT        NOT NULL,
  action             VARCHAR(24)   NOT NULL,
  from_status        VARCHAR(16)   NOT NULL DEFAULT '',
  to_status          VARCHAR(16)   NOT NULL DEFAULT '',
  actor_uid          VARCHAR(64)   NULL,
  actor_name         VARCHAR(64)   NULL,
  at                 DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  reason_code        VARCHAR(64)   NULL,
  note               VARCHAR(1024) NULL,
  request_id         VARCHAR(80)   NOT NULL,
  related_action_id  BIGINT        NULL,
  voided_by_action_id BIGINT       NULL,
  snapshot           JSON          NULL,
  UNIQUE KEY jac_rectify_warning_action_uk_request (ticket_id, request_id),
  KEY jac_rectify_warning_action_idx_ticket_at (ticket_id, at),
  KEY jac_rectify_warning_action_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='整改超期预警工单操作流水';""",
    ),
    (
        "jac_tightening_identity_snapshot",
        "db_schema/sql/tightening.sql:10",
        """CREATE TABLE IF NOT EXISTS jac_tightening_identity_snapshot (
  serial          VARCHAR(64)   NOT NULL COMMENT 'ACDC.Tool.SerialNumber',
  tool_id         BIGINT        NULL,
  tool_identifier VARCHAR(255)  NOT NULL DEFAULT '',
  tool_name       VARCHAR(255)  NOT NULL DEFAULT '',
  max_torque      DECIMAL(14,4) NULL,
  unit_id         BIGINT        NULL COMMENT '该枪最近一次结果所在控制器',
  unit_name       VARCHAR(128)  NOT NULL DEFAULT '',
  ip              VARCHAR(64)   NOT NULL DEFAULT '',
  last_result_ts  DATETIME(3)   NULL,
  updated_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (serial)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧枪身份快照（IP/控制器/额定扭矩）';""",
    ),
    (
        "jac_tightening_sync_state",
        "db_schema/sql/tightening.sql:24",
        """CREATE TABLE IF NOT EXISTS jac_tightening_sync_state (
  name             VARCHAR(32) NOT NULL,
  lease_until      DATETIME(3) NULL,
  last_started_at  DATETIME(3) NULL,
  last_finished_at DATETIME(3) NULL,
  last_result      VARCHAR(512) NULL,
  updated_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧快照同步租约';""",
    ),
    (
        "jac_tightening_result_snapshot",
        "db_schema/sql/tightening.sql:35",
        """CREATE TABLE IF NOT EXISTS jac_tightening_result_snapshot (
  result_id           BIGINT        NOT NULL COMMENT 'ACDC.Result.ID',
  serial              VARCHAR(64)   NOT NULL,
  result_ts           DATETIME(3)   NOT NULL,
  torque              DECIMAL(14,4) NULL,
  angle               DECIMAL(14,4) NULL,
  rundown             DECIMAL(14,4) NULL,
  status_const        VARCHAR(64)   NOT NULL DEFAULT '',
  unit_id             BIGINT        NULL,
  unit_name           VARCHAR(128)  NOT NULL DEFAULT '',
  ip                  VARCHAR(64)   NOT NULL DEFAULT '',
  job_result_id       BIGINT        NULL,
  job_no              VARCHAR(128)  NOT NULL DEFAULT '',
  job_sequence        BIGINT        NULL,
  job_start_at        DATETIME(3)   NULL,
  program_id          BIGINT        NULL,
  program_identifier  VARCHAR(255)  NOT NULL DEFAULT '',
  program_name        VARCHAR(255)  NOT NULL DEFAULT '',
  program_number      VARCHAR(64)   NOT NULL DEFAULT '',
  bolt_number         INT           NULL,
  bolt_name           VARCHAR(128)  NOT NULL DEFAULT '',
  position_name       VARCHAR(128)  NOT NULL DEFAULT '',
  synced_at           DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (result_id),
  KEY jac_tightening_result_snapshot_idx_serial_ts (serial, result_ts),
  KEY jac_tightening_result_snapshot_idx_ts (result_ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧结果本地增量快照（白名单工具）';""",
    ),
    (
        "jac_tightening_program_limit_snapshot",
        "db_schema/sql/tightening.sql:63",
        """CREATE TABLE IF NOT EXISTS jac_tightening_program_limit_snapshot (
  program_id       BIGINT        NOT NULL,
  param_type_id    BIGINT        NOT NULL,
  limit_low        DECIMAL(14,4) NULL,
  limit_high       DECIMAL(14,4) NULL,
  param_value      DECIMAL(14,4) NULL,
  synced_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (program_id, param_type_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧程序规格限快照';""",
    ),
    (
        "jac_tightening_query_audit",
        "db_schema/sql/tightening.sql:73",
        """CREATE TABLE IF NOT EXISTS jac_tightening_query_audit (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  at           DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  caller       VARCHAR(64)   NOT NULL DEFAULT '',
  template     VARCHAR(64)   NOT NULL DEFAULT '',
  serial       VARCHAR(64)   NOT NULL DEFAULT '',
  window_start DATETIME(3)   NULL,
  window_end   DATETIME(3)   NULL,
  rows_returned INT          NOT NULL DEFAULT 0,
  elapsed_ms   INT           NOT NULL DEFAULT 0,
  outcome      VARCHAR(16)   NOT NULL DEFAULT 'ok' COMMENT 'ok / error / budget / circuit / cached',
  source       VARCHAR(16)   NOT NULL DEFAULT 'live' COMMENT 'live / snapshot',
  detail       VARCHAR(255)  NOT NULL DEFAULT '',
  KEY jac_tightening_query_audit_idx_at (at),
  KEY jac_tightening_query_audit_idx_outcome (outcome, at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ToolsNet 只读查询审计（评估读取频率）';""",
    ),
    (
        "jac_toolsnet_budget",
        "db_schema/sql/tightening.sql:90",
        """CREATE TABLE IF NOT EXISTS jac_toolsnet_budget (
  minute_key VARCHAR(20) NOT NULL COMMENT 'YYYY-MM-DD HH:mm',
  used       INT         NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (minute_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ToolsNet 全局分钟查询预算（多进程共享）';""",
    ),
    (
        "jac_tightening_anomaly",
        "db_schema/sql/tightening.sql:97",
        """CREATE TABLE IF NOT EXISTS jac_tightening_anomaly (
  anomaly_id   VARCHAR(48)   NOT NULL,
  serial       VARCHAR(64)   NOT NULL,
  metric       VARCHAR(32)   NOT NULL DEFAULT '',
  rule_code    VARCHAR(32)   NOT NULL DEFAULT '',
  rule_name    VARCHAR(128)  NOT NULL DEFAULT '',
  level        VARCHAR(8)    NOT NULL DEFAULT '预警',
  status       VARCHAR(16)   NOT NULL DEFAULT 'active' COMMENT 'active / recovered',
  start_ts     DATETIME(3)   NULL,
  end_ts       DATETIME(3)   NULL,
  window_start DATETIME(3)   NULL,
  window_end   DATETIME(3)   NULL,
  peak_value   DECIMAL(14,4) NULL,
  threshold    DECIMAL(14,4) NULL,
  point_count  INT           NOT NULL DEFAULT 0,
  indices      JSON          NULL,
  job_nos      JSON          NULL,
  tool_snapshot JSON         NULL,
  dedupe_key   VARCHAR(160)  NOT NULL DEFAULT '',
  alarm_id     VARCHAR(64)   NULL,
  ticket_no    VARCHAR(32)   NULL,
  suppressed   TINYINT       NOT NULL DEFAULT 0,
  detected_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  recovered_at DATETIME(3)   NULL,
  created_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (anomaly_id),
  KEY jac_tightening_anomaly_idx_dedupe (dedupe_key),
  KEY jac_tightening_anomaly_idx_serial (serial, status, start_ts),
  KEY jac_tightening_anomaly_idx_ticket (ticket_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧异常事件（稳定异常 ID）';""",
    ),
    (
        "jac_tightening_correlation",
        "db_schema/sql/tightening.sql:129",
        """CREATE TABLE IF NOT EXISTS jac_tightening_correlation (
  corr_id     VARCHAR(48)  NOT NULL,
  anomaly_id  VARCHAR(48)  NOT NULL,
  case_id     VARCHAR(64)  NOT NULL,
  relation    VARCHAR(16)  NOT NULL DEFAULT 'suggested' COMMENT 'suggested / confirmed / rejected',
  confidence  DECIMAL(5,2) NULL,
  reason      VARCHAR(512) NULL,
  created_by  VARCHAR(64)  NULL,
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (corr_id),
  UNIQUE KEY jac_tightening_correlation_uk_pair (anomaly_id, case_id),
  KEY jac_tightening_correlation_idx_case (case_id),
  KEY jac_tightening_correlation_idx_anomaly (anomaly_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧异常与根因条目关联';""",
    ),
    (
        "jac_tightening_rootcause_analysis",
        "db_schema/sql/tightening.sql:145",
        """CREATE TABLE IF NOT EXISTS jac_tightening_rootcause_analysis (
  anomaly_id    VARCHAR(48)   NOT NULL,
  dedupe_key    VARCHAR(160)  NOT NULL DEFAULT '',
  serial        VARCHAR(64)   NOT NULL DEFAULT '',
  metric        VARCHAR(32)   NOT NULL DEFAULT '',
  rule_code     VARCHAR(32)   NOT NULL DEFAULT '',
  input_hash    VARCHAR(64)   NOT NULL DEFAULT '',
  snapshot_json MEDIUMTEXT    NULL COMMENT '判异快照（用于未落库异常或重试）',
  status        VARCHAR(16)   NOT NULL DEFAULT 'pending' COMMENT 'pending/running/ready/failed',
  result_json   LONGTEXT      NULL COMMENT '完整根因分析结果 JSON',
  llm_status    VARCHAR(16)   NOT NULL DEFAULT '' COMMENT 'ok/fallback',
  llm_error     VARCHAR(512)  NULL,
  model         VARCHAR(64)   NOT NULL DEFAULT '',
  attempts      INT           NOT NULL DEFAULT 0,
  next_retry_at DATETIME(3)   NULL,
  locked_by     VARCHAR(64)   NOT NULL DEFAULT '',
  locked_at     DATETIME(3)   NULL,
  started_at    DATETIME(3)   NULL,
  generated_at  DATETIME(3)   NULL,
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (anomaly_id),
  KEY jac_tightening_rootcause_analysis_idx_status (status, next_retry_at),
  KEY jac_tightening_rootcause_analysis_idx_serial (serial, status),
  KEY jac_tightening_rootcause_analysis_idx_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧判异根因分析异步队列与缓存结果';""",
    ),
    (
        "jac_notify_outbox",
        "db_schema/sql/tightening.sql:172",
        """CREATE TABLE IF NOT EXISTS jac_notify_outbox (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  dedupe_key    VARCHAR(191) NOT NULL,
  channel       VARCHAR(32)  NOT NULL COMMENT 'feishu_app / feishu_webhook / webhook',
  target        VARCHAR(128) NOT NULL DEFAULT '' COMMENT 'open_id / group / webhook key',
  target_name   VARCHAR(128) NOT NULL DEFAULT '',
  title         VARCHAR(255) NOT NULL DEFAULT '',
  body          TEXT         NULL,
  link_url      VARCHAR(512) NOT NULL DEFAULT '',
  payload       JSON         NULL,
  status        VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT 'pending/sending/sent/failed/dead/blocked/cancelled/unknown/skipped',
  attempts      INT          NOT NULL DEFAULT 0,
  next_retry_at DATETIME(3)  NULL,
  last_error    VARCHAR(512) NULL,
  biz_type      VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '业务类型，如 warning_ticket',
  biz_id        VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '业务对象 ID（工单号）',
  biz_version   INT          NOT NULL DEFAULT 0 COMMENT '业务版本快照',
  event         VARCHAR(40)  NOT NULL DEFAULT '' COMMENT '通知事件 code',
  recipient_uid VARCHAR(64)  NULL COMMENT '接收人用户 UID',
  recipient_role VARCHAR(24) NULL COMMENT 'primary/backup/old_owner/group',
  severity      VARCHAR(16)  NULL COMMENT 'warning/major/critical',
  template_code VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '渠道模板标识',
  expire_at     DATETIME(3)  NULL COMMENT '过期时间',
  coalesce_key  VARCHAR(191) NOT NULL DEFAULT '' COMMENT '聚合键',
  locked_by     VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '租约持有者',
  locked_at     DATETIME(3)  NULL COMMENT '租约时间',
  provider_msg_id VARCHAR(128) NOT NULL DEFAULT '' COMMENT '渠道消息 ID',
  fallback_from BIGINT       NULL COMMENT '降级来源任务 ID',
  cancel_reason VARCHAR(64)  NULL COMMENT '取消原因',
  cancelled_at  DATETIME(3)  NULL COMMENT '取消时间',
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  sent_at       DATETIME(3)  NULL,
  UNIQUE KEY jac_notify_outbox_uk_dedupe (dedupe_key),
  KEY jac_notify_outbox_idx_status (status, next_retry_at),
  KEY jac_notify_outbox_idx_biz (biz_type, biz_id),
  KEY jac_notify_outbox_idx_recipient (recipient_uid, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='通知持久化发件箱';""",
    ),
]

MES_DDL: list[tuple[str, str, str]] = [
    # (表名, 来源文件:行号, CREATE TABLE 语句原文)
    (
        "mes_material_bom",
        "poc_demo_data/sql/01_mysql_ddl.sql:20",
        """CREATE TABLE mes_material_bom (
  id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  material_no   VARCHAR(32)  NOT NULL                COMMENT '物料号，如 BOM-MQ-001',
  material_name VARCHAR(128) NOT NULL                COMMENT '物料名称',
  level_code    VARCHAR(8)   NOT NULL                COMMENT '层级：T1/T2/T3',
  parent_no     VARCHAR(32)  DEFAULT NULL            COMMENT '上级物料号（根节点为 NULL）',
  supplier_code VARCHAR(32)  DEFAULT NULL            COMMENT '供应商编码',
  supplier_name VARCHAR(128) DEFAULT NULL            COMMENT '供应商名称',
  usage_per_car DECIMAL(10,4) DEFAULT 1              COMMENT '单车用量',
  version       VARCHAR(16)  DEFAULT NULL            COMMENT 'BOM 版本',
  effective_date DATE        DEFAULT NULL            COMMENT '生效日期',
  PRIMARY KEY (id),
  UNIQUE KEY mes_material_bom_uk_material_no (material_no),
  KEY mes_material_bom_idx_parent (parent_no),
  KEY mes_material_bom_idx_supplier (supplier_code)
) ENGINE=InnoDB COMMENT='涂装物料BOM与多级供货关系（模拟）';""",
    ),
    (
        "mes_supplier",
        "poc_demo_data/sql/01_mysql_ddl.sql:41",
        """CREATE TABLE mes_supplier (
  supplier_code       VARCHAR(32)  NOT NULL COMMENT '供应商编码',
  supplier_name       VARCHAR(128) NOT NULL COMMENT '供应商全称',
  short_name          VARCHAR(64)  DEFAULT NULL COMMENT '简称',
  level_code          VARCHAR(8)   NOT NULL COMMENT '层级：T1/T2/T3',
  parent_supplier_code VARCHAR(32) DEFAULT NULL COMMENT '上级供应商',
  supply_cat          VARCHAR(64)  DEFAULT NULL COMMENT '供货类别：电泳漆/中涂漆/色漆/清漆/树脂/颜料/助剂/溶剂',
  material_scope      VARCHAR(255) DEFAULT NULL COMMENT '供货范围',
  is_critical         TINYINT      DEFAULT 0    COMMENT '是否关键供应商',
  location            VARCHAR(64)  DEFAULT NULL COMMENT '所在地',
  region              VARCHAR(32)  DEFAULT NULL COMMENT '区域',
  certification       VARCHAR(64)  DEFAULT NULL COMMENT '体系认证',
  cert_no             VARCHAR(64)  DEFAULT NULL COMMENT '证书编号',
  cert_expiry         DATE         DEFAULT NULL COMMENT '证书有效期',
  access_status       VARCHAR(16)  DEFAULT NULL COMMENT '准入状态',
  access_level        VARCHAR(16)  DEFAULT NULL COMMENT '准入级别',
  annual_score        DECIMAL(5,1) DEFAULT NULL COMMENT '年度评分',
  audit_score         DECIMAL(5,1) DEFAULT NULL COMMENT '最近审核得分',
  last_audit_date     DATE         DEFAULT NULL COMMENT '最近审核日期',
  cooperation_years   DECIMAL(4,1) DEFAULT NULL COMMENT '合作年限',
  employee_count      INT          DEFAULT NULL COMMENT '员工数',
  annual_capacity     VARCHAR(64)  DEFAULT NULL COMMENT '年产能',
  established_date    DATE         DEFAULT NULL COMMENT '成立日期',
  payment_terms       VARCHAR(64)  DEFAULT NULL COMMENT '账期',
  coop_status         VARCHAR(16)  DEFAULT NULL COMMENT '合作状态',
  credit_code         VARCHAR(64)  DEFAULT NULL COMMENT '统一社会信用代码',
  contact             VARCHAR(32)  DEFAULT NULL COMMENT '接口人',
  contact_phone       VARCHAR(32)  DEFAULT NULL COMMENT '联系电话',
  buyer               VARCHAR(32)  DEFAULT NULL COMMENT '采购员',
  sqe                 VARCHAR(32)  DEFAULT NULL COMMENT 'SQE',
  created_at          DATETIME     DEFAULT NULL COMMENT '创建时间',
  updated_at          DATETIME     DEFAULT NULL COMMENT '更新时间',
  PRIMARY KEY (supplier_code),
  KEY mes_supplier_idx_level (level_code),
  KEY mes_supplier_idx_cat (supply_cat)
) ENGINE=InnoDB COMMENT='涂装物料供应商主数据（模拟）';""",
    ),
    (
        "mes_supplier_material",
        "poc_demo_data/sql/01_mysql_ddl.sql:82",
        """CREATE TABLE mes_supplier_material (
  id                 BIGINT       NOT NULL AUTO_INCREMENT,
  supplier_code      VARCHAR(32)  NOT NULL COMMENT '供应商编码',
  material_no        VARCHAR(32)  NOT NULL COMMENT '物料号',
  material_name      VARCHAR(128) NOT NULL COMMENT '物料名称',
  part_category      VARCHAR(64)  DEFAULT NULL COMMENT '物料类别',
  criticality        VARCHAR(8)   DEFAULT NULL COMMENT '关键度 A/B/C',
  parent_material_no VARCHAR(32)  DEFAULT NULL COMMENT '上级物料号',
  share_pct          DECIMAL(5,2) DEFAULT NULL COMMENT '供货份额 %',
  annual_usage_qty   DECIMAL(14,2) DEFAULT NULL COMMENT '年用量',
  spec_no            VARCHAR(32)  DEFAULT NULL COMMENT '规格号',
  drawing_no         VARCHAR(32)  DEFAULT NULL COMMENT '图号',
  is_dual_source     TINYINT      DEFAULT 0 COMMENT '是否双源',
  sop_date           DATE         DEFAULT NULL COMMENT 'SOP 日期',
  eop_date           DATE         DEFAULT NULL COMMENT 'EOP 日期',
  PRIMARY KEY (id),
  UNIQUE KEY mes_supplier_material_uk_sup_mat (supplier_code, material_no),
  KEY mes_supplier_material_idx_material (material_no)
) ENGINE=InnoDB COMMENT='供货物料关系（模拟）';""",
    ),
    (
        "mes_supplier_metric_spec",
        "poc_demo_data/sql/01_mysql_ddl.sql:106",
        """CREATE TABLE mes_supplier_metric_spec (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  material_no   VARCHAR(32)  NOT NULL COMMENT '物料号',
  metric_code   VARCHAR(32)  NOT NULL COMMENT '特性代码：VISCOSITY/SOLID/FINENESS/...',
  metric_name   VARCHAR(64)  NOT NULL COMMENT '特性名称',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  chart_type    VARCHAR(16)  DEFAULT NULL COMMENT '控制图类型',
  lsl           DECIMAL(12,4) DEFAULT NULL COMMENT '规格下限',
  usl           DECIMAL(12,4) DEFAULT NULL COMMENT '规格上限',
  target        DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  criticality   VARCHAR(8)   DEFAULT NULL COMMENT '关键度',
  subgroup_n    INT          DEFAULT NULL COMMENT '子组大小',
  sampling_freq VARCHAR(32)  DEFAULT NULL COMMENT '抽样频次',
  valid_from    DATE         DEFAULT NULL,
  valid_to      DATE         DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY mes_supplier_metric_spec_uk_mat_metric (material_no, metric_code)
) ENGINE=InnoDB COMMENT='供应商过程特性规格（模拟）';""",
    ),
    (
        "mes_supplier_process_sample",
        "poc_demo_data/sql/01_mysql_ddl.sql:129",
        """CREATE TABLE mes_supplier_process_sample (
  sample_id    VARCHAR(32)  NOT NULL COMMENT '样本号',
  supplier_code VARCHAR(32) NOT NULL COMMENT '供应商编码',
  material_no  VARCHAR(32)  NOT NULL COMMENT '物料号',
  batch_no     VARCHAR(32)  DEFAULT NULL COMMENT '批次号',
  metric_code  VARCHAR(32)  NOT NULL COMMENT '特性代码',
  subgroup_no  INT          DEFAULT NULL COMMENT '子组号',
  sample_seq   INT          DEFAULT NULL COMMENT '样本序号',
  sample_value DECIMAL(12,4) DEFAULT NULL COMMENT '实测值',
  measured_at  DATETIME     DEFAULT NULL COMMENT '测量时间',
  equipment_id VARCHAR(128) DEFAULT NULL COMMENT '测量设备',
  operator     VARCHAR(32)  DEFAULT NULL COMMENT '测量员',
  remark       VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (sample_id),
  KEY mes_supplier_process_sample_idx_sup_metric (supplier_code, metric_code),
  KEY mes_supplier_process_sample_idx_measured (measured_at)
) ENGINE=InnoDB COMMENT='供应商过程实测值（模拟）';""",
    ),
    (
        "mes_supplier_delivery",
        "poc_demo_data/sql/01_mysql_ddl.sql:151",
        """CREATE TABLE mes_supplier_delivery (
  delivery_no    VARCHAR(32) NOT NULL COMMENT '交付单号',
  supplier_code  VARCHAR(32) NOT NULL COMMENT '供应商编码',
  material_no    VARCHAR(32) NOT NULL COMMENT '物料号',
  batch_no       VARCHAR(32) DEFAULT NULL COMMENT '批次号',
  order_no       VARCHAR(32) DEFAULT NULL COMMENT '订单号',
  order_qty      INT         DEFAULT NULL COMMENT '订单数量',
  received_qty   INT         DEFAULT NULL COMMENT '实收数量',
  promised_date  DATE        DEFAULT NULL COMMENT '承诺日期',
  actual_date    DATE        DEFAULT NULL COMMENT '实际日期',
  delay_days     INT         DEFAULT 0 COMMENT '延迟天数',
  shortage_qty   INT         DEFAULT 0 COMMENT '短缺数量',
  transport_mode VARCHAR(16) DEFAULT NULL COMMENT '运输方式',
  premium_freight DECIMAL(10,2) DEFAULT 0 COMMENT '加急运费',
  status         VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (delivery_no),
  KEY mes_supplier_delivery_idx_sup (supplier_code),
  KEY mes_supplier_delivery_idx_date (promised_date)
) ENGINE=InnoDB COMMENT='供应商交付记录（模拟）';""",
    ),
    (
        "mes_supplier_audit",
        "poc_demo_data/sql/01_mysql_ddl.sql:175",
        """CREATE TABLE mes_supplier_audit (
  audit_id      VARCHAR(32) NOT NULL COMMENT '审核编号',
  supplier_code VARCHAR(32) NOT NULL COMMENT '供应商编码',
  audit_type    VARCHAR(16) DEFAULT NULL COMMENT '审核类型',
  audit_standard VARCHAR(32) DEFAULT NULL COMMENT '审核标准',
  audit_date    DATE        DEFAULT NULL COMMENT '审核日期',
  auditor       VARCHAR(32) DEFAULT NULL COMMENT '审核员',
  score         DECIMAL(5,1) DEFAULT NULL COMMENT '得分',
  grade         VARCHAR(4)  DEFAULT NULL COMMENT '等级',
  major_nc      INT         DEFAULT 0 COMMENT '重大不符合项',
  minor_nc      INT         DEFAULT 0 COMMENT '一般不符合项',
  finding_desc  VARCHAR(512) DEFAULT NULL COMMENT '审核发现',
  conclusion    VARCHAR(32) DEFAULT NULL COMMENT '结论',
  corrective_due DATE       DEFAULT NULL COMMENT '纠正措施到期日',
  PRIMARY KEY (audit_id),
  KEY mes_supplier_audit_idx_sup_date (supplier_code, audit_date)
) ENGINE=InnoDB COMMENT='供应商审核记录（模拟）';""",
    ),
    (
        "mes_equipment",
        "poc_demo_data/sql/01_mysql_ddl.sql:197",
        """CREATE TABLE mes_equipment (
  equipment_id   VARCHAR(160) NOT NULL COMMENT '设备唯一键：区域/系统/设备（手册2.6）',
  device_code    VARCHAR(64)  NOT NULL COMMENT '设备码（可跨区域复用，不能单独作主键）',
  device_name    VARCHAR(128) DEFAULT NULL COMMENT '设备名称',
  area_code      VARCHAR(24)  DEFAULT NULL COMMENT '区域代码，如 SPMT02',
  area_name      VARCHAR(64)  DEFAULT NULL COMMENT '区域名称',
  system_code    VARCHAR(64)  DEFAULT NULL COMMENT '系统代码',
  system_kind    VARCHAR(16)  DEFAULT NULL COMMENT '系统类型：SUPPLY/EXHAUST/OVEN/PRETREAT/TREAT/PAINT/PROCESS',
  device_class   VARCHAR(16)  DEFAULT NULL COMMENT '设备类型：ASU/EAU/ARU/EA/EW/OE/PE/M12/M16/BWD/STATION',
  resource_type  VARCHAR(16)  DEFAULT NULL COMMENT '资源类型：设备/工位',
  line_name      VARCHAR(32)  DEFAULT NULL COMMENT '产线',
  model          VARCHAR(64)  DEFAULT NULL COMMENT '型号',
  measure_range  VARCHAR(64)  DEFAULT NULL COMMENT '量程',
  commission_date DATE        DEFAULT NULL COMMENT '投用日期',
  calib_cycle_days INT        DEFAULT NULL COMMENT '标定周期（天）',
  last_calib_date DATE        DEFAULT NULL COMMENT '最近标定日期',
  status         VARCHAR(16)  DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (equipment_id),
  KEY mes_equipment_idx_device_code (device_code),
  KEY mes_equipment_idx_area (area_code),
  KEY mes_equipment_idx_system (system_code),
  KEY mes_equipment_idx_class (device_class)
) ENGINE=InnoDB COMMENT='涂装设备台账（模拟）';""",
    ),
    (
        "mes_paint_process_spec",
        "poc_demo_data/sql/01_mysql_ddl.sql:225",
        """CREATE TABLE mes_paint_process_spec (
  point_id      VARCHAR(16)  NOT NULL COMMENT '参数点号，如 MQ-03',
  process_code  VARCHAR(8)   NOT NULL COMMENT '工序代码：PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS',
  process_name  VARCHAR(32)  NOT NULL COMMENT '工序名称',
  station_code  VARCHAR(32)  DEFAULT NULL COMMENT '工位代码',
  param_name    VARCHAR(64)  NOT NULL COMMENT '参数名称，如 色差ΔE',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  target_value  DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限 LSL',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限 USL',
  criticality   VARCHAR(4)   DEFAULT NULL COMMENT '关键度 A/B/C',
  nature        VARCHAR(8)   DEFAULT NULL COMMENT '指标性质：设计/建议/实测',
  standard_ref  VARCHAR(64)  DEFAULT NULL COMMENT '标准出处，如 手册9.5',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '责任设备/工位',
  remark        VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (point_id),
  KEY mes_paint_process_spec_idx_process (process_code),
  KEY mes_paint_process_spec_idx_station (station_code)
) ENGINE=InnoDB COMMENT='涂装工艺参数规格（模拟，阈值取自手册JH-PNT-STD-002）';""",
    ),
    (
        "mes_work_order",
        "poc_demo_data/sql/01_mysql_ddl.sql:249",
        """CREATE TABLE mes_work_order (
  order_no      VARCHAR(32) NOT NULL COMMENT '工单号',
  vehicle_model VARCHAR(32) DEFAULT NULL COMMENT '车型',
  plan_date     DATE        DEFAULT NULL COMMENT '计划日期',
  plan_qty      INT         DEFAULT NULL COMMENT '计划数量',
  shift         VARCHAR(4)  NOT NULL COMMENT '班次 A/B',
  line_name     VARCHAR(32) DEFAULT NULL COMMENT '产线',
  status        VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (order_no, shift),
  KEY mes_work_order_idx_date (plan_date)
) ENGINE=InnoDB COMMENT='涂装工单（模拟）';""",
    ),
    (
        "mes_vehicle",
        "poc_demo_data/sql/01_mysql_ddl.sql:265",
        """CREATE TABLE mes_vehicle (
  vin             VARCHAR(32) NOT NULL COMMENT 'VIN',
  order_no        VARCHAR(32) DEFAULT NULL COMMENT '工单号',
  vehicle_model   VARCHAR(32) DEFAULT NULL COMMENT '车型',
  config_name     VARCHAR(32) DEFAULT NULL COMMENT '配置',
  color           VARCHAR(32) DEFAULT NULL COMMENT '颜色',
  produce_date    DATE        DEFAULT NULL COMMENT '生产日期',
  shift           VARCHAR(4)  DEFAULT NULL COMMENT '班次',
  paint_start_time DATETIME   DEFAULT NULL COMMENT '涂装进线时间',
  paint_end_time  DATETIME    DEFAULT NULL COMMENT '涂装下线时间',
  vehicle_status  VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (vin),
  KEY mes_vehicle_idx_produce_date (produce_date),
  KEY mes_vehicle_idx_order (order_no)
) ENGINE=InnoDB COMMENT='车身主数据（模拟）';""",
    ),
    (
        "mes_paint_param_result",
        "poc_demo_data/sql/01_mysql_ddl.sql:285",
        """CREATE TABLE mes_paint_param_result (
  record_id     VARCHAR(32)  NOT NULL COMMENT '记录号',
  vin           VARCHAR(32)  NOT NULL COMMENT 'VIN',
  order_no      VARCHAR(32)  DEFAULT NULL COMMENT '工单号',
  process_code  VARCHAR(8)   NOT NULL COMMENT '工序代码',
  process_name  VARCHAR(32)  DEFAULT NULL COMMENT '工序名称',
  station_code  VARCHAR(32)  DEFAULT NULL COMMENT '工位代码',
  point_id      VARCHAR(16)  NOT NULL COMMENT '参数点号',
  param_name    VARCHAR(64)  DEFAULT NULL COMMENT '参数名称',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '责任设备/工位',
  ts            DATETIME     NOT NULL COMMENT '测量时间',
  measure_value DECIMAL(12,4) DEFAULT NULL COMMENT '实测值',
  target_value  DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限 LSL',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限 USL',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  status_code   VARCHAR(8)   NOT NULL COMMENT '判定 OK/NOK',
  error_code    VARCHAR(16)  DEFAULT NULL COMMENT '异常码 E-LOW/E-HIGH/E-DEV/E-MISS',
  sample_seq    INT          DEFAULT NULL COMMENT '工序内采样序号',
  operator_id   VARCHAR(32)  DEFAULT NULL COMMENT '操作员',
  shift         VARCHAR(4)   DEFAULT NULL COMMENT '班次',
  curve_id      VARCHAR(48)  DEFAULT NULL COMMENT '曲线号（抽样子集）',
  batch_no      VARCHAR(32)  DEFAULT NULL COMMENT '涂料批次',
  PRIMARY KEY (record_id),
  KEY mes_paint_param_result_idx_point_ts (point_id, ts),
  KEY mes_paint_param_result_idx_vin (vin),
  KEY mes_paint_param_result_idx_ts (ts),
  KEY mes_paint_param_result_idx_batch (batch_no),
  KEY mes_paint_param_result_idx_process (process_code),
  KEY mes_paint_param_result_idx_status (status_code)
) ENGINE=InnoDB COMMENT='涂装工艺参数测量结果（模拟，230048 行）';""",
    ),
    (
        "mes_paint_curve_feature",
        "poc_demo_data/sql/01_mysql_ddl.sql:321",
        """CREATE TABLE mes_paint_curve_feature (
  curve_id       VARCHAR(48) NOT NULL COMMENT '曲线号',
  record_id      VARCHAR(32) NOT NULL COMMENT '参数记录号',
  curve_type     VARCHAR(24) DEFAULT NULL COMMENT '曲线类型：OVEN_PMT/FILM_THICKNESS/VISCOSITY/PROCESS',
  pmt_peak_c     DECIMAL(10,3) DEFAULT NULL COMMENT 'PMT 峰值 ℃',
  pmt_soak_min   DECIMAL(10,3) DEFAULT NULL COMMENT '保温时间 min',
  heating_rate   DECIMAL(10,3) DEFAULT NULL COMMENT '升温速率 ℃/min',
  uniformity_c   DECIMAL(10,3) DEFAULT NULL COMMENT '炉温均匀性 ±℃',
  film_mean      DECIMAL(10,3) DEFAULT NULL COMMENT '膜厚均值 μm',
  film_range     DECIMAL(10,3) DEFAULT NULL COMMENT '膜厚极差 μm',
  duration_ms    BIGINT      DEFAULT NULL COMMENT '曲线时长 ms',
  scatter_6sigma DECIMAL(10,3) DEFAULT NULL COMMENT '6σ 散布',
  judge_result   VARCHAR(32) DEFAULT NULL COMMENT '判定结果',
  PRIMARY KEY (curve_id),
  KEY mes_paint_curve_feature_idx_record (record_id),
  KEY mes_paint_curve_feature_idx_type (curve_type)
) ENGINE=InnoDB COMMENT='涂装曲线特征（炉温/膜厚/黏度，模拟）';""",
    ),
    (
        "mes_defect_event",
        "poc_demo_data/sql/01_mysql_ddl.sql:343",
        """CREATE TABLE mes_defect_event (
  event_id       VARCHAR(32) NOT NULL COMMENT '缺陷事件号',
  vin            VARCHAR(32) DEFAULT NULL COMMENT 'VIN',
  station_code   VARCHAR(32) DEFAULT NULL COMMENT '工位',
  defect_part    VARCHAR(64) DEFAULT NULL COMMENT '缺陷部位（工序/零件）',
  defect_particle VARCHAR(64) DEFAULT NULL COMMENT '缺陷粒子/参数',
  defect_code    VARCHAR(16) DEFAULT NULL COMMENT '缺陷码：D-PRT/D-ORO/D-SAG/D-COL/D-CRA/D-PIN/D-BLM/D-ADH/D-GLS/D-SEAL',
  defect_desc    VARCHAR(255) DEFAULT NULL COMMENT '缺陷描述',
  detect_method  VARCHAR(32) DEFAULT NULL COMMENT '检出方式',
  severity       VARCHAR(8)  DEFAULT NULL COMMENT '严重度',
  detect_time    DATETIME    DEFAULT NULL COMMENT '检出时间',
  disposition    VARCHAR(32) DEFAULT NULL COMMENT '处置',
  rework_order   VARCHAR(32) DEFAULT NULL COMMENT '返修单号',
  status         VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (event_id),
  KEY mes_defect_event_idx_vin (vin),
  KEY mes_defect_event_idx_code (defect_code),
  KEY mes_defect_event_idx_time (detect_time)
) ENGINE=InnoDB COMMENT='涂装缺陷事件（模拟）';""",
    ),
    (
        "mes_spc_event",
        "poc_demo_data/sql/01_mysql_ddl.sql:367",
        """CREATE TABLE mes_spc_event (
  spc_id        VARCHAR(32) NOT NULL COMMENT 'SPC 事件号',
  point_id      VARCHAR(16) NOT NULL COMMENT '参数点号',
  monitor_param VARCHAR(64) DEFAULT NULL COMMENT '监控参数，如 色差ΔE/膜厚/PMT',
  chart_type    VARCHAR(16) DEFAULT NULL COMMENT '控制图类型',
  rule_name     VARCHAR(64) DEFAULT NULL COMMENT '判异规则',
  trigger_time  DATETIME    DEFAULT NULL COMMENT '触发时间',
  actual_value  DECIMAL(12,4) DEFAULT NULL COMMENT '实际值',
  lcl           DECIMAL(12,4) DEFAULT NULL COMMENT '控制下限',
  cl            DECIMAL(12,4) DEFAULT NULL COMMENT '中心线',
  ucl           DECIMAL(12,4) DEFAULT NULL COMMENT '控制上限',
  alarm_level   VARCHAR(8)  DEFAULT NULL COMMENT '等级：预警/红灯/判异',
  vin           VARCHAR(32) DEFAULT NULL COMMENT '关联 VIN',
  disposition   VARCHAR(64) DEFAULT NULL COMMENT '处置',
  PRIMARY KEY (spc_id),
  KEY mes_spc_event_idx_point (point_id),
  KEY mes_spc_event_idx_time (trigger_time)
) ENGINE=InnoDB COMMENT='涂装 SPC 判异事件（模拟）';""",
    ),
    (
        "mes_supplier_profile",
        "poc_demo_data/sql/01_mysql_ddl.sql:390",
        """CREATE TABLE mes_supplier_profile (
  id               BIGINT      NOT NULL AUTO_INCREMENT,
  supplier_code    VARCHAR(32) NOT NULL COMMENT '供应商编码',
  supplier_name    VARCHAR(128) DEFAULT NULL COMMENT '供应商名称',
  level_code       VARCHAR(8)  DEFAULT NULL COMMENT '层级',
  abnormal_freq    INT         DEFAULT 0 COMMENT '异常频次',
  spc_rel_count    INT         DEFAULT 0 COMMENT 'SPC 关联次数',
  vin_count        INT         DEFAULT 0 COMMENT '影响车辆数',
  unplanned_stop_min INT       DEFAULT 0 COMMENT '非计划停机分钟',
  rpn_avg          DECIMAL(6,2) DEFAULT NULL COMMENT '平均 RPN',
  quality_score    DECIMAL(5,1) DEFAULT NULL COMMENT '质量评分',
  risk_level       VARCHAR(8)  DEFAULT NULL COMMENT '风险等级',
  snapshot_date    DATE        DEFAULT NULL COMMENT '快照日期',
  PRIMARY KEY (id),
  KEY mes_supplier_profile_idx_sup_snap (supplier_code, snapshot_date)
) ENGINE=InnoDB COMMENT='涂装供应商质量画像周快照（模拟）';""",
    ),
    (
        "mes_equipment_health",
        "poc_demo_data/sql/01_mysql_ddl.sql:411",
        """CREATE TABLE mes_equipment_health (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  equipment_id    VARCHAR(160) NOT NULL COMMENT '设备唯一键',
  health_score    DECIMAL(5,1) DEFAULT NULL COMMENT '健康度评分（health-v1 加权总分）',
  score_margin    DECIMAL(5,1) DEFAULT NULL COMMENT '阈值余量分（0-100，权重0.60）',
  score_trend     DECIMAL(5,1) DEFAULT NULL COMMENT '趋势分（0-100，权重0.25）',
  score_window    DECIMAL(5,1) DEFAULT NULL COMMENT '故障窗口分（0-100，权重0.15）',
  score_legacy    DECIMAL(5,1) DEFAULT NULL COMMENT 'health-v1 之前的旧分（审计用）',
  score_version   VARCHAR(16)  DEFAULT NULL COMMENT '评分模型版本，如 health-v1',
  degrade_metric  VARCHAR(32)  DEFAULT NULL COMMENT '退化指标，如 轴承温度 ℃/振动 mm/s',
  current_value   DECIMAL(12,4) DEFAULT NULL COMMENT '当前值',
  threshold_value DECIMAL(12,4) DEFAULT NULL COMMENT '阈值',
  failure_window  VARCHAR(64)  DEFAULT NULL COMMENT '故障窗口',
  maintain_window VARCHAR(64)  DEFAULT NULL COMMENT '维护窗口',
  root_cause_cat  VARCHAR(32)  DEFAULT NULL COMMENT '根因分类：设备磨损/叶轮积漆/过滤器堵塞/润滑不良/电气故障/计划保养',
  confidence      DECIMAL(4,2) DEFAULT NULL COMMENT '置信度',
  snapshot_date   DATE         DEFAULT NULL COMMENT '快照日期',
  PRIMARY KEY (id),
  KEY mes_equipment_health_idx_eq_snap (equipment_id, snapshot_date)
) ENGINE=InnoDB COMMENT='涂装设备健康度每日快照（模拟）';""",
    ),
    (
        "mes_trace_link",
        "poc_demo_data/sql/01_mysql_ddl.sql:436",
        """CREATE TABLE mes_trace_link (
  trace_id     VARCHAR(32) NOT NULL COMMENT '追溯编号',
  direction    VARCHAR(8)  DEFAULT NULL COMMENT '方向：正向/反向',
  trace_start  VARCHAR(64) DEFAULT NULL COMMENT '追溯起点（VIN 或现象）',
  part_name    VARCHAR(64) DEFAULT NULL COMMENT '零件/材料名称',
  material_lot VARCHAR(32) DEFAULT NULL COMMENT '涂料批次',
  t1_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T1 供应商',
  t2_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T2 供应商',
  t3_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T3 供应商',
  rel_equipment VARCHAR(160) DEFAULT NULL COMMENT '关联设备',
  rel_abnormal VARCHAR(128) DEFAULT NULL COMMENT '关联异常',
  conclusion   VARCHAR(512) DEFAULT NULL COMMENT '结论（验收答案，接口需脱敏）',
  status       VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (trace_id)
) ENGINE=InnoDB COMMENT='涂装质量追溯链路（模拟）';""",
    ),
    (
        "mes_rectify_order",
        "poc_demo_data/sql/01_mysql_ddl.sql:456",
        """CREATE TABLE mes_rectify_order (
  rw_no        VARCHAR(16) NOT NULL COMMENT '整改单号',
  source       VARCHAR(16) DEFAULT NULL COMMENT '来源：SPC判异/缺陷/预测维护/供应商',
  problem_desc VARCHAR(512) DEFAULT NULL COMMENT '问题描述',
  resp_dept    VARCHAR(32) DEFAULT NULL COMMENT '责任部门',
  resp_person  VARCHAR(32) DEFAULT NULL COMMENT '责任人',
  supplier_code VARCHAR(32) DEFAULT NULL COMMENT '供应商编码',
  owner_type   VARCHAR(16) DEFAULT NULL COMMENT '责任类型：内部/供应商',
  d8_stage     VARCHAR(8)  DEFAULT NULL COMMENT '8D 阶段',
  d8_due       DATE        DEFAULT NULL COMMENT '8D 到期日',
  create_time  DATETIME    DEFAULT NULL COMMENT '创建时间',
  measure      VARCHAR(512) DEFAULT NULL COMMENT '措施',
  plan_finish  DATE        DEFAULT NULL COMMENT '计划完成',
  actual_finish DATE       DEFAULT NULL COMMENT '实际完成',
  status       VARCHAR(16) DEFAULT NULL COMMENT '状态',
  verify_result VARCHAR(255) DEFAULT NULL COMMENT '验证结果',
  feedback_kb  VARCHAR(8)  DEFAULT NULL COMMENT '是否回流知识库',
  PRIMARY KEY (rw_no),
  KEY mes_rectify_order_idx_supplier (supplier_code),
  KEY mes_rectify_order_idx_status (status)
) ENGINE=InnoDB COMMENT='涂装整改工单（模拟）';""",
    ),
    (
        "mes_fmea_failure_mode",
        "poc_demo_data/sql/01_mysql_ddl.sql:482",
        """CREATE TABLE mes_fmea_failure_mode (
  fm_id         VARCHAR(16) NOT NULL COMMENT 'FMEA 编号',
  process_name  VARCHAR(64) DEFAULT NULL COMMENT '工序名称',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '关联设备',
  failure_mode  VARCHAR(128) DEFAULT NULL COMMENT '失效模式',
  failure_cause VARCHAR(255) DEFAULT NULL COMMENT '失效原因',
  dim_category  VARCHAR(16) DEFAULT NULL COMMENT '维度：参数层/硬件层/工况层/运维层',
  effect        VARCHAR(255) DEFAULT NULL COMMENT '影响',
  severity_s    INT         DEFAULT NULL COMMENT '严重度 S',
  occurrence_o  INT         DEFAULT NULL COMMENT '发生度 O',
  detection_d   INT         DEFAULT NULL COMMENT '探测度 D',
  rpn           INT         DEFAULT NULL COMMENT 'RPN',
  detect_method VARCHAR(128) DEFAULT NULL COMMENT '探测方法',
  control_measure VARCHAR(255) DEFAULT NULL COMMENT '控制措施',
  history_freq  INT         DEFAULT NULL COMMENT '历史频次',
  PRIMARY KEY (fm_id),
  KEY mes_fmea_failure_mode_idx_dim (dim_category),
  KEY mes_fmea_failure_mode_idx_equipment (equipment_id)
) ENGINE=InnoDB COMMENT='涂装 FMEA 失效模式（模拟）';""",
    ),
    (
        "mes_iqc_inspection",
        "poc_demo_data/sql/01_mysql_ddl.sql:506",
        """CREATE TABLE mes_iqc_inspection (
  inspect_no    VARCHAR(32) NOT NULL COMMENT '检验单号',
  supplier_code VARCHAR(32) DEFAULT NULL COMMENT '供应商编码',
  material_no   VARCHAR(32) DEFAULT NULL COMMENT '物料号',
  material_name VARCHAR(128) DEFAULT NULL COMMENT '物料名称',
  batch_no      VARCHAR(32) DEFAULT NULL COMMENT '批次号',
  supplier_name VARCHAR(128) DEFAULT NULL COMMENT '供应商名称',
  inspect_item  VARCHAR(64) DEFAULT NULL COMMENT '检验项目',
  inspect_type  VARCHAR(16) DEFAULT NULL COMMENT '检验类型：来料/加严',
  lot_size      INT         DEFAULT NULL COMMENT '批量',
  sample_size   INT         DEFAULT NULL COMMENT '抽样数',
  defect_qty    INT         DEFAULT 0 COMMENT '不良数',
  defect_level  VARCHAR(8)  DEFAULT NULL COMMENT '缺陷等级',
  aql           VARCHAR(32) DEFAULT NULL COMMENT 'AQL',
  standard_val  VARCHAR(64) DEFAULT NULL COMMENT '标准值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限',
  actual_val    VARCHAR(64) DEFAULT NULL COMMENT '实测值',
  judge_result  VARCHAR(8)  DEFAULT NULL COMMENT '判定：合格/不合格',
  disposition   VARCHAR(16) DEFAULT NULL COMMENT '处置：接收/退货/让步接收',
  repeat_flag   TINYINT     DEFAULT 0 COMMENT '是否重复不合格',
  inspector     VARCHAR(32) DEFAULT NULL COMMENT '检验员',
  inspect_date  DATE        DEFAULT NULL COMMENT '检验日期',
  PRIMARY KEY (inspect_no),
  KEY mes_iqc_inspection_idx_sup_date (supplier_code, inspect_date),
  KEY mes_iqc_inspection_idx_material (material_no),
  KEY mes_iqc_inspection_idx_batch (batch_no)
) ENGINE=InnoDB COMMENT='涂装物料来料检验（模拟）';""",
    ),
    (
        "poc_test_case",
        "poc_demo_data/sql/01_mysql_ddl.sql:539",
        """CREATE TABLE poc_test_case (
  case_id      VARCHAR(16) NOT NULL COMMENT '用例编号',
  domain       VARCHAR(32) DEFAULT NULL COMMENT '能力域',
  scenario     VARCHAR(128) DEFAULT NULL COMMENT '场景',
  input_action VARCHAR(255) DEFAULT NULL COMMENT '输入/操作',
  expected     VARCHAR(255) DEFAULT NULL COMMENT '预期',
  criteria     VARCHAR(255) DEFAULT NULL COMMENT '验收标准',
  rel_tables   VARCHAR(64) DEFAULT NULL COMMENT '关联表/章节',
  priority     VARCHAR(8)  DEFAULT NULL COMMENT '优先级',
  PRIMARY KEY (case_id)
) ENGINE=InnoDB COMMENT='POC 测试用例（模拟）';""",
    ),
    (
        "poc_ground_truth",
        "poc_demo_data/sql/01_mysql_ddl.sql:555",
        """CREATE TABLE poc_ground_truth (
  gt_id         VARCHAR(16) NOT NULL COMMENT '真值编号',
  rel_record    TEXT        DEFAULT NULL COMMENT '关联记录 ID',
  abnormal_desc VARCHAR(255) DEFAULT NULL COMMENT '异常现象',
  truth_dim     VARCHAR(16) DEFAULT NULL COMMENT '真值维度：参数层/硬件层/工况层/运维层',
  truth_cause   VARCHAR(512) DEFAULT NULL COMMENT '真值根因',
  resp_supplier VARCHAR(128) DEFAULT NULL COMMENT '责任供应商/部门',
  level_code    VARCHAR(8)  DEFAULT NULL COMMENT '层级：本厂/T2',
  certainty     VARCHAR(8)  DEFAULT NULL COMMENT '确定度',
  evidence      VARCHAR(255) DEFAULT NULL COMMENT '证据',
  PRIMARY KEY (gt_id)
) ENGINE=InnoDB COMMENT='POC 真值标注（模拟，接口需脱敏）';""",
    ),
    (
        "poc_acceptance_metric",
        "poc_demo_data/sql/01_mysql_ddl.sql:572",
        """CREATE TABLE poc_acceptance_metric (
  metric_id    VARCHAR(16) NOT NULL COMMENT '指标编号',
  domain       VARCHAR(32) DEFAULT NULL COMMENT '能力域',
  metric_name  VARCHAR(128) DEFAULT NULL COMMENT '指标名称',
  target_value VARCHAR(32) DEFAULT NULL COMMENT '目标值',
  actual_value VARCHAR(32) DEFAULT NULL COMMENT '实际值',
  pass_flag    VARCHAR(8)  DEFAULT NULL COMMENT '是否达标',
  remark       VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (metric_id)
) ENGINE=InnoDB COMMENT='POC 验收指标（模拟）';""",
    ),
]


#: 全部 DDL（归档库在前：应用层 SQL 主要依赖它）
DDL_TABLES: list[tuple[str, str, str]] = ARCHIVE_DDL + MES_DDL

#: 表名 → 原始 DDL，供影子表翻译用
DDL_BY_TABLE: dict[str, str] = {name: sql for name, _src, sql in DDL_TABLES}

#: 表名 → 归属 schema（建影子表时要建对 schema）
SCHEMA_OF_TABLE: dict[str, str] = {
    **{name: SCHEMA_ARCHIVE for name, _s, _q in ARCHIVE_DDL},
    **{name: SCHEMA_MES for name, _s, _q in MES_DDL},
}


# ═══════════════════════════════════════════════════════════════════════════
# 4. 应用层 SQL 用例
# ═══════════════════════════════════════════════════════════════════════════


def _rows_at_least(n: int):
    """生成一个"至少返回 n 行"的断言（语法能过但语义不成立时也能暴露出来）。"""

    def _check(cols: Sequence[str], rows: Sequence[Sequence[Any]]) -> str | None:
        if len(rows) < n:
            return f"期望至少 {n} 行，实际 {len(rows)} 行（语法通过但语义不成立）"
        return None

    return _check


def _first_cell_equals(expected: Any) -> Callable[[Sequence[str], Sequence[Sequence[Any]]],
                                                  str | None]:
    """首行首列必须等于 ``expected``（自增值、序列号这类硬断言）。

    用字符串比较：``nextval`` 可能回 int 也可能回 Decimal/字符串，比类型没意义。
    """

    def _check(_cols: Sequence[str], rows: Sequence[Sequence[Any]]) -> str | None:
        if not rows:
            return "期望返回 1 行，实际 0 行（语句跑通了但没结果，语义不成立）"
        got = rows[0][0]
        if str(got) != str(expected):
            return f"期望首列为 {expected!r}，实际 {got!r}（自增/序列推进不符合预期）"
        return None

    return _check


def _first_cell_not_null() -> Callable[[Sequence[str], Sequence[Sequence[Any]]],
                                       str | None]:
    """首行首列必须有值（默认值表达式是否真的生效）。"""

    def _check(_cols: Sequence[str], rows: Sequence[Sequence[Any]]) -> str | None:
        if not rows:
            return "期望返回 1 行，实际 0 行（INSERT 没落库）"
        if rows[0][0] is None:
            return "默认值列读回 NULL：DEFAULT CURRENT_TIMESTAMP(3) 没有生效"
        return None

    return _check


def _json_roundtrip(key: str) -> Callable[[Sequence[str], Sequence[Sequence[Any]]],
                                         str | None]:
    """JSON 列写入后必须能原样解析回 ``dict`` 且包含 ``key``。"""

    def _check(_cols: Sequence[str], rows: Sequence[Sequence[Any]]) -> str | None:
        if not rows:
            return "期望返回 1 行 JSON，实际 0 行（写入没落库或被过滤）"
        raw = rows[0][0]
        if raw is None:
            return "JSON 列读回 NULL（写入丢失）"
        try:
            obj = json.loads(raw if isinstance(raw, str) else str(raw))
        except Exception as exc:  # noqa: BLE001
            return f"读回值不是可解析 JSON（{type(raw).__name__}）：{str(raw)[:120]}（{exc}）"
        if not isinstance(obj, dict) or key not in obj:
            return f"JSON 内容不匹配，期望含键 {key!r}，实际 {obj!r}"
        return None

    return _check


def _columns_are_unique(expect_keys: dict[str, str]
                        ) -> Callable[[Sequence[str], Sequence[Sequence[Any]]], str | None]:
    """元数据查询必须「一列一行」，且 ``col_key`` 与 MySQL 语义一致。

    这是 ``sql_columns`` 的 Gauss 分支最容易退化的点：为了拿 ``COLUMN_KEY``
    去 ``LEFT JOIN pg_index``，会让一列属于 N 个索引就变成 N 行，调用方
    ``table_columns()`` 直接拿到重复列名；索引没命中时还会落成假 ``MUL``。

    ``expect_keys`` 是「列名 → 期望 col_key」的映射，按 MySQL 语义给：
    主键列（含联合主键的每一列）= ``PRI``；**索引首列** = ``MUL``/``UNI``；
    复合索引的第 2..n 列 = 空串。

    ⚠ 上一轮把 ``jac_message.thread_id`` 断言成「不该是 MUL」是**用例写错**：
    它是 ``jac_message_idx_thread_created`` 的首列，MySQL 也给它 ``MUL``。
    真正该盯的是复合索引的**非首列**（``created_at``）不能落成 MUL。
    """
    want_cols = {"name", "type", "nullable", "default_value", "comment", "col_key"}

    def _check(cols: Sequence[str], rows: Sequence[Sequence[Any]]) -> str | None:
        if not rows:
            return "0 行：pg_catalog 元数据查询没返回任何列"
        missing = want_cols - {str(c) for c in cols}
        if missing:
            return (f"输出列缺 {', '.join(sorted(missing))}：调用方按固定列名取值，"
                    f"实际 {list(cols)}")
        names = [str(r[0]) for r in rows]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            return f"列名重复 {dup}：pg_index 的 JOIN 又把一列放大了"
        key_of = {str(r[0]): ("" if r[5] is None else str(r[5])) for r in rows}
        for col, want in expect_keys.items():
            if col not in key_of:
                return f"没查到列 {col}（实际列 {names[:8]}…）"
            got = key_of[col].upper()
            if got != want.upper():
                return (f"{col} 的 col_key 应为 {want or '(空)'}，实际 {got or '(空)'}"
                        "（主键/索引判定写错会让 ORM、迁移脚本误判列角色）")
        return None

    return _check


def build_cases() -> list[Case]:
    """构造全部回归用例。顺序即执行顺序（DDL 必须最先）。"""
    cases: list[Case] = []

    # ── 4.1 建表 DDL（86 条：归档库 62 + MES 业务库 24，原文照搬）──────
    for i, (table, source, sql) in enumerate(DDL_TABLES, start=1):
        cases.append(
            Case(
                cid=f"ddl_{i:02d}",
                category="ddl_table",
                title=f"建表 {table}",
                source=source,
                sql=sql,
                table=table,
                schema=SCHEMA_OF_TABLE.get(table, SCHEMA_ARCHIVE),
            )
        )

    # ── 4.2 补列 ALTER（db_schema/__init__.py::_COLUMN_MIGRATIONS）──
    #
    # ⚠ 这里**不能**直接对真实表发 ALTER：生产代码是"先查 information_schema
    #   看列在不在，不在才 ALTER"，而 `_COLUMN_MIGRATIONS` 里的列大多已经被
    #   合并进 db_schema/sql/*.sql，对真实表 ALTER 必然 DuplicateColumn —— 那是
    #   测试脚手架造出来的假阳性（上一轮 4 条 FAIL 就是这么来的）。
    #
    # 拆成两件事，各测各的：
    #   alt_00  应用真正执行的那条**幂等判定**查询（元数据 + DATABASE() 语义）
    #   alt_xx  列定义语法本身（TINYINT/COMMENT/DATETIME(3) …），在探针临时表上
    #           执行 ALTER，幂等且不污染真实表
    cases.append(
        Case(
            "alt_00", "ddl_alter", "补列前的幂等判定（information_schema + 占位 schema）",
            "db_schema/__init__.py:205",
            "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND COLUMN_NAME=%s",
            params=(SCHEMA_SENTINEL, "jac_message", "elapsed_ms"),
            needs=("jac_message",),
            schema=SCHEMA_ARCHIVE,
            check=lambda _c, rows: None if (rows and int(rows[0][0]) >= 1)
            else "期望命中 1 列（jac_message.elapsed_ms 已在 DDL 中），实际 0 行",
            fail_kind="data",
            note="TABLE_SCHEMA 在 GaussDB 里是 schema 名而非库名，这里显式给 schema",
        )
    )
    # 生产写法用的是 DATABASE()，语义是否等价单独测（md_09 专门验证）
    alters = [
        ("jac_conversation", "is_deleted", "TINYINT NOT NULL DEFAULT 0 COMMENT '1 = 软删'"),
        ("jac_supplier_alert", "supplier_code", "VARCHAR(32) DEFAULT NULL COMMENT '供应商编码'"),
        ("jac_supplier_alert", "risk_score", "DECIMAL(6,2) DEFAULT NULL COMMENT '风险分 0-100'"),
        ("jac_supplier_alert", "status", "VARCHAR(16) NOT NULL DEFAULT 'open' COMMENT 'open/acked/dispatched/closed'"),
        ("jac_supplier_alert", "closed_at", "DATETIME(3) DEFAULT NULL COMMENT '关闭时间'"),
        ("jac_rectify_ticket", "d8_due", "DATE DEFAULT NULL COMMENT '8D 计划完成日'"),
        ("jac_message", "attachments", "JSON NULL COMMENT '本轮附件 DTO 快照'"),
        ("jac_message", "elapsed_ms", "INT NULL COMMENT '本轮总耗时毫秒'"),
        ("jac_vision_blob", "data", "LONGBLOB NOT NULL COMMENT '二进制内容（GaussDB 为 BYTEA）'"),
    ]
    for i, (table, column, ddl) in enumerate(alters, start=1):
        cases.append(
            Case(
                cid=f"alt_{i:02d}",
                category="ddl_alter",
                title=f"补列列定义 {table}.{column}",
                source="db_schema/__init__.py::_COLUMN_MIGRATIONS",
                # 建在探针临时表上：只验证"列定义语法是否被接受"，可重复执行
                sql=f"ALTER TABLE zz_alter_probe ADD COLUMN {column} {ddl}",
                needs=(),
                schema=SCHEMA_ARCHIVE,
                note=f"列定义取自 {table}.{column}；ALTER 到探针表以保持幂等",
            )
        )

    # ── 4.3 标识符 / 反引号 / 跨 schema 限定名 ─────────────────────
    cases += [
        Case(
            "id_01", "identifier", "反引号保留字列 `rows`",
            "dao/attachment_dao.py:38",
            "SELECT id, attachment_id, `rows`, chars FROM `jac_attachment` WHERE 1=0",
            needs=("jac_attachment",),
        ),
        Case(
            "id_02", "identifier", "反引号保留字列 `usage`",
            "dao/archive_dao.py:259",
            "SELECT id, thread_id, `usage`, elapsed_ms FROM `jac_message` WHERE 1=0",
            needs=("jac_message",),
        ),
        Case(
            "id_03", "identifier", "动态反引号表名 + COUNT(*)",
            "dao/base.py:136",
            "SELECT COUNT(*) AS n FROM `jac_conversation`",
            needs=("jac_conversation",),
        ),
        Case(
            "id_04", "identifier", "反引号列名写入（含 JSON）",
            "dao/archive_dao.py:259",
            "INSERT INTO `jac_message` (thread_id, role, content, `usage`, elapsed_ms) "
            "VALUES (%s, %s, %s, %s, %s)",
            params=(f"{RID}-t1", "assistant", "hello", '{"total_tokens": 1}', 12),
            needs=("jac_message",),
        ),
        Case(
            "id_05", "identifier", "跨 schema 限定名 jac_paint_agent.表",
            "services/rectify.py:129",
            "SELECT rw_no, status FROM jac_paint_agent.jac_rectify_ticket",
            needs=("jac_rectify_ticket",),
            schema=SCHEMA_ARCHIVE,
            note="MySQL 这里是跨库；GaussDB 侧已建同名 schema 承载，期望 PASS",
        ),
        Case(
            "id_06", "identifier", "反引号表名 + 反引号列名混合 UPDATE",
            "services/inspect.py:346",
            "UPDATE `jac_inspect_task` SET `last_status` = %s, `last_ms` = %s "
            "WHERE `task_id` = %s",
            params=("ok", 1, f"{RID}-task"),
            needs=("jac_inspect_task",),
        ),
    ]

    # ── 4.4 ON DUPLICATE KEY UPDATE（upsert 热路径）────────────────
    cases += [
        Case(
            "up_01", "upsert", "会话头幂等写入（IF + COALESCE + VALUES）",
            "dao/archive_dao.py:114",
            "INSERT INTO `jac_conversation` (thread_id, title, last_status) "
            "VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE "
            "title = IF(title = '', VALUES(title), title), "
            "last_status = COALESCE(VALUES(last_status), last_status)",
            params=(f"{RID}-conv", "回归标题", "ok"),
            needs=("jac_conversation",),
        ),
        Case(
            "up_02", "upsert", "通用 upsert 模板（反引号列名）",
            "dao/base.py:394",
            "INSERT INTO `jac_rectify_ticket` (`rw_no`, `source`, `problem_desc`, `status`) "
            "VALUES (%s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
            "`source`=VALUES(`source`), `problem_desc`=VALUES(`problem_desc`), "
            "`status`=VALUES(`status`)",
            params=(f"{RID}-RW", "缺陷", "回归用例", "进行中"),
            needs=("jac_rectify_ticket",),
        ),
        Case(
            "up_03", "upsert", "告警实例 upsert（20 列 + occur_count 自增）",
            "services/inspect.py:409",
            "INSERT INTO jac_alarm_event "
            "(alarm_id, fingerprint, kind, level, source, subject, title, detail, rule_code, "
            " rule_name, metric, value, threshold, first_seen_at, last_seen_at, occur_count, "
            " miss_count, status, run_id, payload) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 0, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE "
            " level=VALUES(level), source=VALUES(source), title=VALUES(title), detail=VALUES(detail), "
            " rule_code=VALUES(rule_code), rule_name=VALUES(rule_name), metric=VALUES(metric), "
            " value=VALUES(value), threshold=VALUES(threshold), last_seen_at=VALUES(last_seen_at), "
            " occur_count=occur_count+1, miss_count=0, run_id=VALUES(run_id), payload=VALUES(payload)",
            params=(
                f"{RID}-ALM", f"{RID}-FP", "spc", "预警", "SPC判异", "MQ-03", "回归标题",
                "回归详情", "R1", "单点超限", "torque", 1.5, 1.0, "2026-12-08 10:00:00.000",
                "2026-12-08 10:00:00.000", "待处理", f"{RID}-RUN", '{"k": 1}',
            ),
            needs=("jac_alarm_event",),
        ),
        Case(
            "up_04", "upsert", "时序快照 upsert（34 列全量，原文照搬）",
            "services/ts_snapshot.py:183",
            "INSERT INTO jac_ts_anomaly_snapshot "
            "(snapshot_key, run_id, snapshot_at, snapshot_kind, source, entity, uid, "
            " device_code, device_name, area_name, param, metric_code, unit, methods_key, "
            " run_state, granularity, window_start, window_stop, window_start_ms, window_stop_ms, "
            " data_end, data_end_run, verdict, insufficient, sample_n, counts, summary, baseline, "
            " detectors, notes, algorithm_version, rules_version, rules_hash, generated_at) "
            "VALUES (" + ",".join(["%s"] * 34) + ") "
            "ON DUPLICATE KEY UPDATE run_id=VALUES(run_id), snapshot_at=VALUES(snapshot_at), "
            " source=VALUES(source), verdict=VALUES(verdict), insufficient=VALUES(insufficient), "
            " sample_n=VALUES(sample_n), counts=VALUES(counts), summary=VALUES(summary), "
            " baseline=VALUES(baseline), detectors=VALUES(detectors), notes=VALUES(notes), "
            " data_end=VALUES(data_end), data_end_run=VALUES(data_end_run), "
            " generated_at=VALUES(generated_at)",
            params=(
                f"{RID}-SK", f"{RID}-RUN", "2026-12-08 10:00:00.000", "ts_snapshot", "cron",
                "st_equip_metric_1", "uid-1", "MQ-03", "喷涂机器人", "中涂",
                "temp", "torque", "N·m", "limit", 1, "raw",
                "2026-12-08 09:00:00.000", "2026-12-08 10:00:00.000", 1, 2,
                "2026-12-08 10:00:00.000", None, "normal", 0, 10,
                '{"n": 10}', '{"verdict": "normal"}', '{}', '[]', "备注",
                "ts-v1", "r2026.12", "0" * 40, "2026-12-08 10:00:00.000",
            ),
            needs=("jac_ts_anomaly_snapshot",),
            note="之前裁到 18 列，漏了 generated_at 等 NOT NULL 列，属测试缺陷；现按原文 34 列全量",
        ),
        Case(
            "up_09", "upsert", "异常区间 upsert（22 列全量）",
            "services/ts_snapshot.py:216",
            "INSERT INTO jac_ts_anomaly_segment "
            "(segment_key, snapshot_key, run_id, entity, uid, param, metric_code, "
            " rule_code, rule_name, segment_type, level, start_at, end_at, start_ms, end_ms, "
            " duration_min, n, peak, mean, sigma, detail, payload) "
            "VALUES (" + ",".join(["%s"] * 22) + ") "
            "ON DUPLICATE KEY UPDATE level=VALUES(level), peak=VALUES(peak), "
            " mean=VALUES(mean), sigma=VALUES(sigma), detail=VALUES(detail), payload=VALUES(payload)",
            params=(
                f"{RID}-SEG", f"{RID}-SK", f"{RID}-RUN", "st_equip_metric_1", "uid-1",
                "temp", "torque", "R1", "单点超限", "spike", "预警",
                "2026-12-08 09:30:00.000", "2026-12-08 09:32:00.000", 1, 2,
                2.0, 3, 88.5, 70.2, 1.5, "连续 3 点超限", '{"k": 1}',
            ),
            needs=("jac_ts_anomaly_segment",),
        ),
        Case(
            "up_05", "upsert", "健康度日快照 upsert（20 列全量）",
            "services/health_snapshot.py:68",
            "INSERT INTO jac_health_score_snapshot "
            "(snapshot_date, equipment_id, health_score, score_margin, score_trend, "
            " score_window, score_legacy, score_version, degrade_metric, current_value, "
            " threshold_value, failure_window, maintain_window, root_cause_cat, confidence, "
            " breakdown, source_snapshot_date, source, run_id, computed_at) VALUES ("
            + ", ".join(["%s"] * 20) +
            ") ON DUPLICATE KEY UPDATE health_score=VALUES(health_score), "
            "score_margin=VALUES(score_margin), score_trend=VALUES(score_trend), "
            "score_window=VALUES(score_window), score_legacy=VALUES(score_legacy), "
            "score_version=VALUES(score_version), degrade_metric=VALUES(degrade_metric), "
            "current_value=VALUES(current_value), threshold_value=VALUES(threshold_value), "
            "failure_window=VALUES(failure_window), maintain_window=VALUES(maintain_window), "
            "root_cause_cat=VALUES(root_cause_cat), confidence=VALUES(confidence), "
            "breakdown=VALUES(breakdown), source_snapshot_date=VALUES(source_snapshot_date), "
            "run_id=VALUES(run_id), computed_at=VALUES(computed_at)",
            params=(
                "2026-12-08", f"{RID}-EQ", 90.5, 1.0, 0.5, 0.5, 90.5, "health-v1",
                "temp", 60.0, 70.0, "W1", "W2", "cat", 0.9, "{}", "2026-12-07", "mes",
                f"{RID}-RUN", "2026-12-08 10:00:00.000",
            ),
            needs=("jac_health_score_snapshot",),
        ),
        Case(
            "up_06", "upsert", "多行 VALUES 批量 upsert",
            "dao/base.py:394",
            "INSERT INTO `jac_supplier_spc_limit` "
            "(`supplier_code`, `material_no`, `metric_code`, `baseline_start`, `baseline_end`, `cl`) "
            "VALUES (%s, %s, %s, %s, %s, %s), (%s, %s, %s, %s, %s, %s) "
            "ON DUPLICATE KEY UPDATE `cl`=VALUES(`cl`)",
            params=(
                f"{RID}-S1", "M1", "VISCOSITY", "2026-11-01", "2026-11-30", 1.0,
                f"{RID}-S2", "M2", "SOLID", "2026-11-01", "2026-11-30", 2.0,
            ),
            needs=("jac_supplier_spc_limit",),
        ),
        Case(
            "up_07", "upsert", "供应商日快照 upsert（JSON 列参与更新）",
            "services/supplier_spc.py:310",
            "INSERT INTO jac_supplier_scorecard "
            "(snapshot_date, supplier_code, supplier_name, total_score, metrics) "
            "VALUES (%s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE "
            "supplier_name=VALUES(supplier_name), total_score=VALUES(total_score), "
            "metrics=VALUES(metrics)",
            params=("2026-12-08", f"{RID}-SUP", "回归供应商", 88.5, '{"a": 1}'),
            needs=("jac_supplier_scorecard",),
        ),
        Case(
            "up_08", "upsert", "巡检批次 INSERT（唯一键幂等，无 upsert）",
            "services/inspect.py:399",
            "INSERT INTO jac_inspect_run "
            "(run_id, task_id, kind, trigger_mode, scheduled_at, status) "
            "VALUES (%s, %s, %s, %s, %s, 'running')",
            params=(f"{RID}-RUN2", f"{RID}-TASK", "spc", "cron", "2026-12-08 10:00:00.000"),
            needs=("jac_inspect_run",),
        ),
    ]

    # ── 4.5 INSERT IGNORE / REPLACE ────────────────────────────────
    cases += [
        Case(
            "ii_01", "insert_ignore", "巡检计划种子 INSERT IGNORE",
            "services/inspect.py:261",
            "INSERT IGNORE INTO jac_inspect_task "
            "(task_id, kind, name, cron, enabled, params) VALUES (%s, %s, %s, %s, %s, %s)",
            params=(f"{RID}-INS", "spc", "回归计划", "*/5 * * * *", 1, '{"window": 60}'),
            needs=("jac_inspect_task",),
        ),
        Case(
            "ii_02", "insert_ignore", "存证 REPLACE INTO",
            "dao/base.py:109（写守卫接受 REPLACE）",
            "REPLACE INTO jac_evidence (kind, ref_id, sha256, payload, mode) "
            "VALUES (%s, %s, %s, %s, 'local_hash')",
            params=("spc", f"{RID}-REF", "0" * 64, "{}"),
            needs=("jac_evidence",),
            note="应用代码当前不执行 REPLACE，仅在写守卫正则中接受；此处验证语法",
        ),
        Case(
            "ii_03", "insert_ignore", "INSERT IGNORE 已存在行（幂等）",
            "services/inspect.py:261",
            "INSERT IGNORE INTO jac_alarm_ack (alarm_id, operator, note) "
            "VALUES (%s, %s, %s)",
            params=(f"{RID}-ALM", "tester", "回归"),
            needs=("jac_alarm_ack",),
        ),
    ]

    # ── 4.6 日期时间与 INTERVAL ────────────────────────────────────
    cases += [
        Case(
            "dt_01", "datetime", "NOW(3) 显式更新时间",
            "dao/archive_dao.py:143",
            "UPDATE `jac_conversation` SET message_count = message_count + %s, "
            "updated_at = NOW(3) WHERE thread_id = %s",
            params=(1, f"{RID}-conv"),
            needs=("jac_conversation",),
        ),
        Case(
            "dt_02", "datetime", "NOW(3) - INTERVAL %s SECOND（参数化 INTERVAL）",
            "dao/attachment_dao.py:93",
            "SELECT id FROM `jac_attachment` WHERE thread_id = %s "
            "AND created_at >= NOW(3) - INTERVAL %s SECOND ORDER BY id DESC LIMIT %s",
            params=(f"{RID}-t1", 7200, 6),
            needs=("jac_attachment",),
        ),
        Case(
            "dt_03", "datetime", "DATE_ADD(%s, INTERVAL 1 DAY)",
            "dao/archive_dao.py:334",
            "SELECT id FROM jac_conversation WHERE updated_at < DATE_ADD(%s, INTERVAL 1 DAY)",
            params=("2026-12-01 00:00:00",),
            needs=("jac_conversation",),
        ),
        Case(
            "dt_04", "datetime", "DATE_SUB(CURDATE(), INTERVAL 6 DAY)",
            "services/inspect.py:1275",
            "SELECT DATE(started_at) AS d, SUM(hits) AS hits, SUM(new_hits) AS new_hits, "
            "COUNT(*) AS runs FROM jac_inspect_run "
            "WHERE started_at >= DATE_SUB(CURDATE(), INTERVAL 6 DAY) "
            "GROUP BY DATE(started_at) ORDER BY d",
            needs=("jac_inspect_run",),
        ),
        Case(
            "dt_05", "datetime", "DATE(col) 用于 GROUP BY",
            "services/overview.py:233",
            "SELECT DATE(computed_at) AS d, COUNT(*) AS n "
            "FROM jac_capability_index GROUP BY DATE(computed_at) ORDER BY d",
            needs=("jac_capability_index",),
        ),
        Case(
            "dt_06", "datetime", "DATE(col) BETWEEN 范围过滤",
            "services/supplier_score.py:212",
            "SELECT id FROM jac_supplier_t1_claim_event "
            "WHERE DATE(created_at) BETWEEN %s AND %s",
            params=("2026-12-01", "2026-12-08"),
            needs=("jac_supplier_t1_claim_event",),
        ),
        Case(
            "dt_07", "datetime", "CURRENT_TIMESTAMP(3) 毫秒精度默认值",
            "db_schema/sql/archive.sql:22",
            "INSERT INTO jac_alarm_ack (alarm_id, operator, acked_at) "
            "VALUES (%s, %s, CURRENT_TIMESTAMP(3))",
            params=(f"{RID}-ACK", "tester"),
            needs=("jac_alarm_ack",),
        ),
        Case(
            "dt_08", "datetime", "CURDATE() 与 DATE 列比较",
            "services/inspect.py:1275",
            "SELECT id FROM jac_supplier_alert WHERE snapshot_date >= CURDATE()",
            needs=("jac_supplier_alert",),
        ),
        Case(
            "dt_09", "datetime", "INTERVAL 字面量（非参数）",
            "services/ts_snapshot.py:405",
            "SELECT id FROM jac_ts_anomaly_segment WHERE start_at < NOW() - INTERVAL 7 DAY",
            needs=("jac_ts_anomaly_segment",),
        ),
        Case(
            "dt_10", "datetime", "GROUP BY DATE(列) 按日趋势（存证看板）",
            "services/evidence.py:822",
            "SELECT DATE(chained_at) AS d, status, COUNT(*) AS n FROM jac_evidence "
            "WHERE chained_at >= %s GROUP BY DATE(chained_at), status ORDER BY d ASC",
            params=("1990-01-01 00:00:00.000",),
            needs=("jac_evidence",),
            note=("cutoff 取 1990 年，一条都查不到，只验证 DATE() 与 ``GROUP BY 表达式`` "
                  "的写法；不要改写成 DATE_FORMAT()（Gauss 无）或 TO_CHAR()（MySQL 无）"),
        ),
    ]

    # ── 4.7 聚合与布尔表达式 ──────────────────────────────────────
    cases += [
        Case(
            "ag_01", "aggregate", "SUM(col = '常量') 布尔求和",
            "services/quality.py:124",
            "SELECT point_id, SUM(severity = 'alarm') AS alarms, "
            "SUM(severity = 'warn') AS warns FROM jac_spc_violation GROUP BY point_id",
            needs=("jac_spc_violation",),
        ),
        Case(
            "ag_02", "aggregate", "SUM(col IS NULL) 空值计数（MES 8 个核心字段）",
            "skills/jac-data-quality/scripts/main.py:132",
            "SELECT SUM(record_id IS NULL) AS record_id, SUM(vin IS NULL) AS vin, "
            "SUM(point_id IS NULL) AS point_id, SUM(equipment_id IS NULL) AS equipment_id, "
            "SUM(ts IS NULL) AS ts, SUM(measure_value IS NULL) AS measure_value, "
            "SUM(status_code IS NULL) AS status_code, SUM(batch_no IS NULL) AS batch_no "
            "FROM mes_paint_param_result",
            needs=("mes_paint_param_result",),
            note="原用例误写成 jac_kb_document.parse_msg/error（不存在的列），已按真实语句重建",
        ),
        Case(
            "ag_03", "aggregate", "COUNT(DISTINCT CASE WHEN ...) 不合格车数",
            "services/trace.py:420",
            "SELECT COUNT(DISTINCT vin) AS vehicles, "
            "COUNT(DISTINCT CASE WHEN status_code = 'NOK' THEN vin END) AS nok_vehicles, "
            "SUM(status_code = 'NOK') AS nok_records "
            "FROM mes_paint_param_result WHERE batch_no = %s",
            params=("LOT-MQ-2610-B",),
            needs=("mes_paint_param_result",),
            note="原用例误写成 jac_conversation.status='failed'（不存在的列），已按真实语句重建",
        ),
        Case(
            "ag_04", "aggregate", "MySQL IF() 标量函数",
            "services/supplier_score.py:181",
            "SELECT IF(SUM(hits) = COUNT(*), 1, 0) AS all_hit FROM jac_inspect_run",
            needs=("jac_inspect_run",),
        ),
        Case(
            "ag_05", "aggregate", "SUM(布尔列 = 1)",
            "services/supplier_t1.py",
            "SELECT supplier_code, SUM(veto_flag = 1) AS veto_cnt "
            "FROM jac_supplier_t1_profile GROUP BY supplier_code",
            needs=("jac_supplier_t1_profile",),
        ),
        Case(
            "ag_06", "aggregate", "嵌套聚合子查询（先内层 GROUP BY）",
            "skills/jac-yield-defect/scripts/main.py:186",
            "SELECT COUNT(*) AS groups_, SUM(n) AS total FROM ("
            "SELECT thread_id, COUNT(*) AS n FROM jac_message GROUP BY thread_id) t",
            needs=("jac_message",),
        ),
        Case(
            "ag_07", "aggregate", "COALESCE(SUM(...), 0)",
            "services/inspect.py:1257",
            "SELECT COALESCE(SUM(hits), 0) AS hits FROM jac_inspect_run "
            "WHERE status = 'ok'",
            needs=("jac_inspect_run",),
        ),
        Case(
            "ag_08", "aggregate", "COUNT(*) 与 GROUP BY 多列 + ORDER BY 别名",
            "services/overview.py:139",
            "SELECT kind, level, COUNT(*) AS n FROM jac_alarm_event "
            "GROUP BY kind, level ORDER BY n DESC",
            needs=("jac_alarm_event",),
        ),
        Case(
            "ag_09", "aggregate", "存证看板统计：GROUP BY 单列 + MAX(列) + IN 列表",
            "services/evidence.py:816",
            steps=(
                ("SELECT status, COUNT(*) AS n FROM jac_evidence GROUP BY status", None),
                ("SELECT kind, COUNT(*) AS n FROM jac_evidence GROUP BY kind", None),
                ("SELECT MAX(chain_time) AS t, COUNT(*) AS n FROM jac_evidence "
                 "WHERE status IN (%s, %s)",
                 ("chained", "verified")),
            ),
            needs=("jac_evidence",),
            note="三步都是空表也能执行的聚合，不能依赖数据存在",
        ),
    ]

    # ── 4.8 MySQL 专有函数 ────────────────────────────────────────
    cases += [
        Case(
            "fn_01", "function", "GROUP_CONCAT(DISTINCT x ORDER BY x)",
            "skills/jac-mysql-skill/scripts/main.py:265",
            "SELECT kind, GROUP_CONCAT(DISTINCT rule_code ORDER BY rule_code) AS rules "
            "FROM jac_alarm_event GROUP BY kind",
            needs=("jac_alarm_event",),
        ),
        Case(
            "fn_02", "function", "ORDER BY FIELD(col, ...) 自定义排序",
            "services/supplier_t1.py:649",
            "SELECT supplier_code, band FROM jac_supplier_t1_profile "
            "ORDER BY FIELD(band, '红', '黄', '绿'), risk_score DESC, total_score ASC",
            needs=("jac_supplier_t1_profile",),
        ),
        Case(
            "fn_03", "function", "STDDEV_SAMP 样本标准差",
            "services/quality.py:121",
            "SELECT point_id, STDDEV_SAMP(sample_value) AS sd "
            "FROM jac_spc_violation GROUP BY point_id",
            needs=("jac_spc_violation",),
        ),
        Case(
            "fn_04", "function", "ROW_NUMBER() OVER (PARTITION BY ...)",
            "services/series.py:70",
            "SELECT point_id, occurred_at FROM ("
            "SELECT point_id, occurred_at, "
            "ROW_NUMBER() OVER (PARTITION BY point_id ORDER BY occurred_at DESC) AS rn "
            "FROM jac_spc_violation) t WHERE rn <= %s ORDER BY point_id, occurred_at",
            params=(5,),
            needs=("jac_spc_violation",),
        ),
        Case(
            "fn_05", "function", "LAG(...) OVER (PARTITION BY ...)",
            "services/quality.py:129",
            "SELECT point_id, occurred_at, "
            "LAG(sample_value) OVER (PARTITION BY point_id ORDER BY occurred_at) AS prev "
            "FROM jac_spc_violation",
            needs=("jac_spc_violation",),
        ),
        Case(
            "fn_06", "function", "CONCAT 多列拼接",
            "services/rectify.py",
            "SELECT CONCAT(supplier_code, '-', material_no) AS key_ "
            "FROM jac_supplier_spc_limit",
            needs=("jac_supplier_spc_limit",),
        ),
        Case(
            "fn_07", "function", "CAST(x AS CHAR) MySQL 类型名",
            "services/inspect.py",
            "SELECT CAST(value AS CHAR) AS v FROM jac_alarm_event",
            needs=("jac_alarm_event",),
        ),
        Case(
            "fn_08", "function", "CAST(x AS SIGNED) MySQL 整数类型",
            "services/inspect.py",
            "SELECT CAST(value AS SIGNED) AS v FROM jac_alarm_event",
            needs=("jac_alarm_event",),
        ),
        Case(
            "fn_09", "function", "MIN(DATE(col)) / MAX(DATE(col))",
            "skills/jac-capa-closure/scripts/main.py:131",
            "SELECT MIN(DATE(create_time)) AS d0, MAX(DATE(create_time)) AS d1 "
            "FROM jac_rectify_ticket",
            needs=("jac_rectify_ticket",),
        ),
    ]

    # ── 4.9 分页与子查询计数 ──────────────────────────────────────
    cases += [
        Case(
            "pg_01", "pagination", "LIMIT n OFFSET m 字面量",
            "dao/base.py:323",
            "SELECT id FROM jac_message ORDER BY id ASC LIMIT 10 OFFSET 0",
            needs=("jac_message",),
        ),
        Case(
            "pg_02", "pagination", "LIMIT %s OFFSET %s 参数化",
            "dao/base.py:322",
            "SELECT id FROM jac_message ORDER BY id ASC LIMIT %s OFFSET %s",
            params=(20, 0),
            needs=("jac_message",),
        ),
        Case(
            "pg_03", "pagination", "LIMIT %s 单独参数化",
            "dao/attachment_dao.py:84",
            "SELECT attachment_id FROM `jac_attachment` ORDER BY id ASC LIMIT %s",
            params=(50,),
            needs=("jac_attachment",),
        ),
        Case(
            "pg_04", "pagination", "SELECT COUNT(*) FROM (分页查询) t",
            "dao/base.py:322",
            "SELECT COUNT(*) AS n FROM ("
            "SELECT id FROM jac_message WHERE thread_id = %s ORDER BY id ASC LIMIT %s OFFSET %s) t",
            params=(f"{RID}-t1", 20, 0),
            needs=("jac_message",),
        ),
        Case(
            "pg_05", "pagination", "存证台账分页：COUNT(*) 包子查询 + ORDER BY 非选择列",
            "services/evidence.py:784",
            "SELECT COUNT(*) AS n FROM ("
            "SELECT id, kind, ref_id, status FROM jac_evidence WHERE status = %s "
            "ORDER BY chained_at DESC) t",
            params=("chained",),
            needs=("jac_evidence",),
            note=("dao.base.paginate 的真实形状：ORDER BY 的列不在 SELECT 列表里，"
                  "PG 系允许，但必须现场钉住；已裁剪列，保留原构造"),
        ),
    ]

    # ── 4.10 JSON 列读写 ─────────────────────────────────────────
    cases += [
        Case(
            "js_01", "json", "JSON 列写入（Python json.dumps 字符串）",
            "dao/archive_dao.py:273",
            "INSERT INTO jac_message (thread_id, role, content, tool_calls) "
            "VALUES (%s, %s, %s, %s)",
            params=(f"{RID}-t1", "assistant", "x", '{"calls": [{"name": "a"}]}'),
            needs=("jac_message",),
        ),
        Case(
            "js_02", "json", "JSON 列读取并按 IS NOT NULL 过滤",
            "services/inspect.py",
            "SELECT id, payload FROM jac_alarm_event WHERE payload IS NOT NULL",
            needs=("jac_alarm_event",),
        ),
        Case(
            "js_03", "json", "JSON NOT NULL 列写入",
            "services/ts_snapshot.py:246",
            "INSERT INTO jac_ts_summary_snapshot "
            "(snapshot_key, snapshot_at, window_start, window_stop, payload, generated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            params=(
                f"{RID}-SUM", "2026-12-08 10:00:00.000", "2026-12-07 10:00:00.000",
                "2026-12-08 10:00:00.000", '{"rows": 0}', "2026-12-08 10:00:00.000",
            ),
            needs=("jac_ts_summary_snapshot",),
        ),
        Case(
            "js_04", "json", "JSON 列 UPDATE 覆盖",
            "services/inspect.py:414",
            "UPDATE jac_alarm_event SET payload = %s WHERE alarm_id = %s",
            params=('{"updated": true}', f"{RID}-ALM"),
            needs=("jac_alarm_event",),
        ),
        Case(
            "js_05", "json", "PFMEA 审计 before_json/after_json 往返",
            "services/fmea.py::audit_event",
            steps=(
                ("INSERT INTO `jac_fmea_audit` (audit_id, entity_type, entity_id, "
                 "action, before_json, after_json, actor, role, source) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                 (f"{RID}-AUD", "pfmea", f"{RID}-FM", "create", None,
                  '{"version": 1}', "tester", "admin", "api")),
                ("SELECT `after_json` FROM `jac_fmea_audit` WHERE audit_id = %s",
                 (f"{RID}-AUD",)),
            ),
            needs=("jac_fmea_audit",),
            check=_json_roundtrip("version"),
            note="before_json 允许 NULL，after_json 写入后必须能被 json.loads",
        ),
        Case(
            "js_06", "json", "知识库分片 embedding JSON 列读写",
            "services/kb_service.py::index_document",
            steps=(
                ("INSERT INTO `jac_kb_document` (doc_id, title, sha256, stored_path, "
                 "category, uploaded_at) VALUES (%s, %s, %s, %s, %s, %s)",
                 (f"{RID}-DOC", "回归文档", "0" * 64, f"uploads/{RID}.docx",
                  "pfmea", "2026-12-08 10:00:00.000")),
                ("INSERT INTO `jac_kb_chunk` (doc_id, seq, content, embedding) "
                 "VALUES (%s, %s, %s, %s)",
                 (f"{RID}-DOC", 0, "PFMEA 回归分片", '[0.1, 0.2, 0.3]')),
                ("SELECT `embedding` FROM `jac_kb_chunk` WHERE doc_id = %s AND seq = %s",
                 (f"{RID}-DOC", 0)),
            ),
            needs=("jac_kb_document", "jac_kb_chunk"),
            check=lambda _c, rows: None if (
                rows and json.loads(rows[0][0]) == [0.1, 0.2, 0.3]
            ) else f"期望 embedding 读回 [0.1, 0.2, 0.3]，实际 {rows[:1]}",
            note="embedding 在 MySQL 是 JSON NULL；只做字符串往返，不依赖向量函数",
        ),
    ]

    # ── 4.10.1 PFMEA 工作台 CRUD / 审核 / 图同步 ───────────────────
    cases += [
        Case(
            "fmea_01", "misc", "PFMEA 记录新增（含置信度与来源摘录）",
            "services/fmea.py::create_record",
            "INSERT INTO `jac_pfmea_record` (fm_id, origin, process_name, equipment_id, "
            "failure_mode, failure_cause, dim_category, severity_s, occurrence_o, "
            "detection_d, rpn, source_excerpt, confidence, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            params=(
                f"{RID}-FM", "extract", "中涂喷房", "EQ-MQ-03", "喷涂膜厚不均",
                "雾化器转速漂移", "参数层", 8, 5, 4, 160, "因雾化器转速漂移导致膜厚不均",
                0.8750, "2026-12-08 10:00:00.000", "2026-12-08 10:00:00.000",
            ),
            needs=("jac_pfmea_record",),
        ),
        Case(
            "fmea_02", "misc", "PFMEA 记录软删除（版本号递增）",
            "services/fmea.py::soft_delete_record",
            "UPDATE `jac_pfmea_record` SET is_deleted = %s, deleted_by = %s, "
            "deleted_at = %s, updated_by = %s, updated_at = %s, version = version + 1 "
            "WHERE fm_id = %s AND is_deleted = %s",
            params=(1, "tester", "2026-12-08 10:05:00.000", "tester",
                    "2026-12-08 10:05:00.000", f"{RID}-FM", 0),
            needs=("jac_pfmea_record",),
        ),
        Case(
            "fmea_03", "misc", "PFMEA 覆盖列表筛选与 RPN 排序",
            "services/fmea.py::list_records",
            "SELECT fm_id, process_name, failure_mode, rpn FROM `jac_pfmea_record` "
            "WHERE is_deleted = %s AND process_name LIKE %s ORDER BY rpn DESC LIMIT %s",
            params=(0, "%中涂%", 20),
            needs=("jac_pfmea_record",),
        ),
        Case(
            "fmea_04", "misc", "PFMEA 抽取任务创建",
            "services/fmea_extract.py::create_job",
            "INSERT INTO `jac_fmea_extract_job` (job_id, doc_id, status, chunk_total, "
            "operator, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
            params=(f"{RID}-JOB", f"{RID}-DOC", "queued", 12, "tester",
                    "2026-12-08 10:00:00.000"),
            needs=("jac_fmea_extract_job",),
        ),
        Case(
            "fmea_05", "misc", "PFMEA 抽取候选写入",
            "services/fmea_extract.py::save_candidates",
            "INSERT INTO `jac_fmea_extract_candidate` (candidate_id, job_id, doc_id, "
            "chunk_id, chunk_seq, failure_mode, failure_cause, dim_category, "
            "source_excerpt, confidence, normalized_key, suggested_action, status, "
            "created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            params=(
                f"{RID}-CAND", f"{RID}-JOB", f"{RID}-DOC", 1, 0, "喷涂膜厚不均",
                "雾化器转速漂移", "参数层", "因雾化器转速漂移导致膜厚不均", 0.8750,
                "中涂|喷涂膜厚不均|雾化器转速漂移", "create", "pending_review",
                "2026-12-08 10:01:00.000",
            ),
            needs=("jac_fmea_extract_candidate",),
        ),
        Case(
            "fmea_06", "misc", "PFMEA 候选审核通过回写",
            "services/fmea_extract.py::review_candidate",
            "UPDATE `jac_fmea_extract_candidate` SET status = %s, review_note = %s, "
            "reviewed_by = %s, reviewed_at = %s, created_fm_id = %s "
            "WHERE candidate_id = %s AND status = %s",
            params=("approved", "通过", "tester", "2026-12-08 10:02:00.000",
                    f"{RID}-FM", f"{RID}-CAND", "pending_review"),
            needs=("jac_fmea_extract_candidate",),
        ),
        Case(
            "fmea_07", "misc", "PFMEA 候选按任务与状态分页",
            "services/fmea_extract.py::list_candidates",
            "SELECT candidate_id, failure_mode, status FROM `jac_fmea_extract_candidate` "
            "WHERE job_id = %s AND status = %s ORDER BY id ASC LIMIT %s OFFSET %s",
            params=(f"{RID}-JOB", "pending_review", 20, 0),
            needs=("jac_fmea_extract_candidate",),
        ),
        Case(
            "up_10", "upsert", "PFMEA 图同步 outbox 幂等 upsert 并重置状态",
            "services/fmea.py::enqueue_graph_sync",
            steps=(
                ("INSERT INTO `jac_fmea_graph_sync` (fm_id, desired_op, status, "
                 "attempts, updated_at) VALUES (%s, %s, %s, %s, %s) "
                 "ON DUPLICATE KEY UPDATE desired_op = VALUES(desired_op), "
                 "status = 'pending', attempts = 0, last_error = NULL, "
                 "updated_at = VALUES(updated_at), synced_at = NULL",
                 (f"{RID}-FM", "upsert", "pending", 0, "2026-12-08 10:00:00.000")),
                ("INSERT INTO `jac_fmea_graph_sync` (fm_id, desired_op, status, "
                 "attempts, updated_at) VALUES (%s, %s, %s, %s, %s) "
                 "ON DUPLICATE KEY UPDATE desired_op = VALUES(desired_op), "
                 "status = 'pending', attempts = 0, last_error = NULL, "
                 "updated_at = VALUES(updated_at), synced_at = NULL",
                 (f"{RID}-FM", "delete", "failed", 3, "2026-12-08 10:03:00.000")),
                ("SELECT desired_op, status, attempts, last_error, synced_at "
                 "FROM `jac_fmea_graph_sync` WHERE fm_id = %s",
                 (f"{RID}-FM",)),
            ),
            needs=("jac_fmea_graph_sync",),
            check=lambda _c, rows: None if (
                rows and str(rows[0][0]) == "delete" and str(rows[0][1]) == "pending"
                and int(rows[0][2]) == 0 and rows[0][3] is None and rows[0][4] is None
            ) else f"期望 (delete, pending, 0, None, None)，实际 {rows[:1]}",
            fail_kind="namespace",
            note="重复 enqueue 必须覆盖 desired_op 并重置 attempts/last_error/synced_at",
        ),
    ]

    # ── 4.11 元数据查询 ──────────────────────────────────────────
    cases += [
        Case(
            "md_01", "metadata", "information_schema.COLUMNS 取列结构",
            "dao/base.py:419",
            "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
            "COLUMN_KEY AS col_key, COLUMN_DEFAULT AS default_value, COLUMN_COMMENT AS comment "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
            "ORDER BY ORDINAL_POSITION",
            params=(SCHEMA_SENTINEL, "jac_conversation"),
            schema=SCHEMA_ARCHIVE,
            check=_rows_at_least(1),
            note="COLUMN_TYPE/COLUMN_KEY/COLUMN_COMMENT 是 MySQL 扩展列，需兼容视图支撑",
        ),
        Case(
            "md_02", "metadata", "TABLE_SCHEMA = DATABASE()",
            "skills/_shared/jac_db.py:128",
            "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
            "COLUMN_COMMENT AS comment FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
            params=("jac_conversation",),
            schema=SCHEMA_ARCHIVE,
            check=_rows_at_least(1),
            fail_kind="namespace",
            note="MySQL 里 TABLE_SCHEMA=库名=DATABASE()；GaussDB 里 TABLE_SCHEMA=schema 名、"
                 "DATABASE()=库名，两者不等 → 查不到列，下游 ensure_columns 会误判"
                 "「缺列」而重复 ALTER。修法：改成 current_schema() 或写死 schema 名（见 alt_00）",
        ),
        Case(
            "md_03", "metadata", "information_schema.TABLES 计数",
            "core/config_manager.py:510",
            "SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s",
            params=(SCHEMA_SENTINEL,),
            schema=SCHEMA_ARCHIVE,
            check=_rows_at_least(1),
        ),
        Case(
            "md_04", "metadata", "information_schema.SCHEMATA 探库",
            "db_schema/__init__.py:140",
            "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
            params=(SCHEMA_SENTINEL,),
            schema=SCHEMA_ARCHIVE,
            check=_rows_at_least(1),
            note="验证 schema 建出来了（对应 MySQL 的「库是否存在」探活）",
        ),
        Case(
            "md_05", "metadata", "SELECT DATABASE(), VERSION()",
            "core/config_manager.py:509",
            "SELECT DATABASE() AS db, VERSION() AS ver",
        ),
        Case(
            "md_06", "metadata", "SHOW TABLES",
            "运维排查常用",
            "SHOW TABLES",
        ),
        Case(
            "md_07", "metadata", "DESC 表结构",
            "运维排查常用",
            "DESC jac_conversation",
            needs=("jac_conversation",),
        ),
        Case(
            "md_08", "metadata", "SHOW CREATE TABLE",
            "运维排查常用",
            "SHOW CREATE TABLE jac_conversation",
            needs=("jac_conversation",),
        ),
        Case(
            "md_09", "metadata", "DATABASE() 与 current_schema() 语义对照",
            "迁移语义差异（新增）",
            "SELECT DATABASE() AS db, current_schema() AS sch, "
            "current_database() AS db2",
            check=lambda _c, rows: None if rows and str(rows[0][0]) == str(rows[0][1])
            else ("DATABASE()=" + (str(rows[0][0]) if rows else "?")
                  + " 而 current_schema()=" + (str(rows[0][1]) if rows else "?")
                  + "，两者不等 → 依赖 ``TABLE_SCHEMA=DATABASE()`` 的地方会全部查空"),
            fail_kind="namespace",
            note="MySQL 里两者恒相等，GaussDB 里 db=schema 时才相等",
        ),
    ]

    # ── 4.12 MES 业务库查询（24 张 mes_* 表）──────────────────
    cases += [
        Case(
            "mes_01", "mes_query", "SPC 能力指数全表聚合（LAG + STDDEV_SAMP）",
            "services/quality.py:117",
            "SELECT point_id, COUNT(*) AS n, MIN(measure_value) AS vmin, "
            "MAX(measure_value) AS vmax, AVG(measure_value) AS vavg, "
            "STDDEV_SAMP(measure_value) AS vsd "
            "FROM mes_paint_param_result GROUP BY point_id ORDER BY point_id",
            needs=("mes_paint_param_result",),
        ),
        Case(
            "mes_02", "mes_query", "批次明细按车汇总（SUM 布尔 + MIN/MAX + 多列排序）",
            "services/trace.py:407",
            "SELECT vin, COUNT(*) AS total, SUM(status_code = 'NOK') AS nok, "
            "MIN(ts) AS t0, MAX(ts) AS t1 FROM mes_paint_param_result "
            "WHERE batch_no = %s GROUP BY vin ORDER BY nok DESC, vin",
            params=("LOT-MQ-2610-B",),
            needs=("mes_paint_param_result",),
        ),
        Case(
            "mes_03", "mes_query", "跨 schema 查询 jac_paint_agent.jac_request_log",
            "services/datahub.py:460（按 path 统计调用量）",
            "SELECT path, COUNT(*) AS c FROM jac_paint_agent.jac_request_log "
            "GROUP BY path",
            needs=("jac_request_log",),
            schema=SCHEMA_ARCHIVE,
            note=("MES 侧代码访问归档库的真实路径，测的是 schema 横跨能否成立；"
                  "这里必须跟真实代码一模一样，否则测的是测试脚手架"),
        ),
        Case(
            "mes_04", "mes_query", "工序规范点检（DISTINCT 子查询 IN）",
            "skills/jac-data-quality/scripts/main.py:266",
            "SELECT DISTINCT point_id FROM mes_paint_process_spec",
            needs=("mes_paint_process_spec",),
        ),
        Case(
            "mes_05", "mes_query", "状态分布 GROUP BY + 排序",
            "skills/jac-data-quality/scripts/main.py:410",
            "SELECT status_code AS s, COUNT(*) AS n FROM mes_paint_param_result "
            "GROUP BY status_code ORDER BY n DESC",
            needs=("mes_paint_param_result",),
        ),
        Case(
            "mes_06", "mes_query", "两表连接（曲线特征 × 参数结果）",
            "skills/jac-data-quality/scripts/main.py:359",
            "SELECT COUNT(*) AS n FROM mes_paint_curve_feature c "
            "JOIN mes_paint_param_result p ON p.record_id = c.record_id",
            needs=("mes_paint_curve_feature", "mes_paint_param_result"),
        ),
        Case(
            "mes_07", "mes_query", "设备健康快照多指标一次聚合",
            "skills/jac-data-quality/scripts/main.py:330",
            "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq, "
            "COUNT(DISTINCT snapshot_date) AS n_snap FROM mes_equipment_health",
            needs=("mes_equipment_health",),
        ),
    ]

    # ── 4.13 其他（DELETE LIMIT / IN 列表 / 自赋值抑制 ON UPDATE）───
    cases += [
        Case(
            "ms_01", "misc", "DELETE ... LIMIT（MySQL 扩展）",
            "services/ts_snapshot.py:405",
            "DELETE FROM jac_ts_anomaly_segment WHERE start_at < %s LIMIT 5000",
            params=("2026-01-01 00:00:00.000",),
            needs=("jac_ts_anomaly_segment",),
        ),
        Case(
            "ms_02", "misc", "动态 IN (%s, %s) 列表",
            "dao/attachment_dao.py:119",
            "SELECT attachment_id FROM jac_attachment WHERE attachment_id IN (%s, %s)",
            params=(f"{RID}-a1", f"{RID}-a2"),
            needs=("jac_attachment",),
        ),
        Case(
            "ms_03", "misc", "updated_at = updated_at 抑制自动更新",
            "dao/archive_dao.py:151",
            "UPDATE jac_conversation SET title = %s, updated_at = updated_at "
            "WHERE thread_id = %s",
            params=("新标题", f"{RID}-conv"),
            needs=("jac_conversation",),
        ),
        Case(
            "ms_04", "misc", "LIKE %s 模糊查询",
            "dao/archive_dao.py:327",
            "SELECT id FROM jac_conversation WHERE (title LIKE %s OR thread_id LIKE %s)",
            params=("%回归%", f"%{RID}%"),
            needs=("jac_conversation",),
        ),
        Case(
            "ms_05", "misc", "SELECT ... ORDER BY 多列 + DESC",
            "services/spc.py:70",
            "SELECT id, alarm_id FROM jac_alarm_event "
            "ORDER BY last_seen_at DESC, id DESC LIMIT 50",
            needs=("jac_alarm_event",),
        ),
        Case(
            "ms_06", "misc", "COALESCE(%s, col) 参数优先",
            "services/rectify.py:623",
            "UPDATE jac_rectify_ticket SET verify_result = COALESCE(%s, verify_result) "
            "WHERE rw_no = %s",
            params=(None, f"{RID}-RW"),
            needs=("jac_rectify_ticket",),
        ),
        Case(
            "ms_07", "misc", "COUNT(DISTINCT a, b) 的多列写法（MySQL 扩展）",
            "skills/jac-anomaly-detection/scripts/main.py:857",
            "SELECT COUNT(*) AS raw_, "
            "COUNT(DISTINCT equipment_id, snapshot_date) AS uniq_ "
            "FROM mes_equipment_health",
            needs=("mes_equipment_health",),
            expect="FAIL",
            note=("MySQL 允许 COUNT(DISTINCT a, b)，PG 系内核只接受单列 DISTINCT，"
                  "实测报 42601/42809。若哪天 unexpected_pass，说明可以撤掉"
                  "ms_08 的改写与 CONCAT 拼接"),
        ),
        Case(
            "ms_08", "misc", "COUNT(DISTINCT CONCAT(a, '|', b)) 可移植多列去重",
            "skills/jac-anomaly-detection/scripts/main.py:857（改写后）",
            "SELECT COUNT(*) AS raw_, "
            "COUNT(DISTINCT CONCAT(equipment_id, '|', snapshot_date)) AS uniq_ "
            "FROM mes_equipment_health",
            needs=("mes_equipment_health",),
            note=("ms_07 的替代写法：拼成一个表达式再 DISTINCT，三种模式都能跑。"
                  "分隔符选 '|' 是因为设备号与 ISO 日期都不会包含它"),
        ),
        Case(
            "ms_09", "misc", "派生表批删（替代 DELETE ... LIMIT）",
            "services/ts_snapshot.py:420",
            "DELETE FROM jac_ts_anomaly_segment WHERE id IN ("
            "  SELECT id FROM (SELECT id FROM jac_ts_anomaly_segment "
            "                  WHERE start_at < %s ORDER BY id LIMIT 5000) AS _batch)",
            params=("1990-01-01 00:00:00.000",),
            needs=("jac_ts_anomaly_segment",),
            note=("cutoff 故意取 1990 年 —— 一条都删不到，只验证语法与「派生表最多"
                  "包一层」的结构是否被接受；行数下限不设"),
        ),
        Case(
            "ms_10", "misc", "存证补链：status IN (%s,%s) + ORDER BY + LIMIT 字面量",
            "services/evidence.py:557",
            "SELECT id, kind, ref_id, status FROM jac_evidence "
            "WHERE status IN (%s, %s) ORDER BY chained_at ASC LIMIT 20",
            params=("failed", "local_hash"),
            needs=("jac_evidence",),
            note="已裁剪列，保留原构造（LIKE / IN / LIMIT 都是两栈公共子集）",
        ),
        Case(
            "ms_11", "misc", "UPDATE 命中但值未变 → 存在性探测（不能靠 affected 判存在）",
            "services/evidence.py:279",
            steps=(
                ("INSERT INTO jac_evidence (kind, ref_id, sha256, payload, mode, status) "
                 "VALUES (%s, %s, %s, %s, %s, %s)",
                 ("trace", f"{RID}-EV1", "a" * 64, "{}", "mock", "local_hash")),
                ("UPDATE jac_evidence SET sha256 = %s, payload = %s, status = %s "
                 "WHERE kind = %s AND ref_id = %s",
                 ("a" * 64, "{}", "local_hash", "trace", f"{RID}-EV1")),
                ("SELECT 1 AS n FROM jac_evidence WHERE kind = %s AND ref_id = %s",
                 ("trace", f"{RID}-EV1")),
            ),
            needs=("jac_evidence",),
            note=("第 2 步的值与第 1 步完全相同：MySQL 返回 0（改变行数），"
                  "GaussDB 返回 1（匹配行数）。所以不能拿 affected==0 推断"
                  "「行不存在」去 INSERT —— MySQL 上会撞唯一键 1062。"
                  "第 3 步证明行确实在"),
        ),
    ]

    # ═══════════════════════════════════════════════════════════════════════
    # 4.14 现场待验证项（compat_probe）
    #
    # 这些用例执行的是**方言改写之后**的 SQL —— 也就是只在 ``dialect=gaussdb``
    # 分支上才会跑、开发机上永远走不到的写法。它们无法在本机验证（本机连不上
    # GaussDB），只能静态判断，所以每条都在现场机上跑一遍：
    #
    #   * ``expect="PASS"``  → 改写后的写法必须被 M 兼容库接受；
    #   * ``expect="FAIL"``  → 原 MySQL 写法**必须失败**。这不是"预期中的红"，
    #     而是把"这条写法就是不成立"钉成回归项：一旦某天它变成通过（记
    #     ``FAIL/unexpected_pass``），就说明不兼容清单里可以划掉一条。
    #
    # 判据故意收得很窄：expect=FAIL 的用例只有报出 42601/42883/0A000 这类
    # 语法/特性错误才算确认，报别的（表不存在、列不存在…）一律记
    # ``FAIL/unexpected_fail``，避免"顺手报了个 42P01 就被当成不兼容结论"。
    # ═══════════════════════════════════════════════════════════════════════
    cases += [
        # ── (a)(e) 软删后复用同 business key / 复活语义 ─────────────
        Case(
            "cp_01", "compat_probe", "软删后复用同一 thread_id：部分唯一索引只约束活跃行",
            "dao/archive_dao.py::_ensure_conversation_cur",
            steps=(
                ("INSERT INTO `jac_conversation` (thread_id, title, last_status) "
                 "VALUES (%s, %s, %s)",
                 (f"{RID}-pc1", "现场验证标题", "ok")),
                ("UPDATE `jac_conversation` SET is_deleted = 1 WHERE thread_id = %s",
                 (f"{RID}-pc1",)),
                ("INSERT INTO `jac_conversation` (thread_id, title, last_status) "
                 "VALUES (%s, %s, %s)",
                 (f"{RID}-pc1", "重建标题", "running")),
                ("SELECT COUNT(*) AS total, "
                 "SUM(CASE WHEN is_deleted = 0 THEN 1 ELSE 0 END) AS active_n, "
                 "MAX(CASE WHEN is_deleted = 0 THEN title ELSE '' END) AS active_title "
                 "FROM `jac_conversation` WHERE thread_id = %s",
                 (f"{RID}-pc1",)),
            ),
            needs=("jac_conversation",),
            check=lambda _c, rows: None if (
                rows and int(rows[0][0]) == 2 and int(rows[0][1]) == 1
                and str(rows[0][2]) == "重建标题"
            ) else (
                f"期望 (总行数=2, 活跃=1, 活跃标题=重建标题)，实际 {rows[:1]}"
            ),
            fail_kind="namespace",
            note=("旧严格唯一索引会阻止软删后重建同 thread_id；新部分唯一索引 "
                  "WHERE is_deleted = 0 只对活跃行唯一，软删历史可保留"),
        ),
        Case(
            "cp_02", "compat_probe", "复活软删会话：保留原非空标题与旧行",
            "dao/archive_dao.py::_ensure_conversation_cur",
            steps=(
                ("INSERT INTO `jac_conversation` (thread_id, title, last_status) "
                 "VALUES (%s, %s, %s)",
                 (f"{RID}-pc2", "首次标题", "ok")),
                ("UPDATE `jac_conversation` SET is_deleted = 1 WHERE thread_id = %s",
                 (f"{RID}-pc2",)),
                ("UPDATE `jac_conversation` SET is_deleted = 0, "
                 "title = CASE WHEN title = '' THEN %s ELSE title END, "
                 "last_status = COALESCE(%s, last_status) "
                 "WHERE thread_id = %s AND is_deleted = 1",
                 ("复活标题", "running", f"{RID}-pc2")),
                ("SELECT title, last_status, is_deleted, COUNT(*) OVER () AS n "
                 "FROM `jac_conversation` WHERE thread_id = %s",
                 (f"{RID}-pc2",)),
            ),
            needs=("jac_conversation",),
            check=lambda _c, rows: None if (
                rows and str(rows[0][0]) == "首次标题" and str(rows[0][1]) == "running"
                and int(rows[0][2]) == 0 and int(rows[0][3]) == 1
            ) else (
                f"期望 (title=首次标题, last_status=running, is_deleted=0, 行数=1)，"
                f"实际 {rows[:1]}"
            ),
            fail_kind="namespace",
            note=("生产代码先查活跃行、无则复活最新软删行；CASE WHEN 保留原有非空标题，"
                  "WHERE is_deleted = 1 防止重复复活"),
        ),
        Case(
            "cp_03", "compat_probe", "IF() 标量函数（M 兼容可用）",
            "dao/archive_dao.py（历史写法，已改用 CASE WHEN）",
            "SELECT IF(1 = 1, 'yes', 'no') AS v",
            needs=(),
            check=lambda _c, rows: None if (
                rows and str(rows[0][0]) == "yes"
            ) else f"期望 IF() 返回 yes，实际 {rows[:1]}",
            note=("现场意外通过：M 兼容库**支持** IF()。生产代码仍用 CASE WHEN，"
                  "那是为了 A/PG 模式可移植，不是 M 模式必需——别把改写回退掉，"
                  "也别再把这条当「必须失败」"),
        ),
        Case(
            "cp_26", "compat_probe", "部分唯一索引 WHERE is_deleted = 0：软删后同业务键可重建",
            "db_schema/__init__.py::active_unique_index_sql",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_active_uk_probe", None),
                ("CREATE TABLE %SCHEMA%.zz_active_uk_probe ("
                 "id BIGINT AUTO_INCREMENT PRIMARY KEY, "
                 "biz_key VARCHAR(32) NOT NULL, "
                 "is_deleted SMALLINT NOT NULL DEFAULT 0)", None),
                ("CREATE UNIQUE INDEX zz_active_uk_probe_uk "
                 "ON %SCHEMA%.zz_active_uk_probe (biz_key) WHERE is_deleted = 0",
                 None),
                ("INSERT INTO %SCHEMA%.zz_active_uk_probe (biz_key, is_deleted) "
                 "VALUES ('K1', 0)", None),
                ("UPDATE %SCHEMA%.zz_active_uk_probe SET is_deleted = 1 "
                 "WHERE biz_key = 'K1'", None),
                ("INSERT INTO %SCHEMA%.zz_active_uk_probe (biz_key, is_deleted) "
                 "VALUES ('K1', 0)", None),
                ("SELECT COUNT(*) AS total, "
                 "SUM(CASE WHEN is_deleted = 0 THEN 1 ELSE 0 END) AS active_n "
                 "FROM %SCHEMA%.zz_active_uk_probe WHERE biz_key = 'K1'", None),
            ),
            check=lambda _c, rows: None if (
                rows and int(rows[0][0]) == 2 and int(rows[0][1]) == 1
            ) else f"期望 (总行数=2, 活跃=1)，实际 {rows[:1]}",
            fail_kind="syntax",
            note=("验证 GaussDB M 兼容模式接受部分唯一索引 DDL，且软删行不阻塞同业务键重建；"
                  "生产建表与迁移脚本都依赖这一写法"),
        ),
        # ── (b) JSON 列写入 → 读回 ────────────────────────────────
        Case(
            "cp_04", "compat_probe", "JSON 列写入后原样读回（可 json.loads）",
            "dao/archive_dao.py:273",
            steps=(
                ("INSERT INTO `jac_message` (thread_id, role, content, `usage`) "
                 "VALUES (%s, %s, %s, %s)",
                 (f"{RID}-jt", "assistant", "json 探针", '{"total_tokens": 7}')),
                ("SELECT `usage` FROM `jac_message` WHERE thread_id = %s AND content = %s "
                 "ORDER BY id DESC LIMIT 1",
                 (f"{RID}-jt", "json 探针")),
            ),
            needs=("jac_message",),
            check=_json_roundtrip("total_tokens"),
            note="业务侧只做 json.dumps/loads 的文本往返，不依赖任何 JSON 函数",
        ),
        # ── (d) 方言时间片段 ──────────────────────────────────────
        Case(
            "cp_05", "compat_probe", "CURRENT_TIMESTAMP(3)（bump 的方言时间片段）",
            "dao/archive_dao.py:158 + core/db_driver.py::sql_now",
            "UPDATE `jac_conversation` SET "
            "message_count = message_count + %s, "
            "turn_count = turn_count + %s, "
            "last_status = COALESCE(%s, last_status), "
            "updated_at = CURRENT_TIMESTAMP(3) "
            "WHERE thread_id = %s",
            params=(1, 0, "ok", f"{RID}-pc1"),
            needs=("jac_conversation",),
            rowcount_min=1,
            note="NOW(3) 在 PG 系是 42883（now 不存在），必须换成 CURRENT_TIMESTAMP(3)",
        ),
        Case(
            "cp_06", "compat_probe", "CURRENT_TIMESTAMP(3) - INTERVAL %s SECOND（方言秒数）",
            "dao/archive_dao.py:279 + core/db_driver.py::sql_seconds_ago",
            "SELECT id FROM `jac_message` "
            "WHERE thread_id = %s AND role = %s AND content = %s "
            "AND created_at >= CURRENT_TIMESTAMP(3) - INTERVAL %s SECOND "
            "LIMIT 1",
            params=(f"{RID}-jt", "assistant", "json 探针", 120),
            needs=("jac_message",),
            note=("现场两连告：make_interval → 42883（内核源自 PG 9.2），"
                  "(%s * INTERVAL '1 second') → 42601 at \")\"（M 兼容的 INTERVAL "
                  "走 MySQL 文法 expr unit）→ 只能用 INTERVAL %s SECOND"),
        ),
        Case(
            "cp_07", "compat_probe", "DATE_ADD(%s, INTERVAL 1 DAY)（方言日期加天）",
            "dao/archive_dao.py:385 + core/db_driver.py::sql_add_days",
            "SELECT id FROM `jac_conversation` "
            "WHERE updated_at < DATE_ADD(%s, INTERVAL 1 DAY)",
            params=("2026-12-01 00:00:00",),
            needs=("jac_conversation",),
            note=("现场两连告：CAST(%s AS timestamp) → 42601 at \"timestamp\"（CAST 走 MySQL "
                  "文法），(%s + INTERVAL '1 day') → 42601 at \")\" → 直接用 DATE_ADD"),
        ),
        # ── (d2) 把现场两个真实报错钉成回归项 ────────────────────
        Case(
            "cp_20", "compat_probe", "【必须失败】make_interval(secs => %s)",
            "core/db_driver.py::sql_seconds_ago（修复前）",
            "SELECT id FROM `jac_message` "
            "WHERE created_at >= CURRENT_TIMESTAMP(3) - make_interval(secs => %s) "
            "LIMIT 1",
            params=(120,),
            needs=("jac_message",),
            expect="FAIL",
            note=("现场 42883 Function make_interval(secs := integer) does not exist。"
                  "若哪天变成 unexpected_pass（内核升级到 PG 9.4+），这条可以撤"),
        ),
        Case(
            "cp_21", "compat_probe", "【必须失败】CAST(%s AS timestamp)",
            "core/db_driver.py::sql_add_days（修复前）",
            "SELECT id FROM `jac_conversation` "
            "WHERE updated_at < CAST(%s AS timestamp)",
            params=("2026-12-01 00:00:00",),
            needs=("jac_conversation",),
            expect="FAIL",
            note=("现场 42601 syntax error at or near \"timestamp\"。"
                  "M 兼容的 CAST 只认 CHAR/DATE/DATETIME/DECIMAL/SIGNED 这类类型名"),
        ),
        Case(
            "cp_23", "compat_probe", "【必须失败】(%s * INTERVAL '1 second')",
            "core/db_driver.py::sql_seconds_ago（第二版，已回退）",
            "SELECT id FROM `jac_message` "
            "WHERE created_at >= CURRENT_TIMESTAMP(3) - (%s * INTERVAL '1 second') "
            "LIMIT 1",
            params=(120,),
            needs=("jac_message",),
            expect="FAIL",
            note=("现场 42601 syntax error at or near \")\"：M 兼容的 INTERVAL 走 MySQL "
                  "文法 expr unit，字符串字面量后面没有单位关键字就卡在 \")\" 上。"
                  "正确写法见 cp_06（INTERVAL %s SECOND）"),
        ),
        Case(
            "cp_24", "compat_probe", "【必须失败】(%s + INTERVAL '1 day')",
            "core/db_driver.py::sql_add_days（第二版，已回退）",
            "SELECT id FROM `jac_conversation` "
            "WHERE updated_at < (%s + INTERVAL '1 day')",
            params=("2026-12-01 00:00:00",),
            needs=("jac_conversation",),
            expect="FAIL",
            note=("现场 42601 syntax error at or near \")\"，同上；正确写法见 cp_07（DATE_ADD）"),
        ),
        # ── (h) 自增主键回填 ──────────────────────────────────────
        Case(
            "cp_25", "compat_probe", "INSERT ... RETURNING id（自增回填）",
            "core/db_driver.py::insert_returning / insert_id",
            "INSERT INTO `jac_message` (thread_id, role, content) "
            "VALUES (%s, %s, %s) RETURNING id",
            params=(f"{RID}-ret", "assistant", "RETURNING id 探针"),
            needs=("jac_message",),
            check=lambda _c, rows: None if (
                rows and int(rows[0][0]) > 0
            ) else f"期望 RETURNING 回填一个 >0 的自增 id，实际 {rows[:1]}",
            note=("生产写链路全靠这条：MySQL 侧取 cursor.lastrowid，GaussDB 侧由"
                  " db_driver 追加 RETURNING 再读第一行。若这条挂掉，所有 insert 的"
                  "主键都会是 0 —— 不会报错，只是静默丢 id"),
        ),
        # ── (f) INSERT IGNORE → 先查后插 ─────────────────────────
        Case(
            "cp_08", "compat_probe", "INSERT IGNORE（M 兼容可用）",
            "services/inspect.py:261（改写前）",
            "INSERT IGNORE INTO jac_inspect_task "
            "(task_id, kind, name, cron, enabled, params) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            params=(f"{RID}-ign", "spc", "忽略写法探针", "0 0 3 * * *", 1, "{}"),
            needs=("jac_inspect_task",),
            note=("现场意外通过：M 兼容库**支持** INSERT IGNORE。生产代码仍走先查后插"
                  "（cp_09）+ is_duplicate_key 兜并发，也是为了 A/PG 可移植"),
        ),
        Case(
            "cp_09", "compat_probe", "先查后插（替代 INSERT IGNORE）",
            "services/inspect.py:270",
            steps=(
                ("SELECT task_id FROM jac_inspect_task WHERE task_id = %s",
                 (f"{RID}-task",)),
                ("INSERT INTO jac_inspect_task "
                 "(task_id, kind, name, cron, enabled, params) "
                 "VALUES (%s, %s, %s, %s, %s, %s)",
                 (f"{RID}-task", "spc", "先查后插探针", "0 0 3 * * *", 1, '{"k": 1}')),
            ),
            needs=("jac_inspect_task",),
            rowcount_min=1,
            note=("并发撞键由 db_driver.is_duplicate_key() 判 23505 兜住，"
                  "不依赖 INSERT IGNORE"),
        ),
        # ── (g) 聚合替换 ────────────────────────────────────────
        Case(
            "cp_10", "compat_probe", "【必须失败】string_agg(DISTINCT x, ',')",
            "skills/jac-mysql-skill/scripts/main.py:152 + :274（改写前）",
            "SELECT level, COUNT(*) AS n, "
            "string_agg(DISTINCT status, ',') AS codes "
            "FROM jac_alarm_event GROUP BY level ORDER BY n DESC LIMIT 10",
            needs=("jac_alarm_event",),
            expect="FAIL",
            note=("现场 42601 syntax error at or near \")\"：M 兼容库聚合参数里"
                  "DISTINCT + 第二实参解析不了。所以 _severity_agg 改成候选重试，"
                  "GROUP_CONCAT 优先（见 cp_22）"),
        ),
        Case(
            "cp_22", "compat_probe", "GROUP_CONCAT(DISTINCT x ORDER BY x)（M 兼容可用）",
            "skills/jac-mysql-skill/scripts/main.py::_severity_agg",
            "SELECT defect_code, COUNT(*) AS n, "
            "GROUP_CONCAT(DISTINCT severity ORDER BY severity) AS severities "
            "FROM `mes_defect_event` GROUP BY defect_code ORDER BY n DESC LIMIT 10",
            needs=("mes_defect_event",),
            note=("现场实测 fn_01 同写法 PASS：M 兼容库支持 GROUP_CONCAT，"
                  "所以技能脚本先试它、string_agg 仅作兜底"),
        ),
        # ── (h) 自增重置的三条策略（生产 reset_autoinc_column 按序降级）──
        Case(
            "cp_11", "compat_probe",
            "【必须失败】ALTER COLUMN … RESTART WITH（现场 42601 的原始语句）",
            "tools/load_dump_to_gaussdb.py::reset_autoinc（修复前）",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_ai_probe1", None),
                ("CREATE TABLE %SCHEMA%.zz_ai_probe1 "
                 "(id BIGINT AUTO_INCREMENT PRIMARY KEY, tag VARCHAR(32))", None),
                ("ALTER TABLE %SCHEMA%.zz_ai_probe1 ALTER COLUMN id RESTART WITH 100", None),
            ),
            expect="FAIL",
            note=("identity 列的写法，M 兼容库里 AUTO_INCREMENT 由**序列**承载，"
                  "所以必然 42601；这条就是现场报错的可复现版本"),
        ),
        Case(
            "cp_12", "compat_probe", "【必须失败】ALTER SEQUENCE … RESTART WITH",
            "tools/migrate_to_gaussdb.py::reset_autoinc_column（降级为备用）",
            steps=(
                ("DROP SEQUENCE IF EXISTS %SCHEMA%.zz_seq_probe", None),
                ("CREATE SEQUENCE %SCHEMA%.zz_seq_probe START WITH 1", None),
                ("ALTER SEQUENCE %SCHEMA%.zz_seq_probe RESTART WITH 900", None),
                ("SELECT nextval('%SCHEMA%.zz_seq_probe')", None),
            ),
            expect="FAIL",
            note=("现场 0A000：ALTER SEQUENCE only supports MAXVALUE, CACHE and OWNER。"
                  "所以自增重置必须首选 ALTER TABLE … AUTO_INCREMENT = n（cp_13）"),
        ),
        Case(
            "cp_13", "compat_probe", "ALTER TABLE … AUTO_INCREMENT = n + 下一次取号",
            "tools/migrate_to_gaussdb.py::reset_autoinc_column（首选策略）",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_ai_probe2", None),
                ("CREATE TABLE %SCHEMA%.zz_ai_probe2 "
                 "(id BIGINT AUTO_INCREMENT PRIMARY KEY, tag VARCHAR(32))", None),
                ("ALTER TABLE %SCHEMA%.zz_ai_probe2 AUTO_INCREMENT = 500", None),
                ("INSERT INTO %SCHEMA%.zz_ai_probe2 (tag) VALUES ('probe')", None),
                ("SELECT id FROM %SCHEMA%.zz_ai_probe2 WHERE tag = 'probe'", None),
            ),
            check=_first_cell_equals(500),
            note=("MySQL 语义：AUTO_INCREMENT = n 表示**下一次取 n**（不像 setval 指向"
                  "已用值），所以第一条 INSERT 就是 500；上一轮把期望写成 501 是用例写错"),
        ),
        Case(
            "cp_14", "compat_probe", "【必须失败】setval(pg_get_serial_sequence(…))",
            "tools/load_dump_to_gaussdb.py::find_auto_sequence（降级为备用）",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_ai_probe3", None),
                ("CREATE TABLE %SCHEMA%.zz_ai_probe3 "
                 "(id BIGINT AUTO_INCREMENT PRIMARY KEY, tag VARCHAR(32))", None),
                ("SELECT setval(pg_get_serial_sequence('%SCHEMA%.zz_ai_probe3', 'id')"
                 "::regclass, 700, true)", None),
                ("INSERT INTO %SCHEMA%.zz_ai_probe3 (tag) VALUES ('probe')", None),
                ("SELECT id FROM %SCHEMA%.zz_ai_probe3 WHERE tag = 'probe'", None),
            ),
            expect="FAIL",
            note=("现场 0A000：cannot change sequence owned by auto_increment column。"
                  "两条序列策略只能当兜底，不能放在首选"),
        ),
        # ── (i) 元数据内省：列不能因索引 JOIN 而重复 ──────────────
        Case(
            "cp_15", "compat_probe", "pg_catalog 列内省（一列一行 + col_key 正确）",
            "core/db_driver.py:719（sql_columns 的 Gauss 分支）",
            "SELECT a.attname AS name, "
            "format_type(a.atttypid, a.atttypmod) AS type, "
            "CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END AS nullable, "
            "pg_get_expr(d.adbin, d.adrelid) AS default_value, "
            "COALESCE(col_description(c.oid, a.attnum), '') AS comment, "
            "CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index pki "
            "                    WHERE pki.indrelid = c.oid AND pki.indisprimary "
            "                      AND a.attnum = ANY(pki.indkey)) THEN 'PRI' "
            "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index uki "
            "                    WHERE uki.indrelid = c.oid AND uki.indisunique "
            "                      AND a.attnum = uki.indkey[0]) THEN 'UNI' "
            "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index mki "
            "                    WHERE mki.indrelid = c.oid "
            "                      AND a.attnum = mki.indkey[0]) THEN 'MUL' "
            "     ELSE '' END AS col_key "
            "FROM pg_catalog.pg_attribute a "
            "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_catalog.pg_attrdef d "
            "       ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
            "WHERE n.nspname = %s AND c.relname = %s "
            "  AND a.attnum > 0 AND NOT a.attisdropped "
            "ORDER BY a.attnum",
            params=(SCHEMA_SENTINEL, "jac_message"),
            needs=("jac_message",),
            check=_columns_are_unique({"id": "PRI", "thread_id": "MUL",
                                       "created_at": "", "content": ""}),
            fail_kind="namespace",
            note=("原来 LEFT JOIN pg_index 会让「一列属于 N 个索引」变成 N 行，"
                  "调用方拿到重复列名；这里断言一列一行、主键 PRI、"
                  "复合索引**非首列**（created_at）不给 MUL"),
        ),
        # ── (j) 运行期补列的类型清洗 ──────────────────────────────
        Case(
            "cp_16", "compat_probe", "补列 DDL 类型映射（DATETIME(3)/TINYINT/DOUBLE）",
            "db_schema/__init__.py::sanitize_column_ddl_for_gauss",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_alter_probe2", None),
                ("CREATE TABLE %SCHEMA%.zz_alter_probe2 (id BIGINT)", None),
                ("ALTER TABLE %SCHEMA%.zz_alter_probe2 ADD COLUMN c_ts TIMESTAMP(3)", None),
                ("ALTER TABLE %SCHEMA%.zz_alter_probe2 "
                 "ADD COLUMN c_flag SMALLINT DEFAULT 0", None),
                ("ALTER TABLE %SCHEMA%.zz_alter_probe2 "
                 "ADD COLUMN c_num DOUBLE PRECISION", None),
                ("ALTER TABLE %SCHEMA%.zz_alter_probe2 ADD COLUMN c_txt TEXT", None),
            ),
            note=("清洗后的写法；原来直接发 ADD COLUMN … DATETIME(3) 会 42601，"
                  "然后被 logger.warning 吞掉 → 启动后静默少 4 列"),
        ),
        Case(
            "cp_17", "compat_probe", "COMMENT ON COLUMN 单独发（PG 无内联 COMMENT）",
            "db_schema/__init__.py::ensure_columns",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_alter_probe3", None),
                ("CREATE TABLE %SCHEMA%.zz_alter_probe3 (id BIGINT)", None),
                ("ALTER TABLE %SCHEMA%.zz_alter_probe3 ADD COLUMN note VARCHAR(64)", None),
                ("COMMENT ON COLUMN %SCHEMA%.zz_alter_probe3.note IS '现场验证注释'", None),
            ),
            note="列注释必须拆成 COMMENT ON COLUMN，否则 ALTER 里带 COMMENT 会 42601",
        ),
        Case(
            "cp_18", "compat_probe", "DROP INDEX IF EXISTS schema.idx（PG 无 ON table）",
            "db_schema/__init__.py::prune_redundant_indexes",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_idx_probe", None),
                ("CREATE TABLE %SCHEMA%.zz_idx_probe (id BIGINT, k VARCHAR(8))", None),
                ("CREATE INDEX zz_idx_probe_k ON %SCHEMA%.zz_idx_probe (k)", None),
                ("DROP INDEX IF EXISTS %SCHEMA%.zz_idx_probe_k", None),
            ),
            note="MySQL 的 DROP INDEX x ON t 在 PG 系是语法错误，必须带 schema 且不带 ON",
        ),
        # ── (c) TIMESTAMP(3) 默认值（ON UPDATE 语义缺失的替代断言）────
        Case(
            "cp_19", "compat_probe", "TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3) 落到毫秒",
            "db_schema/sql/archive.sql:22（ON UPDATE 在 PG 系不存在）",
            steps=(
                ("DROP TABLE IF EXISTS %SCHEMA%.zz_ts_probe", None),
                ("CREATE TABLE %SCHEMA%.zz_ts_probe "
                 "(id BIGINT AUTO_INCREMENT PRIMARY KEY, tag VARCHAR(8), "
                 "ts TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3))", None),
                ("INSERT INTO %SCHEMA%.zz_ts_probe (tag) VALUES ('probe')", None),
                ("SELECT ts FROM %SCHEMA%.zz_ts_probe WHERE tag = 'probe'", None),
            ),
            check=_first_cell_not_null(),
            note=("MySQL 的 ``ON UPDATE CURRENT_TIMESTAMP(3)`` 在 PG 系没有对应语法，"
                  "只能靠代码显式赋时间；这条只验默认值本身成立（且带毫秒）"),
        ),
        # ── (d) 巡检台账：高频计划折叠 + 保留失败批次 ────────────
        Case(
            "misc_30", "misc", "台账折叠高频计划（NOT IN + OR 保失败）",
            "services/inspect.py:list_runs",
            "SELECT * FROM jac_inspect_run "
            "WHERE (task_id NOT IN (%s, %s) OR status = 'failed') "
            "ORDER BY started_at DESC, id DESC",
            params=("INS-HEALTH-DAILY", "INS-TS-LIMIT"),
            needs=("jac_inspect_run",),
            note="折叠是压噪不是藏事故：失败批次必须留在列表里",
        ),
        Case(
            "misc_31", "misc", "台账留存清理（先查 id 再 DELETE IN）",
            "services/inspect.py:cleanup_runs",
            "DELETE FROM jac_inspect_run WHERE run_id IN (%s, %s)",
            params=("__compat_probe_no_such_run_1__", "__compat_probe_no_such_run_2__"),
            needs=("jac_inspect_run",),
            note=("MySQL 不允许 DELETE … 子查询引用同表、GaussDB 不支持 DELETE … LIMIT，"
                  "所以必须先 SELECT run_id 再按 IN 删"),
        ),
    ]

    return cases


CASES = build_cases()


# ═══════════════════════════════════════════════════════════════════════════
# 5. MySQL → PostgreSQL/GaussDB 改写建议（只用于报告展示，不自动执行）
# ═══════════════════════════════════════════════════════════════════════════


def _split_top_level(text: str) -> list[str]:
    """按**顶层**逗号切分函数实参（忽略引号与括号内的逗号）。"""
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_quote = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_quote:
            cur.append(ch)
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":  # 转义的单引号
                    cur.append("'")
                    i += 2
                    continue
                in_quote = False
        elif ch == "'":
            in_quote = True
            cur.append(ch)
        elif ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _rewrite_if_functions(s: str) -> str:
    """把 MySQL ``IF(a, b, c)`` 改写为 ``CASE WHEN a THEN b ELSE c END``。

    用括号配平扫描而非正则 —— 实参里本身就可能含括号（如 ``VALUES(title)``）
    或逗号，正则很难正确切分。
    """
    pattern = re.compile(r"\bIF\s*\(", re.I)
    for _ in range(50):  # 嵌套 IF 需要多轮，最多 50 层，防死循环
        m = pattern.search(s)
        if not m:
            break
        # 跳过 CASE WHEN 等已改写的产物：以 IF( 开头才处理
        depth = 0
        end = -1
        i = m.end() - 1
        in_quote = False
        while i < len(s):
            ch = s[i]
            if in_quote:
                if ch == "'":
                    if i + 1 < len(s) and s[i + 1] == "'":
                        i += 2
                        continue
                    in_quote = False
            elif ch == "'":
                in_quote = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = i
                    break
            i += 1
        if end < 0:
            break
        args = _split_top_level(s[m.end():end])
        if len(args) != 3:
            # 不是三参数 IF（可能是存储过程里的其他用法），临时改名跳过这一处
            s = s[:m.start()] + "IFXPROC(" + s[m.end():]
            continue
        cond, then_v, else_v = (a.strip() for a in args)
        s = s[:m.start()] + f"CASE WHEN {cond} THEN {then_v} ELSE {else_v} END" + s[end + 1:]
    return s.replace("IFXPROC(", "IF(")


def mysql_to_pg(sql: str) -> str:
    """把常见 MySQL 构造翻译成 GaussDB(PG 内核) 写法，作为**失败项的改写建议**。

    只覆盖本项目实际出现的构造；翻译结果仅供参考，不会被执行。
    """
    s = sql

    # 反引号 → 双引号（PG 的标识符引用）
    s = s.replace("`", '"')

    # INSERT IGNORE
    s = re.sub(r"\bINSERT\s+IGNORE\s+INTO\b", "INSERT INTO", s, flags=re.I)

    # ON DUPLICATE KEY UPDATE col=VALUES(col) → ON CONFLICT (<唯一键>) DO UPDATE SET col=EXCLUDED.col
    if re.search(r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b", s, re.I):
        s = re.sub(r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b",
                   "ON CONFLICT (<唯一键列>) DO UPDATE SET", s, flags=re.I)
        s = re.sub(r"\bVALUES\s*\(\s*(\"?[A-Za-z0-9_]+\"?)\s*\)",
                   r"EXCLUDED.\1", s, flags=re.I)

    # MySQL IF(a, b, c) → CASE WHEN a THEN b ELSE c END（括号配平扫描，支持嵌套）
    s = _rewrite_if_functions(s)

    # 时间函数
    #
    # ⚠ 现场两次踩坑后的结论（M 兼容库）：``INTERVAL`` 走 **MySQL 文法**
    # ``INTERVAL expr unit``，所以 ``INTERVAL '1 second'``（PG 的字符串字面量写法）
    # 会在紧跟的 ``)`` 上 42601；``make_interval`` 又因内核源自 PG 9.2 而 42883。
    # 唯一两边都成立的形式是 ``INTERVAL <expr> SECOND``，因此这里的建议方向是
    # **往 MySQL 形态靠**，不是往 PG 字面量靠。
    s = re.sub(r"\bNOW\s*\(\s*3\s*\)", "CURRENT_TIMESTAMP(3)", s, flags=re.I)
    s = re.sub(r"\bNOW\s*\(\s*\)", "CURRENT_TIMESTAMP", s, flags=re.I)
    s = re.sub(r"\bCURDATE\s*\(\s*\)", "CURRENT_DATE", s, flags=re.I)
    # DATE_ADD / DATE_SUB 在 M 兼容库本来就能跑，保持原样（只提示，不改写）
    s = re.sub(r"make_interval\s*\(\s*secs\s*(?::=|=>|=)\s*([^()]+?)\)",
               r"INTERVAL \1 SECOND", s, flags=re.I)
    # CAST(...) 先化简，下一步 interval 相加才能匹配到常量的简单形式
    s = re.sub(r"CAST\s*\(\s*([^()]+?)\s+AS\s+timestamp\s*\)", r"\1", s, flags=re.I)
    s = re.sub(r"\(\s*([^()]+?)\s*\*\s*INTERVAL\s+'1 second'\s*\)",
               r"INTERVAL \1 SECOND", s, flags=re.I)
    s = re.sub(r"\(\s*([^()]+?)\s*\+\s*INTERVAL\s+'(\d+) day'\s*\)",
               r"DATE_ADD(\1, INTERVAL \2 DAY)", s, flags=re.I)
    s = re.sub(r"-\s*INTERVAL\s+'(\d+) second'", r"- INTERVAL \1 SECOND", s, flags=re.I)
    s = re.sub(r"-\s*INTERVAL\s+'(\d+) day'", r"- INTERVAL \1 DAY", s, flags=re.I)

    # GROUP_CONCAT(DISTINCT x ORDER BY y) → STRING_AGG(DISTINCT x, ',' ORDER BY y)
    s = re.sub(r"GROUP_CONCAT\s*\(\s*DISTINCT\s+([^()]+?)\s+ORDER\s+BY\s+([^()]+?)\)",
               r"STRING_AGG(DISTINCT \1, ',' ORDER BY \2)", s, flags=re.I)

    # ORDER BY FIELD(col,'a','b') → ORDER BY CASE col WHEN 'a' THEN 1 ... END
    def _field_repl(m: re.Match[str]) -> str:
        col = m.group(1).strip()
        vals = [v.strip() for v in m.group(2).split(",") if v.strip()]
        whens = " ".join(f"WHEN {v} THEN {i + 1}" for i, v in enumerate(vals))
        return f"ORDER BY CASE {col} {whens} ELSE {len(vals) + 1} END"

    s = re.sub(r"ORDER\s+BY\s+FIELD\s*\(\s*([A-Za-z0-9_\"\.]+)\s*,([^()]+?)\)",
               _field_repl, s, flags=re.I)

    # SUM(布尔表达式) → SUM(CASE WHEN ... THEN 1 ELSE 0 END)
    s = re.sub(r"\bSUM\s*\(\s*([A-Za-z0-9_\"\.]+)\s*(=|<>|!=)\s*('(?:[^']|'')*'|-?\d+(?:\.\d+)?)\s*\)",
               r"SUM(CASE WHEN \1 \2 \3 THEN 1 ELSE 0 END)", s, flags=re.I)
    s = re.sub(r"\bSUM\s*\(\s*([A-Za-z0-9_\"\.]+)\s+IS\s+NULL\s*\)",
               r"SUM(CASE WHEN \1 IS NULL THEN 1 ELSE 0 END)", s, flags=re.I)

    # CAST 目标类型
    s = re.sub(r"\bAS\s+CHAR\b", "AS TEXT", s, flags=re.I)
    s = re.sub(r"\bAS\s+SIGNED\b", "AS BIGINT", s, flags=re.I)

    # DATABASE()
    s = re.sub(r"\bDATABASE\s*\(\s*\)", "current_schema()", s, flags=re.I)

    # DELETE ... LIMIT n → DELETE ... WHERE ctid IN (SELECT ctid ... LIMIT n)
    if re.search(r"\bDELETE\s+FROM\b", s, re.I) and re.search(r"\bLIMIT\b", s, re.I):
        s = re.sub(r"\s+LIMIT\s+\d+\s*$",
                   "\n-- PG 不支持 DELETE ... LIMIT，改用 ctid 子查询：\n"
                   "-- WHERE ctid IN (SELECT ctid FROM <同表> WHERE <同条件> LIMIT n)",
                   s, flags=re.I)

    # information_schema 的 MySQL 专有列
    if "information_schema" in s.lower():
        s = re.sub(r"\bCOLUMN_TYPE\b", "data_type", s, flags=re.I)
        s = re.sub(r"\bCOLUMN_COMMENT\b",
                   "col_description((table_schema||'.'||table_name)::regclass::oid, ordinal_position)",
                   s, flags=re.I)
        s = re.sub(r"\bCOLUMN_KEY\b",
                   "CASE WHEN column_name IN (SELECT column_name FROM information_schema.key_column_usage "
                   "WHERE table_schema = c.table_schema AND table_name = c.table_name) "
                   "THEN 'PRI' ELSE '' END", s, flags=re.I)

    return s.strip()


#: 影子表的自增列写法降级顺序：先是标准 identity，再试 serial，最后退化为普通列
IDENTITY_MODES = ("identity", "serial", "plain")


def identity_modes() -> tuple[str, ...]:
    """影子表自增列的尝试顺序。

    M 兼容库原生支持 ``AUTO_INCREMENT``，所以先原样保留（语义不变形）；PG 兼容库
    直接试标准 ``IDENTITY``，避免每次都白撞一次语法错误。
    """
    if IDENT_QUOTE == "`":
        return ("autoinc",) + IDENTITY_MODES
    return IDENTITY_MODES

#: 标识符引用符。**运行时由 `detect_ident_quote()` 覆盖。**
#: GaussDB 的 M/B（MySQL）兼容模式沿用 MySQL 语义：`"..."` 是**字符串字面量**，
#: 只有反引号 `` ` `` 能引用标识符；PG 兼容模式反之。用错就会得到
#: `syntax error at or near ""表名""` —— 这正是首轮真实跑测中全部建表语句全灭的原因。
IDENT_QUOTE = '"'


def qualify_table(sql: str, schema: str, *, quote: str | None = None) -> str:
    """给 ``CREATE TABLE [IF NOT EXISTS] 表名`` 加上 schema 前缀（已限定则不动）。

    ``quote`` 为空串时输出裸标识符（该实例两种引用符都不可用时）。
    """
    if not schema:
        return sql
    q = IDENT_QUOTE if quote is None else quote

    def _repl(m: re.Match[str]) -> str:
        head, name = m.group(1), m.group(2)
        bare = name.strip('"`')
        if "." in bare:
            return m.group(0)
        return f"{head}{q}{schema}{q}.{q}{bare}{q}"

    return re.sub(
        r'(?i)(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(["`]?[A-Za-z0-9_]+["`]?)',
        _repl, sql, count=1,
    )


def qualify_refs(sql: str, *, quote: str | None = None) -> str:
    """给 ``FROM/JOIN/INTO/UPDATE`` 后面的**已知表名**补上 schema 前缀。

    只在 ``search_path`` 不生效时才调用：M 兼容库可能接受 ``SET search_path``
    却仍按默认 schema 解析，此时不显式限定就会整批 42P01。
    未知标识符（子查询、系统表、别名）原样返回。
    """
    q = IDENT_QUOTE if quote is None else quote

    def _repl(m: re.Match[str]) -> str:
        kw, op, name, cl = m.group(1), m.group(2), m.group(3), m.group(4)
        schema = SCHEMA_OF_TABLE.get(name) or SCHEMA_OF_TABLE.get(name.lower())
        if not schema:
            return m.group(0)
        cl = cl or (q if q else op)
        return f"{kw} {q}{schema}{q}.{cl}{name}{cl}"

    return re.sub(
        r"(?i)\b((?:FROM|JOIN|INTO|UPDATE))\s+([\"`]?)([A-Za-z_][A-Za-z0-9_]*)([\"`]?)",
        _repl, sql,
    )


def _find_matching_paren(sql: str, open_idx: int) -> int | None:
    """返回 ``sql[open_idx]`` 对应的右括号位置（忽略单引号字符串内的括号）。"""
    depth = 0
    in_quote = False
    i = open_idx
    while i < len(sql):
        ch = sql[i]
        if in_quote:
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2
                    continue
                in_quote = False
        elif ch == "'":
            in_quote = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def strip_managed_unique_key_clauses(sql: str) -> str:
    """删除软删表受管的唯一键子句，以及无法直译的函数表达式索引子句。

    两种必须摘掉：

    * 旧严格唯一索引 ``jac_conversation_uk_thread_id`` /
      ``jac_pfmea_record_uk_fm_id``：软删后要能复用业务键，改由独立的
      ``WHERE is_deleted = 0`` 部分唯一索引承担；
    * MySQL 8 函数唯一索引 ``((CASE WHEN is_deleted = 0 THEN key ELSE NULL END))``：
      PG 系建表体内不支持该语法，GaussDB 侧同样由独立的部分唯一索引承担。

    只删索引子句本身，逗号留给后续的 ``,\s*,`` / ``,\s*\)`` 清理，
    避免把相邻列定义之间的逗号一并吃掉。
    """
    pattern = re.compile(
        r"(?i)\b(?:UNIQUE\s+|FULLTEXT\s+|SPATIAL\s+)?(?:KEY|INDEX)\s+"
        r"`?([A-Za-z0-9_]+)`?\s*\("
    )
    pieces: list[str] = []
    pos = 0
    for m in pattern.finditer(sql):
        if m.start() < pos:
            continue
        open_idx = m.end() - 1
        close_idx = _find_matching_paren(sql, open_idx)
        if close_idx is None:
            continue
        name = m.group(1)
        inner = sql[open_idx + 1:close_idx].strip()
        functional = inner.startswith("(") or bool(
            re.search(r"(?i)\b(?:CASE|WHEN|WHERE)\b", inner)
        )
        if name.lower() not in ACTIVE_UNIQUE_KEY_NAMES and not functional:
            continue
        pieces.append(sql[pos:m.start()])
        pos = close_idx + 1
    pieces.append(sql[pos:])
    return "".join(pieces)


def pg_active_unique_index_ddl(
    schema: str, table: str, key_col: str, index_name: str, quote: str = '"',
) -> str:
    """GaussDB/PG 部分唯一索引 DDL：仅 ``is_deleted = 0`` 的活跃行业务键唯一。"""
    def _q(name: str) -> str:
        if not quote:
            return str(name)
        return quote + str(name).replace(quote, quote * 2) + quote

    return (
        f"CREATE UNIQUE INDEX {_q(index_name)} ON {_q(schema)}.{_q(table)} "
        f"({_q(key_col)}) WHERE is_deleted = 0"
    )


def mysql_to_pg_ddl(sql: str, *, identity: str = "identity",
                    schema: str | None = None, quote: str | None = None) -> str:
    """把本项目所有 ``CREATE TABLE`` 翻译成 PG 可执行版本，用于建**影子表**。

    只保证"能被 PG 接受"，不保证索引/默认值语义完全等价 —— 影子表的唯一目的
    是让依赖它的查询用例仍能被判定，而不是替代真实 DDL 兼容性结论。

    ``identity`` 用于自增列降级：``identity``（标准写法）→ ``serial`` → ``plain``。
    M 兼容模式下 ``GENERATED BY DEFAULT AS IDENTITY`` 未必被接受，降级后至少能让
    依赖表存在，从而把"表建不出来"和"查询写不对"两类结论分开。
    """
    s = sql
    q = IDENT_QUOTE if quote is None else quote

    # 表级选项（ENGINE / CHARSET / COMMENT）整体去掉
    s = re.sub(r"\)\s*ENGINE\s*=.*$", ")", s, flags=re.I | re.S)
    s = re.sub(r"\)\s*DEFAULT\s+CHARSET\s*=.*$", ")", s, flags=re.I | re.S)

    # 软删表受管唯一键/函数表达式唯一索引：不能留成严格约束，也不支持在
    # CREATE TABLE 里直译，统一由独立的 WHERE is_deleted = 0 部分唯一索引承担。
    s = strip_managed_unique_key_clauses(s)

    # 反引号 → 本实例的标识符引用符（M 兼容模式下必须继续用反引号）
    s = s.replace("`", q)

    # AUTO_INCREMENT → identity / serial / plain（可降级）
    # 注意 NOT NULL 的位置：本项目里既有 ``BIGINT AUTO_INCREMENT`` 也有
    # ``BIGINT NOT NULL AUTO_INCREMENT``，所以不能只匹配紧邻写法。
    if identity == "serial":
        s = re.sub(r"\b(?:BIGINT|INT)\b(?=[^,\n]*\bAUTO_INCREMENT\b)", "BIGSERIAL", s,
                   flags=re.I)
        s = re.sub(r"\bAUTO_INCREMENT\b", "", s, flags=re.I)
    elif identity == "plain":
        s = re.sub(r"\bAUTO_INCREMENT\b", "", s, flags=re.I)
    elif identity == "autoinc":
        pass  # M 兼容库原生支持 AUTO_INCREMENT，原样保留
    else:
        s = re.sub(r"\bAUTO_INCREMENT\b", "GENERATED BY DEFAULT AS IDENTITY", s, flags=re.I)

    # 列类型映射
    s = re.sub(r"\bTINYINT\s*\(\s*1\s*\)", "SMALLINT", s, flags=re.I)
    s = re.sub(r"\bTINYINT\b", "SMALLINT", s, flags=re.I)
    s = re.sub(r"\bMEDIUMTEXT\b|\bLONGTEXT\b|\bTINYTEXT\b", "TEXT", s, flags=re.I)
    s = re.sub(r"\b(?:TINYBLOB|MEDIUMBLOB|LONGBLOB|BLOB)\b", "BYTEA", s, flags=re.I)
    s = re.sub(r"\bDATETIME\s*\(\s*3\s*\)", "TIMESTAMP(3)", s, flags=re.I)
    s = re.sub(r"\bDATETIME\b", "TIMESTAMP", s, flags=re.I)
    s = re.sub(r"\bDOUBLE\b(?!\s+PRECISION)", "DOUBLE PRECISION", s, flags=re.I)
    s = re.sub(r"\bUNSIGNED\b", "", s, flags=re.I)

    # ON UPDATE CURRENT_TIMESTAMP(...) PG 不支持，直接去掉
    s = re.sub(r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP\s*(\(\s*\d+\s*\))?", "", s, flags=re.I)

    # 列内联 COMMENT '...' 去掉
    s = re.sub(r"\bCOMMENT\s+'(?:[^']|'')*'", "", s, flags=re.I)

    # FULLTEXT KEY ... WITH PARSER ngram → 删除整项（PG 无 ngram 全文索引）
    # 必须先连同版本注释/ PARSER 一起删除，否则会残留 /*!50100 */ 或
    # WITH PARSER ngram，M 兼容库建表直接语法错误。
    s = re.sub(
        r",?\s*FULLTEXT\s+(?:KEY|INDEX)\s+`?[A-Za-z0-9_]+`?\s*\([^()]*\)"
        r"(?:\s*/\*!.*?\*/)?(?:\s*WITH\s+PARSER\s+[A-Za-z0-9_]+)?",
        "", s, flags=re.I | re.S,
    )
    s = re.sub(r"\s*WITH\s+PARSER\s+[A-Za-z0-9_]+", "", s, flags=re.I)
    s = re.sub(r"\s*/\*!\d+.*?\*/", "", s, flags=re.I | re.S)
    # UNIQUE KEY name (cols) → UNIQUE (cols)
    s = re.sub(r"\bUNIQUE\s+KEY\s+[A-Za-z0-9_]+\s*\(", "UNIQUE (", s, flags=re.I)
    # KEY name (cols) / INDEX name (cols) → 删除（影子表不需要二级索引）
    s = re.sub(r",?\s*\b(?:KEY|INDEX)\s+[A-Za-z0-9_]+\s*\([^()]*\)", "", s, flags=re.I)

    # 清理多余逗号与空行
    s = re.sub(r",\s*,", ",", s)
    s = re.sub(r",\s*\)", ")", s)
    s = re.sub(r"\(\s*,", "(", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    s = s.strip()
    if schema and not re.search(r"(?i)DROP\s", s):
        s = qualify_table(s, schema, quote=q)
    return s


# ═══════════════════════════════════════════════════════════════════════════
# 6. 连接与执行
# ═══════════════════════════════════════════════════════════════════════════


def quote_ident(name: str) -> str:
    """按当前实例的语义引用标识符。"""
    if not IDENT_QUOTE:
        return name
    return IDENT_QUOTE + name.replace(IDENT_QUOTE, IDENT_QUOTE * 2) + IDENT_QUOTE


def ident_quote_label() -> str:
    return {'"': '双引号（PG 语义）', "`": "反引号（MySQL/M 兼容语义）",
            "": "不加引号"}[IDENT_QUOTE]


def detect_ident_quote(db: Any) -> tuple[str, str]:
    """探测本实例把哪个字符当**标识符**引用符，返回 ``(引用符, 说明)``。

    为什么要探测：M/B 兼容模式沿用 MySQL 语义 —— ``"表名"`` 是字符串字面量而非
    标识符，``CREATE TABLE s."t"`` 会直接 42601；PG 兼容模式反过来不认反引号。
    探针用 "取一个不存在的列" 来区分两种语义：

    * ``SELECT "zz_probe_q"`` 成功 → 它被当成字符串，即双引号不是引用符；
    * 报 42703（列不存在）→ 它被当成标识符，即当前是 PG 语义。
    """
    global IDENT_QUOTE
    why = ""
    try:
        db.run('SELECT "zz_probe_q"')
        why = "双引号被解析为字符串字面量（MySQL/M 兼容语义），改用反引号"
        need_alt = True
    except Exception as exc:  # noqa: BLE001
        code = str(getattr(exc, "pgcode", "") or getattr(exc, "sqlstate", "") or "")
        if code == "42703":
            IDENT_QUOTE = '"'
            return IDENT_QUOTE, "双引号被解析为标识符（PG 语义）"
        why = f"双引号不可用于标识符（{code or type(exc).__name__}），改用反引号"
        need_alt = True
    if not need_alt:  # pragma: no cover - 逻辑上不会到这里
        IDENT_QUOTE = '"'
        return IDENT_QUOTE, "默认双引号"
    # 反引号是否真的是标识符引用符：会报"列不存在"才算数
    try:
        db.run("SELECT `zz_probe_q`")
        why += "；但反引号同样不是引用符"
    except Exception as exc:  # noqa: BLE001
        code = str(getattr(exc, "pgcode", "") or getattr(exc, "sqlstate", "") or "")
        if code == "42703" or ("column" in str(exc).lower()
                               and "exist" in str(exc).lower()):
            IDENT_QUOTE = "`"
            return IDENT_QUOTE, why
        why += f"；反引号报 {code or type(exc).__name__}，退化为不加引号"
    IDENT_QUOTE = ""
    return IDENT_QUOTE, why


class Db:
    """驱动无关的薄封装：psycopg2 与 gaussdb 的 cursor 用法一致。"""

    def __init__(self, conn: Any, label: str):
        self.conn = conn
        self.label = label
        #: 最近一次执行的影响行数（psycopg2 的 ``cursor.rowcount``）。
        #: MySQL upsert 更新返回 2，PG 恒为 1 —— 业务代码不能据此判插入/更新。
        self.last_rowcount = -1

    def run(self, sql: str, params: Sequence[Any] | None = None
            ) -> tuple[list[str], list[tuple[Any, ...]]]:
        cur = self.conn.cursor()
        try:
            if params is None:
                cur.execute(sql)
            else:
                cur.execute(sql, tuple(params))
            cols: list[str] = []
            rows: list[tuple[Any, ...]] = []
            if cur.description:
                cols = [d[0] for d in cur.description]
                rows = list(cur.fetchall())
            try:
                self.last_rowcount = int(cur.rowcount)
            except Exception:  # noqa: BLE001 - 个别驱动/语句不给 rowcount
                self.last_rowcount = -1
            return cols, rows
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass


def connect(driver_mod: Any, *, host: str, port: int, user: str, password: str,
            dbname: str, autocommit: bool, timeout_ms: int) -> Db:
    kwargs: dict[str, Any] = dict(
        host=host, port=port, user=user, password=password, dbname=dbname,
    )
    # 语句超时能防止某条 SQL 把测试挂死；个别驱动不认 options，则退化为默认
    if timeout_ms > 0:
        try:
            conn = driver_mod.connect(
                **kwargs, options=f"-c statement_timeout={int(timeout_ms)}"
            )
        except Exception:  # noqa: BLE001
            conn = driver_mod.connect(**kwargs)
    else:
        conn = driver_mod.connect(**kwargs)
    try:
        conn.autocommit = autocommit
    except Exception:  # noqa: BLE001
        pass
    return Db(conn, dbname)


# 环境类 SQLSTATE（不计入兼容性分母）
ENV_SQLSTATES = {
    "42501",  # insufficient_privilege
    "28P01",  # invalid_password
    "28000",  # invalid_authorization_specification
    "3D000",  # invalid_catalog_name（库不存在）
    "08001",  # sqlclient_unable_to_establish_sqlconnection
    "08003",  # connection_does_not_exist
    "08006",  # connection_failure
    "57P01",  # admin_shutdown
    "53300",  # too_many_connections
}


#: 失败子类 → 人话
SUBSTATUS_LABEL = {
    "syntax": "语法/特性不支持",
    "naming": "索引/约束名冲突",
    "namespace": "schema / 限定名",
    "data": "用例数据不成立（测试缺陷）",
    "idempotent": "幂等路径",
    "auto_fixed": "已自动改写后通过",
    "expected_fail": "按预期失败（已确认不兼容）",
    "unexpected_pass": "意外通过（兼容清单可划掉一条）",
    "unexpected_fail": "失败原因不是语法不支持（需人工判读）",
}

#: 这些 SQLSTATE 说明"用例自身写错/数据不成立"，不是数据库不兼容 → 不计入分母
DATA_SQLSTATES = {"23502", "42703", "42P10", "42804", "22P02", "22007", "22023"}
#: 名称冲突（可机械修复：索引名加表前缀）
NAMING_SQLSTATES = {"42P07", "42710", "42P06"}
#: schema / 表不存在
MISSING_SQLSTATES = {"42P01", "3F000"}
#: 真实语法/特性不支持
SYNTAX_SQLSTATES = {
    "42601",  # syntax_error
    "42883",  # undefined_function
    "0A000",  # feature_not_supported
    "42809",
    "42704",
}


def classify_error(exc: Exception, case: Case, table_state: dict[str, str],
                   shadow_errors: dict[str, str] | None = None
                   ) -> tuple[str, str, str, str]:
    """返回 ``(status, substatus, sqlstate, hint)``。

    分两级的理由：上一轮 19 条 FAIL 里只有 11 条是真的不兼容，其余是测试脚手架
    自己写错了列名/参数。混在一起算兼容率会让结论完全失真，所以
    ``FAIL/data`` 单独计数且**不进分母**。
    """
    sqlstate = ""
    pgerror = getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None) or ""
    if pgerror:
        sqlstate = str(pgerror)

    msg = str(exc)
    # 驱动没暴露 pgcode 时，从消息里捞 5 位 SQLSTATE
    if not sqlstate:
        m = re.search(r"\b([0-9A-Z]{5})\b", msg)
        if m and m.group(1)[:2] in {"08", "28", "3D", "42", "57", "53", "23", "22", "XX"}:
            sqlstate = m.group(1)

    if sqlstate in ENV_SQLSTATES:
        return "ENV", "", sqlstate, "权限/认证/连接问题，先修环境再复跑"

    low = msg.lower()

    def _missing_branch() -> tuple[str, str, str, str]:
        missing = [t for t in case.needs if table_state.get(t) not in {"native", "shadow"}]
        if missing:
            why = "；".join(
                f"{t}: {(shadow_errors or {}).get(t, '影子表创建失败')[:160]}" for t in missing
            )
            return ("SKIP", "", sqlstate,
                    f"依赖表未建成（原 DDL 与影子表都失败）→ {why}")
        if sqlstate == "3F000" or "schema" in low:
            return ("FAIL", "namespace", sqlstate,
                    "跨库限定名在 GaussDB 要靠 schema 承载：需先 CREATE SCHEMA 并授权，"
                    "或把代码里的 jac_paint_agent.表 改成 schema.表")
        return ("FAIL", "namespace", sqlstate,
                "对象不存在：确认是否被 DDL 跳过，或代码引用了未迁移的对象")

    # ① 名称冲突：GaussDB/PG 的索引名在 schema 内全局唯一，MySQL 是表内唯一
    if sqlstate in NAMING_SQLSTATES or "already exists" in low or "已存在" in msg:
        return ("FAIL", "naming", sqlstate,
                "索引/约束名在 GaussDB 里以 schema 为单位唯一，须改为 <表名>_<原索引名>；"
                "已安装的 MySQL 库用 ALTER TABLE ... RENAME INDEX 同步改名")

    # ② 精确 SQLSTATE 优先于模糊文案：42703(column does not exist) 属用例缺陷，
    #    不能被下面的 "does not exist" 兜底误判成对象缺失
    if sqlstate in DATA_SQLSTATES:
        return ("FAIL", "data", sqlstate,
                "测试用例的列名/参数与 DDL 不一致，属用例缺陷（不计入兼容率分母），"
                "需按真实业务语句改写")

    if sqlstate in MISSING_SQLSTATES:
        return _missing_branch()

    # ③ 驱动没给 SQLSTATE 时的模糊兜底
    if "does not exist" in low or "不存在" in msg:
        return _missing_branch()

    # ④ 真语法/特性问题
    hint = ""
    if sqlstate == "42601" and re.search(r'["`]\w+["`]', msg):
        hint = ("报错位置若落在 \"对象名\" / `对象名` 上，说明本实例把双引号当成字符串字面量"
                "（MySQL/M 兼容语义）：标识符要用反引号或不加引号，可用 --ident-quote 显式指定")
    return ("FAIL", "syntax", sqlstate, hint)


# ═══════════════════════════════════════════════════════════════════════════
# 7. 主流程
# ═══════════════════════════════════════════════════════════════════════════


class Runner:
    def __init__(self, db: Db, *, verbose: bool = False, shadow_tables: bool = True,
                 test_db: str = DEFAULT_TEST_DB, debug_shadow: bool = False):
        self.db = db
        self.verbose = verbose
        self.shadow_tables = shadow_tables
        self.test_db = test_db
        self.debug_shadow = debug_shadow
        # 表状态：
        #   native        原 DDL 直接建成
        #   native_failed 原 DDL 失败，还没试影子表
        #   shadow        原 DDL 失败但影子表建成（依赖它的查询仍可判定）
        #   failed        两者都失败，依赖它的用例只能 SKIP
        self.table_state: dict[str, str] = {}
        #: 影子表建失败的具体原因（SKIP 结论里要能看见，否则又变成"莫名跳过"）
        self.shadow_errors: dict[str, str] = {}
        #: 影子表最终用哪种自增写法建成的
        self.shadow_mode: dict[str, str] = {}
        #: search_path 不生效时，改用“每个表引用都显式带 schema”的兜底
        self.explicit_qualify = False

    # ---- 准备 ------------------------------------------------------------
    def prepare(self) -> list[str]:
        """建两个同名 schema、设 search_path、建 ALTER 探针表。"""
        notes: list[str] = []
        for schema in (SCHEMA_ARCHIVE, SCHEMA_MES):
            stmts = [
                f"CREATE SCHEMA IF NOT EXISTS {quote_ident(schema)}",
                f"CREATE SCHEMA {quote_ident(schema)}",
            ]
            last: Exception | None = None
            for stmt in stmts:
                try:
                    self.db.run(stmt)
                    last = None
                    break
                except Exception as exc:  # noqa: BLE001
                    low = str(exc).lower()
                    if "already exists" in low or "已存在" in str(exc):
                        last = None
                        break
                    last = exc
            if last is not None:
                notes.append(
                    f"建 schema {schema} 失败：{type(last).__name__}: {last}"
                    "（跨 schema 用例会失败，请确认账号有 CREATE 权限）"
                )
        # search_path 的值是 GUC 列表，用裸名最稳（加引号时 M 兼容模式可能报错）
        search_path = f"SET search_path TO {SCHEMA_ARCHIVE}, {SCHEMA_MES}, public"
        try:
            self.db.run(search_path)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"设置 search_path 失败：{type(exc).__name__}: {exc}")
        # 光设不校验等于没设：M 兼容库可能接受语句却不改 current_schema()
        try:
            _cols, rows = self.db.run("SELECT current_schema()")
            cur = str(rows[0][0]) if rows else "?"
            if cur not in {SCHEMA_ARCHIVE, SCHEMA_MES, "public"}:
                self.explicit_qualify = True
                notes.append(
                    f"search_path 未生效（current_schema()={cur}），"
                    "已改为给每条表引用显式限定 schema"
                )
        except Exception:  # noqa: BLE001
            self.explicit_qualify = True
        # ALTER 类用例在探针表上执行：既能验证列定义语法，又天然可重复
        try:
            self.db.run("CREATE TEMPORARY TABLE IF NOT EXISTS zz_alter_probe (id BIGINT)")
        except Exception:  # noqa: BLE001
            try:
                self.db.run(
                    "CREATE TABLE IF NOT EXISTS "
                    f"{quote_ident(SCHEMA_ARCHIVE)}.zz_alter_probe (id BIGINT)"
                )
            except Exception as exc:  # noqa: BLE001
                notes.append(f"建 ALTER 探针表失败：{type(exc).__name__}: {exc}")
        return notes

    # ---- 影子表 / 受管唯一索引 -------------------------------------------
    def _ensure_active_unique(self, table: str, schema: str) -> None:
        """给软删表补齐受管部分唯一索引，并清理旧严格唯一索引（先建后删）。"""
        spec = ACTIVE_UNIQUE_SPEC_BY_TABLE.get(table)
        if not spec:
            return
        key_col, active_name, legacy_name = spec
        _cols, rows = self.db.run(
            "SELECT indexname FROM pg_indexes "
            f"WHERE schemaname = '{schema}' AND tablename = '{table}'"
        )
        names = {str(r[0]) for r in rows}
        if active_name not in names:
            self.db.run(
                pg_active_unique_index_ddl(
                    schema, table, key_col, active_name, quote=""
                )
            )
        if legacy_name in names:
            self.db.run(f"DROP INDEX IF EXISTS {schema}.{legacy_name}")

    def ensure_need(self, table: str) -> bool:
        state = self.table_state.get(table)
        if state in {"native", "shadow"}:
            return True
        if state == "failed":
            return False
        # state 为 None（未被 DDL 用例覆盖）或 native_failed —— 都尝试一次影子表
        if not self.shadow_tables or table not in DDL_BY_TABLE:
            self.table_state[table] = "failed"
            self.shadow_errors.setdefault(
                table, "影子表已禁用（--no-shadow）或该表不在 DDL 清单里")
            return False
        schema = SCHEMA_OF_TABLE.get(table, SCHEMA_ARCHIVE)
        errs: list[str] = []
        for mode in identity_modes():
            ddl = mysql_to_pg_ddl(DDL_BY_TABLE[table], identity=mode, schema=schema)
            try:
                self.db.run(ddl)
                self._ensure_active_unique(table, schema)
                self.table_state[table] = "shadow"
                self.shadow_mode[table] = mode
                return True
            except Exception as exc:  # noqa: BLE001
                detail = f"{mode}: {type(exc).__name__}: {exc}"
                errs.append(detail)
                if self.debug_shadow:
                    print(f"    [shadow] {table} 用 {mode} 失败 → {detail[:200]}")
        self.table_state[table] = "failed"
        self.shadow_errors[table] = " ｜ ".join(errs)[:600]
        return False

    # ---- 单条 ------------------------------------------------------------
    def _statements(self, case: Case, schema: str) -> list[tuple[str, Any]]:
        """把用例展开成 ``[(sql, params)]``：支持单语句与 ``case.steps`` 多步。"""
        raw: list[tuple[str, Sequence[Any] | None]] = (
            list(case.steps) if case.steps else [(case.sql, case.params)]
        )
        out: list[tuple[str, Any]] = []
        for i, (sql, params) in enumerate(raw):
            text = (sql or "").replace(SCHEMA_SENTINEL, schema)
            bound: Any = params
            if params is not None:
                bound = tuple(schema if p == SCHEMA_SENTINEL else p for p in params)
            # DDL 用例：建到表归属的 schema 里（MySQL 的库名 → GaussDB 的 schema 名）
            if i == 0 and case.table and case.category == "ddl_table":
                text = qualify_table(text, schema)
            # search_path 不生效时，兜底给表引用补 schema（否则全是 42P01 假失败）。
            # qualify_refs 只认 DDL 清单里的表名，探针表/系统表原样返回，所以对
            # 多步场景里的 CREATE/ALTER 也可以放心调用。
            elif self.explicit_qualify:
                text = qualify_refs(text)
            out.append((text, bound))
        return out

    def run_case(self, case: Case) -> Result:
        # 依赖检查（DDL 用例自身不检查）
        if case.needs:
            missing = [t for t in case.needs if not self.ensure_need(t)]
            if missing:
                why = "；".join(
                    f"{t}: {self.shadow_errors.get(t, '影子表创建失败')[:200]}" for t in missing
                )
                return Result(
                    cid=case.cid, category=case.category, title=case.title,
                    source=case.source, status="SKIP",
                    error=f"依赖表未建成：{', '.join(missing)}（{why}）",
                    note=case.note,
                )

        t0 = time.perf_counter()
        detail = ""
        schema = case.schema or SCHEMA_OF_TABLE.get(case.table or "", SCHEMA_ARCHIVE)
        statements = self._statements(case, schema)
        sql = statements[-1][0]
        params = statements[-1][1]
        try:
            cols: list[str] = []
            rows: list[tuple[Any, ...]] = []
            for text, bound in statements:
                cols, rows = self.db.run(text, bound)
            rowcount = self.db.last_rowcount
            elapsed = int((time.perf_counter() - t0) * 1000)
            # DDL 用例登记表状态
            if case.table:
                self.table_state[case.table] = "native"
                if case.category == "ddl_table":
                    self._ensure_active_unique(case.table, schema)
            # 「这条写法必须失败」的用例：真成功了说明兼容清单可以划掉一条
            if case.expect == "FAIL":
                return Result(
                    cid=case.cid, category=case.category, title=case.title,
                    source=case.source, status="FAIL", substatus="unexpected_pass",
                    elapsed_ms=elapsed,
                    error="本条用例期望在 GaussDB 上失败（原写法不兼容），实际执行成功",
                    suggestion="把这条写法从「不兼容清单」里去掉：M 兼容库已支持它",
                    note=case.note,
                    detail=f"rows={len(rows)} rowcount={rowcount}",
                )
            if case.rowcount_min and rowcount < case.rowcount_min:
                return Result(
                    cid=case.cid, category=case.category, title=case.title,
                    source=case.source, status="FAIL",
                    substatus=case.fail_kind or "data",
                    elapsed_ms=elapsed,
                    error=(f"影响行数 {rowcount} < 期望 {case.rowcount_min}："
                           "语句跑通但一行都没命中，语义不成立（多为数据/唯一键缺失）"),
                    note=case.note,
                    detail=f"rowcount={rowcount}",
                )
            # 可选语义校验
            check_err = None
            if case.check:
                try:
                    check_err = case.check(cols, rows)
                except Exception as exc:  # noqa: BLE001
                    check_err = f"结果校验异常：{type(exc).__name__}: {exc}"
            if check_err:
                return Result(
                    cid=case.cid, category=case.category, title=case.title,
                    source=case.source, status="FAIL",
                    substatus=case.fail_kind or "namespace",
                    elapsed_ms=elapsed,
                    error=check_err, suggestion=mysql_to_pg(sql), note=case.note,
                    detail=detail,
                )
            if self.verbose:
                shape = f"{len(rows)} 行" + (f"，列 {','.join(cols[:5])}" if cols else "")
                detail = shape
            return Result(
                cid=case.cid, category=case.category, title=case.title,
                source=case.source, status="PASS",
                substatus=("idempotent" if case.category == "ddl_alter" else ""),
                elapsed_ms=elapsed, note=case.note, detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不能中断整轮
            elapsed = int((time.perf_counter() - t0) * 1000)
            status, substatus, sqlstate, hint = classify_error(
                exc, case, self.table_state, self.shadow_errors)
            error_text = f"{type(exc).__name__}: {exc}".strip()[:2000]
            # 期望失败的用例：只有"语法/特性不支持"这一档才能算确认不兼容
            if case.expect == "FAIL":
                if status in {"ENV", "SKIP"}:
                    return Result(
                        cid=case.cid, category=case.category, title=case.title,
                        source=case.source, status=status, substatus=substatus,
                        elapsed_ms=elapsed, sqlstate=sqlstate, error=error_text,
                        suggestion=hint, note=case.note,
                    )
                if sqlstate in SYNTAX_SQLSTATES:
                    return Result(
                        cid=case.cid, category=case.category, title=case.title,
                        source=case.source, status="PASS", substatus="expected_fail",
                        elapsed_ms=elapsed, sqlstate=sqlstate,
                        error=error_text, note=case.note,
                        detail="按预期失败；这条写法需要改写，见建议",
                        suggestion=mysql_to_pg(sql),
                    )
                return Result(
                    cid=case.cid, category=case.category, title=case.title,
                    source=case.source, status="FAIL", substatus="unexpected_fail",
                    elapsed_ms=elapsed, sqlstate=sqlstate, error=error_text,
                    suggestion=hint, note=case.note,
                    detail=(f"用例期望的是语法不支持（{'/'.join(sorted(SYNTAX_SQLSTATES))}），"
                            f"但实际报的是 {sqlstate or '未知 SQLSTATE'}，结论不可采信"),
                )
            suggestion = ""
            if status == "FAIL" and substatus == "naming" and case.table:
                # 名称冲突可以机械修复：换名后重建一次，通过则标记 auto_fixed
                if self.ensure_need(case.table):
                    return Result(
                        cid=case.cid, category=case.category, title=case.title,
                        source=case.source, status="PASS", substatus="auto_fixed",
                        elapsed_ms=elapsed, sqlstate=sqlstate,
                        error=f"{type(exc).__name__}: {exc}"[:500],
                        suggestion=hint, note=case.note,
                    )
            if status == "FAIL":
                suggestion = (mysql_to_pg(sql) + ("\n\n-- " + hint if hint else "")).strip()
            if case.table and status == "FAIL":
                # 只标记"原 DDL 失败"，保留一次影子表机会（否则依赖用例全部无谓 SKIP）
                self.table_state[case.table] = "native_failed"
            return Result(
                cid=case.cid, category=case.category, title=case.title,
                source=case.source, status=status, substatus=substatus, elapsed_ms=elapsed,
                sqlstate=sqlstate,
                error=error_text,
                suggestion=suggestion,
                note=case.note + (f"\n{hint}" if hint and status == "FAIL" else ""),
            )


def summarize(results: Sequence[Result]) -> dict[str, Any]:
    total = len(results)
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0, "ENV": 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1

    fail_data = sum(1 for r in results if r.status == "FAIL" and r.substatus == "data")
    fail_real = counts["FAIL"] - fail_data
    judged = counts["PASS"] + fail_real
    pass_rate = (counts["PASS"] / judged * 100.0) if judged else 0.0

    by_sub: dict[str, int] = {}
    for r in results:
        if r.substatus:
            by_sub[r.substatus] = by_sub.get(r.substatus, 0) + 1

    by_cat: list[dict[str, Any]] = []
    for cat in CATEGORY_ORDER:
        items = [r for r in results if r.category == cat]
        if not items:
            continue
        c = {"PASS": 0, "FAIL": 0, "SKIP": 0, "ENV": 0}
        for r in items:
            c[r.status] += 1
        cat_data = sum(1 for r in items if r.status == "FAIL" and r.substatus == "data")
        j = c["PASS"] + c["FAIL"] - cat_data
        by_cat.append({
            "category": cat,
            "label": CATEGORY_LABEL.get(cat, cat),
            "total": len(items),
            **c,
            "failData": cat_data,
            "passRate": round(c["PASS"] / j * 100.0, 2) if j else 0.0,
        })

    return {
        "total": total,
        **counts,
        "failData": fail_data,
        "failReal": fail_real,
        "judged": judged,
        "passRate": round(pass_rate, 2),
        "failRate": round(100.0 - pass_rate, 2) if judged else 0.0,
        "byCategory": by_cat,
        "bySubstatus": by_sub,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 8. 报告输出
# ═══════════════════════════════════════════════════════════════════════════


def print_console(results: Sequence[Result], summary: dict[str, Any],
                   server_info: dict[str, Any], *, verbose: bool) -> None:
    line = "─" * 78
    print()
    print("═" * 78)
    print("  GaussDB MySQL 语法兼容性回归测试")
    print("═" * 78)
    for k, v in server_info.items():
        print(f"  {k:<14}{v}")
    print(line)
    print(f"  用例总数      {summary['total']}")
    print(f"  通过 PASS     {summary['PASS']}")
    print(f"  不通过 FAIL   {summary['FAIL']}"
          f"  （其中真不兼容 {summary['failReal']}，用例缺陷 {summary['failData']}）")
    print(f"  跳过 SKIP     {summary['SKIP']}  （依赖表无法建立，见下方明细）")
    print(f"  环境 ENV      {summary['ENV']}  （权限/认证/库不存在，不计入分母）")
    print(line)
    print(f"  兼容率 （PASS / (PASS + FAIL - 用例缺陷)）  {summary['passRate']:.2f}%")
    print(f"  不兼容率                                    {summary['failRate']:.2f}%")
    print(line)

    header = f"  {'分类':<26}{'总数':>6}{'PASS':>7}{'FAIL':>7}{'SKIP':>7}{'ENV':>6}{'兼容率':>9}"
    print(header)
    for row in summary["byCategory"]:
        print(f"  {row['label']:<26}{row['total']:>6}{row['PASS']:>7}{row['FAIL']:>7}"
              f"{row['SKIP']:>7}{row['ENV']:>6}{row['passRate']:>8.2f}%")

    subs = summary.get("bySubstatus") or {}
    if subs:
        print(line)
        print("  判定细分")
        for key in ("syntax", "naming", "namespace", "data", "auto_fixed", "idempotent",
                    "expected_fail", "unexpected_pass", "unexpected_fail"):
            if subs.get(key):
                print(f"    {SUBSTATUS_LABEL.get(key, key):<24}{subs[key]:>4}")

    # 迁移就绪度三档：只有真不兼容（syntax/namespace）才需要改代码
    real_fails = [r for r in results if r.status == "FAIL" and r.substatus != "data"]
    naming = [r for r in real_fails if r.substatus == "naming"]
    code_side = [r for r in real_fails if r.substatus in {"syntax", "namespace"}]
    print(line)
    print("  迁移就绪度")
    if not real_fails:
        print("    ✅ 可直接迁移：没有发现真实不兼容点")
    else:
        if naming:
            print(f"    ⚠ 改配置即可（{len(naming)} 条）：索引/约束名冲突，"
                  f"执行 --emit-portable-ddl 生成的改名脚本")
        if code_side:
            print(f"    ❗ 需改代码（{len(code_side)} 条）：语法/限定名，见下方不通过明细")
        if summary["failData"]:
            print(f"    🔧 先修测试（{summary['failData']} 条）：用例列名/参数与 DDL 不一致")

    fails = [r for r in results if r.status == "FAIL"]
    if fails:
        print()
        print("═" * 78)
        print(f"  不通过明细（{len(fails)} 条）")
        print("═" * 78)
        for r in fails:
            print(f"\n  [{r.cid}] {r.title}   —— {CATEGORY_LABEL.get(r.category, r.category)}")
            print(f"    出处：{r.source}")
            print(f"    归类：{SUBSTATUS_LABEL.get(r.substatus, r.substatus or '未分类')}")
            if r.sqlstate:
                print(f"    SQLSTATE：{r.sqlstate}")
            print(f"    错误：{r.error}")
            if r.note:
                print(f"    说明：{r.note}")

    skips = [r for r in results if r.status == "SKIP"]
    if skips:
        print()
        print("─" * 78)
        print(f"  跳过明细（{len(skips)} 条，SKIP 必须为 0 才能放心迁移）")
        for r in skips:
            print(f"  [{r.cid}] {r.title} —— {r.error}")

    confirmed = [r for r in results if r.substatus == "expected_fail"]
    if confirmed:
        print()
        print("─" * 78)
        print(f"  已确认不兼容（{len(confirmed)} 条，expect=FAIL 的用例按预期报错）")
        for r in confirmed:
            print(f"  [{r.cid}] {r.title} —— {r.sqlstate} {r.error[:100]}")
        print("  这些写法必须继续留在「已改写」状态，不要回退到 MySQL 版写法。")

    envs = [r for r in results if r.status == "ENV"]
    if envs:
        print()
        print("─" * 78)
        print(f"  环境问题（{len(envs)} 条，请先修复权限/连接再复跑）")
        for r in envs:
            print(f"  [{r.cid}] {r.title} —— {r.sqlstate} {r.error[:160]}")
    print()


def write_json(path: str, results: Sequence[Result], summary: dict[str, Any],
               server_info: dict[str, Any]) -> None:
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "server": server_info,
        "summary": summary,
        "results": [r.as_dict() for r in results],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"  JSON 报告已写入：{path}")


def write_markdown(path: str, results: Sequence[Result], summary: dict[str, Any],
                   server_info: dict[str, Any]) -> None:
    out: list[str] = []
    out.append("# GaussDB MySQL 语法兼容性回归报告")
    out.append("")
    out.append(f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}")
    for k, v in server_info.items():
        out.append(f"- {k}：`{v}`")
    out.append("")
    out.append("## 结论")
    out.append("")
    out.append("| 指标 | 数值 |")
    out.append("| --- | --- |")
    out.append(f"| 用例总数 | {summary['total']} |")
    out.append(f"| 通过 PASS | {summary['PASS']} |")
    out.append(f"| 不通过 FAIL | {summary['FAIL']}（真不兼容 {summary['failReal']}，用例缺陷 {summary['failData']}） |")
    out.append(f"| 跳过 SKIP | {summary['SKIP']} |")
    out.append(f"| 环境问题 ENV | {summary['ENV']} |")
    out.append(f"| **兼容率**（PASS / (PASS+FAIL−用例缺陷)） | **{summary['passRate']:.2f}%** |")
    out.append(f"| 不兼容率 | {summary['failRate']:.2f}% |")
    out.append("")
    subs = summary.get("bySubstatus") or {}
    if subs:
        out.append("## 判定细分")
        out.append("")
        out.append("| 子类 | 含义 | 条数 |")
        out.append("| --- | --- | ---: |")
        for key in ("syntax", "naming", "namespace", "data", "auto_fixed", "idempotent",
                    "expected_fail", "unexpected_pass", "unexpected_fail"):
            if subs.get(key):
                out.append(f"| `{key}` | {SUBSTATUS_LABEL.get(key, key)} | {subs[key]} |")
        out.append("")
        out.append("> `FAIL/data` 是用例自身写错（列名/参数与 DDL 不一致），不计入兼容率分母。")
        out.append("")

    real_fails = [r for r in results if r.status == "FAIL" and r.substatus != "data"]
    naming = [r for r in real_fails if r.substatus == "naming"]
    code_side = [r for r in real_fails if r.substatus in {"syntax", "namespace"}]
    out.append("## 迁移就绪度")
    out.append("")
    if not real_fails:
        out.append("✅ **可直接迁移**：未发现真实不兼容点。")
    else:
        if naming:
            out.append(f"- ⚠ **改配置即可** {len(naming)} 条：索引/约束名冲突。"
                       "PG 的索引名以 schema 为单位唯一，已全部改为 ``<表名>_<原索引名>``；"
                       "存量 MySQL 库执行 ``--emit-portable-ddl`` 生成的 ``RENAME INDEX`` 脚本即可。")
        if code_side:
            out.append(f"- ❗ **需改代码** {len(code_side)} 条：语法/限定名问题，见下方明细。")
        if summary["failData"]:
            out.append(f"- 🔧 **先修测试** {summary['failData']} 条：用例与 DDL 不一致。")
    out.append("")
    out.append("## 分类占比")
    out.append("")
    out.append("| 分类 | 总数 | PASS | FAIL | SKIP | ENV | 兼容率 |")
    out.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in summary["byCategory"]:
        out.append(f"| {row['label']} | {row['total']} | {row['PASS']} | {row['FAIL']} "
                   f"| {row['SKIP']} | {row['ENV']} | {row['passRate']:.2f}% |")
    out.append("")

    fails = [r for r in results if r.status == "FAIL"]
    out.append(f"## 不通过明细（{len(fails)} 条）")
    out.append("")
    if not fails:
        out.append("无。")
    for r in fails:
        out.append(f"### `{r.cid}` {r.title}")
        out.append("")
        out.append(f"- 分类：{CATEGORY_LABEL.get(r.category, r.category)}")
        out.append(f"- 归类：{SUBSTATUS_LABEL.get(r.substatus, r.substatus or '未分类')}")
        out.append(f"- 出处：`{r.source}`")
        if r.sqlstate:
            out.append(f"- SQLSTATE：`{r.sqlstate}`")
        out.append(f"- 错误：`{r.error}`")
        if r.note:
            out.append(f"- 说明：{r.note}")
        if r.suggestion:
            out.append("")
            out.append("<details><summary>改写建议（仅供参考）</summary>")
            out.append("")
            out.append("```sql")
            out.append(r.suggestion)
            out.append("```")
            out.append("")
            out.append("</details>")
        out.append("")

    skips = [r for r in results if r.status == "SKIP"]
    if skips:
        out.append(f"## 跳过明细（{len(skips)} 条）")
        out.append("")
        out.append("| ID | 用例 | 原因 |")
        out.append("| --- | --- | --- |")
        for r in skips:
            out.append(f"| `{r.cid}` | {r.title} | {r.error} |")
        out.append("")

    envs = [r for r in results if r.status == "ENV"]
    if envs:
        out.append(f"## 环境问题（{len(envs)} 条）")
        out.append("")
        out.append("| ID | 用例 | SQLSTATE | 错误 |")
        out.append("| --- | --- | --- | --- |")
        for r in envs:
            out.append(f"| `{r.cid}` | {r.title} | `{r.sqlstate}` | {r.error[:200]} |")
        out.append("")

    confirmed = [r for r in results if r.substatus == "expected_fail"]
    if confirmed:
        out.append(f"## 已确认不兼容（{len(confirmed)} 条）")
        out.append("")
        out.append("这些用例的写法是 ``expect=FAIL``：它们**本来就该报错**，报错即通过。")
        out.append("结论是「这类 MySQL 写法在 M 兼容库里不成立」，业务代码必须保持改写后的写法。")
        out.append("")
        out.append("| ID | 用例 | SQLSTATE | 现场报错 |")
        out.append("| --- | --- | --- | --- |")
        for r in confirmed:
            out.append(f"| `{r.cid}` | {r.title} | `{r.sqlstate}` | {r.error[:200]} |")
        out.append("")

    out.append("## 全部用例")
    out.append("")
    out.append("| ID | 分类 | 用例 | 状态 | 归类 | 耗时(ms) | 出处 |")
    out.append("| --- | --- | --- | --- | --- | ---: | --- |")
    for r in results:
        out.append(f"| `{r.cid}` | {CATEGORY_LABEL.get(r.category, r.category)} | {r.title} "
                   f"| {r.status} | {SUBSTATUS_LABEL.get(r.substatus, r.substatus)} "
                   f"| {r.elapsed_ms} | `{r.source}` |")
    out.append("")

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))
    print(f"  Markdown 报告已写入：{path}")


# ═══════════════════════════════════════════════════════════════════════════
# 9. CLI
# ═══════════════════════════════════════════════════════════════════════════


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="GaussDB / openGauss MySQL 语法兼容性回归测试集",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    g = p.add_argument_group("连接")
    g.add_argument("--host", default=DEFAULT_HOST)
    g.add_argument("--port", type=int, default=DEFAULT_PORT)
    g.add_argument("--user", default=DEFAULT_USER)
    g.add_argument("--password", default=None,
                   help="不给则读 JAC_GAUSSDB_PASSWORD，再退化为交互输入")
    g.add_argument("--admin-db", default=DEFAULT_ADMIN_DB,
                   help="建库用的默认库，一般是 postgres")
    g.add_argument("--test-db", default=DEFAULT_TEST_DB,
                   help="M 兼容模式的测试库名，默认 m_test_db")
    g.add_argument("--timeout-ms", type=int, default=DEFAULT_STATEMENT_TIMEOUT_MS,
                   help="单条语句超时，默认 30000")
    g.add_argument("--keep-db", action="store_true",
                   help="结束后不删测试库（便于人工检查）")
    g.add_argument("--reuse-db", action="store_true",
                   help="测试库已存在时复用，不先 DROP 重建")
    g.add_argument("--no-shadow", action="store_true",
                   help="DDL 失败时不建影子表（依赖它的查询直接 SKIP）")
    g.add_argument("--debug-shadow", action="store_true",
                   help="打印影子表每次尝试的错误（排查 SKIP）")
    g.add_argument("--ident-quote", default="auto",
                   choices=["auto", "dquote", "backtick", "bare"],
                   help="标识符引用符。auto=运行时探测（推荐）；M 兼容模式一般是 backtick")

    g2 = p.add_argument_group("执行")
    g2.add_argument("--suite", default="all", choices=list(SUITE_CHOICES),
                    help="all=全部；archive=只跑归档库（jac_*）；mes=只跑 MES 业务库（mes_*）")
    g2.add_argument("--only-category", default="",
                    help="只跑指定分类，逗号分隔，如 upsert,datetime")
    g2.add_argument("--only-id", default="",
                    help="只跑指定用例 ID，逗号分隔，如 up_03,dt_02")
    g2.add_argument("--verbose", "-v", action="store_true", help="打印更多细节")
    g2.add_argument("--no-strict", action="store_true",
                    help="有 FAIL 也返回 0（默认有 FAIL 返回 1）")

    g3 = p.add_argument_group("报告")
    g3.add_argument("--json", nargs="?", const="", default=None,
                    help="写 JSON 报告；不给路径则用 gaussdb_sql_compat_<ts>.json")
    g3.add_argument("--md", nargs="?", const="", default=None,
                    help="写 Markdown 报告；不给路径则用 gaussdb_sql_compat_<ts>.md")

    g4 = p.add_argument_group("开发辅助")
    g4.add_argument("--list", action="store_true", help="列出全部用例后退出")
    g4.add_argument("--dry-run", action="store_true", help="校验用例结构后退出，不连库")
    g4.add_argument("--selftest", action="store_true", help="自检改写建议函数后退出")
    g4.add_argument("--emit-portable-ddl", default="",
                    help="输出「可移植 DDL」：把目录写成 PG 版建表 SQL + MySQL 改名脚本")
    return p.parse_args(argv)


def case_is_mes(case: Case) -> bool:
    """判断用例是否属于 MES 业务库（依赖表全是 mes_*）。"""
    if case.category == "mes_query" or case.category == "ddl_table" and case.table \
            and case.table.startswith(MES_TABLE_PREFIX):
        return True
    return bool(case.needs) and all(t.startswith(MES_TABLE_PREFIX) for t in case.needs)


def select_cases(args: argparse.Namespace) -> list[Case]:
    cases = CASES
    suite = getattr(args, "suite", "all")
    if suite == "mes":
        cases = [c for c in cases if case_is_mes(c)]
    elif suite == "archive":
        cases = [c for c in cases if not case_is_mes(c)]
    if args.only_category:
        wanted = {c.strip() for c in args.only_category.split(",") if c.strip()}
        unknown = wanted - set(CATEGORY_ORDER)
        if unknown:
            raise SystemExit(f"未知分类：{', '.join(sorted(unknown))}；可选：{', '.join(CATEGORY_ORDER)}")
        cases = [c for c in cases if c.category in wanted]
    if args.only_id:
        wanted = {c.strip() for c in args.only_id.split(",") if c.strip()}
        cases = [c for c in cases if c.cid in wanted]
        missing = wanted - {c.cid for c in CASES}
        if missing:
            raise SystemExit(f"未知用例 ID：{', '.join(sorted(missing))}")
    return list(cases)


def cmd_list() -> int:
    from collections import Counter

    counts = Counter(c.category for c in CASES)
    print(f"共 {len(CASES)} 条用例：")
    for cat in CATEGORY_ORDER:
        if counts.get(cat):
            print(f"  {cat:<14}{CATEGORY_LABEL.get(cat, cat):<28}{counts[cat]}")
    print()
    for c in CASES:
        print(f"  {c.cid:<8} {c.category:<13} {c.title:<40} {c.source}")
    return 0


def _ddl_body(sql: str) -> str:
    """取 ``CREATE TABLE ... (`` 到配对的 ``)`` 之间的内容（按括号深度扫描）。"""
    start = sql.find("(")
    if start < 0:
        return ""
    depth = 0
    in_quote = False
    for i in range(start, len(sql)):
        ch = sql[i]
        if in_quote:
            if ch == "'":
                # 处理 '' 转义
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    continue
                in_quote = False
            continue
        if ch == "'":
            in_quote = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return sql[start + 1:i]
    return ""


_NOT_COLUMN = ("PRIMARY", "UNIQUE", "KEY", "INDEX", "CONSTRAINT", "FOREIGN",
               "FULLTEXT", "SPATIAL", "CHECK")


def ddl_columns(table: str) -> dict[str, tuple[bool, bool]]:
    """列名 → ``(是否 NOT NULL, 是否有默认值/自增)``，从原始 MySQL DDL 解析。"""
    body = _ddl_body(DDL_BY_TABLE.get(table, ""))
    out: dict[str, tuple[bool, bool]] = {}
    for item in _split_top_level(body):
        text = item.strip()
        if not text:
            continue
        head = text.lstrip("`").split("`")[0] if text.startswith("`") else text.split()[0]
        if head.upper() in _NOT_COLUMN:
            continue
        name = head.strip("`\"").strip()
        if not name:
            continue
        up = text.upper()
        not_null = "NOT NULL" in up or "PRIMARY KEY" in up
        has_default = "DEFAULT" in up or "AUTO_INCREMENT" in up
        out[name] = (not_null, has_default)
    return out


def ddl_index_names(table: str) -> list[str]:
    """原始 MySQL DDL 里声明的二级索引 / 唯一索引名。"""
    body = _ddl_body(DDL_BY_TABLE.get(table, ""))
    names: list[str] = []
    for m in re.finditer(r"(?i)\b(?:UNIQUE\s+)?(?:KEY|INDEX)\s+`?([A-Za-z0-9_]+)`?\s*\(",
                         body):
        names.append(m.group(1))
    return names


def _parse_insert(sql: str) -> tuple[str, list[str]] | None:
    m = re.match(r"(?is)\s*INSERT\s+(?:IGNORE\s+)?INTO\s+`?([A-Za-z0-9_.]+)`?\s*\((.*?)\)\s*"
                 r"(?:VALUES|SELECT)", sql)
    if not m:
        return None
    table = m.group(1).strip("`").split(".")[-1]
    cols = [c.strip().strip("`\"") for c in _split_top_level(m.group(2)) if c.strip()]
    return table, cols


def cmd_dry_run(cases: Sequence[Case]) -> int:
    """不连库，做静态结构校验。

    这里做的检查全部来自上一轮真实运行踩过的坑：列名对不上、NOT NULL 列没给值、
    索引名跨表撞车 —— 这几类问题在服务器上表现为 FAIL，但根因在测试用例/DDL 本身，
    提前在本地静态查出来，就不用等跑一轮才发现。
    """
    problems: list[str] = []
    ids = [c.cid for c in CASES]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        problems.append(f"用例 ID 重复：{', '.join(sorted(dup))}")

    tables = set(DDL_BY_TABLE)
    for c in CASES:
        if c.category not in CATEGORY_ORDER:
            problems.append(f"{c.cid}: 未知分类 {c.category}")
        if c.expect not in {"PASS", "FAIL"}:
            problems.append(f"{c.cid}: expect 只能是 PASS/FAIL，实际 {c.expect!r}")
        if c.steps and c.sql:
            problems.append(f"{c.cid}: 同时给了 sql 和 steps，执行时 steps 会覆盖 sql，请删掉一个")
        if not c.steps and c.category != "ddl_table" and not c.sql.strip():
            problems.append(f"{c.cid}: SQL 为空")
        for t in c.needs:
            if t not in tables:
                problems.append(f"{c.cid}: 依赖表 {t} 不在 DDL 清单里")
        # 参数占位符数量（SELECT ... LIMIT 等都用 %s）与 params 长度的一致性
        stmts = list(c.steps) if c.steps else [(c.sql, c.params)]
        for i, (stmt_sql, stmt_params) in enumerate(stmts, start=1):
            tag = f"{c.cid}" + (f" step{i}" if c.steps else "")
            if not (stmt_sql or "").strip():
                problems.append(f"{tag}: SQL 为空")
                continue
            if stmt_params is not None:
                n_slots = len(re.findall(r"(?<!%)%s", stmt_sql))
                if n_slots != len(stmt_params):
                    problems.append(
                        f"{tag}: 占位符 {n_slots} 个，参数 {len(stmt_params)} 个，数量不一致"
                    )
            elif re.search(r"(?<!%)%s", stmt_sql):
                problems.append(f"{tag}: SQL 含 %s 但未提供参数")

    # ---- ① INSERT 列名对账 + NOT NULL 未赋值 ----
    for c in CASES:
        parsed = _parse_insert(c.sql)
        if not parsed:
            continue
        table, cols = parsed
        if table not in DDL_BY_TABLE:
            problems.append(f"{c.cid}: INSERT 目标表 {table} 不在 DDL 清单里")
            continue
        declared = ddl_columns(table)
        unknown = [x for x in cols if x not in declared]
        if unknown:
            problems.append(
                f"{c.cid}: INSERT 列 {', '.join(unknown)} 在 {table} 的 DDL 里不存在")
        missing_required = [
            name for name, (not_null, has_default) in declared.items()
            if not_null and not has_default and name not in cols
        ]
        if missing_required:
            problems.append(
                f"{c.cid}: {table} 的 NOT NULL 无默认值列 "
                f"{', '.join(missing_required)} 未出现在 INSERT 列表里"
            )

    # ---- ② 索引名在同一 schema 内必须唯一 ----
    by_schema: dict[str, dict[str, str]] = {}
    for table, _src, _sql in DDL_TABLES:
        schema = SCHEMA_OF_TABLE.get(table, SCHEMA_ARCHIVE)
        bucket = by_schema.setdefault(schema, {})
        for idx in ddl_index_names(table):
            if idx in bucket:
                problems.append(
                    f"索引名冲突：{schema}.{idx} 同时用于 {bucket[idx]} 和 {table}"
                )
            else:
                bucket[idx] = table

    # 软删表活跃唯一索引不在建表体内声明（由迁移/启动器单独创建），
    # 这里同样纳入 schema 内索引名唯一性检查，并确认旧严格键没有被写回 DDL。
    for table, _key_col, active_name, legacy_name in ACTIVE_UNIQUE_INDEXES:
        schema = SCHEMA_OF_TABLE.get(table, SCHEMA_ARCHIVE)
        bucket = by_schema.setdefault(schema, {})
        if active_name in bucket:
            problems.append(
                f"索引名冲突：{schema}.{active_name} 同时用于 {bucket[active_name]} 和 {table}"
            )
        else:
            bucket[active_name] = table
        if legacy_name in ddl_index_names(table):
            problems.append(
                f"旧严格唯一索引仍写在 DDL 中：{table}.{legacy_name}"
            )

    # ---- ③ 归属 schema 是否齐全 ----
    for table in tables:
        if table not in SCHEMA_OF_TABLE:
            problems.append(f"表 {table} 没有归属 schema")

    if problems:
        print("用例结构校验发现问题：")
        for p in problems:
            print("  ✗", p)
        return 1
    print(f"用例结构校验通过：{len(CASES)} 条，{len(cases)} 条将被执行。")
    print(f"DDL 清单 {len(DDL_TABLES)} 张表；分类 {len(CATEGORY_ORDER)} 个；"
          f"schema {len(by_schema)} 个（{', '.join(sorted(by_schema))}）。")
    return 0


def _extract_indexes(sql: str) -> list[tuple[bool, str, list[str]]]:
    """从原始 MySQL DDL 里抽出二级/唯一索引：``[(是否唯一, 索引名, [列...])]``。

    影子表的翻译会删掉全部索引（只为让查询能跑）；``--emit-portable-ddl`` 输出的
    是**真要拿去部署**的脚本，索引不能丢，所以单独抽出来用 ``CREATE INDEX`` 补回。
    """
    body = _ddl_body(sql)
    out: list[tuple[bool, str, list[str]]] = []
    for m in re.finditer(
            r"(?i)\b(?:(UNIQUE|FULLTEXT)\s+)?(?:KEY|INDEX)\s+"
            r"`?([A-Za-z0-9_]+)`?\s*\(([^)]*)\)", body):
        kind = (m.group(1) or "").upper()
        if kind == "FULLTEXT":
            continue
        name = m.group(2)
        inner = m.group(3).strip()
        # 函数表达式索引（MySQL 8 ``((CASE ...))``）没有列名列表，正则也
        # 无法正确解析嵌套括号；软删表的受管旧/新唯一键由显式部分唯一索引替代。
        functional = inner.startswith("(") or bool(
            re.search(r"(?i)\b(?:CASE|WHEN|WHERE)\b", inner)
        )
        if functional or name.lower() in ACTIVE_UNIQUE_KEY_NAMES:
            continue
        cols = [
            re.sub(r"\(\s*\d+\s*\)", "", c).strip().strip('`"')
            for c in _split_top_level(inner)
        ]
        out.append((kind == "UNIQUE", name, [c for c in cols if c]))
    return out


def emit_portable_ddl(out_dir: str) -> int:
    """输出**可直接拿去用**的两份脚本：

    1. ``portable_ddl_pg.sql``：PG/GaussDB 版建表（含 schema 创建，索引名已带表前缀）
    2. ``mysql_rename_index.sql``：存量 MySQL 库的索引改名脚本
       （``ALTER TABLE ... RENAME INDEX``，把 ``idx_x`` 改成 ``表名_idx_x``）
    """
    os.makedirs(out_dir, exist_ok=True)
    schemas = sorted({SCHEMA_OF_TABLE.get(t, SCHEMA_ARCHIVE) for t, _s, _q in DDL_TABLES})

    pg_lines = ["-- 由 tools/gaussdb_sql_compat.py --emit-portable-ddl 生成",
                "-- 目标：GaussDB / openGauss（PG 语法）。索引名已改为 <表名>_<原索引名>，",
                "-- 因为 PG 的索引名以 schema 为单位唯一，而 MySQL 只在表内唯一。",
                ""]
    for schema in schemas:
        pg_lines.append(f'CREATE SCHEMA IF NOT EXISTS "{schema}";')
    pg_lines.append("")
    index_count = 0
    for table, source, sql in DDL_TABLES:
        schema = SCHEMA_OF_TABLE.get(table, SCHEMA_ARCHIVE)
        pg_lines.append(f"-- {source}")
        # 输出物是给 PG/GaussDB 用的部署脚本，固定用双引号，与运行时探测无关
        pg_lines.append(
            mysql_to_pg_ddl(sql, identity="identity", schema=schema, quote='"') + ";")
        # 索引单独补回（翻译建表时被删掉了）
        for unique, name, cols in _extract_indexes(sql):
            if not cols:
                continue
            pg_lines.append(
                f'CREATE {"UNIQUE " if unique else ""}INDEX "{name}" '
                f'ON {schema}."{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)});'
            )
            index_count += 1
        active_spec = ACTIVE_UNIQUE_SPEC_BY_TABLE.get(table)
        if active_spec:
            key_col, active_name, _legacy_name = active_spec
            pg_lines.append(
                pg_active_unique_index_ddl(
                    schema, table, key_col, active_name, quote='"'
                ) + ";"
            )
            index_count += 1
        pg_lines.append("")

    my_lines = ["-- 存量 MySQL 库的索引改名脚本（PG 要求索引名在 schema 内唯一）",
                "-- 幂等提示：若某索引已是新名字，RENAME 会报 1091，忽略即可。",
                ""]
    for table, _source, _sql in DDL_TABLES:
        for idx in ddl_index_names(table):
            prefix = f"{table}_"
            if idx.startswith(prefix) and len(idx) > len(prefix):
                old = idx[len(prefix):]
                my_lines.append(
                    f"ALTER TABLE `{table}` RENAME INDEX `{old}` TO `{idx}`;")

    pg_path = os.path.join(out_dir, "portable_ddl_pg.sql")
    my_path = os.path.join(out_dir, "mysql_rename_index.sql")
    with open(pg_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(pg_lines) + "\n")
    with open(my_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(my_lines) + "\n")
    print(f"  已输出 PG 建表脚本：{pg_path}（{len(DDL_TABLES)} 张表，{index_count} 个索引）")
    print(f"  已输出 MySQL 索引改名脚本：{my_path}（{len(my_lines) - 3} 条 RENAME）")
    return 0


def cmd_selftest() -> int:
    samples = [
        ("SELECT IF(title = '', VALUES(title), title) FROM t",
         "CASE WHEN title = '' THEN"),
        ("UPDATE t SET a = NOW(3)", "CURRENT_TIMESTAMP(3)"),
        ("SELECT * FROM t WHERE d >= DATE_SUB(CURDATE(), INTERVAL 6 DAY)",
         "DATE_SUB(CURRENT_DATE, INTERVAL 6 DAY)"),
        # M 兼容库的 INTERVAL 是 MySQL 文法（expr unit）：make_interval 与
        # INTERVAL '1 second' 都被现场拒掉，建议方向只能是 INTERVAL <expr> SECOND
        ("SELECT 1 WHERE d >= CURRENT_TIMESTAMP(3) - make_interval(secs => 120)",
         "INTERVAL 120 SECOND"),
        ("SELECT 1 WHERE d >= CURRENT_TIMESTAMP(3) - (120 * INTERVAL '1 second')",
         "INTERVAL 120 SECOND"),
        ("SELECT 1 WHERE d < (CAST('2026-12-01' AS timestamp) + INTERVAL '1 day')",
         "DATE_ADD('2026-12-01', INTERVAL 1 DAY)"),
        ("SELECT GROUP_CONCAT(DISTINCT rule_code ORDER BY rule_code) FROM t",
         "STRING_AGG(DISTINCT rule_code"),
        ("SELECT SUM(status_code = 'NOK') FROM t", "SUM(CASE WHEN status_code = 'NOK' THEN 1 ELSE 0 END)"),
        ("SELECT SUM(x IS NULL) FROM t", "SUM(CASE WHEN x IS NULL THEN 1 ELSE 0 END)"),
        ("SELECT * FROM t ORDER BY FIELD(band, '红', '黄', '绿')", "ORDER BY CASE band WHEN '红' THEN 1"),
        ("INSERT INTO t (a) VALUES (1) ON DUPLICATE KEY UPDATE a=VALUES(a)",
         "ON CONFLICT (<唯一键列>) DO UPDATE SET"),
        ("SELECT DATABASE()", "current_schema()"),
        ("SELECT CAST(x AS SIGNED) FROM t", "CAST(x AS BIGINT)"),
    ]
    bad = 0
    for sql, must in samples:
        out = mysql_to_pg(sql)
        ok = must in out
        print(f"  {'✓' if ok else '✗'} {sql[:60]}")
        if not ok:
            bad += 1
            print(f"      期望包含：{must}")
            print(f"      实际输出：{out[:200]}")

    # DDL 翻译：必须去掉 MySQL 专有标志
    ddl = mysql_to_pg_ddl(DDL_BY_TABLE["jac_conversation"])
    for token in ("`", "ENGINE", "AUTO_INCREMENT", "CHARSET", "ON UPDATE CURRENT_TIMESTAMP",
                  "COMMENT", "DATETIME", "TINYINT", "KEY idx", "FULLTEXT", "PARSER"):
        if token in ddl:
            print(f"  ✗ DDL 翻译残留：{token}")
            bad += 1
    print(f"  ✓ 影子表翻译：{len(ddl)} 字符")
    if "IDENTITY" not in ddl and "identity" not in ddl.lower():
        print("  ✗ 影子表缺 identity 自增")
        bad += 1

    # 软删表：旧严格唯一键 / MySQL 8 函数唯一索引都不能残留进影子表 DDL，
    # 也不能再被索引抽取器当成普通列索引补回。
    legacy_active_ddl = (
        "CREATE TABLE `jac_conversation` (\n"
        " `id` BIGINT AUTO_INCREMENT PRIMARY KEY,\n"
        " `thread_id` VARCHAR(64) NOT NULL,\n"
        " `is_deleted` TINYINT NOT NULL DEFAULT 0,\n"
        " UNIQUE KEY `jac_conversation_uk_thread_id` (`thread_id`)\n"
        ")"
    )
    translated_legacy = mysql_to_pg_ddl(legacy_active_ddl, identity="autoinc")
    if "jac_conversation_uk_thread_id" in translated_legacy \
            or "UNIQUE" in translated_legacy.upper():
        print(f"  ✗ 旧严格唯一键未从 DDL 翻译中剔除：{translated_legacy[:160]}")
        bad += 1
    functional_active_ddl = (
        "CREATE TABLE `jac_conversation` (\n"
        " `id` BIGINT AUTO_INCREMENT PRIMARY KEY,\n"
        " `thread_id` VARCHAR(64) NOT NULL,\n"
        " `is_deleted` TINYINT NOT NULL DEFAULT 0,\n"
        " UNIQUE KEY `jac_conversation_uk_thread_active` "
        "((CASE WHEN is_deleted = 0 THEN thread_id ELSE NULL END))\n"
        ")"
    )
    translated_func = mysql_to_pg_ddl(functional_active_ddl, identity="autoinc")
    if "CASE" in translated_func.upper() or "uk_thread_active" in translated_func:
        print(f"  ✗ 函数表达式唯一索引未从 DDL 翻译中剔除：{translated_func[:200]}")
        bad += 1
    if any("uk_thread_active" in n for _u, n, _c in _extract_indexes(functional_active_ddl)):
        print("  ✗ 索引抽取器误把函数表达式索引当普通列索引")
        bad += 1
    active_sql = pg_active_unique_index_ddl(
        SCHEMA_ARCHIVE, "jac_conversation", "thread_id",
        "jac_conversation_uk_thread_active", quote='"',
    )
    if active_sql != (
        'CREATE UNIQUE INDEX "jac_conversation_uk_thread_active" '
        'ON "jac_paint_agent"."jac_conversation" ("thread_id") '
        'WHERE is_deleted = 0'
    ):
        print(f"  ✗ 部分唯一索引 DDL 不符合预期：{active_sql}")
        bad += 1

    # 最近新增表（非生产窗口/生产日历/统一通知/根因分析）必须能完成影子表翻译
    for table in (
        "jac_production_calendar_override", "jac_equipment_nonprod_window",
        "jac_warning_ticket", "jac_notify_outbox",
        "jac_tightening_rootcause_analysis",
    ):
        recent_ddl = mysql_to_pg_ddl(
            DDL_BY_TABLE[table], schema=SCHEMA_ARCHIVE,
        )
        leftovers = [tok for tok in (
            "ENGINE=", "CHARSET", "DATETIME", "TINYINT", "MEDIUMTEXT", "LONGTEXT",
            "ON UPDATE CURRENT_TIMESTAMP", "COMMENT '",
        ) if tok in recent_ddl]
        if leftovers:
            print(f"  ✗ {table} 影子表翻译残留：{leftovers}")
            bad += 1
        if table not in {"jac_tightening_rootcause_analysis"} and "AUTO_INCREMENT" in recent_ddl.upper():
            # M 兼容模式保留 AUTO_INCREMENT 是正常行为；非 M 模式会转 identity/serial
            pass

    # LIMIT 参数化不应被误伤
    if "%s" not in mysql_to_pg("SELECT 1 FROM t LIMIT %s"):
        print("  ✗ LIMIT %s 被破坏")
        bad += 1

    # 建表语句必须能落到指定 schema
    qualified = mysql_to_pg_ddl(DDL_BY_TABLE["jac_conversation"], schema=SCHEMA_ARCHIVE)
    if f'"{SCHEMA_ARCHIVE}"."jac_conversation"' not in qualified:
        print("  ✗ 影子表未按 schema 限定")
        bad += 1

    # 三种自增写法都要覆盖到 NOT NULL 在 AUTO_INCREMENT 之前的写法
    for mode in IDENTITY_MODES:
        out = mysql_to_pg_ddl(DDL_BY_TABLE["mes_supplier_profile"], identity=mode)
        if "AUTO_INCREMENT" in out.upper():
            print(f"  ✗ identity={mode} 后仍残留 AUTO_INCREMENT")
            bad += 1

    # 索引抽取不能把 ``snapshot_key CHAR(40)`` 这种列定义误判成索引
    for table, _src, ddl in DDL_TABLES:
        upper = {c.upper() for c in ddl_columns(table)}
        for _unique, name, _cols in _extract_indexes(ddl):
            if name.upper() in upper and name.upper() in {"CHAR", "VARCHAR"}:
                print(f"  ✗ {table} 的索引抽取误匹配类型名 {name}")
                bad += 1

    # 错误分类：naming / namespace / data / syntax 要能分开
    cases_by_id = {c.cid: c for c in CASES}
    convo = cases_by_id["ddl_01"]
    probes = [
        ("duplicate key name", "42P07", "FAIL", "naming"),
        ("syntax error at or near 'ENGINE'", "42601", "FAIL", "syntax"),
        ("column \"error\" does not exist", "42703", "FAIL", "data"),
        ("schema \"jac_paint_agent\" does not exist", "3F000", "FAIL", "namespace"),
    ]
    for msg, code, want_status, want_sub in probes:
        exc = Exception(msg)
        exc.pgcode = code  # type: ignore[attr-defined]
        got = classify_error(exc, convo, {})
        if (got[0], got[1]) != (want_status, want_sub):
            print(f"  ✗ 分类错误 {code}: 期望 {(want_status, want_sub)} 实得 {got[:2]}")
            bad += 1

    # 引用符：M 兼容模式必须用反引号，PG 模式必须用双引号，两者都不可用则裸名
    global IDENT_QUOTE
    saved = IDENT_QUOTE
    for q, expect in (('"', '"jac_paint_agent"."t"'), ("`", "`jac_paint_agent`.`t`"),
                      ("", "jac_paint_agent.t")):
        IDENT_QUOTE = q
        out = mysql_to_pg_ddl("CREATE TABLE IF NOT EXISTS `t` (`id` BIGINT)",
                             schema="jac_paint_agent")
        if expect not in out:
            print(f"  ✗ 引用符 {q or '裸名'} 时限定名不对：{out[:70]}")
            bad += 1
        if "ENGINE" in out.upper():
            print(f"  ✗ 引用符 {q or '裸名'} 时表选项未剥离")
            bad += 1
    IDENT_QUOTE = saved

    # 引用符探测：M 兼容 / PG 兼容 / 都不支持 三种实例都要判对
    class _ProbeDb:
        def __init__(self, failures: dict[str, str]):
            self.failures = failures

        def run(self, sql: str, params: object = None):
            for pat, code in self.failures.items():
                if pat in sql:
                    exc = Exception(code)
                    exc.pgcode = code  # type: ignore[attr-defined]
                    raise exc
            return ["one"], [(1,)]

    probe_cases = [
        (_ProbeDb({'"zz_probe_q"': "42601", "`zz_probe_q`": "42703"}), "`", "M 兼容"),
        (_ProbeDb({'"zz_probe_q"': "42703"}), '"', "PG 兼容"),
        (_ProbeDb({'"zz_probe_q"': "42601", "`zz_probe_q`": "42601"}), "", "两者都不支持"),
    ]
    for db, want, label in probe_cases:
        IDENT_QUOTE = '"'
        got, _why = detect_ident_quote(db)
        if got != want:
            print(f"  ✗ {label}实例引用符探测错误：期望 {want!r} 实得 {got!r}")
            bad += 1
    # 自增写法：M 兼容库优先保留 AUTO_INCREMENT
    IDENT_QUOTE = "`"
    modes = identity_modes()
    if modes[0] != "autoinc":
        print(f"  ✗ M 兼容模式自增首选应为 autoinc，实得 {modes}")
        bad += 1
    if "AUTO_INCREMENT" not in mysql_to_pg_ddl(
            DDL_BY_TABLE["mes_supplier_profile"], identity="autoinc").upper():
        print("  ✗ autoinc 模式把 AUTO_INCREMENT 改掉了")
        bad += 1
    # search_path 失效时的表引用限定
    refs = qualify_refs(
        "SELECT COUNT(*) FROM jac_conversation c JOIN `jac_message` m ON 1=1 "
        "WHERE x IN (SELECT 1) AND c.id = ?")
    if "`jac_paint_agent`.`jac_conversation`" not in refs \
            or "`jac_paint_agent`.`jac_message`" not in refs:
        print(f"  ✗ 表引用限定不正确：{refs[:90]}")
        bad += 1
    if qualify_refs("SELECT * FROM (SELECT 1) t") != "SELECT * FROM (SELECT 1) t":
        print("  ✗ 子查询被误加了 schema")
        bad += 1
    IDENT_QUOTE = saved

    print()
    print("自检通过。" if not bad else f"自检失败：{bad} 项。")
    return 0 if not bad else 1


def _pg_quote(name: str) -> str:
    """管理连接（postgres 库）上的库名引用，固定用双引号，不受 --ident-quote 影响。"""
    return '"' + name.replace('"', '""') + '"'


def drop_db_if_exists(admin: Db, name: str) -> None:
    admin.run(f"DROP DATABASE IF EXISTS {_pg_quote(name)}")


def terminate_connections(admin: Db, name: str) -> None:
    try:
        admin.run(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
    except Exception:  # noqa: BLE001 - 视图权限不足时忽略，DROP 再报错也不影响主流程
        pass


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    if args.list:
        return cmd_list()
    if args.emit_portable_ddl:
        return emit_portable_ddl(args.emit_portable_ddl)
    if args.dry_run:
        return cmd_dry_run(select_cases(args))
    if args.selftest:
        return cmd_selftest()

    cases = select_cases(args)
    if not cases:
        print("没有匹配的用例（检查 --only-category / --only-id）。")
        return 1

    password = args.password
    if password is None:
        password = os.environ.get("JAC_GAUSSDB_PASSWORD") or DEFAULT_PASSWORD
        if not password and sys.stdin.isatty():
            password = getpass.getpass("GaussDB 密码：")

    try:
        drv_name, drv = load_driver()
    except DriverUnavailable as exc:
        print(f"[错误] {exc}")
        return 2

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = args.json
    md_path = args.md
    if json_path == "":
        json_path = f"gaussdb_sql_compat_{stamp}.json"
    if md_path == "":
        md_path = f"gaussdb_sql_compat_{stamp}.md"

    admin: Db | None = None
    test: Db | None = None
    results: list[Result] = []
    server_info: dict[str, Any] = {
        "驱动": drv_name,
        "地址": f"{args.host}:{args.port}",
        "用户": args.user,
        "测试库": args.test_db,
        "兼容模式": "M (MySQL)",
    }

    try:
        print(f"[1/5] 连接默认库 {args.admin_db} …")
        admin = connect(drv, host=args.host, port=args.port, user=args.user,
                        password=password, dbname=args.admin_db, autocommit=True,
                        timeout_ms=args.timeout_ms)

        cols, rows = admin.run("SELECT version()")
        version = str(rows[0][0]) if rows else ""
        server_info["服务端版本"] = version.split()[0] if version else "unknown"
        print(f"      服务端：{version[:100]}")

        print(f"[2/5] 准备测试库 {args.test_db}（DBCOMPATIBILITY='M'，TEMPLATE=templatem）…")
        if not args.reuse_db:
            terminate_connections(admin, args.test_db)
            drop_db_if_exists(admin, args.test_db)

        create_sqls = [
            f"CREATE DATABASE {_pg_quote(args.test_db)} "
            "DBCOMPATIBILITY = 'M' TEMPLATE = templatem",
            # 回退：某些环境没有 templatem 模板库，去掉 TEMPLATE 也能建 M 兼容库
            f"CREATE DATABASE {_pg_quote(args.test_db)} DBCOMPATIBILITY = 'M'",
            f"CREATE DATABASE {_pg_quote(args.test_db)}",
        ]
        action = ""
        last_exc: Exception | None = None
        for idx, sql in enumerate(create_sqls):
            try:
                admin.run(sql)
                action = "已创建" if idx == 0 else f"已创建（回退方案 {idx + 1}）"
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc).lower()
                if "already exists" in msg or "已存在" in str(exc):
                    action = "已存在（复用）"
                    break
                # 权限/认证问题回退也没用，直接停下，避免把错误掩盖成"第三种写法"
                code = str(getattr(exc, "pgcode", "") or "")
                if code in {"42501", "28P01", "28000"} or "permission denied" in msg \
                        or "authentication" in msg:
                    break
        if not action:
            print(f"[错误] 建库失败：{type(last_exc).__name__}: {last_exc}")
            print("       请确认账号有 CREATEDB 权限，或改用 --reuse-db 复用已有库。")
            return 2

        try:
            cols, rows = admin.run(
                "SELECT datname, datcompatibility FROM pg_database WHERE datname = %s",
                (args.test_db,),
            )
            compat = rows[0][1] if rows else "?"
            server_info["datcompatibility"] = str(compat)
            print(f"      测试库 {action}；datcompatibility = {compat}")
            if str(compat).upper() not in {"M"}:
                print("      [警告] 该库不是 M 兼容模式，MySQL 语法大概率整体失败。")
        except Exception:  # noqa: BLE001
            print(f"      测试库 {action}")

        print("[3/5] 连接测试库并执行用例 …")
        test = connect(drv, host=args.host, port=args.port, user=args.user,
                       password=password, dbname=args.test_db, autocommit=True,
                       timeout_ms=args.timeout_ms)
        # 先确认本实例把哪个字符当标识符引用符，否则建 schema/影子表会整批 42601
        global IDENT_QUOTE
        forced = {"dquote": '"', "backtick": "`", "bare": ""}
        if args.ident_quote == "auto":
            IDENT_QUOTE, why = detect_ident_quote(test)
            print(f"      标识符引用：{ident_quote_label()} —— {why}")
        else:
            IDENT_QUOTE = forced[args.ident_quote]
            print(f"      标识符引用：{ident_quote_label()}（--ident-quote 指定）")
        runner = Runner(test, verbose=args.verbose, shadow_tables=not args.no_shadow,
                        test_db=args.test_db, debug_shadow=args.debug_shadow)
        for note in runner.prepare():
            print(f"      [警告] {note}")
        for i, case in enumerate(cases, start=1):
            r = runner.run_case(case)
            results.append(r)
            mark = {"PASS": "✓", "FAIL": "✗", "SKIP": "-", "ENV": "!"}.get(r.status, "?")
            if r.status in {"FAIL", "ENV"} or args.verbose:
                print(f"  {mark} [{r.cid}] {r.title}  {r.status}  {r.error[:120]}")
            elif i % 10 == 0 or i == len(cases):
                print(f"  … {i}/{len(cases)}")

        print("[4/5] 统计 …")
        summary = summarize(results)

        print("[5/5] 输出报告 …")
        print_console(results, summary, server_info, verbose=args.verbose)
        shadow = sorted(t for t, st in runner.table_state.items() if st == "shadow")
        if shadow:
            print(f"  注意：以下 {len(shadow)} 张表原 DDL 不兼容，已改用翻译后的影子表继续验证查询用例：")
            print(f"        {', '.join(shadow)}")
            print("        这些表的建表结论仍以 ddl_* 用例的 FAIL 为准。")
            modes = {m for t, m in runner.shadow_mode.items() if t in shadow}
            if modes - {"identity"}:
                print(f"        其中自增列降级为：{', '.join(sorted(modes - {'identity'}))}"
                      "（identity 写法在 M 兼容模式下被拒）")
            print()
        if json_path:
            write_json(json_path, results, summary, server_info)
        if md_path:
            write_markdown(md_path, results, summary, server_info)

        return 0 if (summary["FAIL"] == 0 or args.no_strict) else 1

    except KeyboardInterrupt:
        print("\n[中断] 用户取消。")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] {type(exc).__name__}: {exc}")
        if args.verbose:
            import traceback

            traceback.print_exc()
        return 2
    finally:
        if test is not None:
            test.close()
        if admin is not None:
            if not args.keep_db:
                try:
                    terminate_connections(admin, args.test_db)
                    drop_db_if_exists(admin, args.test_db)
                    print(f"  已删除测试库 {args.test_db}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  [警告] 删除测试库失败：{exc}")
            else:
                print(f"  保留测试库 {args.test_db}（--keep-db）")
            admin.close()


if __name__ == "__main__":
    raise SystemExit(main())
