-- 灌入验收核对：各表行数 + 关键业务自检（POC 演示前跑一遍）
USE jac_paint_mes;

SELECT 'mes_material_bom'        AS tbl, COUNT(*) AS cnt FROM mes_material_bom
UNION ALL SELECT 'mes_supplier',            COUNT(*) FROM mes_supplier
UNION ALL SELECT 'mes_supplier_material',   COUNT(*) FROM mes_supplier_material
UNION ALL SELECT 'mes_supplier_metric_spec', COUNT(*) FROM mes_supplier_metric_spec
UNION ALL SELECT 'mes_supplier_process_sample', COUNT(*) FROM mes_supplier_process_sample
UNION ALL SELECT 'mes_supplier_delivery',   COUNT(*) FROM mes_supplier_delivery
UNION ALL SELECT 'mes_supplier_audit',      COUNT(*) FROM mes_supplier_audit
UNION ALL SELECT 'mes_equipment',           COUNT(*) FROM mes_equipment
UNION ALL SELECT 'mes_paint_process_spec',  COUNT(*) FROM mes_paint_process_spec
UNION ALL SELECT 'mes_work_order',          COUNT(*) FROM mes_work_order
UNION ALL SELECT 'mes_vehicle',             COUNT(*) FROM mes_vehicle
UNION ALL SELECT 'mes_paint_param_result',  COUNT(*) FROM mes_paint_param_result
UNION ALL SELECT 'mes_paint_curve_feature', COUNT(*) FROM mes_paint_curve_feature
UNION ALL SELECT 'mes_defect_event',        COUNT(*) FROM mes_defect_event
UNION ALL SELECT 'mes_spc_event',           COUNT(*) FROM mes_spc_event
UNION ALL SELECT 'mes_supplier_profile',    COUNT(*) FROM mes_supplier_profile
UNION ALL SELECT 'mes_equipment_health',    COUNT(*) FROM mes_equipment_health
UNION ALL SELECT 'mes_trace_link',          COUNT(*) FROM mes_trace_link
UNION ALL SELECT 'mes_rectify_order',       COUNT(*) FROM mes_rectify_order
UNION ALL SELECT 'mes_fmea_failure_mode',   COUNT(*) FROM mes_fmea_failure_mode
UNION ALL SELECT 'mes_iqc_inspection',      COUNT(*) FROM mes_iqc_inspection
UNION ALL SELECT 'poc_test_case',           COUNT(*) FROM poc_test_case
UNION ALL SELECT 'poc_ground_truth',        COUNT(*) FROM poc_ground_truth
UNION ALL SELECT 'poc_acceptance_metric',   COUNT(*) FROM poc_acceptance_metric;

-- 工艺参数规格完整性：应为 56 点且 lsl < target < usl
SELECT COUNT(*) AS spec_points,
       SUM(lower_limit < target_value AND target_value < upper_limit) AS valid_limits
FROM mes_paint_process_spec;

-- 故事线 S1 自检：11-03 A 班 MQ-01/MQ-03/MQ-06 应 72 条全部 NOK
SELECT status_code, COUNT(*) AS cnt,
       ROUND(MIN(measure_value), 3) AS min_val, ROUND(MAX(measure_value), 3) AS max_val
FROM mes_paint_param_result
WHERE ts LIKE '2026-11-03%' AND shift='A' AND point_id IN ('MQ-01','MQ-03','MQ-06')
GROUP BY status_code;

-- 故事线 S2 自检：11-05 MQ-10 断面风速应 8 条 NOK
SELECT status_code, COUNT(*) AS cnt
FROM mes_paint_param_result
WHERE ts LIKE '2026-11-05%' AND point_id='MQ-10'
GROUP BY status_code;

-- 故事线 S3 自检：11-07 ZT-08/ZT-09/QC-04/QC-01 应 208 条、其中 53 条 NOK
SELECT status_code, COUNT(*) AS cnt
FROM mes_paint_param_result
WHERE ts LIKE '2026-11-07%' AND point_id IN ('ZT-08','ZT-09','QC-04','QC-01')
GROUP BY status_code;

-- 故事线 S4 自检：11-09 B 班 MQ-03/MQ-04 应 10 条 NOK
SELECT status_code, COUNT(*) AS cnt
FROM mes_paint_param_result
WHERE ts LIKE '2026-11-09%' AND shift='B' AND point_id IN ('MQ-03','MQ-04')
GROUP BY status_code;

-- 设备健康度 S5：EAU102 轴承温度应 62 → 78 ℃ 递减
SELECT MIN(snapshot_date) AS d0, MAX(snapshot_date) AS d1,
       ROUND(MIN(current_value), 1) AS min_t, ROUND(MAX(current_value), 1) AS max_t,
       ROUND(MIN(health_score), 1) AS min_score
FROM mes_equipment_health
WHERE equipment_id = 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1';

-- 核心字段完整率（应 = 1）
SELECT ROUND(SUM(record_id IS NOT NULL AND vin IS NOT NULL AND point_id IS NOT NULL
             AND equipment_id IS NOT NULL AND ts IS NOT NULL AND measure_value IS NOT NULL
             AND lower_limit IS NOT NULL AND upper_limit IS NOT NULL
             AND status_code IS NOT NULL)
           / COUNT(*), 4) AS core_field_completeness
FROM mes_paint_param_result;
