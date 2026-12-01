-- ============================================================================
-- 江淮汽车 尊界S800 车门拧紧工序 POC 演示库 — MySQL 建库建表脚本
-- 数据库：jac_poc_mes（MES 业务数据，utf8mb4 / InnoDB）
-- 说明：全部字段口径对齐样例数据集《20261112 尊界S800左前车门_Mo业务数据集.xlsx》，
--       并扩展为 4 门（LF/RF/LR/RR）3 产线（总装-车门线、焊装-车身线、涂装-面漆线）。
--       所有数据为模拟数据，仅用于 POC 功能演示。
-- ============================================================================

CREATE DATABASE IF NOT EXISTS jac_poc_mes
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE jac_poc_mes;

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 01 物料 BOM 与多级供货关系
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_material_bom;
CREATE TABLE mes_material_bom (
  id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  material_no   VARCHAR(32)  NOT NULL                COMMENT '物料号，如 BOM-LF-000',
  material_name VARCHAR(128) NOT NULL                COMMENT '物料名称',
  level_code    VARCHAR(8)   NOT NULL                COMMENT '层级：T1/T2/T3',
  parent_no     VARCHAR(32)  DEFAULT NULL            COMMENT '上级物料号（根节点为 NULL）',
  supplier_code VARCHAR(32)  DEFAULT NULL            COMMENT '供应商编码',
  supplier_name VARCHAR(128) DEFAULT NULL            COMMENT '供应商名称',
  usage_per_car DECIMAL(8,2) DEFAULT 1               COMMENT '单车用量',
  version       VARCHAR(16)  DEFAULT NULL            COMMENT 'BOM 版本',
  effective_date DATE        DEFAULT NULL            COMMENT '生效日期',
  PRIMARY KEY (id),
  UNIQUE KEY uk_material_no (material_no),
  KEY idx_parent (parent_no),
  KEY idx_supplier (supplier_code)
) ENGINE=InnoDB COMMENT='物料BOM与多级供货关系（模拟）';

-- ----------------------------------------------------------------------------
-- 02 供应商主数据
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier;
CREATE TABLE mes_supplier (
  id                  BIGINT       NOT NULL AUTO_INCREMENT,
  supplier_code       VARCHAR(32)  NOT NULL           COMMENT '供应商编码 SUP-Tx-NNN',
  supplier_name       VARCHAR(128) NOT NULL           COMMENT '供应商名称',
  short_name          VARCHAR(64)  DEFAULT NULL       COMMENT '简称（页面标签用）',
  level_code          VARCHAR(8)   NOT NULL           COMMENT '层级 T1/T2/T3',
  parent_supplier_code VARCHAR(32) DEFAULT NULL       COMMENT '上级供应商编码（T2/T3→T1 穿透依据）',
  supply_cat          VARCHAR(64)  DEFAULT NULL       COMMENT '供货类别',
  material_scope      VARCHAR(255) DEFAULT NULL       COMMENT '供货范围摘要',
  is_critical         TINYINT(1)   DEFAULT 0          COMMENT '是否关键件供应商（强制SPC监控）',
  location            VARCHAR(64)  DEFAULT NULL       COMMENT '所在地',
  region              VARCHAR(32)  DEFAULT NULL       COMMENT '大区（华东/华中…）',
  certification       VARCHAR(64)  DEFAULT NULL       COMMENT '体系认证',
  cert_no             VARCHAR(64)  DEFAULT NULL       COMMENT '认证证书编号',
  cert_expiry         DATE         DEFAULT NULL       COMMENT '认证到期日',
  access_status       VARCHAR(16)  DEFAULT '合格'      COMMENT '准入状态 合格/观察/暂停',
  access_level        VARCHAR(16)  DEFAULT NULL       COMMENT '准入级别 战略/优选/合格/观察/淘汰',
  annual_score        DECIMAL(5,1) DEFAULT NULL       COMMENT '上年度评分（基线，不参与本期加权）',
  audit_score         DECIMAL(5,1) DEFAULT NULL       COMMENT '最近一次审核得分',
  last_audit_date     DATE         DEFAULT NULL       COMMENT '最近审核日期',
  cooperation_years   DECIMAL(4,1) DEFAULT NULL       COMMENT '合作年限',
  employee_count      INT          DEFAULT NULL       COMMENT '员工人数',
  annual_capacity     VARCHAR(32)  DEFAULT NULL       COMMENT '年产能（描述性）',
  established_date    DATE         DEFAULT NULL       COMMENT '成立日期',
  payment_terms       VARCHAR(32)  DEFAULT NULL       COMMENT '账期',
  coop_status         VARCHAR(16)  DEFAULT '在供'      COMMENT '合作状态 在供/暂停/退出',
  credit_code         VARCHAR(32)  DEFAULT NULL       COMMENT '统一社会信用代码',
  contact             VARCHAR(32)  DEFAULT NULL       COMMENT '接口人',
  contact_phone       VARCHAR(32)  DEFAULT NULL       COMMENT '接口人电话',
  buyer               VARCHAR(32)  DEFAULT NULL       COMMENT '采购员（采购侧责任方）',
  sqe                 VARCHAR(32)  DEFAULT NULL       COMMENT 'SQE（质量侧责任方）',
  created_at          DATETIME     DEFAULT NULL       COMMENT '建档时间',
  updated_at          DATETIME     DEFAULT NULL       COMMENT '最后更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_supplier_code (supplier_code),
  KEY idx_parent_supplier (parent_supplier_code),
  KEY idx_level_status (level_code, coop_status)
) ENGINE=InnoDB COMMENT='供应商主数据（含T1/T2/T3层级，模拟）';

