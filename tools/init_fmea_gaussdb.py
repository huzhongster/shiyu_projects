#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立脚本：在 GaussDB 中创建 PFMEA 模块的 5 张表并写入基线数据（M 兼容模式）。

对应本项目的 ``db_schema/sql/fmea.sql``：
  * jac_pfmea_record             PFMEA 本体事实表（覆盖 MES 基线）
  * jac_fmea_extract_job         文档抽取任务
  * jac_fmea_extract_candidate   抽取候选草稿（待人工审核）
  * jac_fmea_audit               增删改与审核审计台账
  * jac_fmea_graph_sync          PFMEA → Neo4j 同步 outbox

数据初始化：
  * MySQL 侧 jac_pfmea_record / jac_fmea_extract_job / jac_fmea_extract_candidate
    / jac_fmea_graph_sync 均为空表（仅有历史 vision 测试噪声审计行，未纳入）；
  * 页面上的 PFMEA 基线来自 ``conf/door_tightening_fmea.json``（前门铰链拧紧
    等 12 条，fm_id = FM-001..FM-012），本脚本把这 12 条按 ``origin='mes'``
    幂等写入 ``jac_pfmea_record``（已存在同 fm_id 则跳过，不覆盖人工编辑）。

特点：
  * 不依赖本项目任何其他文件，只需要安装 psycopg2：
        pip install psycopg2-binary
  * GaussDB 连接配置写死为生产值，直接执行即可。
  * 幂等：Schema/表/索引全部使用 IF NOT EXISTS（索引额外查 pg_indexes），
    数据按 fm_id 查重后插入；可重复执行，不会删除/覆盖数据。
  * GaussDB 库必须为 M（MySQL）兼容模式，脚本会自动创建/校验。

用法：
    python tools/init_fmea_gaussdb.py --dry-run    # 只打印 SQL 计划与数据摘要
    python tools/init_fmea_gaussdb.py              # 生产建库建表 + 写入基线数据
    python tools/init_fmea_gaussdb.py --no-seed    # 只建表/索引，不写数据
    python tools/init_fmea_gaussdb.py --seed-only  # 表已存在，只补基线数据
    python tools/init_fmea_gaussdb.py --verify     # 只检查表、字段和基线数据
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Sequence

# ═══════════════════════════════════════════════════════════════════════════
# 生产 GaussDB 连接配置（写死；换环境直接改这里）
# ═══════════════════════════════════════════════════════════════════════════
GAUSS_HOST = "10.120.35.2"
GAUSS_PORT = 8000
GAUSS_USER = "root"
GAUSS_PASSWORD = "Jqjt@2024"
GAUSS_DB = "jac_paint_agent"       # 生产 GaussDB 库名
GAUSS_ADMIN_DB = "postgres"        # 建库时连接的系统库
FMEA_SCHEMA = "jac_paint_agent"    # PFMEA 表所在 schema
CONNECT_TIMEOUT = 15

# 软删表仅活跃行唯一：生成列 active_fm_id + 普通唯一索引（GaussDB M 不支持部分索引 WHERE）
PFMEA_ACTIVE_UK = "jac_pfmea_record_uk_fm_active"
PFMEA_LEGACY_UK = "jac_pfmea_record_uk_fm_id"

