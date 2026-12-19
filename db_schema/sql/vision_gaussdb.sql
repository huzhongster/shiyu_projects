-- ═══════════════════════════════════════════════════════════════════════════
-- 视觉检测模块四张表的 GaussDB / openGauss（M 兼容模式）部署脚本
--
-- 说明：
--   1. 本文件由 db_schema/sql/vision.sql 按项目 GaussDB 清洗规则生成；
--      正式建表仍以 vision.sql 为唯一真相源，运行时由 db_schema 自动清洗执行。
--   2. 仅用于 GaussDB 侧手工建表 / 兼容性排查 / 离线部署。
--   3. 执行前先连接目标库；脚本会创建并切换到归档 schema
--      （MySQL 的 jac_paint_agent 库在 GaussDB 中对应同名 schema）。
--   4. 兼容性处理：去掉 ENGINE/CHARSET、内联 COMMENT 拆为 COMMENT ON、
--      DATETIME(3) → TIMESTAMP(3)、TINYINT → SMALLINT、去掉
--      ON UPDATE CURRENT_TIMESTAMP(3)，内联索引拆为独立 CREATE INDEX。
--      自增主键保留 AUTO_INCREMENT（M 兼容库原生支持）。
-- ═══════════════════════════════════════════════════════════════════════════

CREATE SCHEMA IF NOT EXISTS jac_paint_agent;
SET search_path TO jac_paint_agent, public;

CREATE TABLE IF NOT EXISTS jac_vision_task (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id       VARCHAR(48)   NOT NULL,
  status        VARCHAR(16)   NOT NULL DEFAULT 'queued',
  total         INT           NOT NULL DEFAULT 0,
  done          INT           NOT NULL DEFAULT 0,
  ok_count      INT           NOT NULL DEFAULT 0,
  ng_count      INT           NOT NULL DEFAULT 0,
  failed_count  INT           NOT NULL DEFAULT 0,
  threshold     DECIMAL(5,4)  NOT NULL DEFAULT 0.5000,
  operator      VARCHAR(64)   NULL,
  error         VARCHAR(512)  NULL,
  created_at    TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at    TIMESTAMP(3)  NULL,
  finished_at   TIMESTAMP(3)  NULL
);

COMMENT ON TABLE jac_vision_task IS '视觉检测批量任务';
COMMENT ON COLUMN jac_vision_task.task_id IS '任务编号 VT-YYYYMMDD-NNNN';
COMMENT ON COLUMN jac_vision_task.status IS 'queued/running/completed/partial/failed/cancelled';
COMMENT ON COLUMN jac_vision_task.total IS '图片总数';
COMMENT ON COLUMN jac_vision_task.done IS '已处理数';
COMMENT ON COLUMN jac_vision_task.ok_count IS '判定 OK 数';
COMMENT ON COLUMN jac_vision_task.ng_count IS '判定 NG 数';
COMMENT ON COLUMN jac_vision_task.failed_count IS '失败数';
COMMENT ON COLUMN jac_vision_task.threshold IS '置信度阈值';
COMMENT ON COLUMN jac_vision_task.operator IS '操作人';
COMMENT ON COLUMN jac_vision_task.error IS '任务级错误信息';

CREATE UNIQUE INDEX IF NOT EXISTS jac_vision_task_uk_task_id
  ON jac_vision_task (task_id);
CREATE INDEX IF NOT EXISTS jac_vision_task_idx_status
  ON jac_vision_task (status);
CREATE INDEX IF NOT EXISTS jac_vision_task_idx_created
  ON jac_vision_task (created_at);