-- ----------------------------------------------------------------------------
-- 03 产线工位与设备台账
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_equipment;
CREATE TABLE mes_equipment (
  id               BIGINT       NOT NULL AUTO_INCREMENT,
  resource_code    VARCHAR(32)  NOT NULL              COMMENT '资源编号 ST-xx/TQ-xxx/WD-xxx/PT-xxx',
  resource_type    VARCHAR(16)  NOT NULL              COMMENT '类型：产线/工位/工具/设备',
  resource_name    VARCHAR(128) NOT NULL              COMMENT '名称',
  line_name        VARCHAR(64)  NOT NULL              COMMENT '所属产线',
  station_code     VARCHAR(32)  DEFAULT NULL          COMMENT '工位编码',
  model            VARCHAR(64)  DEFAULT NULL          COMMENT '型号',
  measure_range    VARCHAR(32)  DEFAULT NULL          COMMENT '量程',
  commission_date  DATE         DEFAULT NULL          COMMENT '投用日期',
  calib_cycle_days INT          DEFAULT NULL          COMMENT '标定周期(天)',
  last_calib_date  DATE         DEFAULT NULL          COMMENT '上次标定日期',
  status           VARCHAR(16)  DEFAULT '在用'         COMMENT '状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_resource_code (resource_code),
  KEY idx_line_station (line_name, station_code)
) ENGINE=InnoDB COMMENT='产线工位与设备台账（模拟）';

-- ----------------------------------------------------------------------------
-- 04 工艺路线与关键参数控制限（拧紧点）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_process_route;
CREATE TABLE mes_process_route (
  id               BIGINT       NOT NULL AUTO_INCREMENT,
  point_id         VARCHAR(16)  NOT NULL              COMMENT '拧紧点ID，如 LH-01',
  part_name        VARCHAR(64)  NOT NULL              COMMENT '部位',
  station_code     VARCHAR(32)  NOT NULL              COMMENT '工位编码',
  bolt_spec        VARCHAR(32)  DEFAULT NULL          COMMENT '螺栓规格',
  property_class   VARCHAR(16)  DEFAULT NULL          COMMENT '性能等级',
  strategy         VARCHAR(16)  DEFAULT NULL          COMMENT '拧紧策略 TC/TC+TA',
  target_torque    DECIMAL(8,2) NOT NULL              COMMENT '目标扭矩(N·m)',
  lower_torque     DECIMAL(8,2) NOT NULL              COMMENT '扭矩下限(N·m)',
  upper_torque     DECIMAL(8,2) NOT NULL              COMMENT '扭矩上限(N·m)',
  target_angle     DECIMAL(8,1) DEFAULT NULL          COMMENT '目标角度(°)',
  angle_tolerance  DECIMAL(8,1) DEFAULT NULL          COMMENT '角度公差(°)',
  tool_id          VARCHAR(16)  DEFAULT NULL          COMMENT '默认工具ID',
  criticality      VARCHAR(4)   DEFAULT 'B'           COMMENT '关键度 A/B/C',
  remark           VARCHAR(255) DEFAULT NULL          COMMENT '口径说明',
  PRIMARY KEY (id),
  UNIQUE KEY uk_point_id (point_id),
  KEY idx_station (station_code)
) ENGINE=InnoDB COMMENT='工艺路线与关键参数控制限（模拟值）';

-- ----------------------------------------------------------------------------
-- 05 生产工单
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_work_order;
CREATE TABLE mes_work_order (
  id           BIGINT      NOT NULL AUTO_INCREMENT,
  order_no     VARCHAR(32) NOT NULL                   COMMENT '工单号 WO-S800-MMDD',
  vehicle_model VARCHAR(32) DEFAULT 'S800'            COMMENT '车型',
  plan_date    DATE        NOT NULL                   COMMENT '计划生产日期',
  plan_qty     INT         NOT NULL                   COMMENT '计划台数',
  shift        VARCHAR(8)  DEFAULT NULL               COMMENT '班次 A/B',
  line_name    VARCHAR(64) DEFAULT '总装-车门线'        COMMENT '产线',
  status       VARCHAR(16) DEFAULT '已完成'            COMMENT '状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_order_shift (order_no, shift)
) ENGINE=InnoDB COMMENT='生产工单（模拟）';

