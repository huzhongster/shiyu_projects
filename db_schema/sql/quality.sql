-- ─────────────────────────────────────────────────────────────
-- 质量指标表（长城版）
--   cc_capability_index — CPK/CMK 计算快照（替代源项目 process_capability_index）
--   cc_spc_limits       — SPC 控制限快照（替代源项目 spc_control_limits / spc_xbar_r_limits）
--
-- 与源项目差异：
--   * 源项目按 ?line= 分库（seat_line/seat_rail/foam_line）共享一张表，靠 bucket 列区分；
--     本项目单产线单 bucket，bucket 列保留但恒为 changcheng_line_ts，用于未来扩容。
--   * 指标维度列名 metric_field → param（长城侧叫点位参数码 paramCode），
--     同时保留 metric_field 作为别名列以兼容源项目响应形状。
--   * 规格限**不落库**（唯一可写源是 conf/cc_spec_limits.json），因此没有
--     device_parameter_specifications 表。
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS cc_capability_index (
    id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    device_id     VARCHAR(64)  NOT NULL                COMMENT '设备ID，如 SP-YZ-JQ0443',
    param         VARCHAR(128) NOT NULL                COMMENT '点位参数码 paramCode，如 PW_T_CYC',
    bucket        VARCHAR(64)  NOT NULL DEFAULT 'changcheng_line_ts' COMMENT '时序 bucket',
    index_type    VARCHAR(8)   NOT NULL                COMMENT 'CPK / CMK',
    phase         VARCHAR(32)  NOT NULL DEFAULT 'production' COMMENT 'production / commissioning',
    cpk_value     DECIMAL(14,6) NULL                   COMMENT 'Cpk（组内 σ）',
    cp_value      DECIMAL(14,6) NULL                   COMMENT 'Cp（组内 σ）',
    cpu_value     DECIMAL(14,6) NULL                   COMMENT 'Cpu（组内 σ）',
    cpl_value     DECIMAL(14,6) NULL                   COMMENT 'Cpl（组内 σ）',
    cm_value      DECIMAL(14,6) NULL                   COMMENT 'Cm（短时组内 σ 的 Cp，仅 CMK 快照）',
    cmk_value     DECIMAL(14,6) NULL                   COMMENT 'Cmk（短时组内 σ，仅 CMK 快照）',
    mean_value    DECIMAL(20,6) NULL                   COMMENT '均值',
    sigma_value   DECIMAL(20,6) NULL                   COMMENT '与本次指数配套的 σ（CPK→组内, CMK→短时）',
    sigma_short   DECIMAL(20,6) NULL                   COMMENT '组内 σ（Xbar-R r̄/d2）',
    sigma_long    DECIMAL(20,6) NULL                   COMMENT '整体 σ（样本标准差 ddof=1）',
    sigma_method  VARCHAR(32)  NULL                    COMMENT '组内 σ 的估计方法：within_subgroup_range/moving_range/overall',
    lsl           DECIMAL(20,6) NULL                   COMMENT '下规格限（快照，来源 conf/cc_spec_limits.json）',
    usl           DECIMAL(20,6) NULL                   COMMENT '上规格限（快照）',
    target        DECIMAL(20,6) NULL                   COMMENT '目标值（快照，Cpm 分母用）',
    sample_size   INT           NULL                   COMMENT '参与计算的样本数（去重后）',
    capability_level VARCHAR(24) NULL                  COMMENT 'excellent/qualified/unqualified/unknown',
    spec_source   VARCHAR(48)  NULL                    COMMENT '规格限来源：conf/override/dictionary',
    profile       VARCHAR(16)  NULL                    COMMENT '样本口径：raw / spc',
    window_start  DATETIME     NULL                    COMMENT '取样窗口起',
    window_end    DATETIME     NULL                    COMMENT '取样窗口止',
    material_batch VARCHAR(64) NULL                    COMMENT '批次（预留）',
    operator_id   VARCHAR(64)  NULL                    COMMENT '操作员（预留）',
    source        VARCHAR(32)  NULL                    COMMENT '来源：api / scheduler',
    calculated_at DATETIME     NULL                    COMMENT '计算时间',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '落库时间',
    PRIMARY KEY (id),
    KEY idx_device_param (device_id, param),
    KEY idx_calc_at (calculated_at),
    KEY idx_type_phase (index_type, phase)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='CPK/CMK 计算快照';

CREATE TABLE IF NOT EXISTS cc_spc_limits (
    id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    device_id     VARCHAR(64)  NOT NULL                COMMENT '设备ID',
    param         VARCHAR(128) NOT NULL                COMMENT '点位参数码',
    bucket        VARCHAR(64)  NOT NULL DEFAULT 'changcheng_line_ts' COMMENT '时序 bucket',
    chart_type    VARCHAR(24)  NOT NULL DEFAULT 'individual' COMMENT 'individual / xbar_r / stabilized',
    cl            DECIMAL(20,6) NULL                   COMMENT '中心线',
    ucl           DECIMAL(20,6) NULL                   COMMENT '上控制限 +3σ',
    lcl           DECIMAL(20,6) NULL                   COMMENT '下控制限 -3σ',
    ucl_2sigma    DECIMAL(20,6) NULL                   COMMENT '上警戒限 +2σ',
    lcl_2sigma    DECIMAL(20,6) NULL                   COMMENT '下警戒限 -2σ',
    sigma_value   DECIMAL(20,6) NULL                   COMMENT '过程标准差',
    sigma_method  VARCHAR(32)  NULL                    COMMENT 'classic / robust / spread / imr / xbar_r',
    subgroup_size INT          NULL                    COMMENT 'Xbar-R 子组大小',
    sample_size   INT          NULL                    COMMENT '样本数（去重后）',
    raw_count     INT          NULL                    COMMENT '原始样本数',
    removed_count INT          NULL                    COMMENT '预处理丢弃样本数',
    profile       VARCHAR(16)  NULL                    COMMENT '样本口径：raw / spc',
    window_start  DATETIME     NULL                    COMMENT '取样窗口起',
    window_end    DATETIME     NULL                    COMMENT '取样窗口止',
    calculated_at DATETIME     NULL                    COMMENT '计算时间',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '落库时间',
    PRIMARY KEY (id),
    KEY idx_device_param (device_id, param),
    KEY idx_calc_at (calculated_at),
    KEY idx_chart (chart_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='SPC 控制限快照';
