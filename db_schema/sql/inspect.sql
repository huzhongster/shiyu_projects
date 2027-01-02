-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 例行化巡检（计划 / 批次 / 告警实例）
--
-- 为什么需要这三张表：
--   改造前「判异/预警/告警」是离线预生成的 30 行静态数据，服务端只做
--   SELECT，既没有"定期"，也没有"闭环"。本文件把巡检变成可运行的机制：
--
--     jac_inspect_task  巡检计划（cron / 启停 / 阈值），调度器从这里读
--     jac_inspect_run   每次执行的批次（耗时 / 扫描量 / 命中），回答"跑过没有"
--     jac_alarm_event   告警实例（可确认 / 静默 / 派单 / 关闭），回答"处置到哪一步"
--
-- 与既有表的关系：
--   jac_spc_violation  判异**明细**（point + 时间 + 规则 幂等），本表继续复用
--   jac_alarm_ack      历史确认动作表，保留不动；新确认动作直接写 jac_alarm_event
--   jac_supplier_alert 供应商预警推送记录，保留不动
--
-- 注意：本文件被 db_schema.split_sql 朴素切分，**字符串值里不能出现连续两个减号**。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_inspect_task (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='巡检计划（调度真源，前端可改 cron/enabled/params）';

CREATE TABLE IF NOT EXISTS jac_inspect_run (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='巡检批次（幂等键 task_id + scheduled_at，多 worker 不重复执行）';

CREATE TABLE IF NOT EXISTS jac_alarm_event (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='告警/判异实例（巡检产出，可确认静默派单关闭）';
