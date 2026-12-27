-- 06_health_score_model.sql
-- 为 mes_equipment_health 增加 health-v1 可解释评分分项。
-- 可重复执行：MySQL 8.0 不支持 ADD COLUMN IF NOT EXISTS 的旧版本请先查列是否存在。
ALTER TABLE mes_equipment_health
  ADD COLUMN score_margin  DECIMAL(5,1) DEFAULT NULL COMMENT '阈值余量分（0-100，权重0.60）',
  ADD COLUMN score_trend   DECIMAL(5,1) DEFAULT NULL COMMENT '趋势分（0-100，权重0.25）',
  ADD COLUMN score_window  DECIMAL(5,1) DEFAULT NULL COMMENT '故障窗口分（0-100，权重0.15）',
  ADD COLUMN score_legacy  DECIMAL(5,1) DEFAULT NULL COMMENT 'health-v1 之前的旧分（审计用）',
  ADD COLUMN score_version VARCHAR(16) DEFAULT NULL COMMENT '评分模型版本，如 health-v1';
