-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 预警工单闭环（人工处置唯一写模型）
--
-- 与 jac_alarm_event 的关系：
--   jac_alarm_event 是检测信号（扫描器 upsert / 自动恢复），
--   jac_warning_ticket 是人工工单（认领 / 时限 / 派单 / 闭环 / 回撤），
--   同一 alarm_id 只生成一张工单。自动恢复只更新信号，不关闭工单。
--
-- 与 jac_rectify_ticket 的关系：
--   派单后工单保存 rw_no，整改执行仍由现有整改中心负责。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_warning_ticket (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单（人工处置唯一写模型）';

CREATE TABLE IF NOT EXISTS jac_warning_action (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单操作流水（只追加）';

CREATE TABLE IF NOT EXISTS jac_warning_owner_rule (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='预警工单责任人推荐规则（只推荐不自动派单）';

CREATE TABLE IF NOT EXISTS jac_area_silence (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='区域不生产静默窗口';
