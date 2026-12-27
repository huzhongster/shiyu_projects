-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 知识库文档与分片（docx 1.5.2）
--
-- 元数据字段严格对齐 docx 1.5.2.1：
--   标题 / 类型 / 分类 / 版本 / 上传时间 / 文件哈希
--
-- 解析与分片状态机（parse_status）：
--   pending → parsed → chunked
--   failed  （解析失败，error_msg 记原因）
--   unsupported（PDF/docx 缺依赖，属预期降级，不是错误）
--
-- embedding 列先留空占位：向量化（1.5.2.5）不在本期范围，
-- /kb/search?mode=vector 返回 501 并指向本列。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_kb_document (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  doc_id       VARCHAR(40)   NOT NULL COMMENT '业务 ID，如 KB-20261112-0001',
  title        VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '文档标题（缺省取文件名）',
  doc_type     VARCHAR(16)   NOT NULL DEFAULT 'md' COMMENT 'md / html / pdf / docx / txt',
  category     VARCHAR(64)   NOT NULL DEFAULT '未分类' COMMENT '工艺规范/失效案例/整改案例/标准作业/供应商资料',
  version      VARCHAR(32)   NOT NULL DEFAULT 'v1' COMMENT '版本号，同 title 多版本共存',
  sha256       CHAR(64)      NOT NULL COMMENT '文件内容哈希（幂等键）',
  bytes        BIGINT        NOT NULL DEFAULT 0,
  stored_path  VARCHAR(512)  NOT NULL COMMENT '相对项目根，如 data/kb/<doc_id>.md',
  parse_status VARCHAR(16)   NOT NULL DEFAULT 'pending' COMMENT 'pending/parsed/chunked/failed/unsupported',
  parse_msg    VARCHAR(512)  NULL COMMENT '解析失败或降级原因',
  chunk_count  INT           NOT NULL DEFAULT 0,
  uploaded_by  VARCHAR(64)   NULL,
  uploaded_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  parsed_at    DATETIME(3)   NULL,
  UNIQUE KEY jac_kb_document_uk_doc_id (doc_id),
  KEY jac_kb_document_idx_sha (sha256),
  KEY jac_kb_document_idx_category (category),
  KEY jac_kb_document_idx_uploaded (uploaded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识库文档元数据（docx 1.5.2.1）';

CREATE TABLE IF NOT EXISTS jac_kb_chunk (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  doc_id       VARCHAR(40)   NOT NULL,
  seq          INT           NOT NULL COMMENT '片序（从 1 起，同文档内唯一）',
  section_path VARCHAR(512)  NOT NULL DEFAULT '' COMMENT '章节层级，如 "1. 车门拧紧工艺 > 1.2 前门铰链欠拧"',
  content      MEDIUMTEXT    NOT NULL COMMENT '分片正文（默认 500-1000 字）',
  chars        INT           NOT NULL DEFAULT 0 COMMENT '正文字符数（用于检索排序与前端展示）',
  embedding    JSON          NULL COMMENT '向量占位（本期不写入，mode=vector 返回 501）',
  created_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_kb_chunk_uk_doc_seq (doc_id, seq),
  KEY jac_kb_chunk_idx_doc (doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识库分片（docx 1.5.2.3）';
