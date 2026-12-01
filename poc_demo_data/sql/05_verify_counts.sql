-- 灌入验收核对：各表行数 + 关键业务自检（POC 演示前跑一遍）
USE jac_poc_mes;

SELECT 'mes_material_bom'       AS tbl, COUNT(*) AS cnt FROM mes_material_bom
UNION ALL SELECT 'mes_supplier',          COUNT(*) FROM mes_supplier
UNION ALL SELECT 'mes_equipment',         COUNT(*) FROM mes_equipment
UNION ALL SELECT 'mes_process_route',     COUNT(*) FROM mes_process_route
UNION ALL SELECT 'mes_work_order',        COUNT(*) FROM mes_work_order
UNION ALL SELECT 'mes_vehicle',           COUNT(*) FROM mes_vehicle
UNION ALL SELECT 'mes_tightening_result', COUNT(*) FROM mes_tightening_result
UNION ALL SELECT 'mes_curve_feature',     COUNT(*) FROM mes_curve_feature
UNION ALL SELECT 'mes_defect_event',      COUNT(*) FROM mes_defect_event
UNION ALL SELECT 'mes_spc_event',         COUNT(*) FROM mes_spc_event
UNION ALL SELECT 'mes_supplier_profile',  COUNT(*) FROM mes_supplier_profile
UNION ALL SELECT 'mes_equipment_health',  COUNT(*) FROM mes_equipment_health
UNION ALL SELECT 'mes_trace_link',        COUNT(*) FROM mes_trace_link
UNION ALL SELECT 'mes_rectify_order',     COUNT(*) FROM mes_rectify_order
UNION ALL SELECT 'mes_fmea_failure_mode', COUNT(*) FROM mes_fmea_failure_mode
UNION ALL SELECT 'mes_iqc_inspection',    COUNT(*) FROM mes_iqc_inspection
UNION ALL SELECT 'poc_test_case',         COUNT(*) FROM poc_test_case
UNION ALL SELECT 'poc_ground_truth',      COUNT(*) FROM poc_ground_truth
UNION ALL SELECT 'poc_acceptance_metric', COUNT(*) FROM poc_acceptance_metric;

-- 故事线 S1 自检：问题批次锁体点应全部 NOK 且低于下限 7.2
SELECT status_code, COUNT(*) AS cnt, ROUND(MIN(final_torque),2) AS min_tq,
       ROUND(MAX(final_torque),2) AS max_tq
FROM mes_tightening_result
WHERE bolt_lot='LOT-2610-B' AND point_id IN ('LH-09','LH-10','LH-11')
GROUP BY status_code;

-- 故事线 S3 自检：11-07 TQ-011 铰链点应出现超限 NOK
SELECT status_code, COUNT(*) AS cnt
FROM mes_tightening_result
WHERE ts LIKE '2026-11-07%' AND tool_id='TQ-011'
GROUP BY status_code;

-- 核心字段完整率（应 = 1）
SELECT ROUND(SUM(record_id IS NOT NULL AND vin IS NOT NULL AND point_id IS NOT NULL
             AND tool_id IS NOT NULL AND ts IS NOT NULL AND final_torque IS NOT NULL
             AND final_angle IS NOT NULL AND status_code IS NOT NULL)
           / COUNT(*), 4) AS core_field_completeness
FROM mes_tightening_result;
