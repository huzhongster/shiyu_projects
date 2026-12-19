-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 例行化异常检测快照 / 24h 汇总 / 健康评分快照
--
-- 设计边界：
--   * 页面默认读取本文件的快照表，不直接对 TDengine 做全量历史检测；
--   * 实时检测仍走 services/ts_anomaly.detect_point / scan_window；
--   * 快照只存摘要 + 异常段，不存原始曲线点，避免 MySQL 膨胀；
--   * 正常系列也写一行（verdict/counts），用于覆盖率与全厂矩阵。
--
-- 幂等：
--   snapshot_key = SHA1(算法版本|规则版本|entity|param|窗口|粒度|run_state|方法)
--   segment_key  = SHA1(snapshot_key|规则|类型|起止毫秒)
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_ts_anomaly_snapshot (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备时序检测系列快照（正常系列也落行）';

CREATE TABLE IF NOT EXISTS jac_ts_anomaly_segment (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备时序异常段/野值点明细';

CREATE TABLE IF NOT EXISTS jac_ts_summary_snapshot (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='PdM 24h 测点异常密度快照';

CREATE TABLE IF NOT EXISTS jac_health_score_snapshot (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备健康度 health-v1 日快照归档';
