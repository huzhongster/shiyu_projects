-- ============================================================================
-- 江淮汽车 涂装车间工艺质量 POC 演示库 — MySQL 建库建表脚本
-- 数据库：jac_paint_mes（涂装 MES 业务数据，utf8mb4 / InnoDB）
-- 说明：口径依据《江淮涂装车间设备与工序技术标准及指标规范手册》（JH-PNT-STD-002），
--       覆盖 9 大工序 56 个工艺参数点、100 台涂装设备、5 条异常故事线。
--       所有数据为模拟数据，仅用于 POC 功能演示。
--       旧业务域库 jac_poc_mes 保持原样，本项目不再读写。
-- ============================================================================

CREATE DATABASE IF NOT EXISTS jac_paint_mes
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE jac_paint_mes;

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 01 涂装物料 BOM 与多级供货关系
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_material_bom;
CREATE TABLE mes_material_bom (
  id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  material_no   VARCHAR(32)  NOT NULL                COMMENT '物料号，如 BOM-MQ-001',
  material_name VARCHAR(128) NOT NULL                COMMENT '物料名称',
  level_code    VARCHAR(8)   NOT NULL                COMMENT '层级：T1/T2/T3',
  parent_no     VARCHAR(32)  DEFAULT NULL            COMMENT '上级物料号（根节点为 NULL）',
  supplier_code VARCHAR(32)  DEFAULT NULL            COMMENT '供应商编码',
  supplier_name VARCHAR(128) DEFAULT NULL            COMMENT '供应商名称',
  usage_per_car DECIMAL(10,4) DEFAULT 1              COMMENT '单车用量',
  version       VARCHAR(16)  DEFAULT NULL            COMMENT 'BOM 版本',
  effective_date DATE        DEFAULT NULL            COMMENT '生效日期',
  PRIMARY KEY (id),
  UNIQUE KEY mes_material_bom_uk_material_no (material_no),
  KEY mes_material_bom_idx_parent (parent_no),
  KEY mes_material_bom_idx_supplier (supplier_code)
) ENGINE=InnoDB COMMENT='涂装物料BOM与多级供货关系（模拟）';

-- ----------------------------------------------------------------------------
-- 02 供应商主数据
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier;
CREATE TABLE mes_supplier (
  supplier_code       VARCHAR(32)  NOT NULL COMMENT '供应商编码',
  supplier_name       VARCHAR(128) NOT NULL COMMENT '供应商全称',
  short_name          VARCHAR(64)  DEFAULT NULL COMMENT '简称',
  level_code          VARCHAR(8)   NOT NULL COMMENT '层级：T1/T2/T3',
  parent_supplier_code VARCHAR(32) DEFAULT NULL COMMENT '上级供应商',
  supply_cat          VARCHAR(64)  DEFAULT NULL COMMENT '供货类别：电泳漆/中涂漆/色漆/清漆/树脂/颜料/助剂/溶剂',
  material_scope      VARCHAR(255) DEFAULT NULL COMMENT '供货范围',
  is_critical         TINYINT      DEFAULT 0    COMMENT '是否关键供应商',
  location            VARCHAR(64)  DEFAULT NULL COMMENT '所在地',
  region              VARCHAR(32)  DEFAULT NULL COMMENT '区域',
  certification       VARCHAR(64)  DEFAULT NULL COMMENT '体系认证',
  cert_no             VARCHAR(64)  DEFAULT NULL COMMENT '证书编号',
  cert_expiry         DATE         DEFAULT NULL COMMENT '证书有效期',
  access_status       VARCHAR(16)  DEFAULT NULL COMMENT '准入状态',
  access_level        VARCHAR(16)  DEFAULT NULL COMMENT '准入级别',
  annual_score        DECIMAL(5,1) DEFAULT NULL COMMENT '年度评分',
  audit_score         DECIMAL(5,1) DEFAULT NULL COMMENT '最近审核得分',
  last_audit_date     DATE         DEFAULT NULL COMMENT '最近审核日期',
  cooperation_years   DECIMAL(4,1) DEFAULT NULL COMMENT '合作年限',
  employee_count      INT          DEFAULT NULL COMMENT '员工数',
  annual_capacity     VARCHAR(64)  DEFAULT NULL COMMENT '年产能',
  established_date    DATE         DEFAULT NULL COMMENT '成立日期',
  payment_terms       VARCHAR(64)  DEFAULT NULL COMMENT '账期',
  coop_status         VARCHAR(16)  DEFAULT NULL COMMENT '合作状态',
  credit_code         VARCHAR(64)  DEFAULT NULL COMMENT '统一社会信用代码',
  contact             VARCHAR(32)  DEFAULT NULL COMMENT '接口人',
  contact_phone       VARCHAR(32)  DEFAULT NULL COMMENT '联系电话',
  buyer               VARCHAR(32)  DEFAULT NULL COMMENT '采购员',
  sqe                 VARCHAR(32)  DEFAULT NULL COMMENT 'SQE',
  created_at          DATETIME     DEFAULT NULL COMMENT '创建时间',
  updated_at          DATETIME     DEFAULT NULL COMMENT '更新时间',
  PRIMARY KEY (supplier_code),
  KEY mes_supplier_idx_level (level_code),
  KEY mes_supplier_idx_cat (supply_cat)
) ENGINE=InnoDB COMMENT='涂装物料供应商主数据（模拟）';

