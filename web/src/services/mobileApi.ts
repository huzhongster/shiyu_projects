/**
 * `/api/v1/mobile` 工人端聚合接口。
 *
 * 工人端只关心四件事：扫码开工、今天挣了多少、我还有哪些活、工资对不对。
 * 首页由后端一次聚合（任务 + 最近报工 + 看板 + 个人工资），
 * 避免手机在车间弱网下并发打四五个接口。
 */

import { http } from './http'
import type { WorkReport } from './workReportApi'

export type Query = Record<string, unknown>

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
}

/** 首页「我的工资」卡片：未绑定工牌时一律为零值。 */
export interface MyWage {
  employeeId: number | null
  bound: boolean
  today: number
  month: number
  reportCount: number
  pendingApprovals: number
}

export interface MobileTask {
  id: number
  woId: number
  woNo?: string | null
  seq?: number | null
  processId?: number | null
  processName?: string | null
  processNameSnapshot?: string | null
  processNameText?: string | null
  status: string
  statusLabel?: string | null
  planQty?: number | string
  goodQty?: number | string
  defectQty?: number | string
  productName?: string | null
  assigneeName?: string | null
  canStart?: boolean
  canFinish?: boolean
  remainingQty?: number | string
  allowedEvents?: string[]
  /** 列表接口不下发，详情接口会带 */
  woStatus?: string | null
  dispatchRecords?: Record<string, unknown>[]
  workOrder?: {
    id: number
    woNo: string
    productName?: string | null
    planQty: number
    status: string
    statusLabel?: string | null
    priority?: string | null
  } | null
}

export interface MobileHome {
  tasks: PageData<MobileTask>
  recentReports: WorkReport[]
  dashboard: Record<string, unknown>
  myWage: MyWage
}

export interface BindStatus {
  bound: boolean
  employee: {
    id: number
    employeeNo: string
    name: string
    deptId?: number | null
    payType?: string | null
  } | null
}

/** 报工试算：不落库，只告诉工人「这一单能挣多少 / 还剩多少」。 */
export interface ReportPreview {
  reportQty: number
  wageAmount: number
  priceMissing?: boolean
  remainingQty?: number
  overReport?: boolean
  paySnapshot?: Record<string, unknown> | null
}

export interface ReportForm {
  task: MobileTask & Record<string, unknown>
  preview: ReportPreview
  /** 未绑定工牌：表单能打开，但要先选「我是谁」 */
  needsReporter?: boolean
}

export interface ReportPayload {
  taskId: number
  goodQty: number
  defectQty?: number
  defectItems?: { defectItemId: number; qty: number }[]
  reporterId?: number | null
  device?: string
  remark?: string
  /** 幂等键：同一张卡重复点提交不会记两笔 */
  clientUuid?: string
}

/** 日工资明细（`/wage/mine` / `/wage/daily`）。 */
export interface WageDailyRow {
  id: number
  employeeId: number
  employeeName?: string | null
  /** `YYYY-MM-DD`，后端按归属日期落库 */
  workDate: string
  periodMonth?: string
  pieceQty?: number | string
  pieceAmount?: number | string
  timeAmount?: number | string
  pointAmount?: number | string
  adjustAmount?: number | string
  deductAmount?: number | string
  totalAmount?: number | string
  reportCount?: number
  locked?: number
}

export interface WageDailyResult {
  list: WageDailyRow[]
  /** 期间合计 */
  total: number
  count: number
  /** 期间月，`YYYY-MM` */
  month: string
}

export const mobileApi = {
  home: () => http.get<MobileHome>('/mobile/home'),
  tasks: (query: Query = {}) => http.get<PageData<MobileTask>>('/mobile/tasks', { query }),
  availableTasks: (query: Query = {}) =>
    http.get<PageData<MobileTask>>('/mobile/available-tasks', { query }),
  taskDetail: (taskId: number) => http.get<MobileTask>(`/tasks/${taskId}`),
  claim: (taskId: number) => http.post<Record<string, unknown>>(`/tasks/${taskId}/claim`),
  release: (taskId: number) => http.post<Record<string, unknown>>(`/tasks/${taskId}/release`),
  start: (taskId: number) => http.post<Record<string, unknown>>(`/tasks/${taskId}/start`, {}),
  finish: (taskId: number) => http.post<Record<string, unknown>>(`/tasks/${taskId}/finish`, {}),

  bindStatus: () => http.get<BindStatus>('/mobile/bind'),
  bind: (payload: { employeeNo?: string; employeeId?: number }) =>
    http.post<BindStatus>('/mobile/bind', payload),
  unbind: () => http.delete<{ success: boolean; bound: boolean }>('/mobile/bind'),

  reportForm: (taskId: number, query: Query = {}) =>
    http.get<ReportForm>(`/mobile/report-form/${taskId}`, { query }),
  createReport: (payload: ReportPayload) =>
    http.post<WorkReport>('/mobile/reports', { ...payload, source: 'MOBILE', device: 'MOBILE' }),
  myReports: (query: Query = {}) => http.get<PageData<WorkReport>>('/mobile/reports', { query }),

  scan: (code: string) =>
    http.get<Record<string, unknown>>(`/mobile/scan/${encodeURIComponent(code)}`),
  profile: () => http.get<Record<string, unknown>>('/mobile/profile'),
  device: () => http.get<Record<string, unknown>>('/mobile/device'),
  /** 我的工资（`/wage/mine`）：未绑定工牌时后端返回 40303，页面据此给引导。 */
  mineWage: (query: Query = {}) => http.get<WageDailyResult>('/wage/mine', { query }),
}

export default mobileApi