# PFMEA 五张表 + 字段定义（GaussDB M 兼容模式）
FMEA_DDL: list[str] = [
    f"CREATE SCHEMA IF NOT EXISTS {FMEA_SCHEMA}",
    f"SET search_path TO {FMEA_SCHEMA}, public",
    # ── jac_pfmea_record ──
    """CREATE TABLE IF NOT EXISTS jac_pfmea_record (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  fm_id           VARCHAR(48)   NOT NULL,
  origin          VARCHAR(16)   NOT NULL DEFAULT 'manual',
  process_name    VARCHAR(128)  NOT NULL DEFAULT '',
  equipment_id    VARCHAR(64)   NOT NULL DEFAULT '',
  failure_mode    VARCHAR(512)  NOT NULL DEFAULT '',
  failure_cause   VARCHAR(1000) NOT NULL DEFAULT '',
  dim_category    VARCHAR(32)   NOT NULL DEFAULT '',
  effect          VARCHAR(512)  NOT NULL DEFAULT '',
  effect_target   VARCHAR(64)   NOT NULL DEFAULT '',
  severity_s      INT           NOT NULL DEFAULT 0,
  occurrence_o    INT           NOT NULL DEFAULT 0,
  detection_d     INT           NOT NULL DEFAULT 0,
  rpn             INT           NOT NULL DEFAULT 0,
  detect_method   VARCHAR(512)  NOT NULL DEFAULT '',
  control_measure VARCHAR(1000) NOT NULL DEFAULT '',
  history_freq    INT           NOT NULL DEFAULT 0,
  source_doc_id   VARCHAR(40)   DEFAULT NULL,
  source_chunk_id BIGINT        DEFAULT NULL,
  source_excerpt  TEXT          NULL,
  confidence      DECIMAL(5,4)  DEFAULT NULL,
  is_deleted      SMALLINT      NOT NULL DEFAULT 0,
  active_fm_id    VARCHAR(48)   GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN fm_id ELSE NULL END) STORED,
  version         INT           NOT NULL DEFAULT 1,
  created_by      VARCHAR(64)   DEFAULT NULL,
  updated_by      VARCHAR(64)   DEFAULT NULL,
  created_at      TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  deleted_by      VARCHAR(64)   DEFAULT NULL,
  deleted_at      TIMESTAMP(3)  DEFAULT NULL
)""",
    "COMMENT ON TABLE jac_pfmea_record IS 'PFMEA 本体事实表（覆盖 MES 基线）'",
    "COMMENT ON COLUMN jac_pfmea_record.fm_id IS '业务 ID，如 FM001 / FM-M-XXXX'",
    "COMMENT ON COLUMN jac_pfmea_record.origin IS 'mes / manual / extract'",
    "COMMENT ON COLUMN jac_pfmea_record.process_name IS '工序'",
    "COMMENT ON COLUMN jac_pfmea_record.equipment_id IS '设备/工位编码'",
    "COMMENT ON COLUMN jac_pfmea_record.failure_mode IS '失效模式'",
    "COMMENT ON COLUMN jac_pfmea_record.failure_cause IS '失效原因'",
    "COMMENT ON COLUMN jac_pfmea_record.dim_category IS '四维：工况层/运维层/参数层/硬件层'",
    "COMMENT ON COLUMN jac_pfmea_record.effect IS '失效影响'",
    "COMMENT ON COLUMN jac_pfmea_record.effect_target IS '影响对象：安全/质量/交付/设备'",
    "COMMENT ON COLUMN jac_pfmea_record.severity_s IS '严重度 1-10'",
    "COMMENT ON COLUMN jac_pfmea_record.occurrence_o IS '发生度 1-10'",
    "COMMENT ON COLUMN jac_pfmea_record.detection_d IS '探测度 1-10'",
    "COMMENT ON COLUMN jac_pfmea_record.rpn IS 'S x O x D'",
    "COMMENT ON COLUMN jac_pfmea_record.detect_method IS '检测方法'",
    "COMMENT ON COLUMN jac_pfmea_record.control_measure IS '控制措施'",
    "COMMENT ON COLUMN jac_pfmea_record.history_freq IS '历史发生频次'",
    "COMMENT ON COLUMN jac_pfmea_record.source_doc_id IS '来源文档 ID'",
    "COMMENT ON COLUMN jac_pfmea_record.source_chunk_id IS '来源分片 ID'",
    "COMMENT ON COLUMN jac_pfmea_record.source_excerpt IS '来源原文摘录'",
    "COMMENT ON COLUMN jac_pfmea_record.confidence IS '抽取置信度 0-1'",
    "COMMENT ON COLUMN jac_pfmea_record.is_deleted IS '1 = 软删'",
    "COMMENT ON COLUMN jac_pfmea_record.active_fm_id IS '仅活跃行生成 fm_id，软删为 NULL（活跃唯一索引列）'",
    "COMMENT ON COLUMN jac_pfmea_record.version IS '乐观版本号'",
    "COMMENT ON COLUMN jac_pfmea_record.created_by IS '创建人'",
    "COMMENT ON COLUMN jac_pfmea_record.updated_by IS '更新人'",
    "COMMENT ON COLUMN jac_pfmea_record.created_at IS '创建时间'",
    "COMMENT ON COLUMN jac_pfmea_record.updated_at IS '更新时间'",
    "COMMENT ON COLUMN jac_pfmea_record.deleted_by IS '删除人'",
    "COMMENT ON COLUMN jac_pfmea_record.deleted_at IS '删除时间'",
    """CREATE UNIQUE INDEX jac_pfmea_record_uk_fm_active
  ON jac_pfmea_record (active_fm_id)""",
    """CREATE INDEX jac_pfmea_record_idx_deleted
  ON jac_pfmea_record (is_deleted)""",
    """CREATE INDEX jac_pfmea_record_idx_process
  ON jac_pfmea_record (process_name)""",
    """CREATE INDEX jac_pfmea_record_idx_equipment
  ON jac_pfmea_record (equipment_id)""",
    """CREATE INDEX jac_pfmea_record_idx_dim
  ON jac_pfmea_record (dim_category)""",
    """CREATE INDEX jac_pfmea_record_idx_rpn
  ON jac_pfmea_record (rpn)""",
    """CREATE INDEX jac_pfmea_record_idx_origin
  ON jac_pfmea_record (origin)""",
    # ── jac_fmea_extract_job ──
    """CREATE TABLE IF NOT EXISTS jac_fmea_extract_job (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  job_id          VARCHAR(48)  NOT NULL,
  doc_id          VARCHAR(40)  NOT NULL,
  status          VARCHAR(16)  NOT NULL DEFAULT 'queued',
  chunk_total     INT          NOT NULL DEFAULT 0,
  chunk_done      INT          NOT NULL DEFAULT 0,
  candidate_count INT          NOT NULL DEFAULT 0,
  error           VARCHAR(512) NULL,
  operator        VARCHAR(64)  NULL,
  created_at      TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at      TIMESTAMP(3) NULL,
  finished_at     TIMESTAMP(3) NULL
)""",
    "COMMENT ON TABLE jac_fmea_extract_job IS 'PFMEA 文档抽取任务'",
    "COMMENT ON COLUMN jac_fmea_extract_job.job_id IS '对外任务 ID（exj-xxxxxxxx）'",
    "COMMENT ON COLUMN jac_fmea_extract_job.doc_id IS '来源文档 ID'",
    "COMMENT ON COLUMN jac_fmea_extract_job.status IS 'queued/running/review_ready/failed/cancelled'",
    "COMMENT ON COLUMN jac_fmea_extract_job.chunk_total IS '分片总数'",
    "COMMENT ON COLUMN jac_fmea_extract_job.chunk_done IS '已完成分片数'",
    "COMMENT ON COLUMN jac_fmea_extract_job.candidate_count IS '生成的候选数'",
    "COMMENT ON COLUMN jac_fmea_extract_job.error IS '任务错误信息'",
    "COMMENT ON COLUMN jac_fmea_extract_job.operator IS '操作人'",
    "COMMENT ON COLUMN jac_fmea_extract_job.created_at IS '创建时间'",
    "COMMENT ON COLUMN jac_fmea_extract_job.started_at IS '开始时间'",
    "COMMENT ON COLUMN jac_fmea_extract_job.finished_at IS '结束时间'",
    """CREATE UNIQUE INDEX jac_fmea_extract_job_uk_job_id
  ON jac_fmea_extract_job (job_id)""",
    """CREATE INDEX jac_fmea_extract_job_idx_doc
  ON jac_fmea_extract_job (doc_id)""",
    """CREATE INDEX jac_fmea_extract_job_idx_status
  ON jac_fmea_extract_job (status)""",
    """CREATE INDEX jac_fmea_extract_job_idx_created
  ON jac_fmea_extract_job (created_at)""",
    # ── jac_fmea_extract_candidate ──
    """CREATE TABLE IF NOT EXISTS jac_fmea_extract_candidate (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  candidate_id     VARCHAR(48)   NOT NULL,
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
  normalized_key   VARCHAR(255)  NOT NULL DEFAULT '',
  suggested_action VARCHAR(16)   NOT NULL DEFAULT 'create',
  matched_fm_id    VARCHAR(48)   DEFAULT NULL,
  status           VARCHAR(16)   NOT NULL DEFAULT 'pending_review',
  review_note      VARCHAR(512)  NULL,
  reviewed_by      VARCHAR(64)   NULL,
  reviewed_at      TIMESTAMP(3)  NULL,
  created_fm_id    VARCHAR(48)   DEFAULT NULL,
  created_at       TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
)""",
    "COMMENT ON TABLE jac_fmea_extract_candidate IS 'PFMEA 抽取候选草稿（待人工审核）'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.candidate_id IS '对外候选 ID（cand-xxxxxxxx）'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.job_id IS '所属抽取任务 ID'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.doc_id IS '来源文档 ID'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.chunk_id IS '来源分片 ID'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.chunk_seq IS '来源分片序号'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.process_name IS '工序'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.equipment_id IS '设备/工位编码'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.failure_mode IS '失效模式'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.failure_cause IS '失效原因'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.dim_category IS '四维分类'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.effect IS '失效影响'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.effect_target IS '影响对象'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.severity_s IS '严重度 1-10'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.occurrence_o IS '发生度 1-10'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.detection_d IS '探测度 1-10'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.rpn IS 'S x O x D'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.detect_method IS '检测方法'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.control_measure IS '控制措施'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.history_freq IS '历史发生频次'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.source_excerpt IS '来源原文摘录'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.confidence IS '抽取置信度 0-1'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.normalized_key IS '归一化去重键'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.suggested_action IS 'create/update/duplicate'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.matched_fm_id IS '匹配到的既有失效模式'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.status IS 'pending_review/approved/rejected/merged'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.review_note IS '审核备注'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.reviewed_by IS '审核人'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.reviewed_at IS '审核时间'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.created_fm_id IS '审核通过后写入的 fm_id'",
    "COMMENT ON COLUMN jac_fmea_extract_candidate.created_at IS '创建时间'",
    """CREATE UNIQUE INDEX jac_fmea_extract_candidate_uk_candidate_id
  ON jac_fmea_extract_candidate (candidate_id)""",
    """CREATE INDEX jac_fmea_extract_candidate_idx_job
  ON jac_fmea_extract_candidate (job_id)""",
    """CREATE INDEX jac_fmea_extract_candidate_idx_doc
  ON jac_fmea_extract_candidate (doc_id)""",
    """CREATE INDEX jac_fmea_extract_candidate_idx_status
  ON jac_fmea_extract_candidate (status)""",
    """CREATE INDEX jac_fmea_extract_candidate_idx_key
  ON jac_fmea_extract_candidate (normalized_key)""",
    # ── jac_fmea_audit ──
    """CREATE TABLE IF NOT EXISTS jac_fmea_audit (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  audit_id    VARCHAR(48)  NOT NULL,
  entity_type VARCHAR(24)  NOT NULL,
  entity_id   VARCHAR(64)  NOT NULL,
  action      VARCHAR(32)  NOT NULL,
  before_json JSON         NULL,
  after_json  JSON         NULL,
  actor       VARCHAR(64)  NOT NULL DEFAULT 'anonymous',
  role        VARCHAR(32)  NOT NULL DEFAULT 'anonymous',
  source      VARCHAR(32)  NOT NULL DEFAULT 'api',
  created_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
)""",
    "COMMENT ON TABLE jac_fmea_audit IS 'PFMEA 增删改与审核审计台账'",
    "COMMENT ON COLUMN jac_fmea_audit.audit_id IS '对外审计 ID（aud-xxxxxxxx）'",
    "COMMENT ON COLUMN jac_fmea_audit.entity_type IS 'pfmea/candidate/extract_job/document'",
    "COMMENT ON COLUMN jac_fmea_audit.entity_id IS '实体 ID'",
    "COMMENT ON COLUMN jac_fmea_audit.action IS 'create/update/delete/restore/approve/reject/upload/extract'",
    "COMMENT ON COLUMN jac_fmea_audit.before_json IS '变更前快照'",
    "COMMENT ON COLUMN jac_fmea_audit.after_json IS '变更后快照'",
    "COMMENT ON COLUMN jac_fmea_audit.actor IS '操作人'",
    "COMMENT ON COLUMN jac_fmea_audit.role IS '操作人角色'",
    "COMMENT ON COLUMN jac_fmea_audit.source IS 'api/manual/extract/system'",
    "COMMENT ON COLUMN jac_fmea_audit.created_at IS '创建时间'",
    """CREATE UNIQUE INDEX jac_fmea_audit_uk_audit_id
  ON jac_fmea_audit (audit_id)""",
    """CREATE INDEX jac_fmea_audit_idx_entity
  ON jac_fmea_audit (entity_type, entity_id)""",
    """CREATE INDEX jac_fmea_audit_idx_created
  ON jac_fmea_audit (created_at)""",
    # ── jac_fmea_graph_sync ──
    """CREATE TABLE IF NOT EXISTS jac_fmea_graph_sync (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  fm_id       VARCHAR(48)  NOT NULL,
  desired_op  VARCHAR(16)  NOT NULL DEFAULT 'upsert',
  status      VARCHAR(16)  NOT NULL DEFAULT 'pending',
  attempts    INT          NOT NULL DEFAULT 0,
  last_error  VARCHAR(512) NULL,
  created_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  synced_at   TIMESTAMP(3) NULL
)""",
    "COMMENT ON TABLE jac_fmea_graph_sync IS 'PFMEA 到 Neo4j 的同步 outbox'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.fm_id IS 'PFMEA 失效模式 fm_id'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.desired_op IS 'upsert/delete'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.status IS 'pending/running/done/failed'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.attempts IS '已尝试次数'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.last_error IS '最近一次失败错误'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.created_at IS '创建时间'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.updated_at IS '更新时间'",
    "COMMENT ON COLUMN jac_fmea_graph_sync.synced_at IS '同步完成时间'",
    """CREATE UNIQUE INDEX jac_fmea_graph_sync_uk_fm_id
  ON jac_fmea_graph_sync (fm_id)""",
    """CREATE INDEX jac_fmea_graph_sync_idx_status
  ON jac_fmea_graph_sync (status)""",
]