-- ----------------------------------------------------------------------------
-- 03 供货物料关系
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_material;
CREATE TABLE mes_supplier_material (
  id                 BIGINT       NOT NULL AUTO_INCREMENT,
  supplier_code      VARCHAR(32)  NOT NULL COMMENT '供应商编码',
  material_no        VARCHAR(32)  NOT NULL COMMENT '物料号',
  material_name      VARCHAR(128) NOT NULL COMMENT '物料名称',
  part_category      VARCHAR(64)  DEFAULT NULL COMMENT '物料类别',
  criticality        VARCHAR(8)   DEFAULT NULL COMMENT '关键度 A/B/C',
  parent_material_no VARCHAR(32)  DEFAULT NULL COMMENT '上级物料号',
  share_pct          DECIMAL(5,2) DEFAULT NULL COMMENT '供货份额 %',
  annual_usage_qty   DECIMAL(14,2) DEFAULT NULL COMMENT '年用量',
  spec_no            VARCHAR(32)  DEFAULT NULL COMMENT '规格号',
  drawing_no         VARCHAR(32)  DEFAULT NULL COMMENT '图号',
  is_dual_source     TINYINT      DEFAULT 0 COMMENT '是否双源',
  sop_date           DATE         DEFAULT NULL COMMENT 'SOP 日期',
  eop_date           DATE         DEFAULT NULL COMMENT 'EOP 日期',
  PRIMARY KEY (id),
  UNIQUE KEY mes_supplier_material_uk_sup_mat (supplier_code, material_no),
  KEY mes_supplier_material_idx_material (material_no)
) ENGINE=InnoDB COMMENT='供货物料关系（模拟）';

-- ----------------------------------------------------------------------------
-- 04 供应商过程特性规格
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_metric_spec;
CREATE TABLE mes_supplier_metric_spec (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  material_no   VARCHAR(32)  NOT NULL COMMENT '物料号',
  metric_code   VARCHAR(32)  NOT NULL COMMENT '特性代码：VISCOSITY/SOLID/FINENESS/...',
  metric_name   VARCHAR(64)  NOT NULL COMMENT '特性名称',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  chart_type    VARCHAR(16)  DEFAULT NULL COMMENT '控制图类型',
  lsl           DECIMAL(12,4) DEFAULT NULL COMMENT '规格下限',
  usl           DECIMAL(12,4) DEFAULT NULL COMMENT '规格上限',
  target        DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  criticality   VARCHAR(8)   DEFAULT NULL COMMENT '关键度',
  subgroup_n    INT          DEFAULT NULL COMMENT '子组大小',
  sampling_freq VARCHAR(32)  DEFAULT NULL COMMENT '抽样频次',
  valid_from    DATE         DEFAULT NULL,
  valid_to      DATE         DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY mes_supplier_metric_spec_uk_mat_metric (material_no, metric_code)
) ENGINE=InnoDB COMMENT='供应商过程特性规格（模拟）';

-- ----------------------------------------------------------------------------
-- 05 供应商过程实测值
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_process_sample;
CREATE TABLE mes_supplier_process_sample (
  sample_id    VARCHAR(32)  NOT NULL COMMENT '样本号',
  supplier_code VARCHAR(32) NOT NULL COMMENT '供应商编码',
  material_no  VARCHAR(32)  NOT NULL COMMENT '物料号',
  batch_no     VARCHAR(32)  DEFAULT NULL COMMENT '批次号',
  metric_code  VARCHAR(32)  NOT NULL COMMENT '特性代码',
  subgroup_no  INT          DEFAULT NULL COMMENT '子组号',
  sample_seq   INT          DEFAULT NULL COMMENT '样本序号',
  sample_value DECIMAL(12,4) DEFAULT NULL COMMENT '实测值',
  measured_at  DATETIME     DEFAULT NULL COMMENT '测量时间',
  equipment_id VARCHAR(128) DEFAULT NULL COMMENT '测量设备',
  operator     VARCHAR(32)  DEFAULT NULL COMMENT '测量员',
  remark       VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (sample_id),
  KEY mes_supplier_process_sample_idx_sup_metric (supplier_code, metric_code),
  KEY mes_supplier_process_sample_idx_measured (measured_at)
) ENGINE=InnoDB COMMENT='供应商过程实测值（模拟）';

