/**
 * 报废单（MF-032 / QM-020）。
 *
 * 与「不良记录直接扣库存」不同，报废单是**可审计的独立单据**：
 * `草稿 → 待审批 → 已批准 → 已出库`，驳回后可再提交，草稿可撤销。
 *
 * 前端必须尊重三条后端规则（否则会拿到 40013 / 40302）：
 * - 只有 `APPROVED` 能执行出库 `execute`，且出库只发生一次；
 * - 申请人不能自批（`approve` / `reject` 会 40302）；
 * - `PENDING` 状态不能撤销，只能撤回 `withdraw` 回到草稿。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 类型 */

export type ScrapStatus =
  | 'DRAFT'
  | 'PENDING'
  | 'APPROVED'
  | 'REJECTED'
  | 'EXECUTED'
  | 'CANCELLED'

export type ScrapResponsibility = 'SELF' | 'SUPPLIER' | 'CUSTOMER' | 'OTHER'

/** 后端状态机允许事件（与 `scrap_service._STATUS_MACHINE` 一致） */
export type ScrapEvent =
  | 'SUBMIT'
  | 'WITHDRAW'
  | 'APPROVE'
  | 'REJECT'
  | 'EXECUTE'
  | 'CANCEL'
  | 'DELETE'

export interface ScrapOrderRow {
  id: number
  scrapNo: string
  woId?: number | null
  woNo?: string | null
  taskId?: number | null
  processId?: number | null
  processName?: string | null
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  batchNo?: string | null
  warehouseId?: number | null
  warehouseName?: string | null
  /** 报废数量（后端 Numeric → 字符串，请用 toNumber 转换） */
  qty: number | string
  unitCost?: number | string | null
  amount?: number | string | null
  defectItemId?: number | null
  defectItemName?: string | null
  defectRecordId?: number | null
  reason?: string | null
  responsibility?: ScrapResponsibility | null
  responsibilityLabel?: string | null
  status: ScrapStatus
  statusLabel?: string | null
  /** 当前状态可执行的动作（列表与详情都返回，按钮照此渲染） */
  allowedEvents?: ScrapEvent[]
  applyUserId?: number | null
  applyName?: string | null
  approvedBy?: number | null
  approvedName?: string | null
  approvedAt?: string | null
  rejectReason?: string | null
  executedAt?: string | null
  stockOrderId?: number | null
  stockOrderNo?: string | null
  cancelReason?: string | null
  createdAt?: string | null
  updatedAt?: string | null
  remark?: string | null
}

export interface ScrapOrderDetail extends ScrapOrderRow {
  /** 当前状态可执行的动作，页面按钮直接照着渲染，避免前端重复实现状态机 */
  allowedEvents: ScrapEvent[]
}
export interface ScrapOrderPayload {
  productId?: number
  qty?: number | string
  unitCost?: number | string | null
  warehouseId?: number | null
  defectItemId?: number | null
  woId?: number | null
  taskId?: number | null
  batchNo?: string | null
  reason?: string | null
  responsibility?: ScrapResponsibility
}

export interface ScrapQuery {
  keyword?: string
  status?: ScrapStatus | ''
  responsibility?: ScrapResponsibility | ''
  productId?: number
  woId?: number
  dateFrom?: string
  dateTo?: string
  page?: number
  pageSize?: number
}

export interface ScrapStatusBucket {
  count: number
  qty: number
  amount: number
}

export interface ScrapStats {
  byStatus: Record<string, ScrapStatusBucket>
  statusLabels: Record<string, string>
  totalCount: number
  totalQty: number
  /** 计入质量成本的报废损失（仅 APPROVED / EXECUTED） */
  costAmount: number
}

export interface ScrapMeta {
  status: Record<string, string>
  responsibility: Record<string, string>
  /** 单号规则预览，如 `SC20261102001` */
  scrapNoRule: string
}

export interface ScrapListResult {
  list: ScrapOrderRow[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

const clean = (query: ScrapQuery): Record<string, unknown> => {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    out[key] = value
  }
  return out
}

/* ------------------------------------------------------------------ 接口 */

export const scrapApi = {
  /** 枚举字典 + 单号规则预览 */
  meta: () => http.get<ScrapMeta>('/scrap-orders/meta'),

  /** 顶部汇总卡：各状态单据数 + 报废损失金额 */
  stats: (query: ScrapQuery = {}) =>
    http.get<ScrapStats>('/scrap-orders/stats', { query: clean(query) }),

  list: (query: ScrapQuery = {}) =>
    http.get<ScrapListResult>('/scrap-orders', { query: clean(query) }),

  detail: (id: number) => http.get<ScrapOrderDetail>(`/scrap-orders/${id}`),

  create: (payload: ScrapOrderPayload) => http.post<ScrapOrderRow>('/scrap-orders', payload),

  update: (id: number, payload: ScrapOrderPayload) =>
    http.put<ScrapOrderRow>(`/scrap-orders/${id}`, payload),

  remove: (id: number) => http.delete<{ success?: string[] }>(`/scrap-orders/${id}`),

  /* -------------------------------------------------------------- 状态流转 */
  submit: (id: number) => http.post<ScrapOrderRow>(`/scrap-orders/${id}/submit`),
  withdraw: (id: number) => http.post<ScrapOrderRow>(`/scrap-orders/${id}/withdraw`),
  approve: (id: number) => http.post<ScrapOrderRow>(`/scrap-orders/${id}/approve`),
  reject: (id: number, reason: string) =>
    http.post<ScrapOrderRow>(`/scrap-orders/${id}/reject`, { reason }),
  /** 执行报废出库（仅已批准可用，出库单号回写到单据） */
  execute: (id: number) => http.post<ScrapOrderRow>(`/scrap-orders/${id}/execute`),
  cancel: (id: number, reason?: string) =>
    http.post<ScrapOrderRow>(`/scrap-orders/${id}/cancel`, reason ? { reason } : {}),
}

export default scrapApi
