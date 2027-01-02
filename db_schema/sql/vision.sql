-- ═══════════════════════════════════════════════════════════════════════════
-- 视觉检测模块（批量图片检测任务 / 单图结果 / 训练样本维护）
--
-- 三张表：
--   jac_vision_task    一次批量检测任务（进度 / 统计 / 阈值 / 操作人）
--   jac_vision_image   任务内每张图片的检测结果（框 / 判定 / 标注图路径）
--   jac_vision_sample  正常/异常带标注样本（软删、乐观锁）
--   jac_vision_blob    原图/标注图/样本图片与标注文件的二进制内容
-- ═══════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_vision_task (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id       VARCHAR(48)   NOT NULL COMMENT '任务编号 VT-YYYYMMDD-NNNN',
  status        VARCHAR(16)   NOT NULL DEFAULT 'queued' COMMENT 'queued/running/completed/partial/failed/cancelled',
  total         INT           NOT NULL DEFAULT 0 COMMENT '图片总数',
  done          INT           NOT NULL DEFAULT 0 COMMENT '已处理数',
  ok_count      INT           NOT NULL DEFAULT 0 COMMENT '判定 OK 数',
  ng_count      INT           NOT NULL DEFAULT 0 COMMENT '判定 NG 数',
  failed_count  INT           NOT NULL DEFAULT 0 COMMENT '失败数',
  threshold     DECIMAL(5,4)  NOT NULL DEFAULT 0.5000 COMMENT '置信度阈值',
  operator      VARCHAR(64)   NULL COMMENT '操作人',
  error         VARCHAR(512)  NULL COMMENT '任务级错误信息',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at    DATETIME(3)   NULL,
  finished_at   DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_task_uk_task_id (task_id),
  KEY jac_vision_task_idx_status (status),
  KEY jac_vision_task_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测批量任务';

CREATE TABLE IF NOT EXISTS jac_vision_image (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  image_id        VARCHAR(48)   NOT NULL COMMENT '图片记录编号',
  task_id         VARCHAR(48)   NOT NULL COMMENT '所属任务编号',
  seq             INT           NOT NULL DEFAULT 0 COMMENT '任务内序号',
  filename        VARCHAR(255)  NOT NULL COMMENT '原始文件名',
  stored_path     VARCHAR(512)  NOT NULL COMMENT '原图相对项目根路径',
  annotated_path  VARCHAR(512)  NULL COMMENT '标注图相对项目根路径',
  annotated_error VARCHAR(512)  NULL COMMENT '标注图生成失败原因',
  sha256          CHAR(64)      NULL COMMENT '原图 SHA-256',
  bytes           BIGINT        NOT NULL DEFAULT 0 COMMENT '文件字节数',
  width           INT           NULL COMMENT '图片宽',
  height          INT           NULL COMMENT '图片高',
  status          VARCHAR(16)   NOT NULL DEFAULT 'queued' COMMENT 'queued/running/success/failed',
  verdict         VARCHAR(8)    NULL COMMENT 'OK / NG',
  boxes_json      JSON          NULL COMMENT '检测框列表',
  box_count       INT           NOT NULL DEFAULT 0 COMMENT '检测框数',
  max_score       DECIMAL(6,4)  NULL COMMENT '最高置信度',
  labels          VARCHAR(512)  NULL COMMENT '标签 CSV',
  cost_ms         INT           NULL COMMENT '推理耗时毫秒',
  error           VARCHAR(512)  NULL COMMENT '单图错误信息',
  created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  finished_at     DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_image_uk_image_id (image_id),
  KEY jac_vision_image_idx_task (task_id, seq),
  KEY jac_vision_image_idx_status (status),
  KEY jac_vision_image_idx_verdict (verdict)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测单图结果';

CREATE TABLE IF NOT EXISTS jac_vision_sample (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  sample_id        VARCHAR(48)   NOT NULL COMMENT '样本编号',
  sample_type      VARCHAR(8)    NOT NULL COMMENT 'normal / abnormal',
  label            VARCHAR(128)  NULL COMMENT '缺陷或类别标签',
  filename         VARCHAR(255)  NOT NULL COMMENT '原始文件名',
  stored_path      VARCHAR(512)  NOT NULL COMMENT '图片相对项目根路径',
  annotation_path  VARCHAR(512)  NULL COMMENT '标注文件相对项目根路径',
  annotation_json  JSON          NULL COMMENT '归一化后的标注框',
  box_count        INT           NOT NULL DEFAULT 0 COMMENT '标注框数',
  labels           VARCHAR(512)  NULL COMMENT '标签 CSV',
  sha256           CHAR(64)      NULL COMMENT '图片 SHA-256',
  bytes            BIGINT        NOT NULL DEFAULT 0 COMMENT '图片字节数',
  width            INT           NULL COMMENT '图片宽',
  height           INT           NULL COMMENT '图片高',
  batch_id         VARCHAR(48)   NULL COMMENT '上传批次号',
  source           VARCHAR(32)   NOT NULL DEFAULT 'upload' COMMENT '来源',
  remark           VARCHAR(512)  NULL COMMENT '备注',
  is_deleted       TINYINT       NOT NULL DEFAULT 0 COMMENT '1 = 软删',
  version          INT           NOT NULL DEFAULT 1 COMMENT '乐观版本号',
  created_by       VARCHAR(64)   NULL,
  updated_by       VARCHAR(64)   NULL,
  created_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  deleted_by       VARCHAR(64)   NULL,
  deleted_at       DATETIME(3)   NULL,
  UNIQUE KEY jac_vision_sample_uk_sample_id (sample_id),
  KEY jac_vision_sample_idx_type_deleted (sample_type, is_deleted),
  KEY jac_vision_sample_idx_label (label),
  KEY jac_vision_sample_idx_batch (batch_id),
  KEY jac_vision_sample_idx_created (created_at),
  KEY jac_vision_sample_idx_sha256 (sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉异常检测训练样本';

CREATE TABLE IF NOT EXISTS jac_vision_blob (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  owner_type  VARCHAR(16)   NOT NULL COMMENT '归属类型：task_image / sample',
  owner_id    VARCHAR(48)   NOT NULL COMMENT '归属编号：image_id 或 sample_id',
  kind        VARCHAR(16)   NOT NULL COMMENT '内容类型：original/annotated/image/annotation',
  mime        VARCHAR(64)   NOT NULL DEFAULT 'application/octet-stream' COMMENT 'MIME 类型',
  bytes       BIGINT        NOT NULL DEFAULT 0 COMMENT '内容字节数',
  sha256      CHAR(64)      NULL COMMENT '内容 SHA-256',
  data        LONGTEXT      NOT NULL COMMENT 'Base64 编码内容',
  created_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_vision_blob_uk_owner_kind (owner_type, owner_id, kind),
  KEY jac_vision_blob_idx_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视觉检测图片/附件存储（Base64）';