-- ----------------------------------------------------------------------------
-- 06 供应商交付记录
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_delivery;
CREATE TABLE mes_supplier_delivery (
  delivery_no    VARCHAR(32) NOT NULL COMMENT '交付单号',
  supplier_code  VARCHAR(32) NOT NULL COMMENT '供应商编码',
  material_no    VARCHAR(32) NOT NULL COMMENT '物料号',
  batch_no       VARCHAR(32) DEFAULT NULL COMMENT '批次号',
  order_no       VARCHAR(32) DEFAULT NULL COMMENT '订单号',
  order_qty      INT         DEFAULT NULL COMMENT '订单数量',
  received_qty   INT         DEFAULT NULL COMMENT '实收数量',
  promised_date  DATE        DEFAULT NULL COMMENT '承诺日期',
  actual_date    DATE        DEFAULT NULL COMMENT '实际日期',
  delay_days     INT         DEFAULT 0 COMMENT '延迟天数',
  shortage_qty   INT         DEFAULT 0 COMMENT '短缺数量',
  transport_mode VARCHAR(16) DEFAULT NULL COMMENT '运输方式',
  premium_freight DECIMAL(10,2) DEFAULT 0 COMMENT '加急运费',
  status         VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (delivery_no),
  KEY mes_supplier_delivery_idx_sup (supplier_code),
  KEY mes_supplier_delivery_idx_date (promised_date)
) ENGINE=InnoDB COMMENT='供应商交付记录（模拟）';

-- ----------------------------------------------------------------------------
-- 07 供应商审核记录
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_audit;
CREATE TABLE mes_supplier_audit (
  audit_id      VARCHAR(32) NOT NULL COMMENT '审核编号',
  supplier_code VARCHAR(32) NOT NULL COMMENT '供应商编码',
  audit_type    VARCHAR(16) DEFAULT NULL COMMENT '审核类型',
  audit_standard VARCHAR(32) DEFAULT NULL COMMENT '审核标准',
  audit_date    DATE        DEFAULT NULL COMMENT '审核日期',
  auditor       VARCHAR(32) DEFAULT NULL COMMENT '审核员',
  score         DECIMAL(5,1) DEFAULT NULL COMMENT '得分',
  grade         VARCHAR(4)  DEFAULT NULL COMMENT '等级',
  major_nc      INT         DEFAULT 0 COMMENT '重大不符合项',
  minor_nc      INT         DEFAULT 0 COMMENT '一般不符合项',
  finding_desc  VARCHAR(512) DEFAULT NULL COMMENT '审核发现',
  conclusion    VARCHAR(32) DEFAULT NULL COMMENT '结论',
  corrective_due DATE       DEFAULT NULL COMMENT '纠正措施到期日',
  PRIMARY KEY (audit_id),
  KEY mes_supplier_audit_idx_sup_date (supplier_code, audit_date)
) ENGINE=InnoDB COMMENT='供应商审核记录（模拟）';

-- ----------------------------------------------------------------------------
-- 08 涂装设备台账（100 台旋转设备 + 13 个工艺工位）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_equipment;
CREATE TABLE mes_equipment (
  equipment_id   VARCHAR(160) NOT NULL COMMENT '设备唯一键：区域/系统/设备（手册2.6）',
  device_code    VARCHAR(64)  NOT NULL COMMENT '设备码（可跨区域复用，不能单独作主键）',
  device_name    VARCHAR(128) DEFAULT NULL COMMENT '设备名称',
  area_code      VARCHAR(24)  DEFAULT NULL COMMENT '区域代码，如 SPMT02',
  area_name      VARCHAR(64)  DEFAULT NULL COMMENT '区域名称',
  system_code    VARCHAR(64)  DEFAULT NULL COMMENT '系统代码',
  system_kind    VARCHAR(16)  DEFAULT NULL COMMENT '系统类型：SUPPLY/EXHAUST/OVEN/PRETREAT/TREAT/PAINT/PROCESS',
  device_class   VARCHAR(16)  DEFAULT NULL COMMENT '设备类型：ASU/EAU/ARU/EA/EW/OE/PE/M12/M16/BWD/STATION',
  resource_type  VARCHAR(16)  DEFAULT NULL COMMENT '资源类型：设备/工位',
  line_name      VARCHAR(32)  DEFAULT NULL COMMENT '产线',
  model          VARCHAR(64)  DEFAULT NULL COMMENT '型号',
  measure_range  VARCHAR(64)  DEFAULT NULL COMMENT '量程',
  commission_date DATE        DEFAULT NULL COMMENT '投用日期',
  calib_cycle_days INT        DEFAULT NULL COMMENT '标定周期（天）',
  last_calib_date DATE        DEFAULT NULL COMMENT '最近标定日期',
  status         VARCHAR(16)  DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (equipment_id),
  KEY mes_equipment_idx_device_code (device_code),
  KEY mes_equipment_idx_area (area_code),
  KEY mes_equipment_idx_system (system_code),
  KEY mes_equipment_idx_class (device_class)
) ENGINE=InnoDB COMMENT='涂装设备台账（模拟）';

