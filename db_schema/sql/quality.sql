-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 质量指标持久化表
--
-- 为什么要落库而不是每次现算：
--   * CPK/Ppk 需要分钟级原始数据（ToolsNet ACDC / 设备预测性维护 paint_ts 存采样），
--     一次全点位扫描要十几秒。落库后「昨天算过没有」可秒回。
--   * 控制限一旦被现场确认，就应该固定下来（固定控制限），
--     不能每次重算得到略微不同的 UCL/LCL 导致判异结果漂移。
--
-- 与 changcheng 的差异：长城的 cc_capability_index 规格限长期为 null，
-- 只存「算不出来」；江淮的 mes_process_route 有真实 lower/upper_torque，
-- 因此 lsl/usl 列在这里是**必有值**（除少数无规格的工艺参数）。
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_capability_index (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id      VARCHAR(16)   NOT NULL COMMENT '拧紧点/指标 ID，如 DT-FH-01',
  param_name    VARCHAR(32)   NOT NULL DEFAULT 'torque' COMMENT 'torque / angle / rundown',
  index_type    VARCHAR(8)    NOT NULL COMMENT 'CP / CPK / PP / PPK',
  value         DECIMAL(10,4) NULL,
  mean_value    DECIMAL(12,4) NULL,
  sigma         DECIMAL(12,6) NULL COMMENT 'CPK 用组内 σ(Rbar/d2)，PPK 用总体 σ',
  lsl           DECIMAL(12,4) NULL COMMENT '来自 ACDC.ProgramParameter 或 conf/tightening_limits.json',
  usl           DECIMAL(12,4) NULL COMMENT '来自 ACDC.ProgramParameter 或 conf/tightening_limits.json',
  target        DECIMAL(12,4) NULL,
  sample_n      INT           NOT NULL DEFAULT 0 COMMENT '参与计算的样本数（去重后）',
  excluded_n    INT           NOT NULL DEFAULT 0 COMMENT '被排除的样本数（返拧/待机/异常）',
  window_start  DATETIME(3)   NULL,
  window_stop   DATETIME(3)   NULL,
  verdict       VARCHAR(16)   NOT NULL DEFAULT 'unknown' COMMENT 'excellent/good/marginal/poor/unknown',
  spec_source   VARCHAR(64)   NOT NULL DEFAULT 'ACDC.ProgramParameter' COMMENT '规格限来源，便于审计',
  computed_at   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_capability_index_uk_point_param_type_window (point_id, param_name, index_type, window_start, window_stop),
  KEY jac_capability_index_idx_point (point_id),
  KEY jac_capability_index_idx_computed (computed_at),
  KEY jac_capability_index_idx_verdict (verdict)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='过程能力指数（Cpk/Ppk）计算结果';

CREATE TABLE IF NOT EXISTS jac_spc_limits (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id     VARCHAR(16)   NOT NULL,
  param_name   VARCHAR(32)   NOT NULL DEFAULT 'torque',
  chart_type   VARCHAR(8)    NOT NULL DEFAULT 'XBAR' COMMENT 'XBAR / R / S / I-MR',
  cl           DECIMAL(12,4) NULL COMMENT '中心线',
  ucl          DECIMAL(12,4) NULL,
  lcl          DECIMAL(12,4) NULL,
  rbar         DECIMAL(12,4) NULL,
  sigma        DECIMAL(12,6) NULL,
  k_sigma      DECIMAL(4,2)  NOT NULL DEFAULT 3.00 COMMENT '控制限倍数，默认 3σ',
  sample_n     INT           NOT NULL DEFAULT 0,
  subgroup_n   INT           NOT NULL DEFAULT 5 COMMENT '子组大小',
  window_start DATETIME(3)   NULL,
  window_stop  DATETIME(3)   NULL,
  is_locked    TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '1=现场确认过的固定控制限，重算不覆盖',
  computed_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_spc_limits_uk_point_chart (point_id, param_name, chart_type),
  KEY jac_spc_limits_idx_point (point_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='SPC 控制限（可锁定为固定控制限）';

CREATE TABLE IF NOT EXISTS jac_spc_violation (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  point_id     VARCHAR(16)  NOT NULL,
  param_name   VARCHAR(32)  NOT NULL DEFAULT 'torque',
  rule_code    VARCHAR(8)   NOT NULL COMMENT 'R1..R8（Nelson 八条判异）',
  rule_name    VARCHAR(64)  NOT NULL DEFAULT '',
  occurred_at  DATETIME(3)  NOT NULL COMMENT '触发点的时间',
  sample_value DECIMAL(12,4) NULL,
  severity     VARCHAR(16)  NOT NULL DEFAULT 'warn' COMMENT 'warn / alarm',
  detail       VARCHAR(512) NULL,
  detected_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_spc_violation_idx_point_time (point_id, occurred_at),
  KEY jac_spc_violation_idx_rule (rule_code),
  KEY jac_spc_violation_idx_detected (detected_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='SPC 判异命中明细（可重复扫描，按 point+time+rule 幂等）';
