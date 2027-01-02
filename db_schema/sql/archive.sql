-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 会话归档表
--
-- 为什么单独一个库：poc_demo_data/sql/01_mysql_ddl.sql 含
-- DROP TABLE IF EXISTS，重灌 MES 数据会把同库的会话历史一起清空。
--
-- 约定：
--   * 审计时间一律 DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
--     （毫秒精度，便于按请求排序；DATETIME 而非 TIMESTAMP 避免 2038 与时区转换）
--   * 全部 CREATE TABLE IF NOT EXISTS，可重复执行
--   * thread_id 与 LangGraph checkpointer 的 thread_id 一致
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_conversation (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id     VARCHAR(64)  NOT NULL COMMENT 'LangGraph thread_id（UUID）',
  title         VARCHAR(255) NOT NULL DEFAULT '' COMMENT '首轮问题截断，可由用户改名',
  message_count INT          NOT NULL DEFAULT 0,
  turn_count    INT          NOT NULL DEFAULT 0,
  last_status   VARCHAR(16)  NOT NULL DEFAULT 'ok' COMMENT 'ok / error / running',
  is_deleted    TINYINT      NOT NULL DEFAULT 0 COMMENT '1 = 软删（列表不展示，消息保留）',
  active_thread_id VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN thread_id ELSE NULL END) STORED COMMENT '仅活跃行生成 thread_id，软删为 NULL（活跃唯一索引列）',
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  -- thread_id 唯一性只约束活跃行（is_deleted=0）：active_thread_id 由生成列维护，
  -- 见 db_schema.ensure_active_unique_indexes；软删后可复用同一 thread_id。
  KEY jac_conversation_idx_updated_at (updated_at),
  KEY jac_conversation_idx_deleted_updated (is_deleted, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话索引（一个 thread 一行）';

CREATE TABLE IF NOT EXISTS jac_message (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话消息流水';

CREATE TABLE IF NOT EXISTS jac_report (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id  VARCHAR(64)  NOT NULL,
  title      VARCHAR(255) NOT NULL DEFAULT '',
  md_path    VARCHAR(512) NOT NULL COMMENT '相对项目根，如 log/output/<tid>/xxx.md',
  html_path  VARCHAR(512) NULL,
  bytes      BIGINT       NOT NULL DEFAULT 0,
  created_at DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_report_idx_thread (thread_id),
  KEY jac_report_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='finalize_report 落盘登记';