-- ----------------------------------------------------------------------------
-- 06 车辆档案
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_vehicle;
CREATE TABLE mes_vehicle (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  vin            VARCHAR(32) NOT NULL                 COMMENT '车辆VIN',
  order_no       VARCHAR(32) NOT NULL                 COMMENT '工单号',
  vehicle_model  VARCHAR(32) DEFAULT 'S800'           COMMENT '车型',
  config_name    VARCHAR(64) DEFAULT NULL             COMMENT '配置',
  color          VARCHAR(32) DEFAULT NULL             COMMENT '颜色',
  produce_date   DATE        DEFAULT NULL             COMMENT '生产日期',
  shift          VARCHAR(8)  DEFAULT NULL             COMMENT '班次',
  lf_pass_time   DATETIME    DEFAULT NULL             COMMENT '左前门过站时间',
  vehicle_status VARCHAR(16) DEFAULT '已下线'          COMMENT '整车状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_vin (vin),
  KEY idx_order (order_no),
  KEY idx_date (produce_date)
) ENGINE=InnoDB COMMENT='车辆档案（模拟）';

-- ----------------------------------------------------------------------------
-- 07 拧紧结果记录（核心事实表，数据量最大）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_tightening_result;
CREATE TABLE mes_tightening_result (
  id             BIGINT       NOT NULL AUTO_INCREMENT,
  record_id      VARCHAR(16)  NOT NULL                COMMENT '记录ID R000001…',
  vin            VARCHAR(32)  NOT NULL                COMMENT '车辆VIN',
  order_no       VARCHAR(32)  NOT NULL                COMMENT '工单号',
  station_code   VARCHAR(32)  NOT NULL                COMMENT '工位',
  point_id       VARCHAR(16)  NOT NULL                COMMENT '拧紧点ID',
  part_name      VARCHAR(64)  DEFAULT NULL            COMMENT '部位',
  program_no     VARCHAR(32)  DEFAULT NULL            COMMENT '程序号',
  tool_id        VARCHAR(16)  NOT NULL                COMMENT '工具ID',
  ts             DATETIME     NOT NULL                COMMENT '时间戳',
  target_torque  DECIMAL(8,2) DEFAULT NULL            COMMENT '目标扭矩(N·m)',
  peak_torque    DECIMAL(8,2) DEFAULT NULL            COMMENT '峰值扭矩(N·m)',
  final_torque   DECIMAL(8,2) DEFAULT NULL            COMMENT '最终扭矩(N·m)',
  final_angle    DECIMAL(8,1) DEFAULT NULL            COMMENT '最终角度(°)',
  status_code    VARCHAR(8)   NOT NULL                COMMENT '状态码 OK/NOK',
  error_code     VARCHAR(16)  DEFAULT NULL            COMMENT '异常代码 E-LOW/E-HIGH/E-ANGLE/E-SLIP',
  tighten_seq    INT          DEFAULT 1               COMMENT '拧紧序号（返拧>1）',
  operator_id    VARCHAR(16)  DEFAULT NULL            COMMENT '操作员',
  shift          VARCHAR(8)   DEFAULT NULL            COMMENT '班次',
  curve_id       VARCHAR(32)  DEFAULT NULL            COMMENT '曲线ID',
  bolt_lot       VARCHAR(32)  DEFAULT NULL            COMMENT '螺栓批次',
  PRIMARY KEY (id),
  UNIQUE KEY uk_record_id (record_id),
  KEY idx_vin (vin),
  KEY idx_point_ts (point_id, ts),
  KEY idx_tool_ts (tool_id, ts),
  KEY idx_status (status_code),
  KEY idx_lot (bolt_lot)
) ENGINE=InnoDB COMMENT='拧紧结果记录（模拟）';

-- ----------------------------------------------------------------------------
-- 08 拧紧曲线特征（抽样留存 + 全部异常）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_curve_feature;
CREATE TABLE mes_curve_feature (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  curve_id       VARCHAR(32) NOT NULL                 COMMENT '曲线ID',
  record_id      VARCHAR(16) NOT NULL                 COMMENT '关联拧紧记录ID',
  sample_rate    INT         DEFAULT 100              COMMENT '采样率(Hz)',
  snug_torque    DECIMAL(8,2) DEFAULT NULL            COMMENT '贴合点扭矩(N·m)',
  peak_angle     DECIMAL(8,1) DEFAULT NULL            COMMENT '峰值角度(°)',
  yield_flag     VARCHAR(4)  DEFAULT 'N'              COMMENT '屈服标识',
  duration_ms    INT         DEFAULT NULL             COMMENT '拧紧时长(ms)',
  scatter_6sigma DECIMAL(8,3) DEFAULT NULL            COMMENT '6σ散布估计(%)',
  judge_result   VARCHAR(16) DEFAULT '正常'            COMMENT '判定 正常/异常类型',
  PRIMARY KEY (id),
  UNIQUE KEY uk_curve_id (curve_id),
  KEY idx_record (record_id)
) ENGINE=InnoDB COMMENT='拧紧曲线特征（模拟）';