-- ----------------------------------------------------------------------------
-- 09 涂装工艺参数规格（56 点）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_paint_process_spec;
CREATE TABLE mes_paint_process_spec (
  point_id      VARCHAR(16)  NOT NULL COMMENT '参数点号，如 MQ-03',
  process_code  VARCHAR(8)   NOT NULL COMMENT '工序代码：PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS',
  process_name  VARCHAR(32)  NOT NULL COMMENT '工序名称',
  station_code  VARCHAR(32)  DEFAULT NULL COMMENT '工位代码',
  param_name    VARCHAR(64)  NOT NULL COMMENT '参数名称，如 色差ΔE',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  target_value  DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限 LSL',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限 USL',
  criticality   VARCHAR(4)   DEFAULT NULL COMMENT '关键度 A/B/C',
  nature        VARCHAR(8)   DEFAULT NULL COMMENT '指标性质：设计/建议/实测',
  standard_ref  VARCHAR(64)  DEFAULT NULL COMMENT '标准出处，如 手册9.5',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '责任设备/工位',
  remark        VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (point_id),
  KEY mes_paint_process_spec_idx_process (process_code),
  KEY mes_paint_process_spec_idx_station (station_code)
) ENGINE=InnoDB COMMENT='涂装工艺参数规格（模拟，阈值取自手册JH-PNT-STD-002）';

-- ----------------------------------------------------------------------------
-- 10 涂装工单
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_work_order;
CREATE TABLE mes_work_order (
  order_no      VARCHAR(32) NOT NULL COMMENT '工单号',
  vehicle_model VARCHAR(32) DEFAULT NULL COMMENT '车型',
  plan_date     DATE        DEFAULT NULL COMMENT '计划日期',
  plan_qty      INT         DEFAULT NULL COMMENT '计划数量',
  shift         VARCHAR(4)  NOT NULL COMMENT '班次 A/B',
  line_name     VARCHAR(32) DEFAULT NULL COMMENT '产线',
  status        VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (order_no, shift),
  KEY mes_work_order_idx_date (plan_date)
) ENGINE=InnoDB COMMENT='涂装工单（模拟）';

-- ----------------------------------------------------------------------------
-- 11 车身主数据
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_vehicle;
CREATE TABLE mes_vehicle (
  vin             VARCHAR(32) NOT NULL COMMENT 'VIN',
  order_no        VARCHAR(32) DEFAULT NULL COMMENT '工单号',
  vehicle_model   VARCHAR(32) DEFAULT NULL COMMENT '车型',
  config_name     VARCHAR(32) DEFAULT NULL COMMENT '配置',
  color           VARCHAR(32) DEFAULT NULL COMMENT '颜色',
  produce_date    DATE        DEFAULT NULL COMMENT '生产日期',
  shift           VARCHAR(4)  DEFAULT NULL COMMENT '班次',
  paint_start_time DATETIME   DEFAULT NULL COMMENT '涂装进线时间',
  paint_end_time  DATETIME    DEFAULT NULL COMMENT '涂装下线时间',
  vehicle_status  VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (vin),
  KEY mes_vehicle_idx_produce_date (produce_date),
  KEY mes_vehicle_idx_order (order_no)
) ENGINE=InnoDB COMMENT='车身主数据（模拟）';

-- ----------------------------------------------------------------------------
-- 12 涂装工艺参数结果（核心事实表：每车 × 56 参数点）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_paint_param_result;
CREATE TABLE mes_paint_param_result (
  record_id     VARCHAR(32)  NOT NULL COMMENT '记录号',
  vin           VARCHAR(32)  NOT NULL COMMENT 'VIN',
  order_no      VARCHAR(32)  DEFAULT NULL COMMENT '工单号',
  process_code  VARCHAR(8)   NOT NULL COMMENT '工序代码',
  process_name  VARCHAR(32)  DEFAULT NULL COMMENT '工序名称',
  station_code  VARCHAR(32)  DEFAULT NULL COMMENT '工位代码',
  point_id      VARCHAR(16)  NOT NULL COMMENT '参数点号',
  param_name    VARCHAR(64)  DEFAULT NULL COMMENT '参数名称',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '责任设备/工位',
  ts            DATETIME     NOT NULL COMMENT '测量时间',
  measure_value DECIMAL(12,4) DEFAULT NULL COMMENT '实测值',
  target_value  DECIMAL(12,4) DEFAULT NULL COMMENT '目标值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限 LSL',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限 USL',
  unit          VARCHAR(16)  DEFAULT NULL COMMENT '单位',
  status_code   VARCHAR(8)   NOT NULL COMMENT '判定 OK/NOK',
  error_code    VARCHAR(16)  DEFAULT NULL COMMENT '异常码 E-LOW/E-HIGH/E-DEV/E-MISS',
  sample_seq    INT          DEFAULT NULL COMMENT '工序内采样序号',
  operator_id   VARCHAR(32)  DEFAULT NULL COMMENT '操作员',
  shift         VARCHAR(4)   DEFAULT NULL COMMENT '班次',
  curve_id      VARCHAR(48)  DEFAULT NULL COMMENT '曲线号（抽样子集）',
  batch_no      VARCHAR(32)  DEFAULT NULL COMMENT '涂料批次',
  PRIMARY KEY (record_id),
  KEY mes_paint_param_result_idx_point_ts (point_id, ts),
  KEY mes_paint_param_result_idx_vin (vin),
  KEY mes_paint_param_result_idx_ts (ts),
  KEY mes_paint_param_result_idx_batch (batch_no),
  KEY mes_paint_param_result_idx_process (process_code),
  KEY mes_paint_param_result_idx_status (status_code)
) ENGINE=InnoDB COMMENT='涂装工艺参数测量结果（模拟，230048 行）';

