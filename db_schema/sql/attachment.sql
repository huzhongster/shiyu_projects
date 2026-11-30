-- ─────────────────────────────────────────────────────────────
-- 聊天附件表（长城版）
--   cc_chat_attachment — 上传文件的元信息 + 服务端解析摘要
--
-- 与源项目（JAC）差异：
--   * 源项目用 `jac_attachment`，本项目加 `cc_` 前缀（与 cc_capability_index 一致）。
--   * **只存摘要，不存全文**：全文随时可从磁盘重解析（xlsx 几十毫秒），
--     把 40 万字符塞进 MySQL 是纯浪费。需要整表/原文时由 `attachment_read`
--     工具现场切片。
--   * `file_id` 沿用 `core.attachments.new_file_id()`（12 位 hex），因此与
--     `/api/chat/upload` 返回的 `file_id`、`/chat` 请求体的 `attachments`
--     字段完全同一套 id，前端契约零改动。
--   * 历史遗留的 `data/uploads/index.json` 由 `tools/migrate_upload_index.py`
--     一次性导入本表；导入后 index.json 不再读写。
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS cc_chat_attachment (
    id            BIGINT        NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    file_id       VARCHAR(32)   NOT NULL                COMMENT '附件ID（12位hex），对外唯一标识',
    thread_id     VARCHAR(64)   NULL                    COMMENT '所属会话ID；暂存期为 NULL',
    name          VARCHAR(255)  NOT NULL                COMMENT '清洗后的文件名',
    ext           VARCHAR(16)   NOT NULL                COMMENT '后缀，含点，如 .xlsx',
    kind          VARCHAR(16)   NOT NULL DEFAULT 'document' COMMENT 'document / image',
    mime          VARCHAR(128)  NULL                    COMMENT 'MIME 类型',
    bytes         BIGINT        NOT NULL DEFAULT 0      COMMENT '文件字节数',
    sha256        CHAR(64)      NULL                    COMMENT '内容哈希（去重/缓存键）',
    stored_path   VARCHAR(512)  NOT NULL                COMMENT '相对项目根的落盘路径',
    status        VARCHAR(16)   NOT NULL DEFAULT 'tmp'  COMMENT 'tmp / sent',
    parse_status  VARCHAR(16)   NULL                    COMMENT 'ready / failed / None(未解析)',
    parse_format  VARCHAR(24)   NULL                    COMMENT 'text/markdown/csv/json/html/docx/xlsx/pdf/image',
    pages         INT           NULL                    COMMENT 'PDF 页数 / 图片恒 1',
    sheets        INT           NULL                    COMMENT 'xlsx 工作表数',
    row_count     INT           NULL                    COMMENT '表格总行数（列名避开 MySQL 保留字 ROWS）',
    chars         INT           NULL                    COMMENT '可提取文本字符数',
    summary       MEDIUMTEXT    NULL                    COMMENT '注入 Prompt 的摘要（≤ inline_chars）',
    parse_error   VARCHAR(512)  NULL                    COMMENT '解析失败原因（成功为 NULL）',
    parsed_at     DATETIME      NULL                    COMMENT '解析完成时间',
    created_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '上传时间',
    updated_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_file_id (file_id),
    KEY idx_thread (thread_id, created_at),
    KEY idx_sha (sha256),
    KEY idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='聊天附件元信息与解析摘要';
