-- ═══════════════════════════════════════════════════════════════
-- 全量供应商五维质量画像快照（upstream_etl 预计算结果）
--
-- 数据来源：
--   upstream_etl/profile 基于 ODS 表 + MES 交付表计算六维画像后，
--   将 change + claim 合并为第 5 维「变更与索赔」落库；
--   主后端只读查询，按供应商名称/编码搜索并展示画像详情。
--
-- 维度：incoming 来料合格率 / process 过程能力 / delivery 交付履约 /
--       rectify 整改及时率 / change_claim 变更与索赔
--
-- 注意：本文件被 db_schema.split_sql 朴素切分，字符串值里不能出现连续两个减号。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_supplier_profile_snapshot (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date      DATE          NOT NULL COMMENT '快照日（画像窗口截止日）',
  supplier_code      VARCHAR(64)   NOT NULL COMMENT '归一后的供应商编码',
  supplier_name      VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '供应商/公司名称（用于搜索）',
  total_score        DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '五维加权总分 0-100',
  grade              VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label        VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  risk_level         VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低',
  missing_dims       VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '缺失维度 code，逗号分隔',
  incoming_score     DECIMAL(6,2)  NULL COMMENT '来料合格率维度得分',
  process_score      DECIMAL(6,2)  NULL COMMENT '过程能力维度得分',
  delivery_score     DECIMAL(6,2)  NULL COMMENT '交付履约维度得分',
  rectify_score      DECIMAL(6,2)  NULL COMMENT '整改及时率维度得分',
  change_claim_score DECIMAL(6,2)  NULL COMMENT '变更与索赔（change + claim 合并）维度得分',
  dims_json          TEXT          NULL COMMENT '五维明细 JSON：code/name/weight/score/contribution/missing/indicators',
  metrics_json       TEXT          NULL COMMENT '参与算分的原始指标 JSON',
  warnings_json      TEXT          NULL COMMENT '画像告警 JSON 数组',
  window_start       DATE          NULL COMMENT '统计窗口起',
  window_end         DATE          NULL COMMENT '统计窗口止',
  weights_version    VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '权重配置版本',
  source_counts_json TEXT          NULL COMMENT '数据源行数 JSON',
  computed_at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '画像计算时间',
  UNIQUE KEY jac_supplier_profile_snapshot_uk_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_profile_snapshot_idx_name (supplier_name),
  KEY jac_supplier_profile_snapshot_idx_code (supplier_code),
  KEY jac_supplier_profile_snapshot_idx_risk (risk_level, total_score)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='全量供应商五维质量画像快照（upstream_etl 预计算落库）';