-- ----------------------------------------------------------------------------
-- 09 缺陷与质量事件
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_defect_event;
CREATE TABLE mes_defect_event (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  event_id      VARCHAR(16) NOT NULL                  COMMENT '事件ID QE…',
  vin           VARCHAR(32) DEFAULT NULL              COMMENT '车辆VIN',
  station_code  VARCHAR(32) DEFAULT NULL              COMMENT '工位',
  defect_part   VARCHAR(64) DEFAULT NULL              COMMENT '缺陷部位',
  defect_particle VARCHAR(64) DEFAULT NULL            COMMENT '缺陷部件',
  defect_code   VARCHAR(16) DEFAULT NULL              COMMENT '缺陷代码',
  defect_desc   VARCHAR(255) DEFAULT NULL             COMMENT '缺陷描述',
  detect_method VARCHAR(32) DEFAULT NULL              COMMENT '发现方式',
  severity      VARCHAR(16) DEFAULT NULL              COMMENT '严重度 轻微/一般/严重',
  detect_time   DATETIME    DEFAULT NULL              COMMENT '检出时间',
  disposition   VARCHAR(32) DEFAULT NULL              COMMENT '处置',
  rework_order  VARCHAR(16) DEFAULT NULL              COMMENT '返修工单号',
  status        VARCHAR(16) DEFAULT '已关闭'           COMMENT '状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_event_id (event_id),
  KEY idx_vin (vin)
) ENGINE=InnoDB COMMENT='缺陷与质量事件（模拟）';

-- ----------------------------------------------------------------------------
-- 10 SPC/CPK 判异事件
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_spc_event;
CREATE TABLE mes_spc_event (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  spc_id        VARCHAR(16) NOT NULL                  COMMENT '判异ID SPC-…',
  point_id      VARCHAR(16) NOT NULL                  COMMENT '拧紧点ID',
  monitor_param VARCHAR(32) DEFAULT '最终扭矩'          COMMENT '监控参数',
  chart_type    VARCHAR(16) DEFAULT 'I-MR'            COMMENT '控制图类型',
  rule_name     VARCHAR(64) DEFAULT NULL              COMMENT '判异规则',
  trigger_time  DATETIME    DEFAULT NULL              COMMENT '触发时间',
  actual_value  DECIMAL(10,3) DEFAULT NULL            COMMENT '实测值',
  lcl           DECIMAL(10,3) DEFAULT NULL            COMMENT '控制下限',
  cl            DECIMAL(10,3) DEFAULT NULL            COMMENT '中心线',
  ucl           DECIMAL(10,3) DEFAULT NULL           COMMENT '控制上限',
  alarm_level   VARCHAR(16) DEFAULT NULL              COMMENT '告警级别 预警/判异/红灯',
  vin           VARCHAR(32) DEFAULT NULL              COMMENT '关联VIN',
  disposition   VARCHAR(255) DEFAULT NULL             COMMENT '处置',
  PRIMARY KEY (id),
  UNIQUE KEY uk_spc_id (spc_id),
  KEY idx_point_time (point_id, trigger_time)
) ENGINE=InnoDB COMMENT='SPC/CPK判异事件（三级告警，模拟）';

-- ----------------------------------------------------------------------------
-- 11 供应商质量画像与风险分级（快照）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_profile;
CREATE TABLE mes_supplier_profile (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  supplier_code  VARCHAR(32) NOT NULL,
  supplier_name  VARCHAR(128) DEFAULT NULL,
  level_code     VARCHAR(8)  DEFAULT NULL,
  abnormal_freq  INT         DEFAULT 0                COMMENT '异常频次',
  spc_rel_count  INT         DEFAULT 0                COMMENT '关联判异次数',
  vin_count      INT         DEFAULT 0                COMMENT '涉及VIN数',
  unplanned_stop_min INT     DEFAULT 0                COMMENT '非计划停机(分钟)',
  rpn_avg        DECIMAL(8,2) DEFAULT NULL            COMMENT 'RPN均值',
  quality_score  DECIMAL(5,1) DEFAULT NULL            COMMENT '质量评分',
  risk_level     VARCHAR(8)  DEFAULT NULL             COMMENT '风险等级 低/中/高',
  snapshot_date  DATE        DEFAULT NULL             COMMENT '画像日期',
  PRIMARY KEY (id),
  KEY idx_supplier_date (supplier_code, snapshot_date)
) ENGINE=InnoDB COMMENT='供应商质量画像与风险分级（模拟）';

-- ----------------------------------------------------------------------------
-- 12 设备健康度与预测性维护（每日快照）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_equipment_health;
CREATE TABLE mes_equipment_health (
  id              BIGINT      NOT NULL AUTO_INCREMENT,
  equipment_id    VARCHAR(16) NOT NULL                COMMENT '设备ID',
  health_score    DECIMAL(5,1) DEFAULT NULL           COMMENT '健康度评分 0-100',
  degrade_metric  VARCHAR(64) DEFAULT NULL            COMMENT '退化指标',
  current_value   DECIMAL(10,3) DEFAULT NULL          COMMENT '当前值',
  threshold_value DECIMAL(10,3) DEFAULT NULL          COMMENT '阈值',
  failure_window  VARCHAR(64) DEFAULT NULL            COMMENT '预计故障窗口',
  maintain_window VARCHAR(64) DEFAULT NULL            COMMENT '建议维护窗口',
  root_cause_cat  VARCHAR(32) DEFAULT NULL            COMMENT '停机根因分类',
  confidence      DECIMAL(4,2) DEFAULT NULL           COMMENT '置信度',
  snapshot_date   DATE        DEFAULT NULL            COMMENT '快照日期',
  PRIMARY KEY (id),
  KEY idx_equipment_date (equipment_id, snapshot_date)
) ENGINE=InnoDB COMMENT='设备健康度与预测性维护建议（模拟）';

