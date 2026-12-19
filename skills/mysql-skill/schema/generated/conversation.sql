-- 生成物：conversation 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: db_archive.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== conversation_archive ====
CREATE TABLE IF NOT EXISTS conversation_archive (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    conversation_id VARCHAR(64)  NOT NULL COMMENT '会话ID（对应 thread_id）',
    message_id      VARCHAR(64)  NOT NULL COMMENT '消息唯一ID',
    role            VARCHAR(16)  NOT NULL COMMENT '角色: user / assistant',
    content         LONGTEXT     NOT NULL COMMENT '消息正文',
    metadata_json   JSON         DEFAULT NULL COMMENT '扩展元数据（JSON格式）',
    user_id         INT          DEFAULT NULL COMMENT '用户ID（关联 auth 用户表）',
    created_at      DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '消息创建时间',
    INDEX idx_conversation_id (conversation_id),
    INDEX idx_created_at (created_at),
    INDEX idx_role (role),
    INDEX idx_user_id (user_id),
    UNIQUE KEY uk_message_id (message_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话历史归档表';
