-- 生成物：ai_efficiency 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: ai_efficiency/models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== ai_efficiency_record ====
CREATE TABLE IF NOT EXISTS `ai_efficiency_record` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `event_id` VARCHAR(64) NOT NULL COMMENT '事件唯一ID（uuid）',
  `source_type` VARCHAR(32) NOT NULL DEFAULT 'conversation' COMMENT '来源: conversation/tool/skill/report',
  `user_id` BIGINT NULL DEFAULT NULL COMMENT '用户ID（NULL=匿名请求）',
  `username` VARCHAR(64) NULL DEFAULT NULL COMMENT '用户名快照',
  `endpoint` VARCHAR(64) NULL DEFAULT NULL COMMENT '入口: /chat /chat/stream /api/approve /recommended_questions',
  `intent` VARCHAR(64) NULL DEFAULT NULL COMMENT '意图（root_cause/capacity/...）',
  `skill_name` VARCHAR(128) NULL DEFAULT NULL COMMENT '技能名（source_type=tool/skill 时有值）',
  `thread_id` VARCHAR(64) NULL DEFAULT NULL COMMENT '会话线程ID（关联原对话）',
  `request_id` VARCHAR(64) NULL DEFAULT NULL COMMENT '关联 llm_usage_log.request_id',
  `ai_elapsed_ms` DECIMAL(14,2) NOT NULL DEFAULT 0.00 COMMENT 'AI 实际耗时(ms)，人效计算基数',
  `multiplier` DECIMAL(10,4) NOT NULL DEFAULT 0.0000 COMMENT '折算系数（AI 1 分钟 ≈ 人工 N 分钟）',
  `multiplier_key` VARCHAR(64) NULL DEFAULT NULL COMMENT '系数命中键: skill:x / intent:x / endpoint:x / default',
  `hourly_rate` DECIMAL(10,4) NOT NULL DEFAULT 0.0000 COMMENT '工时单价(元/小时)',
  `saved_hours` DECIMAL(12,4) NOT NULL DEFAULT 0.0000 COMMENT '等效节省工时(小时)',
  `saved_value` DECIMAL(14,4) NOT NULL DEFAULT 0.0000 COMMENT '节省价值(元)',
  `currency` VARCHAR(8) NOT NULL DEFAULT 'CNY' COMMENT '币种',
  `capped` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否触发 max_saved_hours 封顶',
  `status` VARCHAR(16) NOT NULL DEFAULT 'ok' COMMENT 'ok/error',
  `metadata_json` JSON NULL DEFAULT NULL COMMENT '扩展元数据（技能列表/工具调用数等）',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_event_id` (`event_id`),
  KEY `idx_created_at` (`created_at`),
  KEY `idx_user_date` (`user_id`, `created_at`),
  KEY `idx_thread` (`thread_id`),
  KEY `idx_source_skill` (`source_type`, `skill_name`),
  KEY `idx_intent` (`intent`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 人效价值明细表（每次 AI 协作一行）';

-- ==== ai_efficiency_daily ====
CREATE TABLE IF NOT EXISTS `ai_efficiency_daily` (
  `id` BIGINT NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `user_id` BIGINT NOT NULL DEFAULT 0 COMMENT '用户ID（0=匿名哨兵）',
  `dimension` VARCHAR(16) NOT NULL DEFAULT 'all' COMMENT '聚合维度: all/intent/skill/source',
  `dimension_value` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '维度取值（all 维度为空串）',
  `event_count` INT NOT NULL DEFAULT 0 COMMENT 'AI 协作次数',
  `total_elapsed_ms` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT 'AI 总耗时(ms)',
  `total_saved_hours` DECIMAL(14,4) NOT NULL DEFAULT 0.0000 COMMENT '等效节省工时合计(小时)',
  `total_saved_value` DECIMAL(16,4) NOT NULL DEFAULT 0.0000 COMMENT '节省价值合计(元)',
  `currency` VARCHAR(8) NOT NULL DEFAULT 'CNY' COMMENT '币种',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_date_user_dim` (`stat_date`, `user_id`, `dimension`, `dimension_value`),
  KEY `idx_stat_date` (`stat_date`),
  KEY `idx_dimension` (`dimension`, `dimension_value`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 人效价值日聚合表（按 日+用户+维度）';