-- ----------------------------------------------------------------------------
-- 13 涂装曲线特征
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_paint_curve_feature;
CREATE TABLE mes_paint_curve_feature (
  curve_id       VARCHAR(48) NOT NULL COMMENT '曲线号',
  record_id      VARCHAR(32) NOT NULL COMMENT '参数记录号',
  curve_type     VARCHAR(24) DEFAULT NULL COMMENT '曲线类型：OVEN_PMT/FILM_THICKNESS/VISCOSITY/PROCESS',
  pmt_peak_c     DECIMAL(10,3) DEFAULT NULL COMMENT 'PMT 峰值 ℃',
  pmt_soak_min   DECIMAL(10,3) DEFAULT NULL COMMENT '保温时间 min',
  heating_rate   DECIMAL(10,3) DEFAULT NULL COMMENT '升温速率 ℃/min',
  uniformity_c   DECIMAL(10,3) DEFAULT NULL COMMENT '炉温均匀性 ±℃',
  film_mean      DECIMAL(10,3) DEFAULT NULL COMMENT '膜厚均值 μm',
  film_range     DECIMAL(10,3) DEFAULT NULL COMMENT '膜厚极差 μm',
  duration_ms    BIGINT      DEFAULT NULL COMMENT '曲线时长 ms',
  scatter_6sigma DECIMAL(10,3) DEFAULT NULL COMMENT '6σ 散布',
  judge_result   VARCHAR(32) DEFAULT NULL COMMENT '判定结果',
  PRIMARY KEY (curve_id),
  KEY mes_paint_curve_feature_idx_record (record_id),
  KEY mes_paint_curve_feature_idx_type (curve_type)
) ENGINE=InnoDB COMMENT='涂装曲线特征（炉温/膜厚/黏度，模拟）';

-- ----------------------------------------------------------------------------
-- 14 涂装缺陷事件
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_defect_event;
CREATE TABLE mes_defect_event (
  event_id       VARCHAR(32) NOT NULL COMMENT '缺陷事件号',
  vin            VARCHAR(32) DEFAULT NULL COMMENT 'VIN',
  station_code   VARCHAR(32) DEFAULT NULL COMMENT '工位',
  defect_part    VARCHAR(64) DEFAULT NULL COMMENT '缺陷部位（工序/零件）',
  defect_particle VARCHAR(64) DEFAULT NULL COMMENT '缺陷粒子/参数',
  defect_code    VARCHAR(16) DEFAULT NULL COMMENT '缺陷码：D-PRT/D-ORO/D-SAG/D-COL/D-CRA/D-PIN/D-BLM/D-ADH/D-GLS/D-SEAL',
  defect_desc    VARCHAR(255) DEFAULT NULL COMMENT '缺陷描述',
  detect_method  VARCHAR(32) DEFAULT NULL COMMENT '检出方式',
  severity       VARCHAR(8)  DEFAULT NULL COMMENT '严重度',
  detect_time    DATETIME    DEFAULT NULL COMMENT '检出时间',
  disposition    VARCHAR(32) DEFAULT NULL COMMENT '处置',
  rework_order   VARCHAR(32) DEFAULT NULL COMMENT '返修单号',
  status         VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (event_id),
  KEY mes_defect_event_idx_vin (vin),
  KEY mes_defect_event_idx_code (defect_code),
  KEY mes_defect_event_idx_time (detect_time)
) ENGINE=InnoDB COMMENT='涂装缺陷事件（模拟）';