# 用于 --verify 的期望表 / 字段
EXPECTED_TABLES: dict[str, list[str]] = {
    "jac_pfmea_record": [
        "id", "fm_id", "origin", "process_name", "equipment_id", "failure_mode",
        "failure_cause", "dim_category", "effect", "effect_target",
        "severity_s", "occurrence_o", "detection_d", "rpn", "detect_method",
        "control_measure", "history_freq", "source_doc_id", "source_chunk_id",
        "source_excerpt", "confidence", "is_deleted", "version", "created_by",
        "updated_by", "created_at", "updated_at", "deleted_by", "deleted_at",
    ],
    "jac_fmea_extract_job": [
        "id", "job_id", "doc_id", "status", "chunk_total", "chunk_done",
        "candidate_count", "error", "operator", "created_at", "started_at",
        "finished_at",
    ],
    "jac_fmea_extract_candidate": [
        "id", "candidate_id", "job_id", "doc_id", "chunk_id", "chunk_seq",
        "process_name", "equipment_id", "failure_mode", "failure_cause",
        "dim_category", "effect", "effect_target", "severity_s",
        "occurrence_o", "detection_d", "rpn", "detect_method",
        "control_measure", "history_freq", "source_excerpt", "confidence",
        "normalized_key", "suggested_action", "matched_fm_id", "status",
        "review_note", "reviewed_by", "reviewed_at", "created_fm_id",
        "created_at",
    ],
    "jac_fmea_audit": [
        "id", "audit_id", "entity_type", "entity_id", "action", "before_json",
        "after_json", "actor", "role", "source", "created_at",
    ],
    "jac_fmea_graph_sync": [
        "id", "fm_id", "desired_op", "status", "attempts", "last_error",
        "created_at", "updated_at", "synced_at",
    ],
}

