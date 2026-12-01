/**
 * 页面列 → 术语字典键映射。
 *
 * 只登记「列语义确实等于某个业务字段」的页面。未登记的页面完全不翻译，
 * 保证 88 个 schema 页零回归。键名缺失时 `termText()` 自动回落默认中文，
 * 所以这里可以放心只列能对上的列。
 */
export const PAGE_TERM_KEYS: Record<string, Record<string, string>> = {
  // 工单列表（WO-01 走模块自带静态 schema）
  'WO-01': {
    code: 'work_order.code',
    productName: 'work_order.productName',
    unit: 'product.unitName',
    status: 'work_order.statusLabel',
    plannedStart: 'work_order.planStartDate',
    plannedEnd: 'work_order.planEndDate',
  },
  // 产品定义
  'BAS-02': { code: 'product.code', name: 'product.name' },
  // 工序
  'BAS-04': { code: 'process.code', name: 'process.name' },
  // 工艺路线
  'BAS-05': { code: 'route.code', name: 'route.name' },
  // 员工档案
  'BAS-08': { code: 'employee.employeeNo', name: 'employee.name' },
  // 绩效工资配置
  'BAS-09': { name: 'pay_scheme.name' },
  // 报工列表
  'RPT-01': {
    code: 'work_report.code',
    quantity: 'work_report.reportQty',
    status: 'work_report.statusLabel',
  },
}

export function pageTermKeys(pageId: string): Record<string, string> | undefined {
  return PAGE_TERM_KEYS[pageId]
}