-- ----------------------------------------------------------------------------
-- 13 全链路双向追溯
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_trace_link;
CREATE TABLE mes_trace_link (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  trace_id      VARCHAR(16) NOT NULL                  COMMENT '追溯ID TR-…',
  direction     VARCHAR(8)  DEFAULT NULL              COMMENT '方向 正向/反向',
  trace_start   VARCHAR(128) DEFAULT NULL             COMMENT '追溯起点',
  part_name     VARCHAR(64) DEFAULT NULL              COMMENT '零部件',
  material_lot  VARCHAR(32) DEFAULT NULL              COMMENT '物料批次',
  t1_supplier   VARCHAR(128) DEFAULT NULL             COMMENT 'T1供应商',
  t2_supplier   VARCHAR(128) DEFAULT NULL             COMMENT 'T2供应商',
  t3_supplier   VARCHAR(128) DEFAULT NULL             COMMENT 'T3供应商',
  rel_equipment VARCHAR(16) DEFAULT NULL              COMMENT '关联设备',
  rel_abnormal  VARCHAR(255) DEFAULT NULL             COMMENT '关联参数异常',
  conclusion    VARCHAR(512) DEFAULT NULL             COMMENT '结论',
  status        VARCHAR(16) DEFAULT '已确认'           COMMENT '状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_trace_id (trace_id)
) ENGINE=InnoDB COMMENT='全链路双向追溯（模拟）';

-- ----------------------------------------------------------------------------
-- 14 协同整改闭环工单
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_rectify_order;
CREATE TABLE mes_rectify_order (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  rw_no         VARCHAR(16) NOT NULL                  COMMENT '工单号 RW…',
  source        VARCHAR(32) DEFAULT NULL              COMMENT '来源 SPC判异/缺陷/巡检/供应商',
  problem_desc  VARCHAR(512) DEFAULT NULL             COMMENT '问题描述',
  resp_dept     VARCHAR(32) DEFAULT NULL              COMMENT '责任部门',
  resp_person   VARCHAR(32) DEFAULT NULL              COMMENT '责任人',
  supplier_code VARCHAR(32) DEFAULT NULL              COMMENT '责任供应商（供应商整改时填）',
  owner_type    VARCHAR(8)  DEFAULT '内部'             COMMENT '责任方 内部/供应商',
  d8_stage      VARCHAR(4)  DEFAULT NULL              COMMENT '8D 当前阶段 D1-D8',
  d8_due        DATE        DEFAULT NULL              COMMENT '8D 计划完成日',
  create_time   DATETIME    DEFAULT NULL              COMMENT '创建时间',
  measure       VARCHAR(512) DEFAULT NULL             COMMENT '整改措施',
  plan_finish   DATE        DEFAULT NULL              COMMENT '计划完成',
  actual_finish DATE        DEFAULT NULL              COMMENT '实际完成',
  status        VARCHAR(16) DEFAULT '已闭环'           COMMENT '状态',
  verify_result VARCHAR(512) DEFAULT NULL             COMMENT '验证结果',
  feedback_kb   VARCHAR(4)  DEFAULT '是'              COMMENT '是否回流知识库',
  PRIMARY KEY (id),
  UNIQUE KEY uk_rw_no (rw_no),
  KEY idx_supplier (supplier_code),
  KEY idx_status_due (status, d8_due)
) ENGINE=InnoDB COMMENT='协同整改闭环工单（模拟）';

-- ----------------------------------------------------------------------------
-- 15 PFMEA 本体知识库·失效模式
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_fmea_failure_mode;
CREATE TABLE mes_fmea_failure_mode (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  fm_id         VARCHAR(16) NOT NULL                  COMMENT '失效模式ID FM-…',
  process_name  VARCHAR(64) DEFAULT NULL              COMMENT '工序',
  equipment_id  VARCHAR(16) DEFAULT NULL              COMMENT '设备',
  failure_mode  VARCHAR(128) DEFAULT NULL             COMMENT '失效模式',
  failure_cause VARCHAR(512) DEFAULT NULL             COMMENT '失效原因',
  dim_category  VARCHAR(16) DEFAULT NULL              COMMENT '四维分类 参数层/硬件层/工况层/运维层',
  effect        VARCHAR(512) DEFAULT NULL             COMMENT '失效后果',
  severity_s    INT         DEFAULT NULL              COMMENT '严重度S',
  occurrence_o  INT         DEFAULT NULL              COMMENT '频度O',
  detection_d   INT         DEFAULT NULL              COMMENT '探测度D',
  rpn           INT         DEFAULT NULL              COMMENT 'RPN',
  detect_method VARCHAR(255) DEFAULT NULL             COMMENT '检测方法',
  control_measure VARCHAR(512) DEFAULT NULL           COMMENT '控制措施',
  history_freq  INT         DEFAULT 0                 COMMENT '历史频次',
  PRIMARY KEY (id),
  UNIQUE KEY uk_fm_id (fm_id)
) ENGINE=InnoDB COMMENT='PFMEA本体知识库·失效模式（模拟）';

