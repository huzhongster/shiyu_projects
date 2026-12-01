/**
 * 质检抽样与让步接收 API 客户端（QM-003 / QM-008 / QM-010 / QM-011 / QM-021）。
 *
 * 与 `quotationApi` 一致：**不做离线 mock 降级**，后端不可达时由页面的
 * `CfgLayout` 展示错误态 + 重试按钮，避免演示数据掩盖真实业务错误。
 * 后端以字符串返回 Decimal（`"20.0000"`），此层统一转 number。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 类型 */
export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

/** 抽样方案（`sampling_plan`）。 */
export interface SamplingPlan {
  id: number
  code: string
  name: string
  scope: string
  level: string
  levelLabel?: string | null
  aql: number
  aqlCritical?: number | null
  fixedSampleSize?: number | null
  maxSampleSize?: number | null
  productId?: number | null
  productCategory?: string | null
  isDefault: boolean | number
  status: string
  note?: string | null
}

export interface SamplingPlanPayload {
  code?: string
  name?: string
  scope?: string
  level?: string
  aql?: number
  aqlCritical?: number | null
  fixedSampleSize?: number | null
  maxSampleSize?: number | null
  productId?: number | null
  productCategory?: string | null
  isDefault?: boolean
  status?: string
  note?: string | null
}

/** 抽样试算结果（不落库）。 */
export interface SamplingPreview {
  level: string
  levelLabel?: string | null
  aql: number
  codeLetter?: string | null
  sampleSize: number
  ac: number
  re: number
  mode: string
  fullInspection: boolean
  capped: boolean
  lotSize: number
  planId?: number | null
  planCode?: string | null
  planName?: string | null
  source: 'PLAN' | 'INLINE' | string
}

/** AQL 字码表（`GET /quality/sampling/aql-table`）。 */
export interface AqlTable {
  levels: Array<{ value: string; label: string }>
  aqls: number[]
  lotRanges: Array<{ low: number; high: number | null; letters: string[] }>
  sampleSizes: number[]
  maxAc: number
}

/** 让步接收单（`concession_order`）。 */
export interface Concession {
  id: number
  concessionNo: string
  source: string
  sourceLabel?: string | null
  inspectionId?: number | null
  insNo?: string | null
  receiptId?: number | null
  woId?: number | null
  woNo?: string | null
  shipmentId?: number | null
  shipmentNo?: string | null
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  batchNo?: string | null
  qty: number
  defectDesc?: string | null
  severity: string
  severityLabel?: string | null
  discountAmount: number
  status: string
  statusLabel?: string | null
  techUserName?: string | null
  techComment?: string | null
  techAt?: string | null
  customerContact?: string | null
  customerComment?: string | null
  customerAt?: string | null
  validUntil?: string | null
  releasedQty: number
  releasedAt?: string | null
  closedAt?: string | null
  createdAt?: string | null
  note?: string | null
  allowedEvents?: string[]
}

export interface ConcessionPayload {
  source?: string
  inspectionId?: number | null
  receiptId?: number | null
  woId?: number | null
  shipmentId?: number | null
  productId?: number | null
  productName?: string | null
  batchNo?: string | null
  qty?: number
  defectDesc?: string | null
  severity?: string
  discountAmount?: number
  customerContact?: string | null
  validUntil?: string | null
  note?: string | null
}

export interface ConcessionMeta {
  status: Record<string, string>
  source: Record<string, string>
  severity: Record<string, string>
  severityTones: Record<string, string>
  requireCustomer: boolean
}

export interface ConcessionStats {
  total: number
  buckets: Array<{ code: string; label: string; count: number }>
  pendingTech: number
  pendingCustomer: number
  approved: number
  releasedQty: number
  discountAmount: number
}

/** 检验单（只列抽样相关字段，其余字段按需透传）。 */
export interface InspectionSampling {
  lotSize: number
  samplingPlanId?: number | null
  samplingLevel?: string | null
  samplingLevelLabel?: string | null
  aql?: number | null
  sampleSize?: number | null
  ac?: number | null
  re?: number | null
  judgementSource?: string | null
  keyFailed?: boolean
}

/** 卡点视图（`GET /quality/gate/scopes`）。 */
export interface GateScope {
  scope: string
  label: string
  enabled: boolean
}

/* ------------------------------------------------------------------ 工具 */
export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

const PLAN_NUMS = ['aql', 'aqlCritical', 'fixedSampleSize', 'maxSampleSize', 'productId']
const CONCESSION_NUMS = ['qty', 'discountAmount', 'releasedQty', 'inspectionId', 'receiptId', 'woId', 'shipmentId']

function numeric<T>(row: T, keys: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  return out as T
}