CREATE TABLE IF NOT EXISTS jac_vision_image (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  image_id        VARCHAR(48)   NOT NULL,
  task_id         VARCHAR(48)   NOT NULL,
  seq             INT           NOT NULL DEFAULT 0,
  filename        VARCHAR(255)  NOT NULL,
  stored_path     VARCHAR(512)  NOT NULL,
  annotated_path  VARCHAR(512)  NULL,
  annotated_error VARCHAR(512)  NULL,
  sha256          CHAR(64)      NULL,
  bytes           BIGINT        NOT NULL DEFAULT 0,
  width           INT           NULL,
  height          INT           NULL,
  status          VARCHAR(16)   NOT NULL DEFAULT 'queued',
  verdict         VARCHAR(8)    NULL,
  boxes_json      JSON          NULL,
  box_count       INT           NOT NULL DEFAULT 0,
  max_score       DECIMAL(6,4)  NULL,
  labels          VARCHAR(512)  NULL,
  cost_ms         INT           NULL,
  error           VARCHAR(512)  NULL,
  created_at      TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  finished_at     TIMESTAMP(3)  NULL
);

COMMENT ON TABLE jac_vision_image IS '视觉检测单图结果';
COMMENT ON COLUMN jac_vision_image.image_id IS '图片记录编号';
COMMENT ON COLUMN jac_vision_image.task_id IS '所属任务编号';
COMMENT ON COLUMN jac_vision_image.seq IS '任务内序号';
COMMENT ON COLUMN jac_vision_image.filename IS '原始文件名';
COMMENT ON COLUMN jac_vision_image.stored_path IS '原图相对项目根路径';
COMMENT ON COLUMN jac_vision_image.annotated_path IS '标注图相对项目根路径';
COMMENT ON COLUMN jac_vision_image.annotated_error IS '标注图生成失败原因';
COMMENT ON COLUMN jac_vision_image.sha256 IS '原图 SHA-256';
COMMENT ON COLUMN jac_vision_image.bytes IS '文件字节数';
COMMENT ON COLUMN jac_vision_image.width IS '图片宽';
COMMENT ON COLUMN jac_vision_image.height IS '图片高';
COMMENT ON COLUMN jac_vision_image.status IS 'queued/running/success/failed';
COMMENT ON COLUMN jac_vision_image.verdict IS 'OK / NG';
COMMENT ON COLUMN jac_vision_image.boxes_json IS '检测框列表';
COMMENT ON COLUMN jac_vision_image.box_count IS '检测框数';
COMMENT ON COLUMN jac_vision_image.max_score IS '最高置信度';
COMMENT ON COLUMN jac_vision_image.labels IS '标签 CSV';
COMMENT ON COLUMN jac_vision_image.cost_ms IS '推理耗时毫秒';
COMMENT ON COLUMN jac_vision_image.error IS '单图错误信息';

CREATE UNIQUE INDEX IF NOT EXISTS jac_vision_image_uk_image_id
  ON jac_vision_image (image_id);
CREATE INDEX IF NOT EXISTS jac_vision_image_idx_task
  ON jac_vision_image (task_id, seq);
CREATE INDEX IF NOT EXISTS jac_vision_image_idx_status
  ON jac_vision_image (status);
CREATE INDEX IF NOT EXISTS jac_vision_image_idx_verdict
  ON jac_vision_image (verdict);

CREATE TABLE IF NOT EXISTS jac_vision_sample (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  sample_id        VARCHAR(48)   NOT NULL,
  sample_type      VARCHAR(8)    NOT NULL,
  label            VARCHAR(128)  NULL,
  filename         VARCHAR(255)  NOT NULL,
  stored_path      VARCHAR(512)  NOT NULL,
  annotation_path  VARCHAR(512)  NULL,
  annotation_json  JSON          NULL,
  box_count        INT           NOT NULL DEFAULT 0,
  labels           VARCHAR(512)  NULL,
  sha256           CHAR(64)      NULL,
  bytes            BIGINT        NOT NULL DEFAULT 0,
  width            INT           NULL,
  height           INT           NULL,
  batch_id         VARCHAR(48)   NULL,
  source           VARCHAR(32)   NOT NULL DEFAULT 'upload',
  remark           VARCHAR(512)  NULL,
  is_deleted       SMALLINT      NOT NULL DEFAULT 0,
  version          INT           NOT NULL DEFAULT 1,
  created_by       VARCHAR(64)   NULL,
  updated_by       VARCHAR(64)   NULL,
  created_at       TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  deleted_by       VARCHAR(64)   NULL,
  deleted_at       TIMESTAMP(3)  NULL
);

