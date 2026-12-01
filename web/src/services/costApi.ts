/**
 * 订单成本与毛利 API 客户端（第二批 FN-016~023）。
 *
 * 主入口：`GET /cost/orders`（订单成本列表 + 汇总）、`GET /cost/orders/{soId}`
 * （单订单五类成本 + 工单明细）、`/drill`（成本穿透）、`/snapshot`（成本快照）。
 */

import { http } from './http'
import type { PageData } from './financeApi'

export interface CostBreakdownItem {
  type: string
  label: string
  amount: number
}

export interface CostItem {
  costType: string
  costTypeLabel: string
  refType: string
  refId: number
  refNo: string
  productId: number | null
  qty: number
  unitCost: number
  amount: number
  priceSource: string
  priceSourceLabel: string
  occurDate: string | null
}

export interface CostWorkOrder {
  woId: number
  woNo: string
  productId: number | null
  productCode: string
  productName: string
  planQty: number
  outputQty: number
  status: string
  isFinished: boolean
  hours: number
  material: number
  labor: number
  outsource: number
  scrap: number
  overhead: number
  total: number
  unitCost: number
  items: CostItem[]
}

export interface OrderCost {
  soId: number
  soNo: string
  customerId: number | null
  customerName: string
  orderDate: string | null
  status: string
  revenue: number
  materialCost: number
  laborCost: number
  outsourceCost: number
  overheadCost: number
  scrapCost: number
  totalCost: number
  grossProfit: number
  grossMargin: number
  isFinished: boolean
  stage: string
  stageLabel: string
  workOrderCount: number
  hours: number
  outputQty: number
  costBreakdown: CostBreakdownItem[]
  overheadRules: Array<{
    ruleId: number
    ruleNo: string
    ruleName: string
    basis: string
    basisLabel: string
    rate: number
    pool: number
  }>
  workOrders: CostWorkOrder[]
}

export interface CostSummary {
  count: number
  revenue: number
  totalCost: number
  grossProfit: number
  grossMargin: number
  lossCount: number
  marginThreshold: number
}

export interface CostDrill {
  order: {
    soId: number
    soNo: string
    customerName: string
    revenue: number
    totalCost: number
    grossProfit: number
    grossMargin: number
    stage: string
    stageLabel: string
  }
  workOrders: CostWorkOrder[]
  materials: Array<{
    txnId: number
    woId: number
    orderNo: string
    bizType: string
    bizTypeLabel: string
    productId: number
    qty: number
    unitCost: number
    amount: number
    occurAt: string | null
  }>
  reports: Array<{
    reportId: number
    reportNo: string
    woId: number
    processId: number
    reporterName: string
    goodQty: number
    durationMin: number
    wageAmount: number
    reportDate: string | null
  }>
  costBreakdown: CostBreakdownItem[]
  hours: number
  outputQty: number
}

export interface CostSnapshot {
  id: number
  snapshotNo: string
  soId: number
  soNo: string
  customerName: string
  revenue: number
  materialCost: number
  laborCost: number
  outsourceCost: number
  overheadCost: number
  scrapCost: number
  totalCost: number
  grossProfit: number
  grossMargin: number
  isLoss: boolean
  marginThreshold: number
  status: string
  statusLabel: string
  frozenAt: string | null
  workOrderCount: number
  note: string | null
}

export interface CostMeta {
  costTypes: Array<{ value: string; label: string }>
  priceSources: Array<{ value: string; label: string }>
  overheadBases: Array<{ value: string; label: string }>
  snapshotStatuses: Array<{ value: string; label: string }>
  defaultMarginThreshold: number
}

export const costApi = {
  meta: () => http.get<CostMeta>('/cost/meta'),

  orders: (query: Record<string, unknown> = {}) =>
    http.get<PageData<OrderCost> & { summary: CostSummary }>('/cost/orders', { query }),

  lossOrders: (query: Record<string, unknown> = {}) =>
    http.get<PageData<OrderCost> & { summary: CostSummary }>('/cost/orders/loss', {
      query,
    }),

  order: (soId: number) => http.get<OrderCost>(`/cost/orders/${soId}`),

  drill: (soId: number) => http.get<CostDrill>(`/cost/orders/${soId}/drill`),

  collect: (soId: number) => http.post<OrderCost>(`/cost/orders/${soId}/collect`, {}),

  snapshot: (soId: number, payload: Record<string, unknown> = {}) =>
    http.post<CostSnapshot>(`/cost/orders/${soId}/snapshot`, payload),

  snapshots: (query: Record<string, unknown> = {}) =>
    http.get<PageData<CostSnapshot>>('/cost/snapshots', { query }),
}
