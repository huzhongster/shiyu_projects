-- 由 generate_data.py 自动生成：LOAD DATA LOCAL INFILE 灌库脚本
-- 执行前请确认 mysql 客户端已启用 local-infile（--local-infile=1）
USE jac_paint_mes;
SET FOREIGN_KEY_CHECKS=0;

-- mes_material_bom
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_material_bom.csv' INTO TABLE mes_material_bom
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(material_no, material_name, level_code, parent_no, supplier_code, supplier_name, usage_per_car, version, effective_date);

-- mes_supplier
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier.csv' INTO TABLE mes_supplier
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(supplier_code, supplier_name, short_name, level_code, parent_supplier_code, supply_cat, material_scope, is_critical, location, region, certification, cert_no, cert_expiry, access_status, access_level, annual_score, audit_score, last_audit_date, cooperation_years, employee_count, annual_capacity, established_date, payment_terms, coop_status, credit_code, contact, contact_phone, buyer, sqe, created_at, updated_at);

-- mes_supplier_material
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_material.csv' INTO TABLE mes_supplier_material
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(supplier_code, material_no, material_name, part_category, criticality, parent_material_no, share_pct, annual_usage_qty, spec_no, drawing_no, is_dual_source, sop_date, eop_date);

-- mes_supplier_metric_spec
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_metric_spec.csv' INTO TABLE mes_supplier_metric_spec
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(material_no, metric_code, metric_name, unit, chart_type, lsl, usl, target, criticality, subgroup_n, sampling_freq, valid_from, valid_to);

-- mes_supplier_process_sample
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_process_sample.csv' INTO TABLE mes_supplier_process_sample
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(sample_id, supplier_code, material_no, batch_no, metric_code, subgroup_no, sample_seq, sample_value, measured_at, equipment_id, operator, remark);

-- mes_supplier_delivery
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_delivery.csv' INTO TABLE mes_supplier_delivery
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(delivery_no, supplier_code, material_no, batch_no, order_no, order_qty, received_qty, promised_date, actual_date, delay_days, shortage_qty, transport_mode, premium_freight, status);

-- mes_supplier_audit
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_audit.csv' INTO TABLE mes_supplier_audit
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(audit_id, supplier_code, audit_type, audit_standard, audit_date, auditor, score, grade, major_nc, minor_nc, finding_desc, conclusion, corrective_due);

-- mes_equipment
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_equipment.csv' INTO TABLE mes_equipment
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(equipment_id, device_code, device_name, area_code, area_name, system_code, system_kind, device_class, resource_type, line_name, model, measure_range, commission_date, calib_cycle_days, last_calib_date, status);

-- mes_paint_process_spec
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_paint_process_spec.csv' INTO TABLE mes_paint_process_spec
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(point_id, process_code, process_name, station_code, param_name, unit, target_value, lower_limit, upper_limit, criticality, nature, standard_ref, equipment_id, remark);

-- mes_work_order
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_work_order.csv' INTO TABLE mes_work_order
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(order_no, vehicle_model, plan_date, plan_qty, shift, line_name, status);

-- mes_vehicle
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_vehicle.csv' INTO TABLE mes_vehicle
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(vin, order_no, vehicle_model, config_name, color, produce_date, shift, paint_start_time, paint_end_time, vehicle_status);

-- mes_paint_param_result
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_paint_param_result.csv' INTO TABLE mes_paint_param_result
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(record_id, vin, order_no, process_code, process_name, station_code, point_id, param_name, equipment_id, ts, measure_value, target_value, lower_limit, upper_limit, unit, status_code, error_code, sample_seq, operator_id, shift, curve_id, batch_no);

-- mes_paint_curve_feature
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_paint_curve_feature.csv' INTO TABLE mes_paint_curve_feature
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(curve_id, record_id, curve_type, pmt_peak_c, pmt_soak_min, heating_rate, uniformity_c, film_mean, film_range, duration_ms, scatter_6sigma, judge_result);

-- mes_defect_event
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_defect_event.csv' INTO TABLE mes_defect_event
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(event_id, vin, station_code, defect_part, defect_particle, defect_code, defect_desc, detect_method, severity, detect_time, disposition, rework_order, status);

-- mes_spc_event
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_spc_event.csv' INTO TABLE mes_spc_event
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(spc_id, point_id, monitor_param, chart_type, rule_name, trigger_time, actual_value, lcl, cl, ucl, alarm_level, vin, disposition);

-- mes_supplier_profile
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_supplier_profile.csv' INTO TABLE mes_supplier_profile
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(supplier_code, supplier_name, level_code, abnormal_freq, spc_rel_count, vin_count, unplanned_stop_min, rpn_avg, quality_score, risk_level, snapshot_date);

-- mes_equipment_health
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_equipment_health.csv' INTO TABLE mes_equipment_health
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(equipment_id, health_score, degrade_metric, current_value, threshold_value, failure_window, maintain_window, root_cause_cat, confidence, snapshot_date, score_margin, score_trend, score_window, score_legacy, score_version);

-- mes_trace_link
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_trace_link.csv' INTO TABLE mes_trace_link
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(trace_id, direction, trace_start, part_name, material_lot, t1_supplier, t2_supplier, t3_supplier, rel_equipment, rel_abnormal, conclusion, status);

-- mes_rectify_order
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_rectify_order.csv' INTO TABLE mes_rectify_order
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(rw_no, source, problem_desc, resp_dept, resp_person, supplier_code, owner_type, d8_stage, d8_due, create_time, measure, plan_finish, actual_finish, status, verify_result, feedback_kb);

-- mes_fmea_failure_mode
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_fmea_failure_mode.csv' INTO TABLE mes_fmea_failure_mode
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(fm_id, process_name, equipment_id, failure_mode, failure_cause, dim_category, effect, severity_s, occurrence_o, detection_d, rpn, detect_method, control_measure, history_freq);

-- mes_iqc_inspection
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/mes_iqc_inspection.csv' INTO TABLE mes_iqc_inspection
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(inspect_no, supplier_code, material_no, material_name, batch_no, supplier_name, inspect_item, inspect_type, lot_size, sample_size, defect_qty, defect_level, aql, standard_val, lower_limit, upper_limit, actual_val, judge_result, disposition, repeat_flag, inspector, inspect_date);

-- poc_test_case
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/poc_test_case.csv' INTO TABLE poc_test_case
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(case_id, domain, scenario, input_action, expected, criteria, rel_tables, priority);

-- poc_ground_truth
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/poc_ground_truth.csv' INTO TABLE poc_ground_truth
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(gt_id, rel_record, abnormal_desc, truth_dim, truth_cause, resp_supplier, level_code, certainty, evidence);

-- poc_acceptance_metric
LOAD DATA LOCAL INFILE '/root/projects/jac_tuzhuang_project/poc_demo_data/output/csv/poc_acceptance_metric.csv' INTO TABLE poc_acceptance_metric
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(metric_id, domain, metric_name, target_value, actual_value, pass_flag, remark);

SET FOREIGN_KEY_CHECKS=1;