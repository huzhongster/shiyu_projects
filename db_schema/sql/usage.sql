-- ═══════════════════════════════════════════════════════════════
-- jac_agent · LLM 用量与请求审计表
--
-- 目的：让「这个月问了多少次、花了多少 token、哪些技能最常被调用」
-- 可查，而不是靠日志 grep。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_llm_usage (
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
  KEY idx_thread (thread_id),
  KEY idx_request (request_id),
  KEY idx_created (created_at),
  KEY idx_model_created (model, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LLM 单次调用用量';

CREATE TABLE IF NOT EXISTS jac_request_log (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  thread_id     VARCHAR(64)  NOT NULL,
  request_id    VARCHAR(64)  NOT NULL,
  question      TEXT         NULL COMMENT '用户原始问题（截断 2000 字）',
  answer_chars  INT          NOT NULL DEFAULT 0,
  tool_calls    INT          NOT NULL DEFAULT 0,
  skill_reads   INT          NOT NULL DEFAULT 0 COMMENT 'read_file("/skills/...") 次数',
  subagents     JSON         NULL COMMENT '本轮触发的子 Agent 名与次数',
  duration_ms   INT          NOT NULL DEFAULT 0,
  status        VARCHAR(16)  NOT NULL DEFAULT 'ok' COMMENT 'ok / error / abort',
  error         VARCHAR(512) NULL,
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY uk_request_id (request_id),
  KEY idx_thread_created (thread_id, created_at),
  KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次 /chat 请求的审计行';