# ═══════════════════════════════════════════════════════════════════════════
# 初始化数据：PFMEA 基线（与 conf/door_tightening_fmea.json 内容一致）
# ═══════════════════════════════════════════════════════════════════════════
FMEA_SEED_RECORDS: list[dict[str, Any]] = [
    {
        "fm_id": "FM-001",
        "process_name": "前门铰链拧紧",
        "equipment_id": "A6830172",
        "failure_mode": "前门铰链螺栓欠拧（扭矩低于下限）",
        "failure_cause": "拧紧程序扭矩设定偏低或拧紧枪标定漂移",
        "dim_category": "参数层",
        "effect": "铰链夹紧力不足，车门下垂/异响",
        "effect_target": "质量",
        "severity_s": 8,
        "occurrence_o": 7,
        "detection_d": 4,
        "detect_method": "终拧扭矩 + 扭矩-角度曲线判定",
        "control_measure": "锁定工艺程序限值、枪标定与首件确认",
        "history_freq": 4,
        "rpn": 224,
    },
    {
        "fm_id": "FM-002",
        "process_name": "前门铰链拧紧",
        "equipment_id": "A6830172",
        "failure_mode": "前门铰链螺栓过拧/滑牙",
        "failure_cause": "套筒磨损或转速过高导致螺纹损伤",
        "dim_category": "硬件层",
        "effect": "螺纹滑牙、螺栓断裂或返修",
        "effect_target": "安全",
        "severity_s": 8,
        "occurrence_o": 5,
        "detection_d": 5,
        "detect_method": "扭矩超上限 + 角度异常判定",
        "control_measure": "套筒寿命点检、转速上限监控",
        "history_freq": 3,
        "rpn": 200,
    },
    {
        "fm_id": "FM-003",
        "process_name": "后门铰链拧紧",
        "equipment_id": "A6830172",
        "failure_mode": "后门铰链螺栓漏拧",
        "failure_cause": "工件定位偏差导致枪未触发或工位互锁失效",
        "dim_category": "运维层",
        "effect": "连接强度不足，车门异响/脱落风险",
        "effect_target": "安全",
        "severity_s": 9,
        "occurrence_o": 6,
        "detection_d": 4,
        "detect_method": "拧紧计数/程序防错与 PLC 完成信号互锁",
        "control_measure": "枪-工位互锁、漏拧防错与首件确认",
        "history_freq": 2,
        "rpn": 216,
    },
    {
        "fm_id": "FM-004",
        "process_name": "门锁锁扣拧紧",
        "equipment_id": "A7391531",
        "failure_mode": "门锁锁扣螺栓扭矩超差",
        "failure_cause": "锁扣支架毛刺或夹紧摩擦异常",
        "dim_category": "工况层",
        "effect": "门锁啮合困难、异响或松动",
        "effect_target": "质量",
        "severity_s": 7,
        "occurrence_o": 6,
        "detection_d": 4,
        "detect_method": "扭矩-角度曲线与终拧扭矩判定",
        "control_measure": "支架来料毛刺检查、夹具定位复核",
        "history_freq": 5,
        "rpn": 168,
    },
    {
        "fm_id": "FM-005",
        "process_name": "门锁锁扣拧紧",
        "equipment_id": "A7391531",
        "failure_mode": "锁扣螺栓假拧紧/浮高",
        "failure_cause": "螺纹孔有焊渣/异物或螺栓浮高",
        "dim_category": "工况层",
        "effect": "假紧固、锁扣松动、车门开闭失效",
        "effect_target": "安全",
        "severity_s": 8,
        "occurrence_o": 5,
        "detection_d": 5,
        "detect_method": "贴合角 + 拧入角度监控",
        "control_measure": "螺纹孔清洁吹扫、浮高检测与扭矩复核",
        "history_freq": 3,
        "rpn": 200,
    },
    {
        "fm_id": "FM-006",
        "process_name": "前门限位器拧紧",
        "equipment_id": "A6800193",
        "failure_mode": "前门限位器螺栓扭矩不合格",
        "failure_cause": "限位器支架变形或螺栓摩擦系数波动",
        "dim_category": "参数层",
        "effect": "限位器松动、开关门异响",
        "effect_target": "质量",
        "severity_s": 7,
        "occurrence_o": 6,
        "detection_d": 4,
        "detect_method": "扭矩监控与返修复检",
        "control_measure": "扭矩/角度窗口监控、支架来料检验",
        "history_freq": 2,
        "rpn": 168,
    },
    {
        "fm_id": "FM-007",
        "process_name": "后门限位器拧紧",
        "equipment_id": "A6800193",
        "failure_mode": "后门限位器螺栓漏拧",
        "failure_cause": "工位传感器误判或人工绕过防错流程",
        "dim_category": "运维层",
        "effect": "限位器脱落、车门过开损伤",
        "effect_target": "安全",
        "severity_s": 9,
        "occurrence_o": 6,
        "detection_d": 4,
        "detect_method": "拧紧枪完成信号与工位互锁",
        "control_measure": "防错流程锁定、首件与巡检确认",
        "history_freq": 1,
        "rpn": 216,
    },
    {
        "fm_id": "FM-008",
        "process_name": "车门终检复紧",
        "equipment_id": "A6830172",
        "failure_mode": "返修螺栓重复拧紧未记录",
        "failure_cause": "返修流程未绑定 VIN/车门追溯码",
        "dim_category": "运维层",
        "effect": "预紧力衰减、扭矩记录失真",
        "effect_target": "质量",
        "severity_s": 6,
        "occurrence_o": 5,
        "detection_d": 4,
        "detect_method": "拧紧结果序列与追溯码校验",
        "control_measure": "返修标识、二次拧紧策略与记录复核",
        "history_freq": 2,
        "rpn": 120,
    },
    {
        "fm_id": "FM-009",
        "process_name": "前门铰链拧紧",
        "equipment_id": "A6830172",
        "failure_mode": "拧紧枪标定漂移",
        "failure_cause": "传感器零点漂移或标定超期",
        "dim_category": "硬件层",
        "effect": "批量扭矩测量偏差、误判风险",
        "effect_target": "质量",
        "severity_s": 8,
        "occurrence_o": 4,
        "detection_d": 4,
        "detect_method": "每日标准件标定与设备点检",
        "control_measure": "标定周期管理、异常枪隔离",
        "history_freq": 3,
        "rpn": 128,
    },
    {
        "fm_id": "FM-010",
        "process_name": "车门终检复紧",
        "equipment_id": "A6800193",
        "failure_mode": "套筒磨损/打滑",
        "failure_cause": "套筒六角磨损或型号不匹配",
        "dim_category": "硬件层",
        "effect": "打滑、扭矩不足或螺纹损伤",
        "effect_target": "质量",
        "severity_s": 7,
        "occurrence_o": 5,
        "detection_d": 3,
        "detect_method": "扭矩-角度曲线斜率异常、套筒寿命计数",
        "control_measure": "套筒寿命台账、型号防错与点检更换",
        "history_freq": 4,
        "rpn": 105,
    },
    {
        "fm_id": "FM-011",
        "process_name": "后门铰链拧紧",
        "equipment_id": "A7391531",
        "failure_mode": "拧紧程序选错/枪程序不匹配",
        "failure_cause": "配方切换未扫码校验或人工误选",
        "dim_category": "工况层",
        "effect": "扭矩/角度规格不匹配、批量超差",
        "effect_target": "质量",
        "severity_s": 9,
        "occurrence_o": 4,
        "detection_d": 5,
        "detect_method": "程序号与工位/枪序列绑定校验",
        "control_measure": "配方防错、扫码切换与权限管控",
        "history_freq": 2,
        "rpn": 180,
    },
    {
        "fm_id": "FM-012",
        "process_name": "门锁锁扣拧紧",
        "equipment_id": "A7391531",
        "failure_mode": "螺栓偏斜/假扭矩",
        "failure_cause": "夹具定位销磨损导致枪轴偏斜",
        "dim_category": "工况层",
        "effect": "螺栓偏斜、假拧紧或滑牙",
        "effect_target": "质量",
        "severity_s": 8,
        "occurrence_o": 5,
        "detection_d": 4,
        "detect_method": "扭矩-角度曲线 + 工位视觉检查",
        "control_measure": "定位销点检更换、夹具重复定位验证",
        "history_freq": 2,
        "rpn": 160,
    },
]

