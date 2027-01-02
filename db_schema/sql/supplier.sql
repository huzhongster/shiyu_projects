-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 供应商质量画像 2.0（算分结果 / 六维明细 / 控制限 / 判异）
--
-- 为什么需要这四张表：
--   改造前"供应商画像"只有 MES 侧一份周快照（mes_supplier_profile），
--   分是拍出来的、维度只有 5 个原始量、没有评级、没有控制图、没有判异。
--   本文件把画像变成**可复算、可追溯、可冻结**的机制：
--
--     jac_supplier_scorecard     每供应商每快照一行算分结果（唯一真源）
--     jac_supplier_dim_score     六维明细（维度分 / 权重 / 贡献 / 指标原值）
--     jac_supplier_spc_limit     过程特性控制限（基线冻结，不随新点漂移）
--     jac_supplier_spc_violation 判异明细（指纹幂等，可确认 / 派单）
--
-- 与既有表的关系：
--   mes_supplier              供应商主数据（准入 / 证书 / 审核 / 责任采购）
--   mes_supplier_material     供货物料关系（穿透链的边）
--   mes_supplier_metric_spec  特性规格（USL/LSL/Target 的唯一来源）
--   mes_supplier_process_sample 过程实测值（控制图原始点）
--   mes_supplier_delivery     交付记录（OTD / 延迟 / 缺件）
--   mes_supplier_audit        二方审核（体系维度）
--   mes_rectify_order         整改工单（供应商责任单 owner_type=供应商）
--   jac_supplier_alert        预警推送记录（保留不动，本文件不动它）
--
-- 注意：本文件被 db_schema.split_sql 朴素切分，字符串值里不能出现连续两个减号。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_supplier_scorecard (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  snapshot_date    DATE          NOT NULL COMMENT '快照日（MES 画像周期，周快照）',
  supplier_code    VARCHAR(32)   NOT NULL,
  supplier_name    VARCHAR(128)  NOT NULL DEFAULT '',
  level_code       VARCHAR(8)    NOT NULL DEFAULT '' COMMENT 'T1 / T2 / T3',
  access_level     VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '战略 / 优选 / 合格 / 观察 / 淘汰',
  total_score      DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '六维加权总分 0-100',
  own_score        DECIMAL(6,2)  NOT NULL DEFAULT 0 COMMENT '本家自身分（不含穿透）',
  child_score_avg  DECIMAL(6,2)  NULL COMMENT '直接下级平均分，无下级为 NULL',
  penetration_score DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '穿透后有效分 0.75*自身+0.25*下级',
  grade            VARCHAR(2)    NOT NULL DEFAULT '' COMMENT 'A 优秀 / B 良好 / C 合格 / D 预警 / E 淘汰',
  grade_label      VARCHAR(16)   NOT NULL DEFAULT '' COMMENT '评级中文名',
  risk_level       VARCHAR(8)    NOT NULL DEFAULT '低' COMMENT '高 / 中 / 低，由评级派生',
  risk_score       DECIMAL(6,2)  NOT NULL DEFAULT 100 COMMENT '风险分 0-100，越高越紧急',
  veto_flag        TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=触发一票否决',
  veto_reason      VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '否决原因（人可读）',
  open_red_cnt     INT           NOT NULL DEFAULT 0 COMMENT '未关闭红灯数',
  metrics          JSON          NULL COMMENT '参与算分的指标原值，便于复算与审计',
  engine_version   VARCHAR(16)   NOT NULL DEFAULT '1.0' COMMENT '评分配置版本，配置改了要能看出来',
  computed_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_scorecard_uk_snapshot_supplier (snapshot_date, supplier_code),
  KEY jac_supplier_scorecard_idx_risk (risk_level, risk_score),
  KEY jac_supplier_scorecard_idx_grade (grade),
  KEY jac_supplier_scorecard_idx_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商质量画像算分结果（每快照每供应商一行，可重复复算覆盖）';

CREATE TABLE IF NOT EXISTS jac_supplier_dim_score (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  scorecard_id  BIGINT       NOT NULL COMMENT 'jac_supplier_scorecard.id',
  snapshot_date DATE         NOT NULL,
  supplier_code VARCHAR(32)  NOT NULL,
  dim_code      VARCHAR(16)  NOT NULL COMMENT 'incoming / process / delivery / impact / rectify / system',
  dim_name      VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '来料质量 / 过程能力 / 交付表现 / 异常影响 / 整改闭环 / 体系准入',
  weight        DECIMAL(5,2) NOT NULL DEFAULT 0 COMMENT '维度权重（百分比）',
  score         DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '维度得分 0-100（指标缺失时按剩余权重归一）',
  contribution  DECIMAL(6,2) NOT NULL DEFAULT 0 COMMENT '对总分的贡献 = score * weight / 100',
  indicators    JSON         NULL COMMENT '指标明细：key/name/unit/value/score/weight',
  UNIQUE KEY jac_supplier_dim_score_uk_card_dim (scorecard_id, dim_code),
  KEY jac_supplier_dim_score_idx_snapshot_dim (snapshot_date, dim_code),
  KEY jac_supplier_dim_score_idx_supplier (supplier_code, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商画像六维明细（删卡同时删维，见 services/supplier_score.py）';

CREATE TABLE IF NOT EXISTS jac_supplier_spc_limit (
  id             BIGINT AUTO_INCREMENT PRIMARY KEY,
  supplier_code  VARCHAR(32)   NOT NULL,
  material_no    VARCHAR(64)   NOT NULL,
  metric_code    VARCHAR(32)   NOT NULL,
  chart_type     VARCHAR(16)   NOT NULL DEFAULT 'I-MR' COMMENT 'I-MR / XBAR-R / P / U',
  lsl            DECIMAL(12,4) NULL COMMENT '规格下限（来自 mes_supplier_metric_spec）',
  usl            DECIMAL(12,4) NULL,
  target         DECIMAL(12,4) NULL,
  cl             DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '中心线（基线均值）',
  ucl            DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '控制上限',
  lcl            DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '控制下限',
  sigma          DECIMAL(12,6) NOT NULL DEFAULT 0 COMMENT '过程标准差（组内或整体，见 sigma_method）',
  sigma_method   VARCHAR(16)   NOT NULL DEFAULT 'overall' COMMENT 'within=MR均值/d2，overall=样本标准差',
  subgroup_n     INT           NOT NULL DEFAULT 1 COMMENT '子组大小，I-MR 为 1',
  baseline_start DATE          NOT NULL COMMENT '基线窗口起（含）',
  baseline_end   DATE          NOT NULL COMMENT '基线窗口止（含）',
  sample_n       INT           NOT NULL DEFAULT 0 COMMENT '基线样本点数',
  is_locked      TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=已冻结，存在未关闭判异时不重算',
  locked_at      DATETIME(3)   NULL,
  updated_at     DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_spc_limit_uk_sup_mat_metric (supplier_code, material_no, metric_code),
  KEY jac_supplier_spc_limit_idx_locked (is_locked),
  KEY jac_supplier_spc_limit_idx_supplier (supplier_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商过程特性控制限（基线冻结，避免限界跟着异常点一起漂）';

CREATE TABLE IF NOT EXISTS jac_supplier_spc_violation (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  violation_id  VARCHAR(48)   NOT NULL COMMENT '指纹幂等键，如 SV-热点串',
  supplier_code VARCHAR(32)   NOT NULL,
  material_no   VARCHAR(64)   NOT NULL DEFAULT '',
  metric_code   VARCHAR(32)   NOT NULL DEFAULT '',
  batch_no      VARCHAR(64)   NOT NULL DEFAULT '',
  chart_type    VARCHAR(16)   NOT NULL DEFAULT 'I-MR',
  rule_code     VARCHAR(8)    NOT NULL DEFAULT 'R1' COMMENT 'Nelson R1..R8',
  rule_name     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '判异规则中文名',
  occurred_at   DATETIME      NOT NULL COMMENT '越限点时刻',
  actual_value  DECIMAL(14,4) NOT NULL DEFAULT 0,
  cl            DECIMAL(12,4) NOT NULL DEFAULT 0,
  ucl           DECIMAL(12,4) NOT NULL DEFAULT 0,
  lcl           DECIMAL(12,4) NOT NULL DEFAULT 0,
  alarm_level   VARCHAR(8)    NOT NULL DEFAULT '判异' COMMENT '红灯 / 判异 / 预警',
  status        VARCHAR(16)   NOT NULL DEFAULT 'open' COMMENT 'open / acked / dispatched / closed',
  alarm_id      VARCHAR(48)   NOT NULL DEFAULT '' COMMENT '派单后关联 jac_alarm_event.alarm_id',
  created_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_supplier_spc_violation_uk_violation (violation_id),
  KEY jac_supplier_spc_violation_idx_supplier_time (supplier_code, occurred_at),
  KEY jac_supplier_spc_violation_idx_status (status),
  KEY jac_supplier_spc_violation_idx_level (alarm_level, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='供应商过程特性判异明细（R1..R8，指纹幂等，可确认/派单/关闭）';
