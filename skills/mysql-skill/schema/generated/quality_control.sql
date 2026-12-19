-- 生成物：quality_control 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: quality_control/quality_models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== device_parameter_specifications ====
CREATE TABLE IF NOT EXISTS device_parameter_specifications (
    id               BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '规格配置ID',
    tenant_id        VARCHAR(64)  NOT NULL DEFAULT 'default' COMMENT '租户ID（预留隔离）',
    device_id        VARCHAR(32)  NOT NULL COMMENT '设备/工位ID（标准化后，如 FS02 / ST50）',
    metric_field     VARCHAR(64)  NOT NULL COMMENT '指标字段名（如 weld_current_a）',
    metric_label     VARCHAR(128) DEFAULT NULL COMMENT '指标中文名（如 焊接电流）',
    bucket           VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data'
                          COMMENT 'InfluxDB bucket（seat_line_data=焊装线, seat_rail_line_data=装配线）',
    usl              DOUBLE       DEFAULT NULL COMMENT '规格上限 USL（大于等于 LSL）',
    lsl              DOUBLE       DEFAULT NULL COMMENT '规格下限 LSL',
    target_value     DOUBLE       DEFAULT NULL COMMENT '目标值（居中目标，用于 Cp 判定偏移）',
    unit             VARCHAR(32)  DEFAULT NULL COMMENT '计量单位（A/V/mm/kN/N）',
    source_type      ENUM('manual','spec_doc','historical_derived','industry_standard')
                           NOT NULL DEFAULT 'manual'
                           COMMENT '规格来源：manual=人工录入 spec_doc=工艺文档 historical_derived=历史3σ推导 industry_standard=行业标准',
    requires_review  TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否需人工复核（历史推导/行业标准=1）',
    derived_from_window VARCHAR(64) DEFAULT NULL COMMENT '推导来源时间窗口（如 -30d，仅 historical_derived 有值）',
    enabled          TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用（参与计算）',
    remark           VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_by       INT          DEFAULT NULL COMMENT '创建人用户ID（预留）',
    created_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                         ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_spec (tenant_id, device_id, metric_field, bucket),
    KEY idx_enabled (enabled),
    KEY idx_device (device_id, bucket)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备参数规格限配置表（USL/LSL，供 CPK/CMK 计算）';

-- ==== spc_control_limits ====
CREATE TABLE IF NOT EXISTS spc_control_limits (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',
    device_id      VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    metric_field   VARCHAR(64)  NOT NULL COMMENT '指标字段名',
    bucket         VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data' COMMENT 'InfluxDB bucket',
    cl             DOUBLE       NOT NULL COMMENT '中心线 CL（样本均值 μ）',
    ucl            DOUBLE       NOT NULL COMMENT '上控制限 UCL（μ + 3σ）',
    lcl            DOUBLE       NOT NULL COMMENT '下控制限 LCL（μ - 3σ）',
    sigma          DOUBLE       DEFAULT NULL COMMENT '过程标准差 σ',
    sample_size    INT          NOT NULL COMMENT '样本量',
    sample_window  VARCHAR(32)  DEFAULT NULL COMMENT '计算窗口描述（如 -30d）',
    window_start   DATETIME     DEFAULT NULL COMMENT '窗口起始时间',
    window_end     DATETIME     DEFAULT NULL COMMENT '窗口结束时间',
    calculated_at  DATETIME     NOT NULL COMMENT '计算时间',
    source         VARCHAR(32)  NOT NULL DEFAULT 'scheduler' COMMENT '来源：scheduler=定时任务 manual=手动触发',
    KEY idx_device_field (device_id, metric_field, bucket, calculated_at),
    KEY idx_calc_time (calculated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='SPC 控制限计算结果表（CL/UCL/LCL，按时间窗口保留历史）';

-- ==== spc_xbar_r_limits ====
CREATE TABLE IF NOT EXISTS spc_xbar_r_limits (
    id               BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',
    device_id        VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    metric_field     VARCHAR(64)  NOT NULL COMMENT '指标字段名',
    bucket           VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data' COMMENT 'InfluxDB bucket',
    subgroup_size    INT          NOT NULL COMMENT '子组大小 n（默认 5）',
    subgroup_count   INT          NOT NULL COMMENT '子组数量 k',
    xbar_cl          DOUBLE       NOT NULL COMMENT 'Xbar 中心线（子组均值均值 x̄̄）',
    xbar_ucl         DOUBLE       NOT NULL COMMENT 'Xbar 上控制限（x̄̄ + A2·R̄）',
    xbar_lcl         DOUBLE       NOT NULL COMMENT 'Xbar 下控制限（x̄̄ - A2·R̄）',
    r_cl             DOUBLE       NOT NULL COMMENT 'R 图中心线（平均极差 R̄）',
    r_ucl            DOUBLE       NOT NULL COMMENT 'R 图控制上限（D4·R̄）',
    r_lcl            DOUBLE       NOT NULL COMMENT 'R 图控制下限（D3·R̄）',
    sigma_est        DOUBLE       DEFAULT NULL COMMENT '过程标准差估计 σ̂ = R̄/d2',
    sample_window    VARCHAR(32)  DEFAULT NULL COMMENT '计算窗口描述（如 -30d）',
    window_start     DATETIME     DEFAULT NULL COMMENT '窗口起始时间',
    window_end       DATETIME     DEFAULT NULL COMMENT '窗口结束时间',
    calculated_at    DATETIME     NOT NULL COMMENT '计算时间',
    source           VARCHAR(32)  NOT NULL DEFAULT 'scheduler' COMMENT '来源：scheduler=定时任务 manual=手动触发',
    KEY idx_device_field (device_id, metric_field, bucket, calculated_at),
    KEY idx_calc_time (calculated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='Xbar-R 子组控制限计算结果表（A2/D3/D4 系数，按时间窗口保留历史）';

-- ==== process_capability_index ====
CREATE TABLE IF NOT EXISTS process_capability_index (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',
    device_id       VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    metric_field    VARCHAR(64)  NOT NULL COMMENT '指标字段名',
    bucket          VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data' COMMENT 'InfluxDB bucket',
    index_type      ENUM('CPK','CMK') NOT NULL COMMENT '指数类型：CPK=量产过程能力 CMK=设备能力',
    phase           ENUM('commissioning','production') NOT NULL DEFAULT 'production'
                          COMMENT '阶段：commissioning=验收期 production=量产期',
    cpk_value       DOUBLE       DEFAULT NULL COMMENT 'Cpk 值',
    cp_value        DOUBLE       DEFAULT NULL COMMENT 'Cp 值',
    mean            DOUBLE       DEFAULT NULL COMMENT '样本均值 μ',
    sigma           DOUBLE       DEFAULT NULL COMMENT '样本标准差 σ',
    usl             DOUBLE       DEFAULT NULL COMMENT '计算所用规格上限',
    lsl             DOUBLE       DEFAULT NULL COMMENT '计算所用规格下限',
    sample_size     INT          NOT NULL COMMENT '样本量',
    capability_level VARCHAR(16) NOT NULL DEFAULT 'unknown'
                          COMMENT '能力等级：excellent(≥1.67) qualified(1.33-1.67) unqualified(<1.33) unknown(未计算)',
    material_batch  VARCHAR(64)  DEFAULT NULL COMMENT '物料批次号（CMK 验收记录用）',
    operator_id     VARCHAR(32)  DEFAULT NULL COMMENT '操作员ID（CMK 验收记录用）',
    window_start    DATETIME     DEFAULT NULL COMMENT '样本窗口起始时间',
    window_end      DATETIME     DEFAULT NULL COMMENT '样本窗口结束时间',
    calculated_at   DATETIME     NOT NULL COMMENT '计算时间',
    source          VARCHAR(32)  NOT NULL DEFAULT 'scheduler' COMMENT '来源：scheduler=定时任务 manual=手动触发',
    KEY idx_device_type (device_id, metric_field, index_type, bucket, calculated_at),
    KEY idx_calc_time (calculated_at),
    KEY idx_level (capability_level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='过程能力指数结果表（CPK/CMK，index_type+phase 区分场景）';

-- ==== spc_alarm_events ====
CREATE TABLE IF NOT EXISTS spc_alarm_events (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '事件ID',
    device_id     VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    metric_field  VARCHAR(64)  NOT NULL COMMENT '指标字段名',
    bucket        VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data' COMMENT 'InfluxDB bucket',
    alarm_type    VARCHAR(32)  NOT NULL
                      COMMENT '判异类型：beyond_ucl/beyond_lcl/run_9/trend_6/alternating_14/zone_a_2of3/zone_b_4of5/beyond_2sigma_3/beyond_1sigma_8',
    rule_index    INT          NOT NULL DEFAULT 0 COMMENT '西部电气规则编号 1-8',
    actual_value  DOUBLE       DEFAULT NULL COMMENT '触发判异时的实际值',
    limit_value   DOUBLE       DEFAULT NULL COMMENT '触发判异时的控制限/边界值',
    severity      VARCHAR(16)  NOT NULL DEFAULT 'warning'
                      COMMENT '严重度：warning/major/severe（越3σ=severe，规则2-8=warning/major）',
    detail        VARCHAR(255) DEFAULT NULL COMMENT '判异描述（如 连续9点位于中心线同侧）',
    event_time    DATETIME     NOT NULL COMMENT '事件时间',
    acknowledged  TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否已确认',
    ack_by        VARCHAR(32)  DEFAULT NULL COMMENT '确认人',
    ack_at        DATETIME     DEFAULT NULL COMMENT '确认时间',
    KEY idx_device_time (device_id, event_time),
    KEY idx_type_time (alarm_type, event_time),
    KEY idx_severity (severity, event_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='SPC 判异告警事件表（西部电气 8 判异准则）';

-- ==== device_status_log ====
CREATE TABLE IF NOT EXISTS device_status_log (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '记录ID',
    device_id      VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    bucket         VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data' COMMENT 'InfluxDB bucket',
    status_from    VARCHAR(32)  DEFAULT NULL COMMENT '变更前状态',
    status_to      VARCHAR(32)  NOT NULL COMMENT '变更后状态（commissioning=验收/调试）',
    change_reason  VARCHAR(255) DEFAULT NULL COMMENT '变更原因（含 验收/大修/新设备 关键词触发 CMK）',
    operator_id    VARCHAR(32)  DEFAULT NULL COMMENT '操作员ID',
    changed_at     DATETIME     NOT NULL COMMENT '变更时间',
    KEY idx_device_time (device_id, changed_at),
    KEY idx_status_to (status_to)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备状态变更日志表（验收/大修/新设备标记，自动触发 CMK）';

-- ==== quality_calculation_log ====
CREATE TABLE IF NOT EXISTS quality_calculation_log (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '日志ID',
    task_type    VARCHAR(32)  NOT NULL COMMENT '任务类型：spc_control_limit/cpk/cmk',
    device_id    VARCHAR(32)  DEFAULT NULL COMMENT '设备/工位ID（批量任务可为空）',
    metric_field VARCHAR(64)  DEFAULT NULL COMMENT '指标字段名',
    status       VARCHAR(16)  NOT NULL COMMENT '执行状态：success/partial/failed',
    duration_ms  INT          DEFAULT NULL COMMENT '执行耗时（毫秒）',
    item_count   INT          DEFAULT NULL COMMENT '处理条目数',
    error_msg    VARCHAR(1000) DEFAULT NULL COMMENT '错误信息',
    executed_at  DATETIME     NOT NULL COMMENT '执行时间',
    KEY idx_task_time (task_type, executed_at),
    KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='质量指标计算任务执行日志表';
