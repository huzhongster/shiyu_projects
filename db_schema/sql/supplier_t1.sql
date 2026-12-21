-- ═══════════════════════════════════════════════════════════════════════════
-- T1 级供应商质量画像（六维：来料合格率 / 过程能力 / 交付履约 /
--                        整改及时率 / 变更频次 / 索赔）
--
-- 表：
--   jac_supplier_t1_profile      画像快照（每快照每供应商一行，可复算覆盖）
--   jac_supplier_t1_change_event 变更事件明细（让步接收批次 + 工程变更整改单）
--   jac_supplier_t1_claim_event  索赔事件明细（退货批次 x 缺陷等级单价）
--
-- 口径：变更 / 索赔由 services/supplier_t1.py 从 MES 只读表推导，
--       不新增 MES 表；权重与锚点见 conf/supplier_t1_weights.json。
--
-- 注意：本文件被 db_schema.split_sql 朴素切分，字符串值里不能出现连续两个减号。
-- ═══════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_supplier_t1_profile (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date   DATE          NOT NULL COMMENT '快照日（28 天窗口的截止日）',
  supplier_code   VARCHAR(32)   NOT NULL,
  supplier_name   VARCHAR(128)  NOT NULL DEFAULT '',
  level_code      VARCHAR(8)    NOT NULL DEFAULT 'T1' COMMENT '画像只覆盖 T1 级',
  total_score     DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '六维加权总分 0-100',
  grade           VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label     VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  band            VARCHAR(8)    NOT NULL DEFAULT '绿' COMMENT '红 / 黄 / 绿 风险等级（A,B 绿 C 黄 D,E 红，一票否决强制红）',
  risk_level      VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低，继承既有 scorecard 口径，不被 band 覆盖',
  risk_score      DECIMAL(6,2)  NOT NULL DEFAULT 100 COMMENT '风险分 0-100，越高越紧急',
  veto_flag       TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1 = 触发一票否决',
  veto_reason     VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '否决原因（人可读）',
  dims            JSON          NULL COMMENT '六维明细：code/name/weight/score/contribution/indicators',
  metrics         JSON          NULL COMMENT '参与算分的指标原值，便于复算与审计',
  engine_version  VARCHAR(16)   NOT NULL DEFAULT '1.0' COMMENT '评分配置版本',
  computed_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_profile_uk_t1_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_t1_profile_idx_t1_band (band),
  KEY jac_supplier_t1_profile_idx_t1_level (level_code),
  KEY jac_supplier_t1_profile_idx_t1_risk (risk_level, risk_score),
  KEY jac_supplier_t1_profile_idx_t1_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 供应商质量画像（六维含变更频次与索赔，红黄绿分级）';

CREATE TABLE IF NOT EXISTS jac_supplier_t1_change_event (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date DATE          NOT NULL,
  supplier_code VARCHAR(32)   NOT NULL,
  event_no      VARCHAR(64)   NOT NULL COMMENT '幂等指纹（来源 + 单号）',
  source        VARCHAR(24)   NOT NULL DEFAULT 'iqc' COMMENT 'iqc = 让步接收批次 / rectify = 工程变更整改单',
  ref_no        VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '批次号或整改单号',
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  material_name VARCHAR(128)  NOT NULL DEFAULT '',
  occurred_on   DATE          NULL COMMENT '发生日期',
  qty           DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '数量（不合格件数，未知为 0）',
  reason        VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '变更原因 / 处置说明',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_change_event_uk_t1_change (snapshot_date, supplier_code, event_no),
  KEY jac_supplier_t1_change_event_idx_t1_change_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 画像变更事件明细（复算覆盖，同一指纹只留一行）';

CREATE TABLE IF NOT EXISTS jac_supplier_t1_claim_event (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date DATE          NOT NULL,
  supplier_code VARCHAR(32)   NOT NULL,
  event_no      VARCHAR(64)   NOT NULL COMMENT '幂等指纹（批次号 + 物料 + 缺陷等级）',
  batch_no      VARCHAR(64)   NOT NULL DEFAULT '',
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  material_name VARCHAR(128)  NOT NULL DEFAULT '',
  defect_level  VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '致命 / 严重 / 轻微',
  defect_qty    DECIMAL(14,2) NOT NULL DEFAULT 0,
  unit_amount   DECIMAL(12,2) NOT NULL DEFAULT 0 COMMENT '单件索赔金额（元）',
  amount        DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '索赔金额（元）',
  occurred_on   DATE          NULL COMMENT '检验日期',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_t1_claim_event_uk_t1_claim (snapshot_date, supplier_code, event_no),
  KEY jac_supplier_t1_claim_event_idx_t1_claim_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='T1 画像索赔事件明细（退货批次 x 缺陷等级单价）';
