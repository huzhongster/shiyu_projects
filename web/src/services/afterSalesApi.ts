/**
 * 售后与客诉 API 客户端（AS-001~023）。
 *
 * 约定与 `mfgApi` / `rdApi` 保持一致：不做离线 mock，后端不可达时由页面
 * `CfgLayout` 展示错误态；后端 Decimal 以字符串返回，本层统一转 number。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 通用 */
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

export interface Option {
  value: string
  label: string
}

export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

function dict(value: unknown): Record<string, string> {
  return (value ?? {}) as Record<string, string>
}

/* ------------------------------------------------------------------ 类型 */
export interface AsMeta {
  sources: Option[]
  categories: Option[]
  severities: Option[]
  priorities: Option[]
  responsibilities: Option[]
  orderTypes: Option[]
  costTypes: Option[]
  costBearers: Option[]
  costTargets: Option[]
  improvementStatuses: Option[]
  statusLabels: Record<string, string>
  statusTones: Record<string, string>
  responseHours: Record<string, number>
  completionEvents: Record<string, Record<string, string[]>>
  slaHours: Record<string, number>
  dedupeDays: number
  callbackDays: number
  closeRequiresImprovement: boolean
  repeatDays: number
  /** 售后工单状态中文名（后端若未返回则由页面兜底） */
  orderStatusLabels?: Record<string, string>
  slaRules?: Array<Record<string, unknown>>
}

export interface SlaState {
  hours: number
  responseDueAt: string | null
  remainingMinutes: number | null
  overdue: boolean
  responded: boolean
  escalated: boolean
  visitDueAt: string | null
  visitOverdue: boolean
}

export interface ComplaintRow {
  id: number
  complaintNo: string
  source: string
  sourceLabel?: string
  category?: string | null
  categoryLabel?: string
  severity?: string | null
  severityLabel?: string
  priority?: string | null
  priorityLabel?: string
  status: string
  statusLabel?: string
  statusTone?: string
  title?: string | null
  description?: string | null
  customerId?: number | null
  customerName?: string | null
  contact?: string | null
  contactPhone?: string | null
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  batchNo?: string | null
  qty?: string | number | null
  reportNo?: string | null
  reportedAt?: string | null
  responseDueAt?: string | null
  acceptedAt?: string | null
  closedAt?: string | null
  responsibility?: string | null
  responsibilityLabel?: string
  responsibilityNote?: string | null
  rootCause?: string | null
  solution?: string | null
  satisfaction?: number | null
  visitNote?: string | null
  visitedAt?: string | null
  visitDueAt?: string | null
  repeatFlag?: boolean
  escalated?: boolean
  respondedFlag?: boolean
  costTotal?: string | number
  aiTags?: string[] | null
  mergedIntoId?: number | null
  slaState?: SlaState | null
  remark?: string | null
  [key: string]: unknown
}

export interface ComplaintAction {
  id: number
  action: string
  actionLabel?: string
  fromStatus?: string | null
  toStatus?: string | null
  operatorName?: string | null
  note?: string | null
  createdAt?: string | null
}

export interface ImprovementRow {
  id: number
  complaintId: number
  content: string
  deptName?: string | null
  ownerName?: string | null
  dueDate?: string | null
  status: string
  statusLabel?: string
  note?: string | null
  verifyNote?: string | null
  verifiedAt?: string | null
  verifiedBy?: string | null
  createdAt?: string | null
  [key: string]: unknown
}

export interface AfterSalesOrderRow {
  id: number
  asoNo: string
  complaintId?: number | null
  complaintNo?: string | null
  /** 售后类型：REPAIR/REPLACE/RETURN/ONSITE/REFUND… */
  type: string
  typeLabel?: string
  status: string
  statusLabel?: string
  customerId?: number | null
  customerName?: string | null
  productId?: number | null
  productName?: string | null
  batchNo?: string | null
  qty?: string | number | null
  unitName?: string | null
  reason?: string | null
  serviceContent?: string | null
  serviceEngineer?: string | null
  serviceDate?: string | null
  spareParts?: Array<Record<string, unknown>> | null
  costAmount?: string | number
  expectFinishAt?: string | null
  approvedAt?: string | null
  finishedAt?: string | null
  closedAt?: string | null
  applicantName?: string | null
  linkType?: string | null
  linkNo?: string | null
  linkId?: number | null
  note?: string | null
  [key: string]: unknown
}

export interface CostRow {
  id: number
  complaintId?: number | null
  asoId?: number | null
  costType: string
  costTypeLabel?: string
  bearer: string
  bearerLabel?: string
  costTarget?: string | null
  costTargetLabel?: string
  amount: string | number
  occurredOn?: string | null
  note?: string | null
  [key: string]: unknown
}