-- ----------------------------------------------------------------------------
-- 16 IQC 来料检验记录
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_iqc_inspection;
CREATE TABLE mes_iqc_inspection (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  inspect_no    VARCHAR(16) NOT NULL                  COMMENT '检验单号 IQC-…',
  supplier_code VARCHAR(32) DEFAULT NULL              COMMENT '供应商编码（批次质量统计主键）',
  material_no   VARCHAR(32) DEFAULT NULL              COMMENT '物料号',
  material_name VARCHAR(128) DEFAULT NULL             COMMENT '物料名称',
  batch_no      VARCHAR(32) DEFAULT NULL              COMMENT '批次',
  supplier_name VARCHAR(128) DEFAULT NULL             COMMENT '供应商',
  inspect_item  VARCHAR(64) DEFAULT NULL              COMMENT '检验项',
  inspect_type  VARCHAR(16) DEFAULT '来料'            COMMENT '检验类型 来料/首件/复检/加严',
  lot_size      INT         DEFAULT NULL              COMMENT '批量（p 图的 n）',
  sample_size   INT         DEFAULT NULL              COMMENT '抽样数',
  defect_qty    INT         DEFAULT 0                 COMMENT '不合格数',
  defect_level  VARCHAR(8)  DEFAULT NULL              COMMENT '最高缺陷等级 致命/严重/轻微',
  aql           VARCHAR(16) DEFAULT NULL              COMMENT '抽样标准，如 GB/T 2828.1 AQL1.0',
  standard_val  VARCHAR(32) DEFAULT NULL              COMMENT '标准值',
  lower_limit   VARCHAR(32) DEFAULT NULL              COMMENT '下限',
  upper_limit   VARCHAR(32) DEFAULT NULL              COMMENT '上限',
  actual_val    VARCHAR(32) DEFAULT NULL              COMMENT '实测值',
  judge_result  VARCHAR(8)  DEFAULT NULL              COMMENT '判定 合格/不合格',
  disposition   VARCHAR(16) DEFAULT NULL              COMMENT '处置 接收/让步接收/退货/挑选',
  repeat_flag   TINYINT(1)  DEFAULT 0                 COMMENT '是否重复不合格',
  inspector     VARCHAR(32) DEFAULT NULL              COMMENT '检验员',
  inspect_date  DATE        DEFAULT NULL              COMMENT '检验日期',
  PRIMARY KEY (id),
  UNIQUE KEY uk_inspect_no (inspect_no),
  KEY idx_batch (batch_no),
  KEY idx_supplier_date (supplier_code, inspect_date),
  KEY idx_supplier_item (supplier_code, inspect_item)
) ENGINE=InnoDB COMMENT='IQC来料检验记录（模拟）';

-- ----------------------------------------------------------------------------
-- 16B 供应商供货物料关系（供应商 × 物料，替代 BOM 单边关联）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_material;
CREATE TABLE mes_supplier_material (
  id              BIGINT      NOT NULL AUTO_INCREMENT,
  supplier_code   VARCHAR(32) NOT NULL                COMMENT '供应商编码',
  material_no     VARCHAR(32) NOT NULL                COMMENT '物料号',
  material_name   VARCHAR(128) DEFAULT NULL           COMMENT '物料名称',
  part_category   VARCHAR(64) DEFAULT NULL            COMMENT '零件类别',
  criticality     VARCHAR(2)  DEFAULT 'B'             COMMENT '关键度 A/B/C',
  parent_material_no VARCHAR(32) DEFAULT NULL         COMMENT '上级物料号',
  share_pct       DECIMAL(5,1) DEFAULT NULL           COMMENT '供货份额 %',
  annual_usage_qty BIGINT     DEFAULT NULL            COMMENT '年用量',
  spec_no         VARCHAR(64) DEFAULT NULL            COMMENT '图号/规格号',
  drawing_no      VARCHAR(64) DEFAULT NULL            COMMENT '图纸号',
  is_dual_source  TINYINT(1)  DEFAULT 0               COMMENT '是否双源供货',
  sop_date        DATE        DEFAULT NULL            COMMENT '量产起始日',
  eop_date        DATE        DEFAULT NULL            COMMENT '量产结束日',
  PRIMARY KEY (id),
  UNIQUE KEY uk_supplier_material (supplier_code, material_no),
  KEY idx_material (material_no),
  KEY idx_criticality (criticality)
) ENGINE=InnoDB COMMENT='供应商供货物料关系（模拟）';