_SEED_INSERT_COLUMNS = (
    "fm_id", "origin", "process_name", "equipment_id", "failure_mode",
    "failure_cause", "dim_category", "effect", "effect_target", "severity_s",
    "occurrence_o", "detection_d", "rpn", "detect_method", "control_measure",
    "history_freq", "is_deleted", "version", "created_by", "updated_by",
)

_SEED_INSERT_SQL = (
    f"INSERT INTO jac_pfmea_record ({', '.join(_SEED_INSERT_COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(_SEED_INSERT_COLUMNS))})"
)


def _seed_params(rec: dict[str, Any]) -> list[Any]:
    return [
        rec["fm_id"],
        "mes",
        rec["process_name"],
        rec["equipment_id"],
        rec["failure_mode"],
        rec["failure_cause"],
        rec["dim_category"],
        rec["effect"],
        rec["effect_target"],
        int(rec["severity_s"]),
        int(rec["occurrence_o"]),
        int(rec["detection_d"]),
        int(rec["rpn"]),
        rec["detect_method"],
        rec["control_measure"],
        int(rec["history_freq"]),
        0,
        1,
        "mes",
        "mes",
    ]


def log(msg: str = "") -> None:
    print(msg, flush=True)


def _require_psycopg2():
    try:
        import psycopg2  # noqa: PLC0415
    except ImportError as exc:
        raise SystemExit(
            "缺少 psycopg2，请先安装：pip install psycopg2-binary\n"
            f"（原始错误：{exc}）"
        ) from exc
    return psycopg2