export interface CostSummary {
  total: number
  byType: Record<string, number>
  byBearer: Record<string, number>
  count: number
}

/** 客诉详情口径：在列表字段之上补充可执行动作与关联子单据。 */
export interface ComplaintDetail extends ComplaintRow {
  allowedEvents?: string[]
  actions?: ComplaintAction[]
  improvements?: ImprovementRow[]
  orders?: AfterSalesOrderRow[]
  costs?: CostRow[]
  costSummary?: CostSummary
  slaState?: SlaState | null
}

export interface KnowledgeRow {
  id: number
  title: string
  category?: string | null
  symptom?: string | null
  cause?: string | null
  solution?: string | null
  keywords?: string | null
  status?: string | null
  hitCount?: number
  createdAt?: string | null
  [key: string]: unknown
}

export interface ComplaintStats {
  from: string
  to: string
  total: number
  open: number
  closed: number
  escalated: number
  repeat: number
  costTotal: number
  avgResponseMinutes: number | null
  avgResolveMinutes: number | null
  satisfactionAvg: number | null
  responseRate: number
  byStatus: Record<string, number>
  byCategory: Record<string, number>
  bySeverity: Record<string, number>
  bySource: Record<string, number>
  byResponsibility: Record<string, number>
  byDay: Array<{ date: string; count: number }>
  labels: Record<string, Record<string, string>>
}

export interface ComplaintRate {
  from: string
  to: string
  complaintCount: number
  complaintQty: number
  shippedQty: number
  ratePer10k: number
  qtyRatePer10k: number
  topCustomers: Array<{ name: string; count: number }>
  topProducts: Array<{ name: string; count: number }>
}

export interface TraceNode {
  nodeType: string
  typeLabel?: string
  code?: string | null
  title?: string | null
  status?: string | null
  statusLabel?: string | null
  time?: string | null
  qty?: number | null
  [key: string]: unknown
}

export interface TraceResult {
  code: string
  complaintNo: string
  nodes?: TraceNode[]
  groups?: Array<{ date: string; nodes: TraceNode[] }>
  summary?: Record<string, unknown>
  degraded?: boolean
  [key: string]: unknown
}

export interface ImpactRow {
  complaintNo: string
  batchNo: string
  totalQty: number
  shipmentCount: number
  customerCount: number
  shipments: Array<{
    id: number
    shipmentNo?: string
    shipmentDate?: string | null
    customerName?: string | null
    status?: string | null
    carrier?: string | null
    logisticsNo?: string | null
  }>
  customers: Array<{ customerId?: number; customerName?: string | null; qty: number; times: number }>
}

export interface AiSuggest {
  keywords: string[]
  actions: string[]
  knowledge: KnowledgeRow[]
  confidence: number
  defectTop?: Array<Record<string, unknown>>
  [key: string]: unknown
}

export interface KnowledgeSuggest {
  keywords: string[]
  list: KnowledgeRow[]
  total: number
}

