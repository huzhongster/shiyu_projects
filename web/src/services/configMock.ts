/**
 * CFG 自定义配置的本地演示数据。
 *
 * 字段名与后端 `/api/v1/config/*` 的返回结构保持一致（camelCase），
 * 仅在「后端不可达」的离线演示模式下使用。
 */

export type MockResource =
  | 'customFields'
  | 'layouts'
  | 'numberRules'
  | 'validateRules'
  | 'printTemplates'
  | 'customEvents'
  | 'eventLogs'
  | 'views'
  | 'filterSchemes'
  | 'mobileCards'

type Row = Record<string, unknown>

const STAMP = '2026-10-28T09:30:00+08:00'

function audit(id: number): Row {
  return { id, status: 'ACTIVE', createdAt: STAMP, updatedAt: STAMP, version: 1 }
}

function seed(): Record<MockResource, Row[]> {
  return {
    customFields: [
      { ...audit(1), entity: 'work_order', fieldKey: 'customer_order_no', label: '客户订单号', fieldType: 'TEXT', options: null, required: true, defaultValue: null, sortNo: 10, enabled: true },
      { ...audit(2), entity: 'work_order', fieldKey: 'urgency_level', label: '紧急程度', fieldType: 'SELECT', options: [{ value: 'NORMAL', label: '普通' }, { value: 'URGENT', label: '加急' }], required: false, defaultValue: 'NORMAL', sortNo: 20, enabled: true },
      { ...audit(3), entity: 'work_report', fieldKey: 'defect_photo', label: '现场照片', fieldType: 'TEXT', options: null, required: false, defaultValue: null, sortNo: 30, enabled: true },
      { ...audit(4), entity: 'product', fieldKey: 'material_grade', label: '材料等级', fieldType: 'SELECT', options: [{ value: 'A', label: 'A 级' }, { value: 'B', label: 'B 级' }], required: false, defaultValue: null, sortNo: 40, enabled: false },
      { ...audit(5), entity: 'customer', fieldKey: 'credit_level', label: '信用等级', fieldType: 'TEXT', options: null, required: false, defaultValue: null, sortNo: 50, enabled: true },
    ],
    layouts: [
      { ...audit(1), entity: 'work_order', scene: 'FORM', name: '工单表单（默认）', layout: [{ key: 'base', title: '基本信息', columns: 2, fields: [{ key: 'code', span: 1, required: true, readonly: false }, { key: 'productId', span: 1 }] }], isDefault: true },
      { ...audit(2), entity: 'work_report', scene: 'FORM', name: '报工表单（工人版）', layout: [{ key: 'report', title: '报工', columns: 2, fields: [{ key: 'goodQty', span: 1, required: true }, { key: 'defectQty', span: 1 }] }], isDefault: true },
    ],
    numberRules: [
      { ...audit(1), ruleKey: 'work_order', name: '工单编号', entity: 'work_order', prefix: 'GD', separator: '', datePattern: 'yyyyMMdd', digits: 4, resetCycle: 'DAY', sample: 'GD202610280001', enabled: true },
      { ...audit(2), ruleKey: 'stock_in', name: '入库单号', entity: 'stock_in', prefix: 'IN', separator: '', datePattern: 'yyyyMMdd', digits: 4, resetCycle: 'DAY', sample: 'IN202610280001' },
      { ruleKey: 'sales_order', prefix: 'SO', datePattern: 'yyyyMMdd', digits: 4, resetCycle: 'DAY', sample: 'SO202610280001', inherited: true },
      { ruleKey: 'product', prefix: 'CP', datePattern: '', digits: 4, resetCycle: 'NONE', sample: 'CP0001', inherited: true },
      { ruleKey: 'defect_item', prefix: 'BL', datePattern: 'yyyyMMdd', digits: 4, resetCycle: 'NONE', sample: 'BL202610280001', inherited: true },
    ],
    validateRules: [
      { ...audit(1), entity: 'work_report', code: 'DEFECT_NEED_PHOTO', name: '不良必须上传照片', trigger: 'SAVE', expression: 'defectQty > 0 AND defectPhoto is_empty', message: '不良数大于 0 时必须上传现场照片', level: 'ERROR', enabled: true },
      { ...audit(2), entity: 'work_order', code: 'PLAN_QTY_POSITIVE', name: '计划数必须大于 0', trigger: 'SAVE', expression: 'planQty <= 0', message: '计划数必须大于 0', level: 'ERROR', enabled: true },
    ],
    printTemplates: [
      { ...audit(1), code: 'WO_FLOWCARD', name: '流转卡', entity: 'work_order_card', paper: 'A4', content: '<div class="tpl">{{code}} / {{productName}}</div>', variables: ['code', 'productName', 'planQty'], isDefault: true },
      { ...audit(2), code: 'WO_LABEL', name: '标签 40×30', entity: 'work_order_label', paper: '40x30', content: '<div class="tpl">{{qr:wo_qr}}</div>', variables: ['qr:wo_qr'], isDefault: false },
    ],
    customEvents: [
      { ...audit(1), code: 'LAST_REPORT_STOCK_IN', name: '末道报工自动入库', event: 'work_report.created', action: 'CREATE_STOCK_ORDER', config: { orderType: 'IN', bizType: 'PROD_IN', autoConfirm: false }, enabled: true },
      { ...audit(2), code: 'DEFECT_RATE_NOTIFY', name: '不良率超阈值通知品管', event: 'work_report.created', action: 'SEND_NOTIFICATION', config: { receivers: ['QC'], template: 'DEFECT_ALERT' }, enabled: false },
    ],
    eventLogs: [
      { ...audit(1), event: 'work_report.created', entity: 'work_report', entityId: 1024, payload: { id: 1024 }, result: 'QUEUED', message: 'action=CREATE_STOCK_ORDER', firedAt: STAMP },
      { ...audit(2), event: 'work_report.created', entity: 'work_report', entityId: 1025, payload: { id: 1025 }, result: 'QUEUED', message: 'action=SEND_NOTIFICATION', firedAt: STAMP },
    ],
    views: [
      { ...audit(1), entity: 'work_order', name: '我的工单', columns: [{ key: 'code', width: 160, hidden: false, order: 1 }, { key: 'productName', width: 200, hidden: false, order: 2 }], sort: { key: 'code', order: 'desc' }, filters: [{ key: 'status', value: '执行中' }], isDefault: true, isShared: false },
      { ...audit(2), entity: 'work_order', name: '交期预警', columns: [{ key: 'code', width: 160, hidden: false, order: 1 }, { key: 'plannedEnd', width: 140, hidden: false, order: 2 }], sort: null, filters: [{ key: 'delay', value: true }], isDefault: false, isShared: true },
    ],
    filterSchemes: [
      { ...audit(1), entity: 'work_order', name: '本周未完成', filters: [{ key: 'status', op: 'in', value: ['待处理', '执行中'] }], isDefault: true, isShared: true },
      { ...audit(2), entity: 'task', name: '待我处理', filters: [{ key: 'assigneeId', op: 'eq', value: 'CURRENT_USER' }], isDefault: false, isShared: false },
    ],
    mobileCards: [
      { ...audit(1), entity: 'MOBILE_HOME', fields: ['TO_REPORT', 'MY_TODAY', 'MY_WAGE'], actions: null, style: null },
    ],
  }
}