COMMENT ON TABLE jac_vision_sample IS '视觉异常检测训练样本';
COMMENT ON COLUMN jac_vision_sample.sample_id IS '样本编号';
COMMENT ON COLUMN jac_vision_sample.sample_type IS 'normal / abnormal';
COMMENT ON COLUMN jac_vision_sample.label IS '缺陷或类别标签';
COMMENT ON COLUMN jac_vision_sample.filename IS '原始文件名';
COMMENT ON COLUMN jac_vision_sample.stored_path IS '图片相对项目根路径';
COMMENT ON COLUMN jac_vision_sample.annotation_path IS '标注文件相对项目根路径';
COMMENT ON COLUMN jac_vision_sample.annotation_json IS '归一化后的标注框';
COMMENT ON COLUMN jac_vision_sample.box_count IS '标注框数';
COMMENT ON COLUMN jac_vision_sample.labels IS '标签 CSV';
COMMENT ON COLUMN jac_vision_sample.sha256 IS '图片 SHA-256';
COMMENT ON COLUMN jac_vision_sample.bytes IS '图片字节数';
COMMENT ON COLUMN jac_vision_sample.width IS '图片宽';
COMMENT ON COLUMN jac_vision_sample.height IS '图片高';
COMMENT ON COLUMN jac_vision_sample.batch_id IS '上传批次号';
COMMENT ON COLUMN jac_vision_sample.source IS '来源';
COMMENT ON COLUMN jac_vision_sample.remark IS '备注';
COMMENT ON COLUMN jac_vision_sample.is_deleted IS '1 = 软删';
COMMENT ON COLUMN jac_vision_sample.version IS '乐观版本号';

CREATE UNIQUE INDEX IF NOT EXISTS jac_vision_sample_uk_sample_id
  ON jac_vision_sample (sample_id);
CREATE INDEX IF NOT EXISTS jac_vision_sample_idx_type_deleted
  ON jac_vision_sample (sample_type, is_deleted);
CREATE INDEX IF NOT EXISTS jac_vision_sample_idx_label
  ON jac_vision_sample (label);
CREATE INDEX IF NOT EXISTS jac_vision_sample_idx_batch
  ON jac_vision_sample (batch_id);
CREATE INDEX IF NOT EXISTS jac_vision_sample_idx_created
  ON jac_vision_sample (created_at);
CREATE INDEX IF NOT EXISTS jac_vision_sample_idx_sha256
  ON jac_vision_sample (sha256);

CREATE TABLE IF NOT EXISTS jac_vision_blob (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  owner_type  VARCHAR(16)   NOT NULL,
  owner_id    VARCHAR(48)   NOT NULL,
  kind        VARCHAR(16)   NOT NULL,
  mime        VARCHAR(64)   NOT NULL DEFAULT 'application/octet-stream',
  bytes       BIGINT        NOT NULL DEFAULT 0,
  sha256      CHAR(64)      NULL,
  data        LONGTEXT      NOT NULL,
  created_at  TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
);

COMMENT ON TABLE jac_vision_blob IS '视觉检测图片/附件存储（Base64）';
COMMENT ON COLUMN jac_vision_blob.owner_type IS '归属类型：task_image / sample';
COMMENT ON COLUMN jac_vision_blob.owner_id IS '归属编号：image_id 或 sample_id';
COMMENT ON COLUMN jac_vision_blob.kind IS '内容类型：original/annotated/image/annotation';
COMMENT ON COLUMN jac_vision_blob.mime IS 'MIME 类型';
COMMENT ON COLUMN jac_vision_blob.bytes IS '内容字节数';
COMMENT ON COLUMN jac_vision_blob.sha256 IS '内容 SHA-256';
COMMENT ON COLUMN jac_vision_blob.data IS 'Base64 编码内容';

CREATE UNIQUE INDEX IF NOT EXISTS jac_vision_blob_uk_owner_kind
  ON jac_vision_blob (owner_type, owner_id, kind);
CREATE INDEX IF NOT EXISTS jac_vision_blob_idx_owner
  ON jac_vision_blob (owner_id);
