/**
 * 生产工单 / 任务 / 委外 / 领退料接口封装（WO-01 ~ WO-10）。
 *
 * 约定：
 * * 只用真实接口，不做演示降级（生产执行页面必须反映真实数据）；
 * * 后端 Decimal 以字符串返回，这里统一转 number，避免模板里到处 `Number()`；
 * * 时间统一裁成 `YYYY-MM-DD HH:mm` 展示。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 基础类型 */
export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export type Query = Record<string, unknown>

/* ------------------------------------------------------------------ 工具 */
export function toNumber(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value))
  return Number.isFinite(num) ? num : 0
}

export function formatDate(value: unknown): string {
  if (!value) return '—'
  const text = String(value)
  return text.length >= 10 ? text.slice(0, 10) : text
}

export function formatDateTime(value: unknown): string {
  if (!value) return '—'
  const text = String(value).replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

export function formatQty(value: unknown): string {
  const num = toNumber(value)
  return String(Number(num.toFixed(4)))
}

export function formatMoney(value: unknown): string {
  const num = toNumber(value)
  return num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

const NUM_KEYS = [
  'planQty', 'goodQtyTotal', 'defectQtyTotal', 'outputQtyTotal', 'reportCount',
  'taskTotal', 'taskDone', 'percent', 'isDelayed',
]
const TASK_NUM_KEYS = [
  'planQty', 'goodQty', 'defectQty', 'dispatchedQty', 'remainingQty', 'dispatchableQty', 'seq',
]

function numeric<T>(row: T, keys: string[], nested?: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  if (nested && Array.isArray(out.tasks)) {
    out.tasks = (out.tasks as Record<string, unknown>[]).map((line) => numeric(line, nested))
  }
  return out as T
}

/* ------------------------------------------------------------------ 工单 */
export interface ProcessNode {
  id: string
  taskId: number
  seq: number
  name: string
  status: string
  statusLabel: string
  completed: number
  planned: number
  percent: number
  assigneeName?: string | null
  isKey?: boolean
  isLast?: boolean
  outsourceStatus?: string | null
}

export interface WorkOrderTask {
  id: number
  woId: number
  woNo?: string | null
  seq: number
  processId?: number | null
  processName?: string | null
  processNameSnapshot?: string | null
  status: string
  statusLabel?: string | null
  taskType?: string | null
  taskTypeLabel?: string | null
  planQty: number
  goodQty: number
  defectQty: number
  dispatchedQty: number
  remainingQty?: number
  dispatchableQty?: number
  assigneeType?: string | null
  assigneeId?: number | null
  assigneeName?: string | null
  planStartAt?: string | null
  planEndAt?: string | null
  actualStartAt?: string | null
  actualEndAt?: string | null
  deviceId?: number | null
  isKey?: number
  isLast?: number
  outsourceStatus?: string | null
  outsourceOrderId?: number | null
  productName?: string | null
  productCode?: string | null
  unitName?: string | null
  allowedEvents?: string[]
  canDispatch?: boolean
  canStart?: boolean
  canFinish?: boolean
}

export interface WorkOrderRow {
  id: number
  woNo: string
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  planQty: number
  unitId?: number | null
  unitName?: string | null
  routeId?: number | null
  bomId?: number | null
  status: string
  statusLabel?: string | null
  priority?: string | null
  priorityLabel?: string | null
  source?: string | null
  sourceLabel?: string | null
  customerId?: number | null
  customerName?: string | null
  salesOrderId?: number | null
  planStartAt?: string | null
  planEndAt?: string | null
  actualStartAt?: string | null
  actualEndAt?: string | null
  goodQtyTotal?: number
  defectQtyTotal?: number
  outputQtyTotal?: number
  reportCount?: number
  isDelayed?: number
  delayLabel?: string | null
  ownerUserId?: number | null
  ownerName?: string | null
  deptId?: number | null
  remark?: string | null
  createdAt?: string | null
  taskTotal?: number
  taskDone?: number
  percent?: number
  /** 自定义字段值（键为后端 `field_key`，原始 snake_case）；列表与详情都返回。 */
  customFields?: Record<string, unknown>
}

export interface MaterialRow {
  materialId: number
  materialCode?: string | null
  materialName?: string | null
  spec?: string | null
  unitName?: string | null
  qtyPerUnit: number
  lossRate: number
  requireQty: number
  warehouseId?: number | null
  productId: number
  issuedQty: number
  returnedQty: number
  netIssuedQty: number
  remainingQty: number
  overIssuedQty: number
  stockQty: number
}

export interface MaterialSummary {
  woId: number
  woNo: string
  items: MaterialRow[]
  summary: {
    requiredTotal: number
    issuedTotal: number
    returnedTotal: number
    remainingTotal: number
    allIssued: boolean
  }
}

export interface WorkOrderProgress {
  taskTotal: number
  taskDone: number
  percent: number
  planQty: number
  goodQty: number
  outputQty: number
  defectQty: number
  finishRate: number
  outputRate: number
  reportCount: number
}

export interface WorkOrderDetail extends WorkOrderRow {
  allowedEvents?: string[]
  tasks?: WorkOrderTask[]
  processNodes?: ProcessNode[]
  progress?: WorkOrderProgress
  materials?: MaterialRow[]
  materialSummary?: MaterialSummary
  /** 后端返回的是报工**条数**（`ReportRepo.count_by_wo`），不是明细数组。 */
  reports?: number
}

export interface WorkOrderLinePayload {
  productId: number
  qty: number
  warehouseId?: number
  batchNo?: string
}

const WO_NUMS = NUM_KEYS
const MATERIAL_NUM_KEYS = [
  'qtyPerUnit', 'lossRate', 'requireQty', 'issuedQty', 'returnedQty',
  'netIssuedQty', 'remainingQty', 'overIssuedQty', 'stockQty',
]

function materialSummary(raw: MaterialSummary): MaterialSummary {
  return {
    ...raw,
    items: (raw.items ?? []).map((item) => numeric(item, MATERIAL_NUM_KEYS)),
    summary: raw.summary ?? {
      requiredTotal: 0, issuedTotal: 0, returnedTotal: 0, remainingTotal: 0, allIssued: false,
    },
  }
}

export const workOrderApi = {
  list: (query: Query = {}): Promise<PageData<WorkOrderRow>> =>
    http.get<PageData<WorkOrderRow>>('/work-orders', { query })
      .then((page) => ({ ...page, list: page.list.map((row) => numeric(row, WO_NUMS)) })),

  detail: (id: number): Promise<WorkOrderDetail> =>
    http.get<WorkOrderDetail>(`/work-orders/${id}`).then((data) => {
      const out = numeric(data, WO_NUMS, TASK_NUM_KEYS)
      if (out.materialSummary) out.materialSummary = materialSummary(out.materialSummary)
      return out
    }),

  create: (payload: Record<string, unknown>): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>('/work-orders', payload),

  update: (id: number, payload: Record<string, unknown>): Promise<WorkOrderDetail> =>
    http.put<WorkOrderDetail>(`/work-orders/${id}`, payload),

  remove: (id: number): Promise<{ deleted: boolean }> =>
    http.delete<{ deleted: boolean }>(`/work-orders/${id}`),

  start: (id: number): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/start`),
  withdraw: (id: number): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/withdraw`),
  finish: (id: number): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/finish`),
  cancel: (id: number, reason?: string): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/cancel`, { reason }),
  setUrgent: (id: number, urgent: boolean): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/urgent`, { urgent }),
  copy: (id: number, payload: Record<string, unknown> = {}): Promise<WorkOrderDetail> =>
    http.post<WorkOrderDetail>(`/work-orders/${id}/copy`, payload),
  split: (id: number, payload: Record<string, unknown>): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>(`/work-orders/${id}/split`, payload),
  merge: (payload: Record<string, unknown>): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>('/work-orders/merge', payload),
  batch: (payload: Record<string, unknown>): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>('/work-orders/batch', payload),

  tasks: (id: number): Promise<WorkOrderTask[]> =>
    http.get<WorkOrderTask[]>(`/work-orders/${id}/tasks`)
      .then((rows) => rows.map((row) => numeric(row, TASK_NUM_KEYS))),
  progress: (id: number): Promise<WorkOrderProgress> =>
    http.get<WorkOrderProgress>(`/work-orders/${id}/progress`),
  materials: (id: number): Promise<MaterialSummary> =>
    http.get<MaterialSummary>(`/work-orders/${id}/materials`).then(materialSummary),
  delayImpact: (id: number): Promise<Record<string, unknown>> =>
    http.get<Record<string, unknown>>(`/work-orders/${id}/delay-impact`),

  issueMaterial: (id: number, payload: {
    lines: WorkOrderLinePayload[]
    warehouseId?: number
    remark?: string
  }): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>(`/work-orders/${id}/issue-material`, payload),

  returnMaterial: (id: number, payload: {
    lines: WorkOrderLinePayload[]
    warehouseId?: number
    remark?: string
  }): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>(`/work-orders/${id}/return-material`, payload),
}

/* ------------------------------------------------------------------ 任务 */
/** 派工记录（`GET /tasks/{id}/dispatch-records`）。后端会补 `actionLabel` 与 from/to 名称。 */
export interface DispatchRecord {
  id: number
  taskId: number
  woId?: number | null
  action?: string | null
  actionLabel?: string | null
  fromType?: string | null
  fromId?: number | null
  fromName?: string | null
  toType?: string | null
  toId?: number | null
  toName?: string | null
  /** 新的指派对象名称（等同 toName，兼容旧字段名） */
  assigneeName?: string | null
  qty?: number | string
  reason?: string | null
  operatorId?: number | null
  createdAt?: string | null
  createdBy?: number | null
}

export const taskApi = {
  list: (query: Query = {}): Promise<PageData<WorkOrderTask>> =>
    http.get<PageData<WorkOrderTask>>('/tasks', { query })
      .then((page) => ({ ...page, list: page.list.map((row) => numeric(row, TASK_NUM_KEYS)) })),

  mine: (query: Query = {}): Promise<PageData<WorkOrderTask> | WorkOrderTask[]> =>
    http.get<PageData<WorkOrderTask> | WorkOrderTask[]>('/tasks/mine', { query }),

  available: (query: Query = {}): Promise<WorkOrderTask[]> =>
    http.get<WorkOrderTask[]>('/tasks/available', { query }),

  detail: (id: number): Promise<WorkOrderTask> =>
    http.get<WorkOrderTask>(`/tasks/${id}`).then((row) => numeric(row, TASK_NUM_KEYS)),

  dispatchRecords: (id: number): Promise<DispatchRecord[]> =>
    http.get<DispatchRecord[]>(`/tasks/${id}/dispatch-records`),

  dispatch: (id: number, payload: Record<string, unknown>): Promise<WorkOrderTask> =>
    http.post<WorkOrderTask>(`/tasks/${id}/dispatch`, payload),

  reassign: (id: number, payload: Record<string, unknown>): Promise<WorkOrderTask> =>
    http.post<WorkOrderTask>(`/tasks/${id}/reassign`, payload),

  batchDispatch: (payload: Record<string, unknown>): Promise<{
    success: number[]
    failed: Array<{ id: number; code: number; message: string }>
  }> => http.post<{ success: number[]; failed: Array<{ id: number; code: number; message: string }> }>(
    '/tasks/batch-dispatch', payload,
  ),

  claim: (id: number): Promise<WorkOrderTask> => http.post<WorkOrderTask>(`/tasks/${id}/claim`),
  release: (id: number): Promise<WorkOrderTask> => http.post<WorkOrderTask>(`/tasks/${id}/release`),
  start: (id: number): Promise<WorkOrderTask> => http.post<WorkOrderTask>(`/tasks/${id}/start`),
  finish: (id: number, payload: Record<string, unknown> = {}): Promise<WorkOrderTask> =>
    http.post<WorkOrderTask>(`/tasks/${id}/finish`, payload),
  skip: (id: number, payload: Record<string, unknown> = {}): Promise<WorkOrderTask> =>
    http.post<WorkOrderTask>(`/tasks/${id}/skip`, payload),
  reopen: (id: number): Promise<WorkOrderTask> => http.post<WorkOrderTask>(`/tasks/${id}/reopen`),
  reset: (id: number): Promise<WorkOrderTask> => http.post<WorkOrderTask>(`/tasks/${id}/reset`),
}

/* ------------------------------------------------------------------ 委外 */
export interface OutsourceOrder {
  id: number
  osNo: string
  taskId?: number | null
  woId?: number | null
  woNo?: string | null
  supplierId?: number | null
  supplierName?: string | null
  supplierCode?: string | null
  supplierContact?: string | null
  supplierPhone?: string | null
  processId?: number | null
  processName?: string | null
  taskSeq?: number | null
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  returnedQty: number
  defectQty: number
  receivedQty?: number
  remainingQty?: number
  percent?: number
  unitPrice?: number
  amount?: number
  status: string
  statusLabel?: string | null
  sentAt?: string | null
  expectReturnAt?: string | null
  returnedAt?: string | null
  note?: string | null
  isOverdue?: boolean
  allowedEvents?: string[]
  createdAt?: string | null
  stockOrders?: Array<Record<string, unknown>>
}

const OS_NUM_KEYS = [
  'qty', 'returnedQty', 'defectQty', 'receivedQty', 'remainingQty', 'percent',
  'unitPrice', 'amount', 'taskSeq',
]

export const outsourceApi = {
  list: (query: Query = {}): Promise<PageData<OutsourceOrder>> =>
    http.get<PageData<OutsourceOrder>>('/outsource-orders', { query })
      .then((page) => ({ ...page, list: page.list.map((row) => numeric(row, OS_NUM_KEYS)) })),

  detail: (id: number): Promise<OutsourceOrder> =>
    http.get<OutsourceOrder>(`/outsource-orders/${id}`).then((row) => numeric(row, OS_NUM_KEYS)),

  create: (payload: Record<string, unknown>): Promise<OutsourceOrder> =>
    http.post<OutsourceOrder>('/outsource-orders', payload),

  update: (id: number, payload: Record<string, unknown>): Promise<OutsourceOrder> =>
    http.put<OutsourceOrder>(`/outsource-orders/${id}`, payload),

  send: (id: number, payload: Record<string, unknown> = {}): Promise<OutsourceOrder> =>
    http.post<OutsourceOrder>(`/outsource-orders/${id}/send`, payload),

  receive: (id: number, payload: Record<string, unknown>): Promise<OutsourceOrder> =>
    http.post<OutsourceOrder>(`/outsource-orders/${id}/receive`, payload),

  cancel: (id: number, payload: Record<string, unknown> = {}): Promise<OutsourceOrder> =>
    http.post<OutsourceOrder>(`/outsource-orders/${id}/cancel`, payload),

  close: (id: number): Promise<OutsourceOrder> =>
    http.post<OutsourceOrder>(`/outsource-orders/${id}/close`),

  remove: (id: number): Promise<{ deleted: boolean }> =>
    http.delete<{ deleted: boolean }>(`/outsource-orders/${id}`),
}

/* ------------------------------------------------------------------ 工位机 */
export interface KioskMetrics {
  [key: string]: unknown
}

export const kioskApi = {
  board: (query: Query = {}): Promise<PageData<WorkOrderTask>> =>
    http.get<PageData<WorkOrderTask>>('/kiosk/board', { query })
      .then((page) => ({ ...page, list: page.list.map((row) => numeric(row, TASK_NUM_KEYS)) })),

  myTasks: (query: Query = {}): Promise<PageData<WorkOrderTask>> =>
    http.get<PageData<WorkOrderTask>>('/kiosk/tasks', { query })
      .then((page) => ({ ...page, list: page.list.map((row) => numeric(row, TASK_NUM_KEYS)) })),

  scan: (code: string): Promise<Record<string, unknown>> =>
    http.get<Record<string, unknown>>(`/kiosk/scan/${encodeURIComponent(code)}`),

  report: (payload: Record<string, unknown>): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>('/kiosk/reports', payload),

  metrics: (query: Query = {}): Promise<KioskMetrics> =>
    http.get<KioskMetrics>('/kiosk/metrics', { query }),

  device: (): Promise<Record<string, unknown>> => http.get<Record<string, unknown>>('/kiosk/device'),
}
