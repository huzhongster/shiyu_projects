-- 生成物：ontology 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: ontology_control/ontology_models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== ontology_entities ====
CREATE TABLE IF NOT EXISTS ontology_entities (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增ID',
    entity_id    VARCHAR(64)  NOT NULL COMMENT '业务实体ID（如 STP-OP010 / FM-OP130-01 / CAU-OP130-01-02）',
    entity_type  VARCHAR(32)  NOT NULL COMMENT '实体类型：step/variant/failure_mode/cause/effect/device/defect/parameter',
    name         VARCHAR(512) NOT NULL COMMENT '实体名称（中文展示名）',
    name_en      VARCHAR(512) DEFAULT NULL COMMENT '英文名',
    description  TEXT         DEFAULT NULL COMMENT '描述',
    properties   JSON         DEFAULT NULL COMMENT '扩展属性（sev/occ/detect/rpn/function/variants/effect 等）',
    meta         JSON         DEFAULT NULL COMMENT '语义元数据（causeLayer/mappedStation/mappedDefect/specialClass 等）',
    source       VARCHAR(16)  NOT NULL DEFAULT 'manual' COMMENT '来源：pfmea=解析产物 manual=人工录入 import=导入确认',
    status       VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT '状态：pending=待确认 confirmed=已确认',
    doc_id       BIGINT       DEFAULT NULL COMMENT '来源导入文档ID（ontology_documents.id）',
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_entity_id (entity_id),
    KEY idx_type_status (entity_type, status),
    KEY idx_source (source),
    KEY idx_doc (doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='本体实体表（过程步骤/产品变体/失效模式/失效原因/失效后果/设备/缺陷/参数）';

-- ==== ontology_rules ====
CREATE TABLE IF NOT EXISTS ontology_rules (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增ID',
    rule_id         VARCHAR(64)  NOT NULL COMMENT '规则ID（如 RULE-OP130-01-02）',
    step            VARCHAR(32)  DEFAULT NULL COMMENT '过程步骤码（如 OP130）',
    step_id         VARCHAR(64)  DEFAULT NULL COMMENT '步骤实体ID（STP-OP130）',
    cause_id        VARCHAR(64)  DEFAULT NULL COMMENT '原因实体ID（CAU-...）',
    cause           VARCHAR(512) DEFAULT NULL COMMENT '失效原因文本',
    failure_mode_id VARCHAR(64)  DEFAULT NULL COMMENT '失效模式实体ID（FM-...）',
    failure_mode    VARCHAR(512) DEFAULT NULL COMMENT '失效模式文本',
    effect_id       VARCHAR(64)  DEFAULT NULL COMMENT '失效后果实体ID（EFF-...）',
    effect          VARCHAR(512) DEFAULT NULL COMMENT '失效后果文本',
    sev             INT          DEFAULT NULL COMMENT '严重度 S（1-10）',
    occ             INT          DEFAULT NULL COMMENT '频度 O（1-10）',
    detect          INT          DEFAULT NULL COMMENT '探测度 D（1-10）',
    rpn             INT          DEFAULT NULL COMMENT '风险优先数 RPN = S×O×D（自动计算）',
    class           VARCHAR(32)  DEFAULT NULL COMMENT '特殊特性等级（CC/KCC/SC/KPC）',
    variants        JSON         DEFAULT NULL COMMENT '适用变体列表（如 ["2nd_40IB"]）',
    status          VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT '状态：pending/confirmed',
    doc_id          BIGINT       DEFAULT NULL COMMENT '来源导入文档ID',
    created_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_rule_id (rule_id),
    KEY idx_step (step),
    KEY idx_status (status),
    KEY idx_rpn (rpn),
    KEY idx_doc (doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='PFMEA 因果规则表（cause→failureMode→effect，S/O/D/RPN）';

-- ==== ontology_relationships ====
CREATE TABLE IF NOT EXISTS ontology_relationships (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增ID',
    rel_id      VARCHAR(64) NOT NULL COMMENT '关系ID（如 REL-STP-OP130-01）',
    source_id   VARCHAR(64) NOT NULL COMMENT '源实体ID',
    target_id   VARCHAR(64) NOT NULL COMMENT '目标实体ID',
    predicate   VARCHAR(32) NOT NULL COMMENT '关系谓词（causes/resultsIn/occursAt/controlledBy/preventedBy/detectedBy/appliesTo/mappedToStation/mappedToDefect）',
    properties  JSON        DEFAULT NULL COMMENT '扩展属性',
    status      VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT '状态：pending/confirmed',
    doc_id      BIGINT      DEFAULT NULL COMMENT '来源导入文档ID',
    created_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_rel_id (rel_id),
    UNIQUE KEY uk_src_tgt_pred (source_id, target_id, predicate),
    KEY idx_source (source_id),
    KEY idx_target (target_id),
    KEY idx_predicate (predicate),
    KEY idx_doc (doc_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='本体实体关系表（源实体-谓词-目标实体）';

-- ==== ontology_documents ====
CREATE TABLE IF NOT EXISTS ontology_documents (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增ID',
    doc_id       VARCHAR(64)  NOT NULL COMMENT '文档ID（uuid）',
    file_name    VARCHAR(255) NOT NULL COMMENT '原始文件名',
    file_path    VARCHAR(512) DEFAULT NULL COMMENT '存储路径（相对项目根）',
    file_type    VARCHAR(16)  DEFAULT NULL COMMENT '文件类型：xls/xlsx/其他',
    status       VARCHAR(16)  NOT NULL DEFAULT 'uploaded'
                       COMMENT '状态流转：uploaded→drafted→ai_drafted→confirmed / failed',
    draft        JSON         DEFAULT NULL COMMENT '本地解析出的结构化知识库（kb）',
    ai_modeling  JSON         DEFAULT NULL COMMENT 'LLM 建模建议（实体映射/关系补全/分类修正）',
    error        VARCHAR(1000) DEFAULT NULL COMMENT '失败原因',
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    UNIQUE KEY uk_doc_id (doc_id),
    KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='本体导入原始文档表（.xls/.xlsx 及解析/建模结果）';

-- ==== ontology_import_jobs ====
CREATE TABLE IF NOT EXISTS ontology_import_jobs (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增ID',
    job_id      VARCHAR(64) NOT NULL COMMENT '任务ID（uuid）',
    doc_id      VARCHAR(64) DEFAULT NULL COMMENT '关联文档ID',
    job_type    VARCHAR(16) NOT NULL COMMENT '任务类型：parse/llm_model/confirm',
    status      VARCHAR(16) NOT NULL DEFAULT 'running' COMMENT '状态：running/success/failed',
    detail      JSON        DEFAULT NULL COMMENT '结果摘要（条数/耗时等）',
    created_at  TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    finished_at DATETIME    DEFAULT NULL COMMENT '完成时间',
    UNIQUE KEY uk_job_id (job_id),
    KEY idx_doc (doc_id),
    KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
COMMENT='本体导入流水线任务表（parse/llm_model/confirm）';