def connect(psycopg2, database: str):
    conn = psycopg2.connect(
        host=GAUSS_HOST,
        port=GAUSS_PORT,
        user=GAUSS_USER,
        password=GAUSS_PASSWORD,
        dbname=database,
        connect_timeout=CONNECT_TIMEOUT,
        client_encoding="UTF8",
    )
    conn.autocommit = True
    return conn


def ensure_m_database(psycopg2) -> None:
    """目标库不存在则创建 M 兼容库；存在则校验必须是 M 兼容模式。"""
    conn = connect(psycopg2, GAUSS_ADMIN_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT datcompatibility FROM pg_database WHERE datname = %s",
            (GAUSS_DB,),
        )
        row = cur.fetchone()
        if row:
            compat = str(row[0] or "").upper()
            log(f"目标库已存在：{GAUSS_DB}（DBCOMPATIBILITY={compat or '未声明'}）")
            if compat and compat != "M":
                raise SystemExit(
                    f"目标库 {GAUSS_DB} 是 {compat} 兼容模式，本项目需要 M（MySQL）"
                    "兼容模式。\n请换库名，或确认无用后手工 DROP 再重建：\n"
                    f"  CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
                )
            return

        last: Exception | None = None
        for stmt in (
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem",
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M'",
        ):
            try:
                cur.execute(stmt)
                log(f"✓ 已创建目标库 {GAUSS_DB}（M 兼容）")
                return
            except Exception as exc:  # noqa: BLE001 - 依次降级尝试
                last = exc
                log(f"  · 建库失败，降级重试：{exc}")
        raise SystemExit(f"创建目标库 {GAUSS_DB} 失败：{last}")
    finally:
        conn.close()


def _is_index_stmt(stmt: str) -> bool:
    upper = stmt.lstrip().upper()
    return upper.startswith("CREATE INDEX ") or upper.startswith("CREATE UNIQUE INDEX ")


def _index_name(stmt: str) -> str:
    """从 CREATE [UNIQUE] INDEX <name> ... 中截取索引名。"""
    parts = stmt.strip().split()
    if not parts:
        return ""
    if parts[0].upper() == "CREATE" and parts[1].upper() == "UNIQUE":
        return parts[3].strip('`"')
    return parts[2].strip('`"')


def _index_exists(cur, name: str) -> bool:
    """GaussDB 不支持 CREATE INDEX IF NOT EXISTS，改为先查 pg_indexes。"""
    try:
        cur.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname = %s AND indexname = %s LIMIT 1",
            (FMEA_SCHEMA, name),
        )
        return cur.fetchone() is not None
    except Exception:  # noqa: BLE001 - 目录不可用时退回直接执行并靠报错判断
        return False