/* ------------------------------------------------------------------ 接口 */
export const afterSalesApi = {
  meta: () => http.get<AsMeta>('/after-sales/meta'),

  stats: (query: PageQuery = {}) =>
    http.get<ComplaintStats>('/after-sales/stats', { query: clean(query) }),

  rate: (query: PageQuery = {}) =>
    http.get<ComplaintRate>('/after-sales/rate', { query: clean(query) }),

  complaints: (query: PageQuery = {}) =>
    http.get<PageData<ComplaintRow>>('/after-sales/complaints', { query: clean(query) }),

  complaint: (id: number) => http.get<ComplaintDetail>(`/after-sales/complaints/${id}`),

  createComplaint: (body: Record<string, unknown>) =>
    http.post<ComplaintRow>('/after-sales/complaints', body),

  updateComplaint: (id: number, body: Record<string, unknown>) =>
    http.put<ComplaintRow>(`/after-sales/complaints/${id}`, body),

  act: (id: number, event: string, body: Record<string, unknown> = {}) =>
    http.post<ComplaintDetail>(`/after-sales/complaints/${id}/${event}`, body),

  escalate: (id: number, body: Record<string, unknown> = {}) =>
    http.post<ComplaintDetail>(`/after-sales/complaints/${id}/escalate`, body),

  escalateScan: (body: Record<string, unknown> = {}) =>
    http.post<{ escalated: number[] }>('/after-sales/escalate-scan', body),

  visit: (id: number, body: Record<string, unknown>) =>
    http.post<ComplaintDetail>(`/after-sales/complaints/${id}/visit`, body),

  responsibility: (id: number, body: Record<string, unknown>) =>
    http.post<ComplaintDetail>(`/after-sales/complaints/${id}/responsibility`, body),

  trace: (id: number, query: PageQuery = {}) =>
    http.get<TraceResult>(`/after-sales/complaints/${id}/trace`, { query: clean(query) }),

  impact: (id: number) => http.get<ImpactRow>(`/after-sales/complaints/${id}/impact`),

  aiSuggest: (id: number) => http.get<AiSuggest>(`/after-sales/complaints/${id}/ai-suggest`),

  merge: (id: number, body: Record<string, unknown>) =>
    http.post<ComplaintDetail>(`/after-sales/complaints/${id}/merge`, body),

  improvements: (id: number) =>
    http.get<{ list: ImprovementRow[]; total: number }>(
      `/after-sales/complaints/${id}/improvements`,
    ),

  createImprovement: (id: number, body: Record<string, unknown>) =>
    http.post<ImprovementRow>(`/after-sales/complaints/${id}/improvements`, body),

  updateImprovement: (improvementId: number, body: Record<string, unknown>) =>
    http.put<ImprovementRow>(`/after-sales/improvements/${improvementId}`, body),

  verifyImprovement: (improvementId: number, body: Record<string, unknown> = {}) =>
    http.post<ImprovementRow>(`/after-sales/improvements/${improvementId}/verify`, body),

  deleteImprovement: (improvementId: number) =>
    http.delete<null>(`/after-sales/improvements/${improvementId}`),

  orders: (query: PageQuery = {}) =>
    http.get<PageData<AfterSalesOrderRow>>('/after-sales/orders', { query: clean(query) }),

  order: (id: number) => http.get<AfterSalesOrderRow>(`/after-sales/orders/${id}`),

  createOrder: (body: Record<string, unknown>) =>
    http.post<AfterSalesOrderRow>('/after-sales/orders', body),

  updateOrder: (id: number, body: Record<string, unknown>) =>
    http.put<AfterSalesOrderRow>(`/after-sales/orders/${id}`, body),

  approveOrder: (id: number, body: Record<string, unknown> = {}) =>
    http.post<AfterSalesOrderRow>(`/after-sales/orders/${id}/approve`, body),

  rejectOrder: (id: number, body: Record<string, unknown> = {}) =>
    http.post<AfterSalesOrderRow>(`/after-sales/orders/${id}/reject`, body),

  actOrder: (id: number, event: string, body: Record<string, unknown> = {}) =>
    http.post<AfterSalesOrderRow>(`/after-sales/orders/${id}/${event}`, body),

  costs: (query: PageQuery = {}) =>
    http.get<PageData<CostRow>>('/after-sales/costs', { query: clean(query) }),

  createCost: (body: Record<string, unknown>) => http.post<CostRow>('/after-sales/costs', body),

  updateCost: (id: number, body: Record<string, unknown>) =>
    http.put<CostRow>(`/after-sales/costs/${id}`, body),

  deleteCost: (id: number) => http.delete<null>(`/after-sales/costs/${id}`),

  knowledgeList: (query: PageQuery = {}) =>
    http.get<PageData<KnowledgeRow>>('/after-sales/knowledge', { query: clean(query) }),

  suggestKnowledge: (query: PageQuery = {}) =>
    http.get<KnowledgeSuggest>('/after-sales/knowledge/suggest', { query: clean(query) }),

  createKnowledge: (body: Record<string, unknown>) =>
    http.post<KnowledgeRow>('/after-sales/knowledge', body),

  updateKnowledge: (id: number, body: Record<string, unknown>) =>
    http.put<KnowledgeRow>(`/after-sales/knowledge/${id}`, body),

  deleteKnowledge: (id: number) => http.delete<null>(`/after-sales/knowledge/${id}`),
}

/** 把后端 `{value,label}` 列表转成字典，供表格 / 下拉直接查中文。 */
export function optionDict(options: Option[] | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  ;(options ?? []).forEach((item) => {
    out[item.value] = item.label
  })
  return out
}

/** 统计接口返回的 `byXxx` 计数转成图表行（可按字典翻译中文）。 */
export function statRows(
  counts: Record<string, number> | undefined,
  labels: Record<string, string> | undefined,
): Array<{ key: string; label: string; value: number; percent: number }> {
  const rows = Object.entries(counts ?? {}).map(([key, value]) => ({
    key,
    label: dict(labels)[key] ?? key,
    value,
    percent: 0,
  }))
  const max = Math.max(1, ...rows.map((item) => item.value))
  return rows
    .map((item) => ({ ...item, percent: Math.round((item.value / max) * 100) }))
    .sort((a, b) => b.value - a.value)
}
