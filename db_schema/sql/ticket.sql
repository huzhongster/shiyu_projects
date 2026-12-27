-- ═══════════════════════════════════════════════════════════════
-- jac_agent · 整改工单（运行期可写）
--
-- 为什么不在 mes_rectify_order 里写：
--   mes_rectify_order 属于 MES 业务库 jac_poc_mes，本服务**只读**，且
--   poc_demo_data/sql/01_mysql_ddl.sql 含 DROP TABLE —— 重灌演示数据会把
--   运行期新建的工单一起清空。因此运行期写操作全部落本表，
--   列表接口合并「mes_rectify_order（历史 8 条）+ 本表（新增）」两源。
--
-- 列名刻意与 mes_rectify_order 保持一致（rw_no / source / problem_desc /
-- resp_dept / resp_person / create_time / measure / plan_finish /
-- actual_finish / status / verify_result / feedback_kb），便于 UNION 读取。
--
-- 状态词（与 jac-capa-closure 的 STATUS_CLOSED 一致，不得自创）：
--   待分派 / 进行中 / 待验证 / 已闭环 / 已挂起
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_rectify_ticket (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  rw_no         VARCHAR(32)   NOT NULL COMMENT '工单号，续接两表 MAX + 1，如 RW009',
  source        VARCHAR(32)   NOT NULL DEFAULT '缺陷' COMMENT 'SPC判异 / 缺陷 / 预测维护',
  problem_desc  VARCHAR(1024) NOT NULL DEFAULT '' COMMENT '问题描述',
  resp_dept     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '责任部门',
  resp_person   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '责任人',
  create_time   DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  measure       VARCHAR(1024) NULL COMMENT '整改措施',
  plan_finish   DATETIME(3)   NULL COMMENT '计划完成时间',
  actual_finish DATETIME(3)   NULL COMMENT '实际完成时间',
  status        VARCHAR(16)   NOT NULL DEFAULT '进行中' COMMENT '待分派/进行中/待验证/已闭环/已挂起',
  verify_result VARCHAR(512)  NULL COMMENT '验证结论（cpk/nok_rate 前后对比摘要）',
  feedback_kb   VARCHAR(8)    NOT NULL DEFAULT '否' COMMENT '是否回流知识库：是/否',
  link_type     VARCHAR(16)   NULL COMMENT '关联对象类型：alarm / spc / trace / equipment / supplier_alert',
  link_ref      VARCHAR(64)   NULL COMMENT '关联对象 ID',
  thread_id     VARCHAR(64)   NULL COMMENT '产生该工单的对话 thread_id（人工建单为空）',
  supplier_code VARCHAR(32)   NULL COMMENT '责任供应商',
  owner_type    VARCHAR(8)    NOT NULL DEFAULT '内部' COMMENT '责任方 内部/供应商',
  d8_stage      VARCHAR(4)    NULL COMMENT '8D 阶段 D1-D8',
  d8_due        DATE          NULL COMMENT '8D 计划完成日',
  verify_passed TINYINT       NULL COMMENT '效果验证是否通过：1/0，NULL 未验证',
  verified_at   DATETIME(3)   NULL COMMENT '最近效果验证时间',
  verified_by   VARCHAR(64)   NULL COMMENT '最近效果验证人',
  kb_doc_id     VARCHAR(40)   NULL COMMENT '知识库整改案例文档 ID',
  updated_by    VARCHAR(64)   NULL COMMENT '最近更新人',
  version       INT           NOT NULL DEFAULT 1 COMMENT '乐观锁版本号',
  updated_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  UNIQUE KEY jac_rectify_ticket_uk_rw_no (rw_no),
  KEY jac_rectify_ticket_idx_status (status),
  KEY jac_rectify_ticket_idx_created (create_time),
  KEY jac_rectify_ticket_idx_thread (thread_id),
  KEY jac_rectify_ticket_idx_link (link_type, link_ref),
  KEY jac_rectify_ticket_idx_supplier (supplier_code),
  KEY jac_rectify_ticket_idx_d8 (d8_stage)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运行期整改工单（可写）';

CREATE TABLE IF NOT EXISTS jac_rectify_event (
  id        BIGINT AUTO_INCREMENT PRIMARY KEY,
  rw_no     VARCHAR(32)   NOT NULL COMMENT '工单号',
  at        DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  action    VARCHAR(16)   NOT NULL COMMENT 'created/assigned/feedback/verified/closed/updated',
  actor     VARCHAR(64)   NULL COMMENT '操作人',
  note      VARCHAR(1024) NULL COMMENT '说明（反馈内容 / 验证结论 / 变更字段）',
  payload   JSON          NULL COMMENT '结构化附加信息（前后对比数值等）',
  KEY jac_rectify_event_idx_rw_at (rw_no, at),
  KEY jac_rectify_event_idx_action (action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='整改工单时间线';