-- ----------------------------------------------------------------------------
-- 15 SPC 判异事件
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_spc_event;
CREATE TABLE mes_spc_event (
  spc_id        VARCHAR(32) NOT NULL COMMENT 'SPC 事件号',
  point_id      VARCHAR(16) NOT NULL COMMENT '参数点号',
  monitor_param VARCHAR(64) DEFAULT NULL COMMENT '监控参数，如 色差ΔE/膜厚/PMT',
  chart_type    VARCHAR(16) DEFAULT NULL COMMENT '控制图类型',
  rule_name     VARCHAR(64) DEFAULT NULL COMMENT '判异规则',
  trigger_time  DATETIME    DEFAULT NULL COMMENT '触发时间',
  actual_value  DECIMAL(12,4) DEFAULT NULL COMMENT '实际值',
  lcl           DECIMAL(12,4) DEFAULT NULL COMMENT '控制下限',
  cl            DECIMAL(12,4) DEFAULT NULL COMMENT '中心线',
  ucl           DECIMAL(12,4) DEFAULT NULL COMMENT '控制上限',
  alarm_level   VARCHAR(8)  DEFAULT NULL COMMENT '等级：预警/红灯/判异',
  vin           VARCHAR(32) DEFAULT NULL COMMENT '关联 VIN',
  disposition   VARCHAR(64) DEFAULT NULL COMMENT '处置',
  PRIMARY KEY (spc_id),
  KEY mes_spc_event_idx_point (point_id),
  KEY mes_spc_event_idx_time (trigger_time)
) ENGINE=InnoDB COMMENT='涂装 SPC 判异事件（模拟）';

-- ----------------------------------------------------------------------------
-- 16 供应商质量画像
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_profile;
CREATE TABLE mes_supplier_profile (
  id               BIGINT      NOT NULL AUTO_INCREMENT,
  supplier_code    VARCHAR(32) NOT NULL COMMENT '供应商编码',
  supplier_name    VARCHAR(128) DEFAULT NULL COMMENT '供应商名称',
  level_code       VARCHAR(8)  DEFAULT NULL COMMENT '层级',
  abnormal_freq    INT         DEFAULT 0 COMMENT '异常频次',
  spc_rel_count    INT         DEFAULT 0 COMMENT 'SPC 关联次数',
  vin_count        INT         DEFAULT 0 COMMENT '影响车辆数',
  unplanned_stop_min INT       DEFAULT 0 COMMENT '非计划停机分钟',
  rpn_avg          DECIMAL(6,2) DEFAULT NULL COMMENT '平均 RPN',
  quality_score    DECIMAL(5,1) DEFAULT NULL COMMENT '质量评分',
  risk_level       VARCHAR(8)  DEFAULT NULL COMMENT '风险等级',
  snapshot_date    DATE        DEFAULT NULL COMMENT '快照日期',
  PRIMARY KEY (id),
  KEY mes_supplier_profile_idx_sup_snap (supplier_code, snapshot_date)
) ENGINE=InnoDB COMMENT='涂装供应商质量画像周快照（模拟）';

-- ----------------------------------------------------------------------------
-- 17 涂装设备健康度快照
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_equipment_health;
CREATE TABLE mes_equipment_health (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  equipment_id    VARCHAR(160) NOT NULL COMMENT '设备唯一键',
  health_score    DECIMAL(5,1) DEFAULT NULL COMMENT '健康度评分（health-v1 加权总分）',
  score_margin    DECIMAL(5,1) DEFAULT NULL COMMENT '阈值余量分（0-100，权重0.60）',
  score_trend     DECIMAL(5,1) DEFAULT NULL COMMENT '趋势分（0-100，权重0.25）',
  score_window    DECIMAL(5,1) DEFAULT NULL COMMENT '故障窗口分（0-100，权重0.15）',
  score_legacy    DECIMAL(5,1) DEFAULT NULL COMMENT 'health-v1 之前的旧分（审计用）',
  score_version   VARCHAR(16)  DEFAULT NULL COMMENT '评分模型版本，如 health-v1',
  degrade_metric  VARCHAR(32)  DEFAULT NULL COMMENT '退化指标，如 轴承温度 ℃/振动 mm/s',
  current_value   DECIMAL(12,4) DEFAULT NULL COMMENT '当前值',
  threshold_value DECIMAL(12,4) DEFAULT NULL COMMENT '阈值',
  failure_window  VARCHAR(64)  DEFAULT NULL COMMENT '故障窗口',
  maintain_window VARCHAR(64)  DEFAULT NULL COMMENT '维护窗口',
  root_cause_cat  VARCHAR(32)  DEFAULT NULL COMMENT '根因分类：设备磨损/叶轮积漆/过滤器堵塞/润滑不良/电气故障/计划保养',
  confidence      DECIMAL(4,2) DEFAULT NULL COMMENT '置信度',
  snapshot_date   DATE         DEFAULT NULL COMMENT '快照日期',
  PRIMARY KEY (id),
  KEY mes_equipment_health_idx_eq_snap (equipment_id, snapshot_date)
) ENGINE=InnoDB COMMENT='涂装设备健康度每日快照（模拟）';

