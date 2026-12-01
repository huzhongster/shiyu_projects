/**
 * 财务域 API 客户端（第二批 FN-007~015）。
 *
 * 覆盖：应收/应付凭证、收付款单与核销、账龄、对账单、财务概览与元数据。
 * 所有列表接口都返回 `{ list, total, page, pageSize, totalPages }`。
 */

import { http } from './http'

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface Option {
  id: number
  code: string
  label: string
}

export type InvoiceDirection = 'AR' | 'AP'
export type SettlementDirection = 'RECEIPT' | 'PAYMENT'

export interface FinanceInvoice {
  id: number
  docNo: string
  direction: InvoiceDirection
  partnerId: number | null
  partnerName: string | null
  sourceType: string
  sourceLabel: string
  sourceNo: string | null
  orderNo: string | null
  docDate: string | null
  dueDate: string | null
  creditDays: number | null
  amount: number
  settledAmount: number
  balance: number
  status: string
  statusLabel: string
  badDebtStatus: string | null
  agingDays: number | null
  agingBucket: string | null
  isOverdue: boolean
  overdueDays: number | null
  level: string | null
  levelLabel: string | null
  remark: string | null
  allocations?: InvoiceAllocation[]
  allowedEvents?: string[]
}

export interface InvoiceAllocation {
  id: number
  docId: number
  docNo: string
  invoiceId: number
  invoiceNo: string
  amount: number
  allocatedAt: string | null
  docDate: string | null
  method: string | null
  methodLabel: string | null
}

export interface AgingBucket {
  key: string
  label: string
  amount: number
}

export interface InvoiceStats {
  direction: string
  count: number
  totalAmount: number
  settledAmount: number
  balance: number
  overdueCount: number
  overdueAmount: number
  badDebtAmount: number
  buckets: AgingBucket[]
}

export interface OverdueLevel {
  value: string
  label: string
  threshold: number
  count: number
  amount: number
}

export interface FinanceOverview {
  receivable: InvoiceStats
  payable: InvoiceStats
  receivableOverdue: { count: number; amount: number; levels: OverdueLevel[] }
  payableOverdue: { count: number; amount: number; levels: OverdueLevel[] }
  topReceivables: Array<{ partnerId: number; partnerName: string; amount: number }>
}

export interface AgingPartnerRow {
  partnerId: number
  partnerName: string
  count: number
  b0_30: number
  b31_60: number
  b61_90: number
  b90p: number
  total: number
}

export interface AgingResult {
  direction: string
  asOf: string
  buckets: AgingBucket[]
  total: number
  partners: AgingPartnerRow[]
}

export interface FinanceSettlement {
  id: number
  docNo: string
  direction: SettlementDirection
  directionLabel: string
  partnerId: number | null
  partnerName: string | null
  docDate: string | null
  amount: number
  allocatedAmount: number
  balance: number
  method: string
  methodLabel: string
  bankRef: string | null
  status: string
  statusLabel: string
  confirmedAt: string | null
  isPrepay: boolean
  remark: string | null
  allocations?: SettlementAllocation[]
  allowedEvents?: string[]
}

export interface SettlementAllocation {
  invoiceId: number
  invoiceNo: string
  sourceNo: string | null
  invoiceAmount: number
  invoiceStatus: string
  invoiceBalance: number
  dueDate: string | null
  amount: number
  allocatedAt: string | null
}

export interface StatementLine {
  seq: number
  invoiceId: number
  invoiceNo: string
  sourceType: string
  sourceNo: string | null
  docDate: string | null
  dueDate: string | null
  amount: number
  settledAmount: number
  balance: number
  remark: string | null
}

export interface FinanceStatement {
  id: number
  statementNo: string
  direction: string
  directionLabel: string
  partnerId: number
  partnerName: string
  periodStart: string
  periodEnd: string
  openingBalance: number
  periodAmount: number
  periodSettled: number
  closingBalance: number
  invoiceCount: number
  status: string
  statusLabel: string
  sentAt: string | null
  confirmedAt: string | null
  confirmNote: string | null
  partnerTitle?: string
  lines?: StatementLine[]
  remark: string | null
  allowedEvents?: string[]
}

export interface FinanceMeta {
  direction: string
  directionLabel: string
  statuses: Array<{ value: string; label: string }>
  sources: Array<{ value: string; label: string }>
  agingBuckets: Array<{ key: string; label: string }>
  levels: Array<{ value: string; label: string; threshold: number }>
  statement: {
    statuses: Array<{ value: string; label: string }>
  }
  settlement: {
    methods: Array<{ value: string; label: string }>
    statuses: Array<{ value: string; label: string }>
  }
}

function clean(query: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    out[key] = value
  }
  return out
}

