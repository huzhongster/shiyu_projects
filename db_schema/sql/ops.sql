-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 运维侧写入表（报警确认 / 供应商预警 / 存证）
--
-- 三张表都只存「人的动作」与「哈希」，不复制 MES 业务事实：
--   报警内容仍从 mes_spc_event / mes_defect_event / mes_equipment_health 现算，
--   本表只记「谁在什么时候确认/静默了哪条报警」。
--
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_alarm_ack (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  alarm_id   VARCHAR(64)  NOT NULL COMMENT '与 /alarm/list 的 id 一致（ALM-<spcId> 等）',
  operator   VARCHAR(64)  NULL COMMENT '确认人',
  note       VARCHAR(512) NULL COMMENT '确认说明',
  mute_until DATETIME(3)  NULL COMMENT '静默至（期间不再推送）',
  acked_at   DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_alarm_id (alarm_id),
  KEY idx_acked (acked_at),
  KEY idx_mute (mute_until)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报警确认/静默';

CREATE TABLE IF NOT EXISTS jac_supplier_alert (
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
  UNIQUE KEY uk_alert_id (alert_id),
  KEY idx_supplier (supplier_code),
  KEY idx_level_time (level, pushed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商风险预警推送（docx 1.4.5.1）';

CREATE TABLE IF NOT EXISTS jac_evidence (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  kind       VARCHAR(16)  NOT NULL COMMENT 'trace / spc / rca / rectify',
  ref_id     VARCHAR(64)  NOT NULL COMMENT '被存证对象的业务 ID',
  sha256     CHAR(64)     NOT NULL COMMENT '规范化 JSON 的 SHA-256',
  payload    MEDIUMTEXT   NULL COMMENT '被存证内容（规范化 JSON，便于复算哈希）',
  mode       VARCHAR(16)  NOT NULL DEFAULT 'local_hash' COMMENT 'local_hash = 本地哈希占位，未真正上链',
  chained_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_kind_ref (kind, ref_id),
  KEY idx_chained (chained_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='存证哈希占位（docx 1.4.3.2）';
