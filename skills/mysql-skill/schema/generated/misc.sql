-- 生成物：misc 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: skills/_shared/import_seat_devices.py, tools/daily_alarm_stats.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== seat_device_master ====
CREATE TABLE IF NOT EXISTS `seat_device_master` (
    `id` BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
    `device_id` VARCHAR(20) NOT NULL COMMENT '设备/工位ID（如FS02、EQ01、A01、P03）',
    `device_name` VARCHAR(200) NOT NULL COMMENT '设备/工位名称',
    `category` ENUM('station','equipment','auxiliary','product','material','error')
        NOT NULL COMMENT '节点类型',
    `sub_type` VARCHAR(50) DEFAULT NULL COMMENT '子类型（如welding/inspection/robot/press等）',
    `parent_device_id` VARCHAR(20) DEFAULT NULL COMMENT '关联父设备ID（工位关联设备时填写）',
    `influx_measurement` VARCHAR(50) DEFAULT NULL COMMENT 'InfluxDB measurement名称',
    `mqtt_topic` VARCHAR(200) DEFAULT NULL COMMENT 'MQTT topic',
    `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用（1=启用, 0=停用）',
    `sort_order` INT NOT NULL DEFAULT 0 COMMENT '排序序号（工艺流顺序）',
    `tags_json` JSON DEFAULT NULL COMMENT '额外标签信息（JSON格式）',
    `created_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `updated_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',

    UNIQUE KEY `uk_device_id` (`device_id`),
    KEY `idx_category` (`category`),
    KEY `idx_parent_device` (`parent_device_id`),
    KEY `idx_active_order` (`is_active`, `sort_order`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='座椅产线设备主数据表-所有工位/设备/辅助区/产品/物料/异常节点';

-- ==== daily_alarm_stats ====
CREATE TABLE IF NOT EXISTS `daily_alarm_stats` (
        `id`          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
        `report_date` DATE         NOT NULL COMMENT '统计日期',
        `total_events`    INT      NOT NULL DEFAULT 0 COMMENT '异常事件总数',
        `error_events`    INT      NOT NULL DEFAULT 0 COMMENT 'ERROR 级别事件数',
        `alarm_signals`   INT      NOT NULL DEFAULT 0 COMMENT '独立报警信号数',
        `error_pct`       DECIMAL(5,2) NOT NULL DEFAULT 0.00 COMMENT 'ERROR 占比 (%)',
        `alarm_pct`       DECIMAL(5,2) NOT NULL DEFAULT 0.00 COMMENT '独立报警占比 (%)',
        `created_at`      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
        `updated_at`      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
        PRIMARY KEY (`id`),
        UNIQUE KEY `uk_date` (`report_date`),
        KEY `idx_report_date` (`report_date`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    COMMENT='每日PLC产线报警统计表';