-- ----------------------------------------------------------------------------
-- 18 涂装质量追溯链路
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_trace_link;
CREATE TABLE mes_trace_link (
  trace_id     VARCHAR(32) NOT NULL COMMENT '追溯编号',
  direction    VARCHAR(8)  DEFAULT NULL COMMENT '方向：正向/反向',
  trace_start  VARCHAR(64) DEFAULT NULL COMMENT '追溯起点（VIN 或现象）',
  part_name    VARCHAR(64) DEFAULT NULL COMMENT '零件/材料名称',
  material_lot VARCHAR(32) DEFAULT NULL COMMENT '涂料批次',
  t1_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T1 供应商',
  t2_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T2 供应商',
  t3_supplier  VARCHAR(128) DEFAULT NULL COMMENT 'T3 供应商',
  rel_equipment VARCHAR(160) DEFAULT NULL COMMENT '关联设备',
  rel_abnormal VARCHAR(128) DEFAULT NULL COMMENT '关联异常',
  conclusion   VARCHAR(512) DEFAULT NULL COMMENT '结论（验收答案，接口需脱敏）',
  status       VARCHAR(16) DEFAULT NULL COMMENT '状态',
  PRIMARY KEY (trace_id)
) ENGINE=InnoDB COMMENT='涂装质量追溯链路（模拟）';

-- ----------------------------------------------------------------------------
-- 19 整改工单
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_rectify_order;
CREATE TABLE mes_rectify_order (
  rw_no        VARCHAR(16) NOT NULL COMMENT '整改单号',
  source       VARCHAR(16) DEFAULT NULL COMMENT '来源：SPC判异/缺陷/预测维护/供应商',
  problem_desc VARCHAR(512) DEFAULT NULL COMMENT '问题描述',
  resp_dept    VARCHAR(32) DEFAULT NULL COMMENT '责任部门',
  resp_person  VARCHAR(32) DEFAULT NULL COMMENT '责任人',
  supplier_code VARCHAR(32) DEFAULT NULL COMMENT '供应商编码',
  owner_type   VARCHAR(16) DEFAULT NULL COMMENT '责任类型：内部/供应商',
  d8_stage     VARCHAR(8)  DEFAULT NULL COMMENT '8D 阶段',
  d8_due       DATE        DEFAULT NULL COMMENT '8D 到期日',
  create_time  DATETIME    DEFAULT NULL COMMENT '创建时间',
  measure      VARCHAR(512) DEFAULT NULL COMMENT '措施',
  plan_finish  DATE        DEFAULT NULL COMMENT '计划完成',
  actual_finish DATE       DEFAULT NULL COMMENT '实际完成',
  status       VARCHAR(16) DEFAULT NULL COMMENT '状态',
  verify_result VARCHAR(255) DEFAULT NULL COMMENT '验证结果',
  feedback_kb  VARCHAR(8)  DEFAULT NULL COMMENT '是否回流知识库',
  PRIMARY KEY (rw_no),
  KEY mes_rectify_order_idx_supplier (supplier_code),
  KEY mes_rectify_order_idx_status (status)
) ENGINE=InnoDB COMMENT='涂装整改工单（模拟）';

-- ----------------------------------------------------------------------------
-- 20 FMEA 失效模式
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_fmea_failure_mode;
CREATE TABLE mes_fmea_failure_mode (
  fm_id         VARCHAR(16) NOT NULL COMMENT 'FMEA 编号',
  process_name  VARCHAR(64) DEFAULT NULL COMMENT '工序名称',
  equipment_id  VARCHAR(160) DEFAULT NULL COMMENT '关联设备',
  failure_mode  VARCHAR(128) DEFAULT NULL COMMENT '失效模式',
  failure_cause VARCHAR(255) DEFAULT NULL COMMENT '失效原因',
  dim_category  VARCHAR(16) DEFAULT NULL COMMENT '维度：参数层/硬件层/工况层/运维层',
  effect        VARCHAR(255) DEFAULT NULL COMMENT '影响',
  severity_s    INT         DEFAULT NULL COMMENT '严重度 S',
  occurrence_o  INT         DEFAULT NULL COMMENT '发生度 O',
  detection_d   INT         DEFAULT NULL COMMENT '探测度 D',
  rpn           INT         DEFAULT NULL COMMENT 'RPN',
  detect_method VARCHAR(128) DEFAULT NULL COMMENT '探测方法',
  control_measure VARCHAR(255) DEFAULT NULL COMMENT '控制措施',
  history_freq  INT         DEFAULT NULL COMMENT '历史频次',
  PRIMARY KEY (fm_id),
  KEY mes_fmea_failure_mode_idx_dim (dim_category),
  KEY mes_fmea_failure_mode_idx_equipment (equipment_id)
) ENGINE=InnoDB COMMENT='涂装 FMEA 失效模式（模拟）';

