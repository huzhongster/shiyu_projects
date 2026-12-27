-- 设备级/区域级非生产时段窗口
-- 与 jac_area_silence 的区别：jac_area_silence 保持区域级手工静默；
-- 本表承载设备级窗口、规则/AI 候选以及人工确认/驳回的完整审计。
CREATE TABLE IF NOT EXISTS jac_equipment_nonprod_window (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备级/区域级非生产时段窗口（规则兜底、AI候选与人工确认）';

-- 生产日历手动覆盖（按自然日指定生产日/非生产日；优先级：设备 > 区域 > 产线 > 全厂）
CREATE TABLE IF NOT EXISTS jac_production_calendar_override (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='生产日历手动覆盖（按日指定生产日/非生产日，支持全厂/产线/区域/设备）';
