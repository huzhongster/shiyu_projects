-- ─────────────────────────────────────────────────────────────
-- conversation_archive — 对话历史归档
-- 与 deepagent_plc 的 conversation_archive 同构（去掉 auth 相关语义，user_id 保留但恒为 NULL）
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS conversation_archive (
    id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    conversation_id VARCHAR(64)   NOT NULL                COMMENT '会话ID（= thread_id）',
    message_id      VARCHAR(64)   NOT NULL                COMMENT '消息唯一ID',
    role            VARCHAR(16)   NOT NULL                COMMENT '角色：user / assistant / system',
    content         LONGTEXT      NOT NULL                COMMENT '消息正文',
    metadata_json   JSON          NULL                    COMMENT '扩展元数据（artifacts/attachments/token_usage/quota…）',
    user_id         INT           NULL                    COMMENT '用户ID（本项目单租户，恒为 NULL，保留列以兼容旧数据）',
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '落库时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_message_id (message_id),
    KEY idx_conversation_id (conversation_id),
    KEY idx_created_at (created_at),
    KEY idx_role (role),
    KEY idx_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='对话历史归档（主页对话框的持久化真源）';
