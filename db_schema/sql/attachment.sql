-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 问答附件（AI智能问答输入框上传的图片 / 文档）
--
-- 与 jac_kb_document 的区别：
--   jac_kb_document  知识库语料，长期沉淀，可被检索复用；
--   jac_attachment   单次会话的提问附件，随会话走，按 ttl_days 惰性清理。
--
-- summary 存的是**解析后的文本摘要**（文档骨架 + 表格预览 / 图片视觉描述），
-- 重建 Prompt 时直接用它，不必每次重新解析原文件。
--
-- 注意：`rows` 是 MySQL 8 的保留字（窗口函数 ROWS），字段名与所有引用
-- 都必须带反引号，否则 CREATE/SELECT 一律报 1064。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_attachment (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  attachment_id VARCHAR(40)  NOT NULL COMMENT '对外 ID（att-xxxxxxxx）',
  thread_id     VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '所属会话',
  kind          VARCHAR(16)  NOT NULL DEFAULT 'document' COMMENT 'image / document',
  filename      VARCHAR(255) NOT NULL DEFAULT '' COMMENT '原始文件名（已清洗）',
  ext           VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '小写后缀，含点',
  mime          VARCHAR(128) NOT NULL DEFAULT '',
  bytes         BIGINT       NOT NULL DEFAULT 0,
  sha256        CHAR(64)     NOT NULL DEFAULT '',
  stored_path   VARCHAR(512) NOT NULL DEFAULT '' COMMENT '相对项目根，如 data/uploads/<tid>/<aid>__x.xlsx',
  status        VARCHAR(16)  NOT NULL DEFAULT 'ready' COMMENT 'ready / failed',
  parse_format  VARCHAR(32)  NOT NULL DEFAULT '' COMMENT 'text / markdown / csv / json / docx / xlsx / pdf / image',
  pages         INT          NOT NULL DEFAULT 0,
  sheets        INT          NOT NULL DEFAULT 0,
  `rows`        INT          NOT NULL DEFAULT 0,
  chars         INT          NOT NULL DEFAULT 0,
  summary       MEDIUMTEXT   NULL COMMENT '内联进 Prompt 的解析摘要',
  mm_text       MEDIUMTEXT   NULL COMMENT '图片的多模态理解结果',
  error         VARCHAR(512) NULL COMMENT '解析失败原因',
  created_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_attachment_uk_attachment_id (attachment_id),
  KEY jac_attachment_idx_thread_created (thread_id, created_at),
  KEY jac_attachment_idx_sha (sha256),
  KEY jac_attachment_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='问答附件（上传后解析，随会话分轮内联）';