def _execute_create_table(cur, stmt: str) -> tuple[bool, str]:
    """建表；失败时返回错误（PFMEA 表均为普通类型，不做列类型降级）。"""
    try:
        cur.execute(stmt)
        return True, ""
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "pgcode", "") or ""
        return False, f"[{code}] {str(exc).strip().replace(chr(10), ' ')}"


def _ensure_active_column(cur) -> None:
    """旧表补生成列 active_fm_id（GaussDB M 不支持部分唯一索引 WHERE）。"""
    try:
        cur.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s LIMIT 1",
            (FMEA_SCHEMA, "jac_pfmea_record"),
        )
        if cur.fetchone() is None:
            return
        cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s AND column_name = %s LIMIT 1",
            (FMEA_SCHEMA, "jac_pfmea_record", "active_fm_id"),
        )
        if cur.fetchone() is not None:
            return
        cur.execute(
            f"ALTER TABLE {FMEA_SCHEMA}.jac_pfmea_record ADD COLUMN active_fm_id "
            "VARCHAR(48) GENERATED ALWAYS AS "
            "(CASE WHEN is_deleted = 0 THEN fm_id ELSE NULL END) STORED"
        )
        log("  + 已补列：jac_pfmea_record.active_fm_id")
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "pgcode", "") or ""
        msg = str(exc).strip().replace("\n", " ")
        log(f"  ! 生成列 active_fm_id 检查失败 [{code}] {msg}")


def run_ddl(psycopg2) -> int:
    log("\n=== 建库 ===")
    ensure_m_database(psycopg2)

    log("\n=== 建 Schema / 表 / 索引 ===")
    conn = connect(psycopg2, GAUSS_DB)
    failed = 0
    try:
        cur = conn.cursor()
        _ensure_active_column(cur)
        for idx, stmt in enumerate(FMEA_DDL, 1):
            first_line = stmt.splitlines()[0]
            try:
                if _is_index_stmt(stmt):
                    name = _index_name(stmt)
                    if name and _index_exists(cur, name):
                        log(f"  · 索引已存在，跳过：{name}")
                        continue
                    try:
                        cur.execute(stmt)
                    except Exception as exc:  # noqa: BLE001 - 并发/已存在时忽略
                        if "already exists" in str(exc).lower():
                            log(f"  · 索引已存在，跳过：{name}")
                            continue
                        raise
                    continue
                if stmt.lstrip().upper().startswith("CREATE TABLE"):
                    ok, err = _execute_create_table(cur, stmt)
                    if not ok:
                        failed += 1
                        log(f"  ✗ 第 {idx} 条执行失败 {err}")
                        log(f"    SQL：{first_line}")
                        continue
                    continue
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 第 {idx} 条执行失败 [{code}] {msg}")
                log(f"    SQL：{first_line}")
                failed += 1
        # 旧严格唯一索引会阻止软删后复用同一 fm_id：先确认新部分唯一索引存在，
        # 再删除旧索引；新索引未确认时保留旧索引并不误报成功。
        if _index_exists(cur, PFMEA_LEGACY_UK):
            if _index_exists(cur, PFMEA_ACTIVE_UK):
                try:
                    cur.execute(
                        f"DROP INDEX IF EXISTS {FMEA_SCHEMA}.{PFMEA_LEGACY_UK}"
                    )
                    log(f"  - 已清理旧严格唯一索引：{PFMEA_LEGACY_UK}")
                except Exception as exc:  # noqa: BLE001
                    code = getattr(exc, "pgcode", "") or ""
                    msg = str(exc).strip().replace("\n", " ")
                    log(f"  ✗ 删除旧严格唯一索引失败 [{code}] {msg}")
                    failed += 1
            else:
                log(
                    f"  ! 活跃唯一索引 {PFMEA_ACTIVE_UK} 尚未确认存在，"
                    f"保留旧严格唯一索引 {PFMEA_LEGACY_UK}"
                )
        if not failed:
            log(f"  ✓ PFMEA 模块 DDL 全部执行成功（{len(FMEA_DDL)} 条）")
    finally:
        conn.close()
    return failed


def seed_records(psycopg2) -> tuple[int, int, int]:
    """把 12 条 PFMEA 基线按 fm_id 幂等写入 jac_pfmea_record。

    返回 ``(inserted, skipped, failed)``；已存在同 fm_id 的行一律跳过，
    不覆盖人工修改过的归档记录。
    """
    log("\n=== 写入 PFMEA 基线数据 ===")
    conn = connect(psycopg2, GAUSS_DB)
    inserted = skipped = failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {FMEA_SCHEMA}, public")
        for rec in FMEA_SEED_RECORDS:
            fm_id = rec["fm_id"]
            cur.execute(
                "SELECT 1 FROM jac_pfmea_record WHERE fm_id = %s",
                (fm_id,),
            )
            if cur.fetchone() is not None:
                skipped += 1
                continue
            try:
                cur.execute(_SEED_INSERT_SQL, _seed_params(rec))
                inserted += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 基线 {fm_id} 写入失败 [{code}] {msg}")
        log(
            f"  基线数据 {len(FMEA_SEED_RECORDS)} 条："
            f"新增 {inserted}，已存在跳过 {skipped}，失败 {failed}"
        )
    finally:
        conn.close()
    return inserted, skipped, failed