-- ----------------------------------------------------------------------------
-- 21 来料检验 IQC
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_iqc_inspection;
CREATE TABLE mes_iqc_inspection (
  inspect_no    VARCHAR(32) NOT NULL COMMENT '检验单号',
  supplier_code VARCHAR(32) DEFAULT NULL COMMENT '供应商编码',
  material_no   VARCHAR(32) DEFAULT NULL COMMENT '物料号',
  material_name VARCHAR(128) DEFAULT NULL COMMENT '物料名称',
  batch_no      VARCHAR(32) DEFAULT NULL COMMENT '批次号',
  supplier_name VARCHAR(128) DEFAULT NULL COMMENT '供应商名称',
  inspect_item  VARCHAR(64) DEFAULT NULL COMMENT '检验项目',
  inspect_type  VARCHAR(16) DEFAULT NULL COMMENT '检验类型：来料/加严',
  lot_size      INT         DEFAULT NULL COMMENT '批量',
  sample_size   INT         DEFAULT NULL COMMENT '抽样数',
  defect_qty    INT         DEFAULT 0 COMMENT '不良数',
  defect_level  VARCHAR(8)  DEFAULT NULL COMMENT '缺陷等级',
  aql           VARCHAR(32) DEFAULT NULL COMMENT 'AQL',
  standard_val  VARCHAR(64) DEFAULT NULL COMMENT '标准值',
  lower_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '下限',
  upper_limit   DECIMAL(12,4) DEFAULT NULL COMMENT '上限',
  actual_val    VARCHAR(64) DEFAULT NULL COMMENT '实测值',
  judge_result  VARCHAR(8)  DEFAULT NULL COMMENT '判定：合格/不合格',
  disposition   VARCHAR(16) DEFAULT NULL COMMENT '处置：接收/退货/让步接收',
  repeat_flag   TINYINT     DEFAULT 0 COMMENT '是否重复不合格',
  inspector     VARCHAR(32) DEFAULT NULL COMMENT '检验员',
  inspect_date  DATE        DEFAULT NULL COMMENT '检验日期',
  PRIMARY KEY (inspect_no),
  KEY mes_iqc_inspection_idx_sup_date (supplier_code, inspect_date),
  KEY mes_iqc_inspection_idx_material (material_no),
  KEY mes_iqc_inspection_idx_batch (batch_no)
) ENGINE=InnoDB COMMENT='涂装物料来料检验（模拟）';

-- ----------------------------------------------------------------------------
-- 22 POC 测试用例
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_test_case;
CREATE TABLE poc_test_case (
  case_id      VARCHAR(16) NOT NULL COMMENT '用例编号',
  domain       VARCHAR(32) DEFAULT NULL COMMENT '能力域',
  scenario     VARCHAR(128) DEFAULT NULL COMMENT '场景',
  input_action VARCHAR(255) DEFAULT NULL COMMENT '输入/操作',
  expected     VARCHAR(255) DEFAULT NULL COMMENT '预期',
  criteria     VARCHAR(255) DEFAULT NULL COMMENT '验收标准',
  rel_tables   VARCHAR(64) DEFAULT NULL COMMENT '关联表/章节',
  priority     VARCHAR(8)  DEFAULT NULL COMMENT '优先级',
  PRIMARY KEY (case_id)
) ENGINE=InnoDB COMMENT='POC 测试用例（模拟）';

-- ----------------------------------------------------------------------------
-- 23 真值标注
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_ground_truth;
CREATE TABLE poc_ground_truth (
  gt_id         VARCHAR(16) NOT NULL COMMENT '真值编号',
  rel_record    TEXT        DEFAULT NULL COMMENT '关联记录 ID',
  abnormal_desc VARCHAR(255) DEFAULT NULL COMMENT '异常现象',
  truth_dim     VARCHAR(16) DEFAULT NULL COMMENT '真值维度：参数层/硬件层/工况层/运维层',
  truth_cause   VARCHAR(512) DEFAULT NULL COMMENT '真值根因',
  resp_supplier VARCHAR(128) DEFAULT NULL COMMENT '责任供应商/部门',
  level_code    VARCHAR(8)  DEFAULT NULL COMMENT '层级：本厂/T2',
  certainty     VARCHAR(8)  DEFAULT NULL COMMENT '确定度',
  evidence      VARCHAR(255) DEFAULT NULL COMMENT '证据',
  PRIMARY KEY (gt_id)
) ENGINE=InnoDB COMMENT='POC 真值标注（模拟，接口需脱敏）';

-- ----------------------------------------------------------------------------
-- 24 验收指标
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_acceptance_metric;
CREATE TABLE poc_acceptance_metric (
  metric_id    VARCHAR(16) NOT NULL COMMENT '指标编号',
  domain       VARCHAR(32) DEFAULT NULL COMMENT '能力域',
  metric_name  VARCHAR(128) DEFAULT NULL COMMENT '指标名称',
  target_value VARCHAR(32) DEFAULT NULL COMMENT '目标值',
  actual_value VARCHAR(32) DEFAULT NULL COMMENT '实际值',
  pass_flag    VARCHAR(8)  DEFAULT NULL COMMENT '是否达标',
  remark       VARCHAR(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (metric_id)
) ENGINE=InnoDB COMMENT='POC 验收指标（模拟）';