-- ----------------------------------------------------------------------------
-- 16C 供应商过程特性规格（SPC 的规格限来源，工艺给定）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_metric_spec;
CREATE TABLE mes_supplier_metric_spec (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  material_no    VARCHAR(32) NOT NULL                 COMMENT '物料号',
  metric_code    VARCHAR(32) NOT NULL                 COMMENT '特性编码，如 FRICTION',
  metric_name    VARCHAR(64) NOT NULL                 COMMENT '特性名称',
  unit           VARCHAR(16) DEFAULT NULL             COMMENT '单位',
  chart_type     VARCHAR(16) DEFAULT 'I-MR'           COMMENT 'I-MR/XBAR-R/P/U',
  lsl            DECIMAL(12,4) DEFAULT NULL           COMMENT '规格下限',
  usl            DECIMAL(12,4) DEFAULT NULL           COMMENT '规格上限',
  target         DECIMAL(12,4) DEFAULT NULL           COMMENT '目标值',
  criticality    VARCHAR(2)  DEFAULT 'B'              COMMENT '关键度 A/B/C',
  subgroup_n     INT         DEFAULT 1                COMMENT '子组大小',
  sampling_freq  VARCHAR(32) DEFAULT NULL             COMMENT '抽样频次描述',
  valid_from     DATE        DEFAULT NULL,
  valid_to       DATE        DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_material_metric (material_no, metric_code),
  KEY idx_metric (metric_code)
) ENGINE=InnoDB COMMENT='供应商过程特性规格（SPC规格限来源，模拟）';

-- ----------------------------------------------------------------------------
-- 16D 供应商过程实测值（控制图原始点，不做预聚合）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_process_sample;
CREATE TABLE mes_supplier_process_sample (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  sample_id     VARCHAR(24) NOT NULL                  COMMENT '样本编号 SPS-…',
  supplier_code VARCHAR(32) NOT NULL                  COMMENT '供应商编码',
  material_no   VARCHAR(32) DEFAULT NULL              COMMENT '物料号',
  batch_no      VARCHAR(32) DEFAULT NULL              COMMENT '批次',
  metric_code   VARCHAR(32) NOT NULL                  COMMENT '特性编码',
  subgroup_no   INT         DEFAULT 1                 COMMENT '子组序号',
  sample_seq    INT         DEFAULT 1                 COMMENT '子组内序号',
  sample_value  DECIMAL(12,4) NOT NULL                COMMENT '实测值',
  measured_at   DATETIME    NOT NULL                  COMMENT '测量时间',
  equipment_id  VARCHAR(16) DEFAULT NULL              COMMENT '测量设备',
  operator      VARCHAR(32) DEFAULT NULL              COMMENT '测量人',
  remark        VARCHAR(255) DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sample_id (sample_id),
  KEY idx_supplier_metric_time (supplier_code, metric_code, measured_at),
  KEY idx_batch (batch_no)
) ENGINE=InnoDB COMMENT='供应商过程实测值（控制图原始点，模拟）';

-- ----------------------------------------------------------------------------
-- 16E 供应商交付记录（OTD / 缺件 / 运费）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_delivery;
CREATE TABLE mes_supplier_delivery (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  delivery_no    VARCHAR(24) NOT NULL                 COMMENT '送货单号 DLV-…',
  supplier_code  VARCHAR(32) NOT NULL                 COMMENT '供应商编码',
  material_no    VARCHAR(32) DEFAULT NULL             COMMENT '物料号',
  batch_no       VARCHAR(32) DEFAULT NULL             COMMENT '批次',
  order_no       VARCHAR(24) DEFAULT NULL             COMMENT '采购订单号',
  order_qty      INT         DEFAULT NULL             COMMENT '订单数量',
  received_qty   INT         DEFAULT NULL             COMMENT '实收数量',
  promised_date  DATE        DEFAULT NULL             COMMENT '承诺到货日',
  actual_date    DATE        DEFAULT NULL             COMMENT '实际到货日',
  delay_days     INT         DEFAULT 0                COMMENT '延迟天数（提前为负）',
  shortage_qty   INT         DEFAULT 0                COMMENT '缺件数量',
  transport_mode VARCHAR(16) DEFAULT NULL             COMMENT '运输方式',
  premium_freight DECIMAL(10,2) DEFAULT 0             COMMENT '加急运费（元）',
  status         VARCHAR(16) DEFAULT '已收货'          COMMENT '状态',
  PRIMARY KEY (id),
  UNIQUE KEY uk_delivery_no (delivery_no),
  KEY idx_supplier_date (supplier_code, actual_date),
  KEY idx_batch (batch_no)
) ENGINE=InnoDB COMMENT='供应商交付记录（模拟）';

