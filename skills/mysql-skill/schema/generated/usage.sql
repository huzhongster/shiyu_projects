-- 生成物：usage 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: core/usage_store.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== llm_usage_log ====
CREATE TABLE IF NOT EXISTS llm_usage_log (
    id                  BIGINT AUTO_INCREMENT PRIMARY KEY,
    request_id          VARCHAR(64)  NOT NULL COMMENT '请求唯一ID（uuid）',
    user_id             BIGINT       DEFAULT NULL COMMENT '用户ID（NULL=匿名请求）',
    username            VARCHAR(64)  DEFAULT NULL COMMENT '用户名快照',
    endpoint            VARCHAR(64)  NOT NULL COMMENT '入口: /chat /chat/stream /api/approve /recommended_questions',
    model               VARCHAR(128) DEFAULT NULL COMMENT '产生用量的模型名',
    thread_id           VARCHAR(64)  DEFAULT NULL COMMENT '会话线程ID（关联原对话）',
    intent              VARCHAR(64)  DEFAULT NULL COMMENT '意图预判结果',
    llm_call_count      INT          DEFAULT 0 COMMENT '本次请求 LLM 调用次数（含子Agent）',
    prompt_tokens       BIGINT       DEFAULT 0 COMMENT '输入 token（含缓存命中）',
    completion_tokens   BIGINT       DEFAULT 0 COMMENT '输出 token',
    total_tokens        BIGINT       DEFAULT 0 COMMENT '总 token',
    cache_hit_tokens    BIGINT       DEFAULT 0 COMMENT 'DeepSeek 缓存命中输入 token',
    cache_miss_tokens   BIGINT       DEFAULT 0 COMMENT '未命中输入 token',
    status              VARCHAR(16)  DEFAULT 'ok' COMMENT 'ok / error / partial',
    error_msg           VARCHAR(512) DEFAULT NULL COMMENT '异常摘要',
    elapsed_ms          BIGINT       DEFAULT 0 COMMENT '请求耗时（毫秒）',
    created_at          DATETIME(3)  DEFAULT CURRENT_TIMESTAMP(3) COMMENT '请求时间',
    UNIQUE KEY uk_request_id (request_id),
    INDEX idx_user_created (user_id, created_at),
    INDEX idx_created_at (created_at),
    INDEX idx_endpoint (endpoint),
    INDEX idx_thread_id (thread_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LLM 请求用量明细表';

-- ==== llm_usage_daily ====
CREATE TABLE IF NOT EXISTS llm_usage_daily (
    id                  BIGINT AUTO_INCREMENT PRIMARY KEY,
    stat_date           DATE         NOT NULL COMMENT '统计日期',
    user_id             BIGINT       NOT NULL DEFAULT 0 COMMENT '用户ID（0=匿名哨兵组）',
    username            VARCHAR(64)  DEFAULT NULL COMMENT '用户名快照（最近一次写入）',
    request_count       INT          DEFAULT 0 COMMENT '请求数',
    success_count       INT          DEFAULT 0 COMMENT '成功请求数',
    error_count         INT          DEFAULT 0 COMMENT '异常请求数',
    llm_call_count      INT          DEFAULT 0 COMMENT 'LLM 调用次数合计',
    prompt_tokens       BIGINT       DEFAULT 0 COMMENT '输入 token 合计',
    completion_tokens   BIGINT       DEFAULT 0 COMMENT '输出 token 合计',
    total_tokens        BIGINT       DEFAULT 0 COMMENT '总 token 合计',
    cache_hit_tokens    BIGINT       DEFAULT 0 COMMENT '缓存命中 token 合计',
    cache_miss_tokens   BIGINT       DEFAULT 0 COMMENT '未命中 token 合计',
    updated_at          DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '最近更新时间',
    UNIQUE KEY uk_date_user (stat_date, user_id),
    INDEX idx_stat_date (stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='LLM 用量日聚合表（用户维度）';
