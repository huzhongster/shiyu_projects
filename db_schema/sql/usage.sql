-- ─────────────────────────────────────────────────────────────
-- llm_usage_log / llm_usage_daily — LLM token 用量明细与日聚合
-- 与 deepagent_plc 同构
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS llm_usage_log (
    id                BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    request_id        VARCHAR(64)  NOT NULL                COMMENT '单次请求ID（幂等键）',
    user_id           BIGINT       NULL                    COMMENT '用户ID（单租户，恒为 NULL）',
    username          VARCHAR(64)  NULL                    COMMENT '用户名',
    endpoint          VARCHAR(64)  NOT NULL                COMMENT '端点：/chat /chat/stream',
    model             VARCHAR(128) NULL                    COMMENT '模型名',
    thread_id         VARCHAR(64)  NULL                    COMMENT '会话ID',
    intent            VARCHAR(64)  NULL                    COMMENT '意图分类',
    llm_call_count    INT          NULL                    COMMENT 'LLM 调用次数',
    prompt_tokens     BIGINT       NULL                    COMMENT '输入 token',
    completion_tokens BIGINT       NULL                    COMMENT '输出 token',
    total_tokens      BIGINT       NULL                    COMMENT '合计 token',
    cache_hit_tokens  BIGINT       NULL                    COMMENT '缓存命中 token',
    cache_miss_tokens BIGINT       NULL                    COMMENT '缓存未命中 token',
    status            VARCHAR(16)  NOT NULL DEFAULT 'ok'   COMMENT '状态：ok / error',
    error_msg         VARCHAR(512) NULL                    COMMENT '错误摘要',
    elapsed_ms        BIGINT       NULL                    COMMENT '耗时（毫秒）',
    created_at        DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '落库时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_request_id (request_id),
    KEY idx_user_created (user_id, created_at),
    KEY idx_created_at (created_at),
    KEY idx_endpoint (endpoint),
    KEY idx_thread_id (thread_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='LLM token 用量明细';

CREATE TABLE IF NOT EXISTS llm_usage_daily (
    stat_date         DATE         NOT NULL COMMENT '统计日期',
    user_id           BIGINT       NOT NULL DEFAULT 0 COMMENT '用户ID（0 = 全部）',
    username          VARCHAR(64)  NULL     COMMENT '用户名',
    request_count     INT          NULL     COMMENT '请求数',
    success_count     INT          NULL     COMMENT '成功数',
    error_count       INT          NULL     COMMENT '失败数',
    llm_call_count    INT          NULL     COMMENT 'LLM 调用次数',
    prompt_tokens     BIGINT       NULL     COMMENT '输入 token',
    completion_tokens BIGINT       NULL     COMMENT '输出 token',
    total_tokens      BIGINT       NULL     COMMENT '合计 token',
    cache_hit_tokens  BIGINT       NULL     COMMENT '缓存命中 token',
    cache_miss_tokens BIGINT       NULL     COMMENT '缓存未命中 token',
    updated_at        DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                            ON UPDATE CURRENT_TIMESTAMP
                                            COMMENT '更新时间',
    -- (stat_date, user_id) 即主键，等价于源项目的 uk_date_user，无需再建唯一索引
    PRIMARY KEY (stat_date, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='LLM token 用量日聚合';
