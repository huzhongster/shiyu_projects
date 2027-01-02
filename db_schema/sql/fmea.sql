-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 车门拧紧 PFMEA 本体知识库（失效模式 / 原因 / 影响 / 控制措施）
--
-- 数据来源与覆盖关系：
--   conf/door_tightening_fmea.json  车门拧紧 PFMEA 初始基线（12 条 FM-001..FM-012）；
--   jac_pfmea_record                可编辑事实源，同一 fm_id 覆盖基线行；
--                                   origin='mes' 仅表示基线来源，手工新增与
--                                   文档抽取确认的记录也落这张表。
--
-- 软删除：is_deleted=1 的归档行会遮蔽同 fm_id 的基线行（读接口不返回），
-- 同时写入图同步 outbox 的 delete 操作，保证知识图谱不残留已删模式。
-- 同一 fm_id 允许保留多条软删历史行，但活跃行唯一（is_deleted=0）：
-- 由生成列 active_fm_id + 唯一索引保证（见 db_schema.ensure_active_unique_indexes）。
--
-- 抽取任务：先建 job，再逐分片扫描写入 candidate 草稿；候选仅在人工审核
-- 通过（approved）后才写入 jac_pfmea_record。模型永远不直接改事实表。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_pfmea_record (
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
  active_fm_id    VARCHAR(48)   GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN fm_id ELSE NULL END) STORED COMMENT '仅活跃行生成 fm_id，软删为 NULL（活跃唯一索引列）',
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 本体事实表（覆盖 MES 基线）';

CREATE TABLE IF NOT EXISTS jac_fmea_extract_job (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 文档抽取任务';

CREATE TABLE IF NOT EXISTS jac_fmea_extract_candidate (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 抽取候选草稿（待人工审核）';

CREATE TABLE IF NOT EXISTS jac_fmea_audit (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 增删改与审核审计台账';

CREATE TABLE IF NOT EXISTS jac_fmea_graph_sync (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PFMEA 到 Neo4j 的同步 outbox';
