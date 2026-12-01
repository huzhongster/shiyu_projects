/**
 * 工资调整单（RPT-05）。
 *
 * 调整单是「绩效之外」的人工加减项：`金额` 可正可负，正数进加项、负数进扣项，
 * 最终并入当月工资核算（后端 `approved_sum` 按正负分桶）。
 *
 * 必须尊重的后端规则：
 * - 工资期间 `LOCKED` 时不能新建调整单（`PERIOD_LOCKED`）；
 * - 调整金额不能为 0（`QTY_RULE`）；
 * - 驳回原因必填；
 * - `APPROVED` 的调整单不允许删除。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 类型 */

export type AdjustmentStatus = 'DRAFT' | 'PENDING' | 'APPROVED' | 'REJECTED'

export type AdjustmentEvent = 'SUBMIT' | 'APPROVE' | 'REJECT' | 'DELETE'

export type WagePeriodStatus = 'OPEN' | 'LOCKED'

export interface WageAdjustmentRow {
  id: number
  adjustNo: string
  employeeId: number
  employeeName?: string | null
  /** 期间月，格式 `YYYY-MM` */
  periodMonth: string
  /** 调整类型，默认 `BONUS`（后端不做枚举校验，前端负责给出可读项） */
  adjustType: string
  /** Numeric(18,2) → 字符串，正数为加项、负数为扣项 */
  amount: number | string
  reason?: string | null
  approvalStatus: AdjustmentStatus
  approverId?: number | null
  approvedAt?: string | null
  rejectReason?: string | null
  /** 是否需要二级审批 */
  secondLevel?: boolean
  /** 是否计入工资核算 */
  effective?: boolean
  createdAt?: string | null
  updatedAt?: string | null
  remark?: string | null
}

export interface WageAdjustmentPayload {
  employeeId: number
  /** `YYYY-MM`（也接受 `YYYY-MM-DD`，后端只取月份） */
  month: string
  adjustType: string
  /** 允许负数；0 会被后端拒绝 */
  amount: number
  reason?: string
  secondLevel?: boolean
}

export interface WageAdjustmentQuery {
  keyword?: string
  approvalStatus?: AdjustmentStatus | ''
  employeeId?: number
  periodMonth?: string
  adjustType?: string
  page?: number
  pageSize?: number
}

export interface WageAdjustmentListResult {
  list: WageAdjustmentRow[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface WagePeriod {
  id: number
  periodMonth: string
  status: WagePeriodStatus
  lockedAt?: string | null
  remark?: string | null
}

export interface EmployeeOption {
  id: number
  label: string
  code?: string | null
}

export interface BatchApproveResult {
  success: number
  failed: { id: number; code?: number; message?: string }[]
}

/* ------------------------------------------------------------------ 枚举 */

export const ADJUST_TYPES: { value: string; label: string }[] = [
  { value: 'BONUS', label: '奖励 / 补贴' },
  { value: 'DEDUCT', label: '扣款 / 处罚' },
  { value: 'ATTENDANCE', label: '考勤调整' },
  { value: 'QUALITY', label: '质量奖惩' },
  { value: 'OTHER', label: '其他' },
]

export const ADJUST_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  ADJUST_TYPES.map((item) => [item.value, item.label]),
)

export const ADJUSTMENT_STATUS_LABEL: Record<AdjustmentStatus, string> = {
  DRAFT: '草稿',
  PENDING: '待审批',
  APPROVED: '已批准',
  REJECTED: '已驳回',
}

/** 与后端 `MACHINES['adjustment']` 对齐（`WITHDRAW` 机器支持，但没有对外路由，故不暴露） */
export const ADJUSTMENT_EVENTS: Record<AdjustmentStatus, AdjustmentEvent[]> = {
  DRAFT: ['SUBMIT', 'APPROVE', 'DELETE'],
  PENDING: ['APPROVE', 'REJECT'],
  APPROVED: [],
  REJECTED: ['SUBMIT'],
}

export const ADJUSTMENT_EVENT_LABEL: Record<AdjustmentEvent, string> = {
  SUBMIT: '提交',
  APPROVE: '批准',
  REJECT: '驳回',
  DELETE: '删除',
}

const clean = (query: WageAdjustmentQuery): Record<string, unknown> => {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    out[key] = value
  }
  return out
}

/* ------------------------------------------------------------------ 接口 */

export const wageApi = {
  adjustments: (query: WageAdjustmentQuery = {}) =>
    http.get<WageAdjustmentListResult>('/wage/adjustments', { query: clean(query) }),

  createAdjustment: (payload: WageAdjustmentPayload) =>
    http.post<WageAdjustmentRow>('/wage/adjustments', payload),

  submitAdjustment: (id: number) =>
    http.post<WageAdjustmentRow>(`/wage/adjustments/${id}/submit`),

  /** 批准（草稿被批准时后端会自动提交，一步到位） */
  approveAdjustment: (id: number) =>
    http.post<WageAdjustmentRow>(`/wage/adjustments/${id}/approve`, {}),

  rejectAdjustment: (id: number, reason: string) =>
    http.post<WageAdjustmentRow>(`/wage/adjustments/${id}/reject`, { reason }),

  batchApprove: (ids: number[]) =>
    http.post<BatchApproveResult>('/wage/adjustments/batch-approve', { ids }),

  deleteAdjustment: (id: number) => http.delete<{ success: boolean; id: number }>(
    `/wage/adjustments/${id}`,
  ),

  /** 工资期间（`LOCKED` 的月份不能新建调整单） */
  periods: () => http.get<WagePeriod[]>('/wage/periods'),

  /** 员工下拉（复用主数据通用 options 接口） */
  employees: (keyword?: string) =>
    http.get<EmployeeOption[]>('/employees/options', {
      query: { keyword, limit: 200 },
    }),
}

export default wageApi
