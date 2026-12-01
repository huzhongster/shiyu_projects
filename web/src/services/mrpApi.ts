/**
 * MRP 物料需求计划 API 客户端（第二批 PU-006~016）。
 *
 * 运算链路：BOM 逐层展开 → 低层码 → 净需求 → 批量规则 → 提前期倒推 → 建议转 PO。
 */

import { http } from './http'
import type { PageData } from './financeApi'

export interface MrpSource {
  type: string
  productId?: number
  parentId?: number
  parentCode?: string
  qty: number
}

export interface MrpSuggestion {
  id: number | null
  runId: number | null
  level: number
  productId: number
  productCode: string
  productName: string
  unitId: number | null
  unitName: string
  grossQty: number
  onHandQty: number
  inTransitQty: number
  wipQty: number
  allocatedQty: number
  safetyStock: number
  netQty: number
  suggestQty: number
  lotRule: string
  lotRuleLabel: string
  needDate: string | null
  suggestDate: string | null
  isOverdue: boolean
  leadTimeDays: number
  supplierId: number | null
  supplierName: string
  refPrice: number
  amount: number
  sources: MrpSource[]
  status: string
  statusLabel: string
  poId: number | null
  poNo: string | null
  remark: string | null
}

export interface MrpTrace {
  materialId: number
  materialCode: string
  materialName: string
  level: number
  grossQty: number
  onHandQty: number
  inTransitQty: number
  wipQty: number
  allocatedQty: number
  safetyStock: number
  netQty: number
  suggestQty: number
  lotRule: string
  lotRuleLabel: string
  needDate: string | null
  suggestDate: string | null
  leadTimeDays: number
}

export interface MrpRun {
  id?: number
  runNo?: string
  scope: string
  scopeLabel: string
  isSimulation: boolean
  durationMs: number
  orderCount: number
  materialCount: number
  suggestionCount: number
  overdueCount: number
  status?: string
  statusLabel?: string
  startedAt?: string | null
  operatorName?: string | null
  suggestions: MrpSuggestion[]
  trace: MrpTrace[]
}

export interface MrpRunRow {
  id: number
  runNo: string
  scope: string
  scopeLabel: string
  startedAt: string | null
  finishedAt: string | null
  durationMs: number
  orderCount: number
  materialCount: number
  suggestionCount: number
  overdueCount: number
  status: string
  statusLabel: string
  isSimulation: boolean
  operatorName: string | null
  remark: string | null
}

export interface MrpConvertResult {
  success: boolean
  orders: Array<{ poId: number; poNo: string; lines: number }>
  converted: number
}

export interface MrpPlanRow {
  id: number
  productId: number
  productCode: string
  productName: string
  warehouseId: number | null
  warehouseName: string
  lotRule: string
  lotRuleLabel: string
  lotSize: number
  minOrderQty: number
  coverDays: number
  leadTimeDays: number
  inspectionDays: number
  safetyStock: number
  supplierId: number | null
  supplierName: string
  refPrice: number
  status: string
  remark: string | null
}

export interface MrpMeta {
  scopes: Array<{ value: string; label: string }>
  lotRules: Array<{ value: string; label: string }>
  runStatuses: Array<{ value: string; label: string }>
  suggestStatuses: Array<{ value: string; label: string }>
}

export const mrpApi = {
  meta: () => http.get<MrpMeta>('/mrp/meta'),

  run: (payload: Record<string, unknown> = {}) =>
    http.post<MrpRun>('/mrp/run', payload),

  simulate: (payload: Record<string, unknown> = {}) =>
    http.post<MrpRun>('/mrp/simulate', payload),

  runs: (query: Record<string, unknown> = {}) =>
    http.get<PageData<MrpRunRow>>('/mrp/runs', { query }),

  runDetail: (id: number) => http.get<MrpRun>(`/mrp/runs/${id}`),

  suggestions: (query: Record<string, unknown> = {}) =>
    http.get<PageData<MrpSuggestion> & {
      summary: { amount: number; overdueCount: number }
    }>('/mrp/suggestions', { query }),

  convert: (payload: {
    suggestionIds: number[]
    overrides?: Array<{ suggestionId: number; qty?: number; price?: number }>
    supplierId?: number
    expectDate?: string
    warehouseId?: number
    note?: string
  }) => http.post<MrpConvertResult>('/mrp/suggestions/convert', payload),

  ignore: (suggestionIds: number[]) =>
    http.post<{ success: boolean; updated: number }>('/mrp/suggestions/ignore', {
      suggestionIds,
    }),

  plans: (query: Record<string, unknown> = {}) =>
    http.get<PageData<MrpPlanRow>>('/mrp/plans', { query }),

  savePlan: (payload: Record<string, unknown>) =>
    http.post<MrpPlanRow>('/mrp/plans', payload),

  deletePlan: (id: number) => http.delete<{ id: number }>(`/mrp/plans/${id}`),
}