export const financeApi = {
  meta: () => http.get<FinanceMeta>('/finance/meta'),

  overview: () => http.get<FinanceOverview>('/finance/overview'),

  /* ------------------------------------------------------------ 应收应付 */
  invoices: (query: Record<string, unknown> = {}, direction: InvoiceDirection = 'AR') =>
    http.get<PageData<FinanceInvoice>>('/finance/invoices', {
      query: { ...clean(query), direction },
    }),

  invoiceStats: (direction: InvoiceDirection = 'AR') =>
    http.get<InvoiceStats>('/finance/invoices/stats', { query: { direction } }),

  invoice: (id: number, direction: InvoiceDirection = 'AR') =>
    http.get<FinanceInvoice>(`/finance/invoices/${id}`, { query: { direction } }),

  createInvoice: (payload: Record<string, unknown>, direction: InvoiceDirection = 'AR') =>
    http.post<FinanceInvoice>('/finance/invoices', payload, { query: { direction } }),

  updateInvoice: (
    id: number,
    payload: Record<string, unknown>,
    direction: InvoiceDirection = 'AR',
  ) => http.put<FinanceInvoice>(`/finance/invoices/${id}`, payload, {
    query: { direction },
  }),

  cancelInvoice: (id: number, reason = '', direction: InvoiceDirection = 'AR') =>
    http.post<FinanceInvoice>(
      `/finance/invoices/${id}/cancel`,
      { reason },
      { query: { direction } },
    ),

  adjustInvoice: (
    id: number,
    payload: { reason: string; amount?: number; delta?: number },
    direction: InvoiceDirection = 'AR',
  ) => http.post<FinanceInvoice>(`/finance/invoices/${id}/adjust`, payload, {
    query: { direction },
  }),

  /* --------------------------------------------------------------- 账龄 */
  aging: (direction: InvoiceDirection = 'AR', asOf?: string) =>
    http.get<AgingResult>('/finance/aging', { query: { direction, asOf } }),

  overdue: (direction: InvoiceDirection = 'AR', level?: string) =>
    http.get<{
      direction: string
      asOf: string
      count: number
      amount: number
      levels: OverdueLevel[]
      list: FinanceInvoice[]
    }>('/finance/overdue', { query: { direction, level } }),

  /* ------------------------------------------------------------ 收付款 */
  settlements: (
    query: Record<string, unknown> = {},
    direction: SettlementDirection = 'RECEIPT',
  ) =>
    http.get<PageData<FinanceSettlement>>('/finance/settlements', {
      query: { ...clean(query), direction },
    }),

  settlement: (id: number, direction: SettlementDirection = 'RECEIPT') =>
    http.get<FinanceSettlement>(`/finance/settlements/${id}`, { query: { direction } }),

  createSettlement: (
    payload: Record<string, unknown>,
    direction: SettlementDirection = 'RECEIPT',
  ) => http.post<FinanceSettlement>('/finance/settlements', payload, {
    query: { direction },
  }),

  confirmSettlement: (id: number, direction: SettlementDirection = 'RECEIPT') =>
    http.post<FinanceSettlement>(`/finance/settlements/${id}/confirm`, {}, {
      query: { direction },
    }),

  applySettlement: (
    id: number,
    allocations: Array<{ invoiceId: number; amount: number }>,
    direction: SettlementDirection = 'RECEIPT',
  ) => http.post<FinanceSettlement>(`/finance/settlements/${id}/apply`, { allocations }, {
    query: { direction },
  }),

  cancelSettlement: (id: number, direction: SettlementDirection = 'RECEIPT') =>
    http.post<FinanceSettlement>(`/finance/settlements/${id}/cancel`, {}, {
      query: { direction },
    }),

  prepayments: (direction: SettlementDirection = 'RECEIPT', partnerId?: number) =>
    http.get<{
      direction: string
      count: number
      balance: number
      list: FinanceSettlement[]
    }>('/finance/prepayments', { query: { direction, partnerId } }),

  /* ----------------------------------------------------------- 对账单 */
  statements: (query: Record<string, unknown> = {}) =>
    http.get<PageData<FinanceStatement>>('/finance/statements', { query: clean(query) }),

  statement: (id: number) =>
    http.get<FinanceStatement>(`/finance/statements/${id}`),

  createStatement: (payload: Record<string, unknown>) =>
    http.post<FinanceStatement>('/finance/statements', payload),

  issueStatement: (id: number) =>
    http.post<FinanceStatement>(`/finance/statements/${id}/issue`, {}),

  confirmStatement: (id: number, note = '') =>
    http.post<FinanceStatement>(`/finance/statements/${id}/confirm`, { note }),

  disputeStatement: (id: number, note: string) =>
    http.post<FinanceStatement>(`/finance/statements/${id}/dispute`, { note }),

  cancelStatement: (id: number) =>
    http.post<FinanceStatement>(`/finance/statements/${id}/cancel`, {}),
}

/* -------------------------------------------------------------- 展示辅助 */
export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

export function formatMoney(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  return num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function formatQty(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  return String(Number(num.toFixed(4)))
}

export function formatDate(value: unknown): string {
  if (!value) return '—'
  const text = String(value)
  return text.length >= 10 ? text.slice(0, 10) : text
}

export function today(): string {
  return new Date().toISOString().slice(0, 10)
}

/** 本月 1 日。 */
export function monthStart(): string {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-01`
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}