const store = seed()

export function mockList(resource: MockResource, params: Record<string, unknown> = {}): Row[] {
  const entity = typeof params.entity === 'string' ? params.entity : ''
  const keyword = typeof params.keyword === 'string' ? params.keyword.trim().toLowerCase() : ''
  return store[resource].filter((row) => {
    if (entity && row.entity !== entity) return false
    if (!keyword) return true
    return Object.values(row).some((value) => typeof value === 'string' && value.toLowerCase().includes(keyword))
  })
}

export function mockSave(resource: MockResource, payload: Row): Row {
  const id = typeof payload.id === 'number' ? payload.id : 0
  const rows = store[resource]
  if (id) {
    const index = rows.findIndex((row) => row.id === id)
    if (index >= 0) {
      const current = rows[index] ?? {}
      const next = { ...current, ...payload, updatedAt: STAMP }
      rows[index] = next
      return next
    }
  }
  const maxId = rows.reduce((max, row) => Math.max(max, Number(row.id) || 0), 0)
  const created = { ...audit(maxId + 1), ...payload, id: maxId + 1 }
  rows.push(created)
  return created
}

export function mockRemove(resource: MockResource, id: number): void {
  const rows = store[resource]
  const index = rows.findIndex((row) => row.id === id)
  if (index >= 0) rows.splice(index, 1)
}
