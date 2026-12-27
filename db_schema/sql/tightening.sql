-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 拧紧场景（ToolsNet）
--
-- 解决四类问题：
--   1. 读取安全：本地身份/结果/程序限值快照 + 查询审计/预算
--   2. TS-01：枪 IP/Unit/Job 标识
--   3. TS-03：异常事件 + 通知 outbox（飞书应用机器人 / Webhook）
--   4. TS-05：异常 ↔ 根因条目统一关联
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_tightening_identity_snapshot (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧枪身份快照（IP/控制器/额定扭矩）';


CREATE TABLE IF NOT EXISTS jac_tightening_sync_state (
  name             VARCHAR(32) NOT NULL,
  lease_until      DATETIME(3) NULL,
  last_started_at  DATETIME(3) NULL,
  last_finished_at DATETIME(3) NULL,
  last_result      VARCHAR(512) NULL,
  updated_at       DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧快照同步租约';

CREATE TABLE IF NOT EXISTS jac_tightening_result_snapshot (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧结果本地增量快照（白名单工具）';

CREATE TABLE IF NOT EXISTS jac_tightening_program_limit_snapshot (
  program_id       BIGINT        NOT NULL,
  param_type_id    BIGINT        NOT NULL,
  limit_low        DECIMAL(14,4) NULL,
  limit_high       DECIMAL(14,4) NULL,
  param_value      DECIMAL(14,4) NULL,
  synced_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (program_id, param_type_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧程序规格限快照';

CREATE TABLE IF NOT EXISTS jac_tightening_query_audit (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ToolsNet 只读查询审计（评估读取频率）';

CREATE TABLE IF NOT EXISTS jac_toolsnet_budget (
  minute_key VARCHAR(20) NOT NULL COMMENT 'YYYY-MM-DD HH:mm',
  used       INT         NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (minute_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ToolsNet 全局分钟查询预算（多进程共享）';

CREATE TABLE IF NOT EXISTS jac_tightening_anomaly (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧异常事件（稳定异常 ID）';

CREATE TABLE IF NOT EXISTS jac_tightening_correlation (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧异常与根因条目关联';

CREATE TABLE IF NOT EXISTS jac_tightening_rootcause_analysis (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='拧紧判异根因分析异步队列与缓存结果';

CREATE TABLE IF NOT EXISTS jac_notify_outbox (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='通知持久化发件箱';
