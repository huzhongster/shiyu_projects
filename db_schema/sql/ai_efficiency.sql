-- ─────────────────────────────────────────────────────────────
-- ai_efficiency_record / ai_efficiency_daily — AI 人效价值明细与日聚合
-- 与 deepagent_plc 同构；skill_name 改为绑定 cc-* 技能名
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ai_efficiency_record (
    id             BIGINT        NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    event_id       VARCHAR(64)   NOT NULL                COMMENT '事件ID（幂等键）',
    source_type    VARCHAR(32)   NOT NULL DEFAULT 'conversation' COMMENT '来源类型',
    user_id        BIGINT        NULL                    COMMENT '用户ID（单租户，恒为 NULL）',
    username       VARCHAR(64)   NULL                    COMMENT '用户名',
    endpoint       VARCHAR(64)   NULL                    COMMENT '端点',
    intent         VARCHAR(64)   NULL                    COMMENT '意图',
    skill_name     VARCHAR(128)  NULL                    COMMENT '命中的 cc-* 技能名',
    thread_id      VARCHAR(64)   NULL                    COMMENT '会话ID',
    request_id     VARCHAR(64)   NULL                    COMMENT '请求ID',
    ai_elapsed_ms  DECIMAL(14,2) NULL                    COMMENT 'AI 实际耗时（毫秒）',
    multiplier     DECIMAL(10,4) NULL                    COMMENT '人效倍率',
    multiplier_key VARCHAR(64)   NULL                    COMMENT '倍率档位键',
    hourly_rate    DECIMAL(10,2) NULL                    COMMENT '时薪（元/小时）',
    saved_hours    DECIMAL(14,4) NULL                    COMMENT '等效节省工时（小时）',
    saved_value    DECIMAL(14,2) NULL                    COMMENT '等效节省金额',
    currency       VARCHAR(8)    NOT NULL DEFAULT 'CNY'  COMMENT '币种',
    capped         TINYINT(1)    NULL                    COMMENT '是否被单次上限截断',
    status         VARCHAR(16)   NULL                    COMMENT '状态',
    metadata_json  JSON          NULL                    COMMENT '扩展元数据',
    created_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
                                                         COMMENT '落库时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_event_id (event_id),
    KEY idx_created_at (created_at),
    KEY idx_thread_id (thread_id),
    KEY idx_skill (skill_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='AI 人效价值明细';

CREATE TABLE IF NOT EXISTS ai_efficiency_daily (
    stat_date          DATE          NOT NULL COMMENT '统计日期',
    user_id            BIGINT        NOT NULL DEFAULT 0 COMMENT '用户ID（0 = 全部）',
    dimension          VARCHAR(16)   NOT NULL DEFAULT 'all' COMMENT '维度：all/skill/intent',
    -- 注意：作为主键成员必须 NOT NULL（MySQL 1171）。全部维度行用空串表示「无取值」。
    dimension_value    VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '维度取值（all 维度用空串）',
    event_count        INT           NULL     COMMENT '事件数',
    total_elapsed_ms   BIGINT        NULL     COMMENT 'AI 总耗时（毫秒）',
    total_saved_hours  DECIMAL(16,4) NULL     COMMENT '等效节省工时合计',
    total_saved_value  DECIMAL(16,2) NULL     COMMENT '等效节省金额合计',
    currency           VARCHAR(8)    NULL     COMMENT '币种',
    updated_at         DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP
                                                ON UPDATE CURRENT_TIMESTAMP
                                                COMMENT '更新时间',
    PRIMARY KEY (stat_date, user_id, dimension, dimension_value)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='AI 人效价值日聚合';
