/**
 * 报警中心展示的涂装喷涂业务告警类型（与涂装预警工单 5 类口径一致）。
 * 不包含 tightening_spc（车门拧紧）、supplier/supplier_spc、rectify。
 */
export const PAINT_ALARM_KINDS = ['spc', 'cpk', 'equipment', 'ts_limit', 'ts_anomaly'];
export const PAINT_ALARM_KINDS_CSV = PAINT_ALARM_KINDS.join(',');
