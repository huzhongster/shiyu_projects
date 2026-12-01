import { mockPage } from '@/services/mockClient'
import type { WorkOrderRow, WorkOrderStatus } from '@/types/business'
import type { PageQuery, PageResult } from '@/types/ui'

const processTemplates = [
  [
    { id: 'cutting', name: '下料', percent: 100, completed: 240, planned: 240 },
    { id: 'bending', name: '折弯', percent: 58, completed: 140, planned: 240 },
    { id: 'assembly', name: '装配', percent: 0, completed: 0, planned: 240 },
  ],
  [
    { id: 'cutting', name: '下料', percent: 100, completed: 500, planned: 500 },
    { id: 'welding', name: '焊接', percent: 100, completed: 500, planned: 500 },
    { id: 'packing', name: '包装', percent: 80, completed: 400, planned: 500 },
  ],
  [
    { id: 'printing', name: '印刷', percent: 0, completed: 0, planned: 1000 },
    { id: 'forming', name: '成型', percent: 0, completed: 0, planned: 1000 },
    { id: 'packing', name: '包装', percent: 0, completed: 0, planned: 1000 },
  ],
]

const productNames = ['餐盒', '铝合金支架', '包装纸箱', '不锈钢面板', '塑料托盘', '工业连接件']
const statuses: WorkOrderStatus[] = ['执行中', '草稿', '已结束', '执行中', '已取消']

const workOrders: WorkOrderRow[] = Array.from({ length: 28 }, (_, index) => {
  const sequence = String(index + 1).padStart(4, '0')
  const status = statuses[index % statuses.length] ?? '草稿'
  return {
    id: `wo-${sequence}`,
    code: `GD20261028${sequence}`,
    productCode: `CP${String(index + 1).padStart(4, '0')}`,
    productName: productNames[index % productNames.length] ?? '标准产品',
    specification: index % 3 === 0 ? '200×150' : index % 3 === 1 ? '1084×5mm' : '',
    processes: (processTemplates[index % processTemplates.length] ?? []).map((node) => ({ ...node, id: `${node.id}-${sequence}` })),
    unit: index % 2 === 0 ? '件' : '个',
    status,
    plannedStart: `2026-10-${String(20 + (index % 8)).padStart(2, '0')} 08:00`,
    plannedEnd: `2026-10-${String(28 + (index % 3)).padStart(2, '0')} 18:00`,
    delayed: index % 7 === 0 && status !== '已结束' && status !== '已取消',
    urgent: index % 9 === 0,
    reportCount: status === '草稿' ? 0 : index % 5,
  }
})

export async function fetchWorkOrders(query: PageQuery): Promise<PageResult<WorkOrderRow>> {
  const code = String(query.filters.code ?? '').trim().toLowerCase()
  const productCode = String(query.filters.productCode ?? '').trim().toLowerCase()
  const productName = String(query.filters.productName ?? '').trim().toLowerCase()
  const status = String(query.filters.status ?? '')
  const delayed = String(query.filters.delayed ?? '')
  const filtered = workOrders.filter((row) => {
    if (code && !row.code.toLowerCase().includes(code)) return false
    if (productCode && !row.productCode.toLowerCase().includes(productCode)) return false
    if (productName && !row.productName.toLowerCase().includes(productName)) return false
    if (status && row.status !== status) return false
    if (delayed === 'yes' && !row.delayed) return false
    if (delayed === 'no' && row.delayed) return false
    return true
  })
  if (query.sort) {
    const { key, order } = query.sort
    const direction = order === 'asc' ? 1 : -1
    filtered.sort((left, right) => String(left[key as keyof WorkOrderRow] ?? '').localeCompare(String(right[key as keyof WorkOrderRow] ?? '')) * direction)
  } else {
    filtered.sort((left, right) => Number(right.urgent) - Number(left.urgent) || left.plannedEnd.localeCompare(right.plannedEnd))
  }
  return mockPage(filtered, query)
}

export function updateWorkOrderStatus(id: string, status: WorkOrderStatus): void {
  const order = workOrders.find((row) => row.id === id)
  if (!order) throw new Error('该工单不存在或已被删除')
  order.status = status
  order.delayed = false
}

/** 完整命中集（导出、批量操作使用） */
export function listAllWorkOrders(query: PageQuery): WorkOrderRow[] {
  const code = String(query.filters.code ?? '').trim().toLowerCase()
  const productCode = String(query.filters.productCode ?? '').trim().toLowerCase()
  const productName = String(query.filters.productName ?? '').trim().toLowerCase()
  const status = String(query.filters.status ?? '')
  const delayed = String(query.filters.delayed ?? '')
  return workOrders.filter((row) => {
    if (code && !row.code.toLowerCase().includes(code)) return false
    if (productCode && !row.productCode.toLowerCase().includes(productCode)) return false
    if (productName && !row.productName.toLowerCase().includes(productName)) return false
    if (status && row.status !== status) return false
    if (delayed === 'yes' && !row.delayed) return false
    if (delayed === 'no' && row.delayed) return false
    return true
  })
}

export function findWorkOrder(id: string): WorkOrderRow | undefined {
  return workOrders.find((row) => row.id === id)
}

/**
 * 统一写入入口：状态流转、批量开始、导入都走这里。
 * `expectedVersion` 非空时做乐观锁校验，与后端 40902 语义对齐。
 */
export function updateWorkOrder(id: string, values: Record<string, unknown>, expectedVersion?: number): WorkOrderRow {
  const order = workOrders.find((row) => row.id === id)
  if (!order) throw new Error('该工单不存在或已被删除')
  // expectedVersion 目前仅作语义占位：真实后端由 40902 返回冲突
  void expectedVersion
  Object.assign(order, values)
  if (values.status !== undefined) order.delayed = false
  return order
}

export function deleteWorkOrder(id: string): void {
  const index = workOrders.findIndex((row) => row.id === id)
  if (index < 0) throw new Error('该工单不存在或已被删除')
  workOrders.splice(index, 1)
}

export function createWorkOrder(values: Record<string, unknown>): WorkOrderRow {
  const sequence = String(workOrders.length + 1).padStart(4, '0')
  const base = workOrders[0]
  const created: WorkOrderRow = {
    id: `wo-${sequence}`,
    code: String(values.code ?? `GD20261028${sequence}`),
    productCode: String(values.productCode ?? `CP${sequence}`),
    productName: String(values.productName ?? values.name ?? '新建产品'),
    specification: String(values.specification ?? ''),
    processes: base ? base.processes.map((node) => ({ ...node, percent: 0, completed: 0 })) : [],
    unit: String(values.unit ?? '件'),
    status: (values.status as WorkOrderStatus | undefined) ?? '草稿',
    plannedStart: String(values.plannedStart ?? '2026-11-01 08:00'),
    plannedEnd: String(values.plannedEnd ?? '2026-11-05 18:00'),
    delayed: false,
    urgent: false,
    reportCount: 0,
  }
  workOrders.unshift(created)
  return created
}

export function copyWorkOrder(id: string): WorkOrderRow {
  const source = workOrders.find((row) => row.id === id)
  if (!source) throw new Error('该工单不存在或已被删除')
  const sequence = String(workOrders.length + 1).padStart(4, '0')
  const copy: WorkOrderRow = {
    ...source,
    id: `wo-${sequence}`,
    code: `GD20261028${sequence}`,
    status: '草稿',
    delayed: false,
    urgent: false,
    reportCount: 0,
    processes: source.processes.map((node) => ({ ...node, percent: 0, completed: 0 })),
  }
  workOrders.unshift(copy)
  return copy
}
