/**
 * `/api/v1/work-reports` 报工。
 *
 * 列表/详情字段与 `work_report` 表一致（已序列化为 camelCase）；
 * 创建时报工数量按录入单位换算为主单位，工资由后端计价引擎计算。
 */

import { http } from './http'

export type Query = Record<string, unknown>

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface ReportableTask {
  taskId: number
  woId: number
  woNo?: string | null
  productName?: string | null
  processId?: number | null
  processName?: string | null
  status: string
  planQty: number
  reportedQty: number
  remainingQty: number
}

export interface WorkReport {
  id: number
  reportNo: string
  woId: number
  woNo?: string | null
  taskId: number
  processId?: number | null
  productId?: number | null
  reporterId?: number | null
  reporterName?: string | null
  reportQty?: number | string
  goodQty?: number | string
  defectQty?: number | string
  durationMin?: number | string
  pricingType?: string
  unitPrice?: number | string
  wageAmount?: number | string
  approveStatus?: string
  approverName?: string | null
  approvedAt?: string | null
  rejectReason?: string | null
  reportDate?: string | null
  startAt?: string | null
  endAt?: string | null
  source?: string
  priceMissing?: number
  isCounted?: number
  isReverse?: number
  remark?: string | null
  createdAt?: string
  counted?: boolean
  /** 列表富化字段（后端 `list_page` 补充） */
  approveStatusLabel?: string | null
  sourceLabel?: string | null
  deviceLabel?: string | null
  statusText?: string | null
  processName?: string | null
  teamName?: string | null
  defects?: Array<Record<string, unknown>>
  auditLogs?: Array<Record<string, unknown>>
}

export interface WorkReportPayload {
  taskId: number
  goodQty?: number
  defectQty?: number
  unitId?: number | null
  defectItems?: Array<{ defectItemId: number; qty: number }>
  /** 报工员工（`employee.id`）；不传则用当前登录账号绑定的员工 */
  reporterId?: number | null
  employeeId?: number | null
  startAt?: string | null
  endAt?: string | null
  durationMin?: number | null
  metricQty?: number | null
  metricUnitId?: number | null
  sopAcknowledged?: boolean
  remark?: string | null
  clientUuid?: string
}

export interface ReportPreview {
  reportQty: number
  wageAmount: number
  priceMissing: boolean
  remainingQty: number
  overReport: boolean
  paySnapshot?: Record<string, unknown> | null
}

export const workReportsApi = {
  list: (query: Query = {}): Promise<PageData<WorkReport>> =>
    http.get<PageData<WorkReport>>('/work-reports', { query }),
  detail: (id: number): Promise<WorkReport> => http.get<WorkReport>(`/work-reports/${id}`),
  create: (payload: WorkReportPayload): Promise<WorkReport & { duplicated?: boolean }> =>
    http.post<WorkReport & { duplicated?: boolean }>('/work-reports', payload),
  update: (id: number, payload: Record<string, unknown>): Promise<WorkReport> =>
    http.put<WorkReport>(`/work-reports/${id}`, payload),
  remove: (id: number): Promise<{ deleted: boolean }> =>
    http.delete<{ deleted: boolean }>(`/work-reports/${id}`),
  reportableTasks: (query: Query = {}): Promise<ReportableTask[]> =>
    http.get<ReportableTask[]>('/work-reports/reportable-tasks', { query }),
  preview: (payload: WorkReportPayload): Promise<ReportPreview> =>
    http.post<ReportPreview>('/work-reports/preview', payload),
  submit: (id: number): Promise<WorkReport> => http.post<WorkReport>(`/work-reports/${id}/submit`),
  approve: (id: number, payload: Record<string, unknown> = {}): Promise<WorkReport> =>
    http.post<WorkReport>(`/work-reports/${id}/approve`, payload),
  reject: (id: number, payload: Record<string, unknown>): Promise<WorkReport> =>
    http.post<WorkReport>(`/work-reports/${id}/reject`, payload),
  reverse: (id: number, payload: Record<string, unknown> = {}): Promise<WorkReport> =>
    http.post<WorkReport>(`/work-reports/${id}/reverse`, payload),
  recent: (limit = 10): Promise<WorkReport[]> =>
    http.get<WorkReport[]>('/work-reports/recent', { query: { limit } }),
  /** 扫码解析：支持报工单号 / 任务二维码 / 工单号 */
  scan: (code: string): Promise<Record<string, unknown>> =>
    http.get<Record<string, unknown>>(`/work-reports/scan/${encodeURIComponent(code)}`),
  /** 批量审批：返回成功条数与逐条失败原因 */
  batchApprove: (payload: { ids: number[]; remark?: string }): Promise<{
    success: number
    failed: Array<{ id: number; code: number; message: string }>
  }> =>
    http.post<{ success: number; failed: Array<{ id: number; code: number; message: string }> }>(
      '/work-reports/batch-approve', payload,
    ),
  /** 记录 E-SOP 已阅读（报工前置门禁） */
  markSopViewed: (id: number): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>(`/work-reports/${id}/sop-viewed`),
}
