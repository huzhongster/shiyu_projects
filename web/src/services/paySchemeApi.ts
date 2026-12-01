/**
 * `/api/v1/pay-schemes` 计件/绩效工资方案。
 *
 * 后端字段（`pay_scheme` 表）：code / name / template / metric / expression /
 * unitPrice / minAmount / maxAmount / tierScope / tierMode / metricUnitId /
 * defectPricing / reworkPricing / allocationMethod / roundMode / status；
 * 详情额外返回阶梯 `tiers` 与成员分成 `splits`。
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

export interface PayTier {
  id?: number
  seq: number
  minQty: number
  maxQty?: number | null
  price: number
}

export interface PaySplit {
  id?: number
  employeeId: number
  ratio: number
}

export interface PayScheme {
  id: number
  code: string
  name: string
  template?: string | null
  metric: string
  expression?: string | null
  unitPrice?: number | null
  minAmount?: number | null
  maxAmount?: number | null
  tierScope: string
  tierMode: string
  metricUnitId?: number | null
  defectPricing?: string | null
  reworkPricing?: string | null
  allocationMethod?: string | null
  roundMode?: string | null
  status?: string
  priority?: number
  productId?: number | null
  processId?: number | null
  employeeId?: number | null
  remark?: string | null
  tiers?: PayTier[]
  splits?: PaySplit[]
  /** 列表富化字段（后端 `PaySchemeService.list_page` 补出） */
  tierCount?: number
  splitCount?: number
  employeeCount?: number
  productName?: string | null
  processName?: string | null
  metricUnitName?: string | null
  createdAt?: string
  updatedAt?: string
}

export interface SimulateResult {
  schemeId: number
  schemeCode: string
  template: string
  metric: string
  tierScope: string
  tierMode: string
  tierOffset: number
  qty: number
  unitPrice: number
  tierMinQty?: number | null
  amount: number
  clamped: boolean
  breakdown: Record<string, number>
  employees: Array<{ employeeId: number; ratio?: number; amount: number }>
  roundAdjust: number
}

export type PaySchemePayload = Partial<Omit<PayScheme, 'id' | 'tiers' | 'splits'>> & {
  code?: string
  name?: string
  tiers?: PayTier[]
  splits?: PaySplit[]
}

export const paySchemesApi = {
  list: (query: Query = {}): Promise<PageData<PayScheme>> =>
    http.get<PageData<PayScheme>>('/pay-schemes', { query }),
  detail: (id: number): Promise<PayScheme> => http.get<PayScheme>(`/pay-schemes/${id}`),
  create: (payload: PaySchemePayload): Promise<PayScheme> =>
    http.post<PayScheme>('/pay-schemes', payload),
  update: (id: number, payload: PaySchemePayload): Promise<PayScheme> =>
    http.put<PayScheme>(`/pay-schemes/${id}`, payload),
  remove: (id: number): Promise<{ deleted: boolean }> =>
    http.delete<{ deleted: boolean }>(`/pay-schemes/${id}`),
  simulate: (id: number, params: Query): Promise<SimulateResult> =>
    http.get<SimulateResult>(`/pay-schemes/${id}/simulate`, { query: params }),
}