def verify(psycopg2) -> int:
    """只读检查 PFMEA 表、字段以及基线数据是否齐全。"""
    conn = connect(psycopg2, GAUSS_DB)
    bad = 0
    try:
        cur = conn.cursor()
        log("\n=== 表 / 字段检查 ===")
        for table, expected_cols in EXPECTED_TABLES.items():
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s",
                (FMEA_SCHEMA, table),
            )
            existing = {str(r[0]) for r in cur.fetchall()}
            if not existing:
                log(f"  ✗ 表不存在：{FMEA_SCHEMA}.{table}")
                bad += 1
                continue
            missing = [c for c in expected_cols if c not in existing]
            if missing:
                log(f"  ✗ {FMEA_SCHEMA}.{table} 缺字段：{', '.join(missing)}")
                bad += 1
            else:
                log(f"  ✓ {FMEA_SCHEMA}.{table}（{len(expected_cols)} 个字段齐全）")

        log("\n=== 索引检查 ===")
        try:
            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = %s",
                (FMEA_SCHEMA,),
            )
            existing_indexes = {str(r[0]) for r in cur.fetchall()}
            if PFMEA_ACTIVE_UK not in existing_indexes:
                log(f"  ✗ 缺少活跃唯一索引：{PFMEA_ACTIVE_UK}")
                bad += 1
            else:
                log(f"  ✓ 活跃唯一索引存在：{PFMEA_ACTIVE_UK}")
            if PFMEA_LEGACY_UK in existing_indexes:
                log(
                    f"  ✗ 仍存在旧严格唯一索引：{PFMEA_LEGACY_UK}"
                    "（会阻止软删后复用同一 fm_id）"
                )
                bad += 1
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ 索引检查失败 [{code}] {msg}")
            bad += 1

        log("\n=== 基线数据检查 ===")
        try:
            cur.execute(
                f"SELECT fm_id FROM {FMEA_SCHEMA}.jac_pfmea_record "
                "WHERE is_deleted = 0"
            )
            existing_ids = {str(r[0]) for r in cur.fetchall()}
            expected_ids = [r["fm_id"] for r in FMEA_SEED_RECORDS]
            missing_ids = [fm for fm in expected_ids if fm not in existing_ids]
            cur.execute(
                f"SELECT COUNT(*) FROM {FMEA_SCHEMA}.jac_pfmea_record"
            )
            total = int((cur.fetchone() or [0])[0] or 0)
            log(f"  jac_pfmea_record 当前总记录数：{total}")
            if missing_ids:
                log(
                    f"  ✗ 缺少基线记录（{len(missing_ids)} 条）："
                    f"{', '.join(missing_ids)}"
                )
                bad += 1
            else:
                log(
                    f"  ✓ PFMEA 基线 {len(expected_ids)} 条齐全"
                    f"（{expected_ids[0]}..{expected_ids[-1]}）"
                )
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ 基线数据检查失败 [{code}] {msg}")
            bad += 1

        if bad:
            log(f"\n检查完成：{bad} 项存在问题")
        else:
            log("\n检查完成：5 张 PFMEA 表、字段与基线数据全部齐全")
        return 1 if bad else 0
    finally:
        conn.close()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="在 GaussDB 中创建 PFMEA 模块的 5 张表并写入基线数据（配置写死）",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="只打印将要执行的 SQL 与数据计划，不连接数据库")
    p.add_argument("--verify", action="store_true",
                   help="只检查 PFMEA 表、字段和基线数据是否齐全，不建表")
    p.add_argument("--no-seed", action="store_true",
                   help="只建表/索引，不写入基线数据")
    p.add_argument("--seed-only", action="store_true",
                   help="跳过建库建表，只补写 PFMEA 基线数据")
    args = p.parse_args(argv)
    if args.dry_run and args.verify:
        p.error("--dry-run 与 --verify 只能二选一")
    if args.no_seed and args.seed_only:
        p.error("--no-seed 与 --seed-only 只能二选一")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    if args.dry_run:
        log(f"目标库：{GAUSS_DB} @ {GAUSS_HOST}:{GAUSS_PORT}")
        log(f"PFMEA Schema：{FMEA_SCHEMA}")
        log(f"待执行 SQL：{len(FMEA_DDL)} 条")
        for i, stmt in enumerate(FMEA_DDL, 1):
            first = stmt.splitlines()[0]
            log(f"{i:02d}. {first}")
        if args.no_seed:
            log("\n数据初始化：已跳过（--no-seed）")
        else:
            log(
                f"\n数据初始化：{len(FMEA_SEED_RECORDS)} 条 PFMEA 基线"
                f"（{FMEA_SEED_RECORDS[0]['fm_id']}..{FMEA_SEED_RECORDS[-1]['fm_id']}）"
                " 幂等写入 jac_pfmea_record（origin='mes'，已存在则跳过）"
            )
        return 0

    psycopg2 = _require_psycopg2()
    if args.verify:
        return verify(psycopg2)

    log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
    try:
        if not args.seed_only:
            failed = run_ddl(psycopg2)
            if failed:
                log(f"\n完成，但有 {failed} 条 SQL 执行失败，请根据上面的报错处理。")
                return 1
        if not args.no_seed:
            _, _, seed_failed = seed_records(psycopg2)
            if seed_failed:
                log(f"\n完成，但有 {seed_failed} 条基线数据写入失败，请根据上面的报错处理。")
                return 1
        return verify(psycopg2)
    except KeyboardInterrupt:
        log("\n已中断")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name in ("OperationalError", "InterfaceError"):
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"\n连接 GaussDB 失败：[{code}] {msg}")
            log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
            log("排查：本机到目标端口是否放通（telnet 10.120.35.2 8000）、口令是否正确。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
