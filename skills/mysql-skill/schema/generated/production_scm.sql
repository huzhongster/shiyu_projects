-- 生成物：production_scm 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: production_scm/models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== prod_order ====
CREATE TABLE IF NOT EXISTS prod_order (
    id               BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '工单ID',
    order_no         VARCHAR(64)  NOT NULL COMMENT '工单号（唯一）',
    source_order_id  VARCHAR(64)  DEFAULT NULL COMMENT '来源销售订单号（aps_sales_orders.订单编号，MRP 握手点）',
    product_category VARCHAR(128) DEFAULT NULL COMMENT '产品品类（如 主驾驶座椅-真皮-带电动按摩）',
    product_code     VARCHAR(64)  DEFAULT NULL COMMENT '产品SKU',
    qty              INT          NOT NULL DEFAULT 0 COMMENT '计划数量',
    actual_qty       INT          NOT NULL DEFAULT 0 COMMENT '实际完成数量',
    line_id          VARCHAR(32)  DEFAULT NULL COMMENT '产线ID（seat_rail / seat_line）',
    priority         VARCHAR(16)  NOT NULL DEFAULT 'normal' COMMENT '优先级：urgent/normal/low',
    plan_start       DATETIME     DEFAULT NULL COMMENT '计划开始时间',
    plan_end         DATETIME     DEFAULT NULL COMMENT '计划结束时间',
    status           VARCHAR(24)  NOT NULL DEFAULT 'planned'
                          COMMENT '状态：planned/released/in_progress/completed/cancelled',
    remark           VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                          ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_order_no (order_no),
    KEY idx_status (status),
    KEY idx_line (line_id),
    KEY idx_plan (plan_start, plan_end)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='生产工单表（需求预测→MRP-lite→工单，与销售订单握手）';

-- ==== prod_schedule ====
CREATE TABLE IF NOT EXISTS prod_schedule (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '排程ID',
    order_no     VARCHAR(64)  NOT NULL COMMENT '工单号（关联 prod_order.order_no）',
    station      VARCHAR(32)  NOT NULL COMMENT '工序/工位（ST00-ST90 / FS01-FS11）',
    seq          INT          NOT NULL DEFAULT 0 COMMENT '工序顺序',
    plan_qty     INT          NOT NULL DEFAULT 0 COMMENT '计划数量',
    actual_qty   INT          NOT NULL DEFAULT 0 COMMENT '实际完成数量',
    plan_start   DATETIME     DEFAULT NULL COMMENT '计划开始',
    plan_end     DATETIME     DEFAULT NULL COMMENT '计划结束',
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    KEY idx_order (order_no, seq),
    KEY idx_station (station)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='工序排程表（工单×工位计划与实际进度）';

-- ==== employee ====
CREATE TABLE IF NOT EXISTS employee (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '人员ID',
    emp_no       VARCHAR(32)  NOT NULL COMMENT '工号（唯一）',
    name         VARCHAR(64)  NOT NULL COMMENT '姓名',
    team         VARCHAR(32)  DEFAULT NULL COMMENT '班组（如 A班/B班）',
    skill_cert   VARCHAR(128) DEFAULT NULL COMMENT '技能证书（焊工证/电工证/检验员等，逗号分隔）',
    position     VARCHAR(64)  DEFAULT NULL COMMENT '岗位（操作员/班组长/质检员/设备员）',
    phone        VARCHAR(32)  DEFAULT NULL COMMENT '联系电话',
    is_active    TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否在职',
    remark       VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                      ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_emp_no (emp_no),
    KEY idx_team (team),
    KEY idx_active (is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='人员主数据表（工号/班组/技能证书）';

-- ==== shift_roster ====
CREATE TABLE IF NOT EXISTS shift_roster (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '排班ID',
    shift_date   DATE         NOT NULL COMMENT '班次日期',
    shift        VARCHAR(8)   NOT NULL DEFAULT 'A' COMMENT '班次：A=白班 B=夜班',
    team         VARCHAR(32)  DEFAULT NULL COMMENT '班组',
    line_id      VARCHAR(32)  DEFAULT NULL COMMENT '产线ID',
    emp_no       VARCHAR(32)  NOT NULL COMMENT '工号（关联 employee.emp_no）',
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    KEY idx_date_line (shift_date, line_id, shift),
    KEY idx_emp (emp_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='班组排班表（日期×班次×产线×人员）';

-- ==== equip_maintain ====
CREATE TABLE IF NOT EXISTS equip_maintain (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '保养记录ID',
    equip_code     VARCHAR(32)  NOT NULL COMMENT '设备编号（EQ-R10 / EQ01 等）',
    maintain_type  VARCHAR(16)  NOT NULL DEFAULT '保养'
                        COMMENT '类型：保养/维修/点检',
    plan_date      DATE         NOT NULL COMMENT '计划日期',
    done_date      DATE         DEFAULT NULL COMMENT '完成日期',
    parts_cost     DECIMAL(12,2) DEFAULT 0 COMMENT '备件费用（元）',
    content        VARCHAR(255) DEFAULT NULL COMMENT '保养/维修内容',
    status         VARCHAR(16)  NOT NULL DEFAULT 'planned'
                        COMMENT '状态：planned/done/overdue/cancelled',
    operator       VARCHAR(64)  DEFAULT NULL COMMENT '执行人',
    remark         VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                        ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    KEY idx_equip (equip_code, plan_date),
    KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='设备保养/维修计划与执行记录表';

-- ==== ecn_change ====
CREATE TABLE IF NOT EXISTS ecn_change (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '变更单ID',
    ecn_no         VARCHAR(64)  NOT NULL COMMENT '变更单号（唯一）',
    ecn_type       VARCHAR(16)  NOT NULL COMMENT '变更类型：工艺/设计/物料',
    affected_model VARCHAR(128) DEFAULT NULL COMMENT '受影响产品型号/SKU',
    title          VARCHAR(255) DEFAULT NULL COMMENT '变更标题',
    reason         VARCHAR(255) DEFAULT NULL COMMENT '变更原因',
    status         VARCHAR(24)  NOT NULL DEFAULT 'draft'
                        COMMENT '状态：draft/review/approved/rejected/implemented',
    approved_by    VARCHAR(64)  DEFAULT NULL COMMENT '批准人',
    effective_date DATE         DEFAULT NULL COMMENT '生效日期',
    created_by     VARCHAR(64)  DEFAULT NULL COMMENT '发起人',
    created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                        ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_ecn_no (ecn_no),
    KEY idx_status (status),
    KEY idx_type (ecn_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='工程变更单表（ECN，生产与质量共享节点★）';

-- ==== ecn_impact ====
CREATE TABLE IF NOT EXISTS ecn_impact (
    id         BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '影响面ID',
    ecn_no     VARCHAR(64)  NOT NULL COMMENT '变更单号（关联 ecn_change.ecn_no）',
    domain     VARCHAR(16)  NOT NULL COMMENT '影响域：生产/质量/供应链',
    ref_table  VARCHAR(64)  DEFAULT NULL COMMENT '受影响表（如 device_parameter_specifications / aps_bom）',
    ref_id     VARCHAR(64)  DEFAULT NULL COMMENT '受影响记录ID/编号',
    impact_desc VARCHAR(255) DEFAULT NULL COMMENT '影响描述',
    created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    KEY idx_ecn (ecn_no),
    KEY idx_domain (domain)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='工程变更影响面表（三域通过 domain 共享引用★）';

-- ==== purchase_order ====
CREATE TABLE IF NOT EXISTS purchase_order (
    id               BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '采购单ID',
    po_number        VARCHAR(64)  NOT NULL COMMENT '采购单号（唯一）',
    material_code    VARCHAR(64)  DEFAULT NULL COMMENT '物料编码',
    material_name    VARCHAR(128) DEFAULT NULL COMMENT '物料名称',
    supplier         VARCHAR(64)  DEFAULT NULL COMMENT '供应商名称',
    order_qty        DECIMAL(14,2) DEFAULT 0 COMMENT '采购数量',
    received_qty     DECIMAL(14,2) DEFAULT 0 COMMENT '已到货数量',
    unit_price       DECIMAL(12,2) DEFAULT 0 COMMENT '单价（元）',
    order_date       DATE         DEFAULT NULL COMMENT '下单日期',
    expected_arrival DATE         DEFAULT NULL COMMENT '预计到货日期',
    actual_arrival   DATE         DEFAULT NULL COMMENT '实际到货日期',
    related_order_no VARCHAR(64)  DEFAULT NULL COMMENT '关联销售订单号（需求驱动）',
    status           VARCHAR(16)  NOT NULL DEFAULT 'draft'
                          COMMENT '状态：draft/issued/in_transit/received/cancelled',
    remark           VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at       TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                          ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_po_no (po_number),
    KEY idx_status (status),
    KEY idx_arrival (expected_arrival),
    KEY idx_supplier (supplier)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='采购单表（采购管理子节点）';

-- ==== supplier ====
CREATE TABLE IF NOT EXISTS supplier (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '供应商ID',
    supplier_code VARCHAR(32)  NOT NULL COMMENT '供应商编码（唯一）',
    name          VARCHAR(128) NOT NULL COMMENT '供应商名称',
    category      VARCHAR(64)  DEFAULT NULL COMMENT '供货品类（钢卷/紧固件/线束/外协加工等）',
    contact       VARCHAR(64)  DEFAULT NULL COMMENT '联系人',
    phone         VARCHAR(32)  DEFAULT NULL COMMENT '联系电话',
    address       VARCHAR(255) DEFAULT NULL COMMENT '地址',
    is_active     TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否合作中',
    remark        VARCHAR(255) DEFAULT NULL COMMENT '备注',
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
                       ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_supplier_code (supplier_code),
    KEY idx_active (is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='供应商主数据表（供应商管理子节点）';

-- ==== supplier_score ====
CREATE TABLE IF NOT EXISTS supplier_score (
    id             BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '评分ID',
    supplier_code  VARCHAR(32)  NOT NULL COMMENT '供应商编码（关联 supplier.supplier_code）',
    score_period   VARCHAR(16)  NOT NULL DEFAULT 'monthly' COMMENT '评分周期：monthly/quarterly',
    period_label   VARCHAR(16)  DEFAULT NULL COMMENT '周期标签（如 2026-08）',
    quality_score  DECIMAL(5,2) DEFAULT NULL COMMENT '质量得分（IQC 合格率×100）',
    delivery_score DECIMAL(5,2) DEFAULT NULL COMMENT '交付得分（准时交付率×100）',
    total_score    DECIMAL(5,2) DEFAULT NULL COMMENT '综合得分（加权）',
    level          VARCHAR(8)   DEFAULT NULL COMMENT '等级：A/B/C/D',
    evaluated_at   DATETIME     NOT NULL COMMENT '评估时间',
    remark         VARCHAR(255) DEFAULT NULL COMMENT '备注',
    KEY idx_supplier_period (supplier_code, period_label),
    KEY idx_level (level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='供应商评分表（IQC 合格率驱动供应商评分★）';

-- ==== forecast_result ====
CREATE TABLE IF NOT EXISTS forecast_result (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '预测结果ID',
    customer        VARCHAR(64)  DEFAULT NULL COMMENT '客户标识（如 lixiang_l9）',
    category        VARCHAR(128) NOT NULL COMMENT '产品品类',
    horizon         INT          NOT NULL DEFAULT 6 COMMENT '展望月数',
    history_months  JSON         DEFAULT NULL COMMENT '历史月份序列',
    history_values  JSON         DEFAULT NULL COMMENT '历史需求序列',
    forecast_values JSON         DEFAULT NULL COMMENT '预测需求序列',
    forecast_total  DECIMAL(14,2) DEFAULT 0 COMMENT '展望期预测总量',
    locked_floor    DECIMAL(14,2) DEFAULT 0 COMMENT '锁单需求下限',
    method          VARCHAR(32)  DEFAULT NULL COMMENT '预测方法（holt_winters/moving_average）',
    calculated_at   DATETIME     NOT NULL COMMENT '计算时间',
    KEY idx_customer_cat (customer, category, calculated_at),
    KEY idx_calc_time (calculated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='需求预测结果表（每日跑批落库，需求预测子节点）';

-- ==== delivery_risk ====
CREATE TABLE IF NOT EXISTS delivery_risk (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '风险ID',
    order_id      VARCHAR(64)  NOT NULL COMMENT '销售订单号（aps_sales_orders.订单编号）',
    customer_id   VARCHAR(64)  DEFAULT NULL COMMENT '客户名称',
    product_code  VARCHAR(64)  DEFAULT NULL COMMENT '产品SKU',
    due_date      DATE         DEFAULT NULL COMMENT '交付日期',
    days_left     INT          DEFAULT NULL COMMENT '剩余交付天数',
    risk_level    VARCHAR(8)   NOT NULL DEFAULT 'low' COMMENT '风险等级：high/medium/low',
    risk_score    INT          NOT NULL DEFAULT 0 COMMENT '风险评分（0-100）',
    reason        VARCHAR(255) DEFAULT NULL COMMENT '风险原因',
    checked_at    DATETIME     NOT NULL COMMENT '巡检时间',
    KEY idx_order_time (order_id, checked_at),
    KEY idx_level (risk_level)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='交付风险巡检结果表（交付风险子节点）';

-- ==== scm_event_log ====
CREATE TABLE IF NOT EXISTS scm_event_log (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '事件ID',
    domain      VARCHAR(32)  NOT NULL COMMENT '事件域：inventory/logistics/purchase/supplier/ecn',
    event_type  VARCHAR(32)  NOT NULL COMMENT '事件类型：stock_level/arrival/order_status/score/issued',
    event_key   VARCHAR(64)  DEFAULT NULL COMMENT '业务主键（po_number/supplier_code/ecn_no 等）',
    payload     JSON         DEFAULT NULL COMMENT '事件负载（JSON）',
    ts          DATETIME     NOT NULL COMMENT '事件时间',
    created_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '落库时间',
    KEY idx_domain_ts (domain, ts),
    KEY idx_key (event_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='供应链事件日志表（MQTT 模拟流落地，供大屏/审计查询）';
