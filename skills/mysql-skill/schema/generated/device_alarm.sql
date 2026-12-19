-- 生成物：device_alarm 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: device_alarm/threshold_models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== device_metric_thresholds ====
CREATE TABLE IF NOT EXISTS device_metric_thresholds (
    id                    BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '规则ID',
    tenant_id             VARCHAR(64)  NOT NULL DEFAULT 'default' COMMENT '租户ID（预留隔离）',
    created_by            INT          DEFAULT NULL COMMENT '创建人用户ID（预留）',
    device_id             VARCHAR(32)  NOT NULL COMMENT '设备/工位ID（标准化后，如 FS02）',
    measurement           VARCHAR(64)  DEFAULT NULL COMMENT 'InfluxDB measurement，留空则按设备推导',
    bucket                VARCHAR(64)  NOT NULL DEFAULT 'seat_line_data'
                             COMMENT 'InfluxDB bucket（seat_line_data=座椅焊装线, seat_rail_line_data=第二排骨架线）',
    metric_field          VARCHAR(64)  NOT NULL COMMENT '指标字段名（如 weld_current_a）',
    metric_label          VARCHAR(128) DEFAULT NULL COMMENT '指标中文名（告警文案用）',
    mode                  ENUM('range','target') NOT NULL DEFAULT 'range'
                             COMMENT '阈值模式：range=上下限  target=目标值双向偏离',
    upper_limit           DOUBLE       DEFAULT NULL COMMENT '上限（range模式）',
    lower_limit           DOUBLE       DEFAULT NULL COMMENT '下限（range模式）',
    target_value          DOUBLE       DEFAULT NULL COMMENT '目标值（target模式）',
    deviation_base        DOUBLE       DEFAULT NULL COMMENT '偏离百分比分母覆盖值（阈值接近0时必填）',
    pct_warning           DOUBLE       NOT NULL DEFAULT 10 COMMENT 'warning 偏离百分比',
    pct_major             DOUBLE       NOT NULL DEFAULT 20 COMMENT 'major 偏离百分比',
    pct_severe            DOUBLE       NOT NULL DEFAULT 30 COMMENT 'severe 偏离百分比',
    agg_fn                ENUM('last','mean','max','min') NOT NULL DEFAULT 'last'
                             COMMENT '取数聚合函数',
    window_sec            INT          NOT NULL DEFAULT 300 COMMENT '取数回溯窗口（秒）',
    consecutive_required  INT          NOT NULL DEFAULT 1 COMMENT '连续命中次数才告警（去抖）',
    throttle_sec          INT          DEFAULT NULL COMMENT '覆盖全局节流窗口（秒），NULL=用 notify_config',
    notify_channels       JSON         DEFAULT NULL COMMENT '覆盖渠道列表，NULL=按级别路由',
    notify_groups         JSON         DEFAULT NULL COMMENT '覆盖收件人分组，NULL=按级别路由',
    enabled               TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
    remark                VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at            TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at            TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_rule (tenant_id, device_id, metric_field, bucket),
    KEY idx_enabled (enabled),
    KEY idx_device (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备指标告警阈值规则表';

-- ==== device_metric_threshold_state ====
CREATE TABLE IF NOT EXISTS device_metric_threshold_state (
    rule_id            BIGINT PRIMARY KEY COMMENT '规则ID（关联 device_metric_thresholds.id）',
    last_level         VARCHAR(16) NOT NULL DEFAULT 'normal' COMMENT '最近一次等级（升级去重依据）',
    breach_streak      INT         NOT NULL DEFAULT 0 COMMENT '连续越界次数',
    last_eval_value    DOUBLE      DEFAULT NULL COMMENT '最近一次评估值',
    last_deviation_pct DOUBLE      DEFAULT NULL COMMENT '最近一次偏离百分比',
    last_eval_at       DATETIME    DEFAULT NULL COMMENT '最近评估时间',
    last_notified_at   DATETIME    DEFAULT NULL COMMENT '最近通知时间',
    error_count        INT         NOT NULL DEFAULT 0 COMMENT '连续取数失败次数',
    last_error         VARCHAR(255) DEFAULT NULL COMMENT '最近错误信息',
    updated_at         TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP
                         ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备指标阈值规则运行态表';

-- ==== device_metric_alarm_events ====
CREATE TABLE IF NOT EXISTS device_metric_alarm_events (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '事件ID',
    rule_id         BIGINT       NOT NULL COMMENT '规则ID',
    device_id       VARCHAR(32)  NOT NULL COMMENT '设备/工位ID',
    metric_field    VARCHAR(64)  NOT NULL COMMENT '指标字段名',
    level           VARCHAR(16)  NOT NULL COMMENT '告警等级 warning/major/severe',
    prev_level      VARCHAR(16)  NOT NULL DEFAULT 'normal' COMMENT '上一等级',
    actual_value    DOUBLE       NOT NULL COMMENT '实际值',
    limit_value     DOUBLE       DEFAULT NULL COMMENT '越界侧阈值/目标值',
    breach_side     ENUM('above','below') DEFAULT NULL COMMENT '越界方向',
    deviation_pct   DOUBLE       NOT NULL COMMENT '偏离百分比',
    title           VARCHAR(255) DEFAULT NULL COMMENT '告警标题',
    message         TEXT         DEFAULT NULL COMMENT '告警正文',
    notified        TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否已通知',
    notify_result   JSON         DEFAULT NULL COMMENT '通知结果',
    event_time      DATETIME     NOT NULL COMMENT '事件时间',
    KEY idx_rule_time (rule_id, event_time),
    KEY idx_device_time (device_id, event_time),
    KEY idx_level (level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备指标告警事件历史表';