-- ----------------------------------------------------------------------------
-- 16F 供应商体系/过程审核记录（体系维度依据）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS mes_supplier_audit;
CREATE TABLE mes_supplier_audit (
  id             BIGINT      NOT NULL AUTO_INCREMENT,
  audit_id       VARCHAR(24) NOT NULL                 COMMENT '审核单号 AUD-…',
  supplier_code  VARCHAR(32) NOT NULL                 COMMENT '供应商编码',
  audit_type     VARCHAR(16) DEFAULT NULL             COMMENT '体系/过程/产品/飞行检查',
  audit_standard VARCHAR(32) DEFAULT NULL             COMMENT 'IATF16949/VDA6.3/ISO9001',
  audit_date     DATE        DEFAULT NULL             COMMENT '审核日期',
  auditor        VARCHAR(32) DEFAULT NULL             COMMENT '审核员',
  score          DECIMAL(5,1) DEFAULT NULL            COMMENT '审核得分',
  grade          VARCHAR(4)  DEFAULT NULL             COMMENT '审核等级 A/B/C',
  major_nc       INT         DEFAULT 0                COMMENT '重大不符合项数',
  minor_nc       INT         DEFAULT 0                COMMENT '一般不符合项数',
  finding_desc   VARCHAR(512) DEFAULT NULL            COMMENT '主要发现',
  conclusion     VARCHAR(16) DEFAULT NULL             COMMENT '通过/有条件通过/不通过',
  corrective_due DATE        DEFAULT NULL             COMMENT '纠正措施到期日',
  PRIMARY KEY (id),
  UNIQUE KEY uk_audit_id (audit_id),
  KEY idx_supplier_date (supplier_code, audit_date)
) ENGINE=InnoDB COMMENT='供应商体系/过程审核记录（模拟）';

-- ----------------------------------------------------------------------------
-- 17 POC 测试用例
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_test_case;
CREATE TABLE poc_test_case (
  id           BIGINT      NOT NULL AUTO_INCREMENT,
  case_id      VARCHAR(16) NOT NULL                   COMMENT '用例ID TC-…',
  domain       VARCHAR(64) DEFAULT NULL               COMMENT '功能域',
  scenario     VARCHAR(255) DEFAULT NULL              COMMENT '测试场景',
  input_action VARCHAR(512) DEFAULT NULL              COMMENT '输入/操作',
  expected     VARCHAR(512) DEFAULT NULL              COMMENT '预期结果',
  criteria     VARCHAR(512) DEFAULT NULL              COMMENT '判定标准',
  rel_tables   VARCHAR(64) DEFAULT NULL               COMMENT '关联数据表',
  priority     VARCHAR(8)  DEFAULT 'P1'               COMMENT '优先级',
  PRIMARY KEY (id),
  UNIQUE KEY uk_case_id (case_id)
) ENGINE=InnoDB COMMENT='POC测试用例';

-- ----------------------------------------------------------------------------
-- 18 POC 真值标注（根因命中率/判异准确率计算依据）
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_ground_truth;
CREATE TABLE poc_ground_truth (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  gt_id         VARCHAR(16) NOT NULL                  COMMENT '标注ID GT-…',
  rel_record    VARCHAR(255) DEFAULT NULL             COMMENT '关联记录/事件',
  abnormal_desc VARCHAR(512) DEFAULT NULL             COMMENT '异常现象',
  truth_dim     VARCHAR(16) DEFAULT NULL              COMMENT '真值维度 参数层/硬件层/工况层/运维层',
  truth_cause   VARCHAR(512) DEFAULT NULL             COMMENT '真值根因',
  resp_supplier VARCHAR(128) DEFAULT NULL             COMMENT '责任供应商/部门',
  level_code    VARCHAR(16) DEFAULT NULL              COMMENT '层级 T1/T2/T3/本厂',
  certainty     VARCHAR(8)  DEFAULT '100%'            COMMENT '确定性',
  evidence      VARCHAR(512) DEFAULT NULL             COMMENT '标注依据',
  PRIMARY KEY (id),
  UNIQUE KEY uk_gt_id (gt_id)
) ENGINE=InnoDB COMMENT='POC真值标注（模拟）';

-- ----------------------------------------------------------------------------
-- 19 POC 验收指标与模拟实测
-- ----------------------------------------------------------------------------
DROP TABLE IF EXISTS poc_acceptance_metric;
CREATE TABLE poc_acceptance_metric (
  id           BIGINT      NOT NULL AUTO_INCREMENT,
  metric_id    VARCHAR(16) NOT NULL                   COMMENT '指标ID AC-…',
  domain       VARCHAR(64) DEFAULT NULL               COMMENT '功能域',
  metric_name  VARCHAR(128) DEFAULT NULL              COMMENT '指标名称',
  target_value VARCHAR(64) DEFAULT NULL               COMMENT '目标值',
  actual_value VARCHAR(64) DEFAULT NULL               COMMENT '模拟实测值',
  pass_flag    VARCHAR(8)  DEFAULT NULL               COMMENT '是否达标',
  remark       VARCHAR(512) DEFAULT NULL              COMMENT '备注',
  PRIMARY KEY (id),
  UNIQUE KEY uk_metric_id (metric_id)
) ENGINE=InnoDB COMMENT='POC验收指标与模拟实测';

-- ============================================================================
-- 建表完成。数据灌入见 sql/02_mysql_load.sql（由 generate_data.py 自动生成）。
-- ============================================================================