function numericList<T>(rows: T[], keys: string[]): T[] {
  return (rows ?? []).map((row) => numeric(row, keys))
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

/* ------------------------------------------------------------------ 接口 */
export const qcAqlApi = {
  /* ---- 字码表与试算 ---- */
  aqlTable: () => http.get<AqlTable>('/quality/sampling/aql-table'),

  preview: (payload: {
    lotSize?: number
    level?: string
    aql?: number
    scope?: string
    productId?: number
    samplingPlanId?: number
    fixedSampleSize?: number
    maxSampleSize?: number
    autoPlan?: boolean
  }) =>
    http.post<SamplingPreview>('/quality/sampling/preview', payload).then((data) => numeric(data, ['aql', 'lotSize'])),

  /* ---- 抽样方案 ---- */
  plans: (query: PageQuery = {}) =>
    http
      .get<PageData<SamplingPlan>>('/quality/sampling/plans', { query: clean(query) })
      .then((data) => ({ ...data, list: numericList(data?.list ?? [], PLAN_NUMS) })),

  planDetail: (id: number) =>
    http.get<SamplingPlan>(`/quality/sampling/plans/${id}`).then((data) => numeric(data, PLAN_NUMS)),

  defaultPlan: (query: { scope?: string; productId?: number } = {}) =>
    http.get<SamplingPlan | null>('/quality/sampling/plans/default', { query: clean(query) }),

  createPlan: (payload: SamplingPlanPayload) =>
    http.post<SamplingPlan>('/quality/sampling/plans', payload),

  updatePlan: (id: number, payload: SamplingPlanPayload) =>
    http.put<SamplingPlan>(`/quality/sampling/plans/${id}`, payload),

  deletePlan: (id: number) => http.delete<{ success: boolean }>(`/quality/sampling/plans/${id}`),

  /* ---- 检验单卡点建单与判定 ---- */
  fromReceipt: (receiptId: number, body: Record<string, unknown> = {}) =>
    http.post<Record<string, unknown>>(`/quality/inspections/from-receipt/${receiptId}`, body),

  fromShipment: (shipmentId: number, body: Record<string, unknown> = {}) =>
    http.post<Record<string, unknown>>(`/quality/inspections/from-shipment/${shipmentId}`, body),

  fromWorkOrder: (woId: number, body: Record<string, unknown> = {}) =>
    http.post<Record<string, unknown>>(`/quality/inspections/from-work-order/${woId}`, body),

  fromBatch: (batchNo: string, body: Record<string, unknown> = {}) =>
    http.post<Record<string, unknown>>(`/quality/inspections/from-batch/${encodeURIComponent(batchNo)}`, body),

  judgeInspection: (id: number, body: Record<string, unknown>) =>
    http.post<Record<string, unknown>>(`/quality/inspections/${id}/judge`, body),

  /* ---- 让步接收 ---- */
  concessionMeta: () => http.get<ConcessionMeta>('/quality/concessions/meta'),

  concessionStats: () => http.get<ConcessionStats>('/quality/concessions/stats'),

  concessions: (query: PageQuery = {}) =>
    http
      .get<PageData<Concession>>('/quality/concessions', { query: clean(query) })
      .then((data) => ({ ...data, list: numericList(data?.list ?? [], CONCESSION_NUMS) })),

  concessionDetail: (id: number) =>
    http.get<Concession>(`/quality/concessions/${id}`).then((data) => numeric(data, CONCESSION_NUMS)),

  concessionsOfInspection: (inspectionId: number) =>
    http
      .get<{ list: Concession[] }>(`/quality/inspections/${inspectionId}/concessions`)
      .then((data) => numericList(data?.list ?? [], CONCESSION_NUMS)),

  createConcession: (payload: ConcessionPayload) =>
    http.post<Concession>('/quality/concessions', payload),

  updateConcession: (id: number, payload: ConcessionPayload) =>
    http.put<Concession>(`/quality/concessions/${id}`, payload),

  deleteConcession: (id: number) => http.delete<{ success: boolean }>(`/quality/concessions/${id}`),

  submitConcession: (id: number) => http.post<Concession>(`/quality/concessions/${id}/submit`),

  techApprove: (id: number, payload: { comment: string; discountAmount?: number; validUntil?: string | null }) =>
    http.post<Concession>(`/quality/concessions/${id}/tech-approve`, payload),

  techReject: (id: number, comment: string) =>
    http.post<Concession>(`/quality/concessions/${id}/tech-reject`, { comment }),

  customerApprove: (id: number, body: { comment?: string; customerContact?: string } = {}) =>
    http.post<Concession>(`/quality/concessions/${id}/customer-approve`, body),

  customerReject: (id: number, comment: string) =>
    http.post<Concession>(`/quality/concessions/${id}/customer-reject`, { comment }),

  skipCustomer: (id: number, comment = '') =>
    http.post<Concession>(`/quality/concessions/${id}/skip-customer`, { comment }),

  closeConcession: (id: number) => http.post<Concession>(`/quality/concessions/${id}/close`),

  cancelConcession: (id: number, reason = '') =>
    http.post<Concession>(`/quality/concessions/${id}/cancel`, { reason }),

  /* ---- 卡点自检（运营排查用） ---- */
  gateScopes: () =>
    http
      .get<{ enabled: boolean; list: Array<{ value: string; label: string }> }>('/quality/gate/scopes')
      .then((data) => ({ enabled: Boolean(data?.enabled), list: data?.list ?? [] })),

  gateCheck: (body: {
    scope: string
    productId?: number
    batchNo?: string
    woId?: number
    receiptId?: number
    shipmentId?: number
  }) => http.post<Record<string, unknown>>('/quality/gate/check', body),
}
