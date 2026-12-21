-- ═══════════════════════════════════════════════════════════════
-- 文件登记与数据库 BLOB 存储
--
-- jac_file        服务端文件登记/白名单（文件名、类型、大小、摘要、用途）
-- jac_file_chunk  文件内容分块（Base64，兼容 MySQL / GaussDB M 模式）
--
-- 所有上传文件只通过 file_id 引用，不保存客户端文件路径。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_file (
  file_id     VARCHAR(48)  NOT NULL PRIMARY KEY COMMENT '服务端文件 ID（fil-...）',
  purpose     VARCHAR(24)  NOT NULL COMMENT 'attachment / kb / report / vision_image / vision_annotation',
  filename    VARCHAR(255) NOT NULL DEFAULT '' COMMENT '清洗后的展示文件名，不参与寻址',
  ext         VARCHAR(16)  NOT NULL DEFAULT '' COMMENT '小写扩展名，含点',
  mime        VARCHAR(128) NOT NULL DEFAULT '' COMMENT '服务端校验后确定的 MIME',
  bytes       BIGINT       NOT NULL DEFAULT 0,
  sha256      CHAR(64)     NOT NULL DEFAULT '',
  chunk_count INT          NOT NULL DEFAULT 0,
  status      VARCHAR(16)  NOT NULL DEFAULT 'ready' COMMENT 'ready / rejected',
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_file_idx_purpose (purpose),
  KEY jac_file_idx_sha (sha256),
  KEY jac_file_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='服务端文件登记与白名单';

CREATE TABLE IF NOT EXISTS jac_file_chunk (
  file_id   VARCHAR(48) NOT NULL COMMENT 'jac_file.file_id',
  seq       INT         NOT NULL COMMENT '从 0 开始的块序号',
  data      LONGTEXT    NOT NULL COMMENT 'Base64 编码的文件块',
  bytes     INT         NOT NULL DEFAULT 0 COMMENT '解码后的字节数',
  PRIMARY KEY (file_id, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据库文件内容分块';
