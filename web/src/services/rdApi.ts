/**
 * 工程变更 API 客户端（RD-017~023）。
 *
 * 约定与 `qcAqlApi` / `quotationApi` 一致：**不做离线 mock 降级**，后端不可达时
 * 由页面 `CfgLayout` 展示错误态 + 重试；后端 Decimal 以字符串返回
 * （`"3.0000"`），本层统一转 number，避免页面出现 `'3.0000'.toFixed` 之类问题
 * 。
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

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

/* ------------------------------------------------------------------ 类型 */
/** 审批节点（`ecn_approval`）。 */
export interface EcnApproval {
  id: number
  ecnId: number
  seq: number
  node: string
  nodeLabel?: string | null
  nodeName?: string | null
  status: string
  statusLabel?: string | null
  approverUserId?: number | null
  approverName?: string | null
  comment?: string | null
  actedAt?: string | null
}

/** 变更明细（`ecn_line`）。 */
export interface EcnLine {
  id: number
  ecnId: number
  seq: number
  action: string
  actionLabel?: string | null
  materialId?: number | null
  materialCode?: string | null
  materialName?: string | null
  unitId?: number | null
  unitName?: string | null
  oldQty?: number | null
  newQty?: number | null
  oldLossRate?: number | null
  newLossRate?: number | null
  newMaterialId?: number | null
  newMaterialCode?: string | null
  newMaterialName?: string | null
  oldProcessId?: number | null
  oldProcessName?: string | null
  newProcessId?: number | null
  newProcessName?: string | null
  remark?: string | null
}

export interface EcnLinePayload {
  action?: string
  materialId?: number | null
  materialName?: string | null
  unitId?: number | null
  oldQty?: number | null
  newQty?: number | null
  oldLossRate?: number | null
  newLossRate?: number | null
  newMaterialId?: number | null
  newMaterialName?: string | null
  oldProcessId?: number | null
  newProcessId?: number | null
  remark?: string | null
}

/** 影响分析条目（`ecn_impact`）。 */
export interface EcnImpact {
  id: number
  ecnId: number
  objectType: string
  objectTypeLabel?: string | null
  objectId?: number | null
  objectNo?: string | null
  productId?: number | null
  productName?: string | null
  qty: number
  amount: number
  status?: string | null
  stage?: string | null
  stageLabel?: string | null
  detail?: Record<string, unknown> | null
  handled: number
  handledFlag?: boolean
  handledAt?: string | null
  note?: string | null
}

export interface ImpactSummary {
  total: number
  byType: Array<{ code: string; label: string; count: number }>
  amount: number
  qty: number
  handled: number
  pending: number
  hasHighRisk: boolean
}

export interface ImpactResult {
  ecnId: number
  count: number
  items: EcnImpact[]
  summary: ImpactSummary
}

/** 变更单（`ecn_doc`）。 */
export interface EcnDoc {
  id: number
  ecnNo: string
  title: string
  changeType: string
  changeTypeLabel?: string | null
  source?: string | null
  sourceLabel?: string | null
  riskLevel: string
  riskLabel?: string | null
  riskTone?: string | null
  effectMode: string
  effectLabel?: string | null
  effectDate?: string | null
  productId?: number | null
  productName?: string | null
  bomId?: number | null
  routeId?: number | null
  reason?: string | null
  description?: string | null
  status: string
  statusLabel?: string | null
  urgent: number
  urgentFlag?: boolean
  applicantId?: number | null
  applicantName?: string | null
  submittedAt?: string | null
  approvedAt?: string | null
  rejectedReason?: string | null
  executedAt?: string | null
  closedAt?: string | null
  verifyDueAt?: string | null
  verifyResult?: string | null
  verifyResultLabel?: string | null
  verifyOverdue?: boolean
  verifiedAt?: string | null
  newBomId?: number | null
  newBomVersion?: string | null
  newRouteId?: number | null
  switchWhenQty?: number | null
  executeNote?: string | null
  note?: string | null
  lineCount?: number
  currentNode?: { seq: number; node: string; nodeLabel?: string | null; status: string } | null
  allowedEvents?: string[]
  lines?: EcnLine[]
  approvals?: EcnApproval[]
  impacts?: EcnImpact[]
  impactSummary?: ImpactSummary
  createdAt?: string | null
}

export interface EcnPayload {
  title?: string
  changeType?: string
  source?: string | null
  riskLevel?: string
  effectMode?: string
  effectDate?: string | null
  productId?: number | null
  productName?: string | null
  bomId?: number | null
  routeId?: number | null
  reason?: string | null
  description?: string | null
  urgent?: boolean
  note?: string | null
}

export interface EcnMeta {
  status: Record<string, string>
  changeType: Record<string, string>
  source: Record<string, string>
  riskLevel: Record<string, string>
  riskTones: Record<string, string>
  effectMode: Record<string, string>
  approvalNode: Record<string, string>
  approvalStatus: Record<string, string>
  lineAction: Record<string, string>
  impactType: Record<string, string>
  impactStage: Record<string, string>
  verifyResult: Record<string, string>
  approvalChain: string[]
  approvalChainText: string
  verifyDays: number
  highRiskRequireBoss: boolean
}

export interface EcnStats {
  total: number
  buckets: Array<{ code: string; label: string; count: number }>
  pending: number
  approved: number
  executed: number
  rejected: number
  highRisk: number
  verifyOverdue: number
  impactedAmount: number
  verifyDays: number
}

export interface VerifyResult {
  ecnId: number
  verifyResult: string
  verifiedAt?: string | null
  verifyDueAt?: string | null
  diff: { added: number; removed: number; changed: number; matched: number; note?: string }
  items: EcnImpact[]
}

/* ------------------------------------------------------------------ 数值归一 */
const ECN_NUMS = ['productId', 'bomId', 'routeId', 'newBomId', 'newRouteId', 'switchWhenQty']
const LINE_NUMS = [
  'materialId',
  'unitId',
  'oldQty',
  'newQty',
  'oldLossRate',
  'newLossRate',
  'newMaterialId',
  'oldProcessId',
  'newProcessId',
]
const IMPACT_NUMS = ['qty', 'amount', 'productId', 'objectId']

function numeric<T>(row: T, keys: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  return out as T
}

function numericList<T>(rows: T[] | undefined, keys: string[]): T[] {
  return (rows ?? []).map((row) => numeric(row, keys))
}

function normalizeEcn(row: EcnDoc): EcnDoc {
  const out = numeric(row, ECN_NUMS)
  if (out.lines) out.lines = numericList(out.lines, LINE_NUMS)
  if (out.impacts) out.impacts = numericList(out.impacts, IMPACT_NUMS)
  if (out.impactSummary) {
    out.impactSummary = {
      ...out.impactSummary,
      amount: toNumber(out.impactSummary.amount),
      qty: toNumber(out.impactSummary.qty),
    }
  }
  return out
}

function normalizeImpactResult(data: ImpactResult): ImpactResult {
  return {
    ...data,
    items: numericList(data?.items, IMPACT_NUMS),
    summary: data?.summary
      ? { ...data.summary, amount: toNumber(data.summary.amount), qty: toNumber(data.summary.qty) }
      : { total: 0, byType: [], amount: 0, qty: 0, handled: 0, pending: 0, hasHighRisk: false },
  }
}

/* ------------------------------------------------------------------ 接口 */
export interface ApiOption {
  id: number
  code: string
  label: string
}

export const rdApi = {
  /** 基础资料下拉（不复用 `fetchOptions`：它在失败时会静默返回演示选项）。 */
  options: (entity: 'product' | 'process' | 'employee' | 'warehouse', keyword?: string) =>
    http
      .get<ApiOption[]>(`/options/${entity}`, { query: clean({ keyword, limit: 200 }) })
      .then((rows) => rows ?? []),

  /* ---- 字典与统计 ---- */
  meta: () => http.get<EcnMeta>('/ecn/meta'),

  stats: () => http.get<EcnStats>('/ecn/stats').then((data) => ({ ...data, impactedAmount: toNumber(data.impactedAmount) })),

  /* ---- 变更单 ---- */
  list: (query: PageQuery = {}) =>
    http
      .get<PageData<EcnDoc>>('/ecn', { query: clean(query) })
      .then((data) => ({ ...data, list: (data?.list ?? []).map(normalizeEcn) })),

  ledger: (query: PageQuery = {}) =>
    http
      .get<PageData<EcnDoc>>('/ecn/ledger', { query: clean(query) })
      .then((data) => ({ ...data, list: (data?.list ?? []).map(normalizeEcn) })),

  detail: (id: number) => http.get<EcnDoc>(`/ecn/${id}`).then(normalizeEcn),

  create: (payload: EcnPayload) => http.post<EcnDoc>('/ecn', payload).then(normalizeEcn),

  update: (id: number, payload: EcnPayload) => http.put<EcnDoc>(`/ecn/${id}`, payload).then(normalizeEcn),

  remove: (id: number) => http.delete<{ success: boolean }>(`/ecn/${id}`),

  /* ---- 明细 ---- */
  lines: (id: number) => http.get<EcnLine[]>(`/ecn/${id}/lines`).then((rows) => numericList(rows, LINE_NUMS)),

  addLine: (id: number, payload: EcnLinePayload) => http.post<EcnLine>(`/ecn/${id}/lines`, payload),

  updateLine: (lineId: number, payload: EcnLinePayload) => http.put<EcnLine>(`/ecn/lines/${lineId}`, payload),

  removeLine: (lineId: number) => http.delete<{ success: boolean }>(`/ecn/lines/${lineId}`),

  /* ---- 审批链 ---- */
  approvals: (id: number) => http.get<EcnApproval[]>(`/ecn/${id}/approvals`),

  submit: (id: number) => http.post<EcnDoc>(`/ecn/${id}/submit`).then(normalizeEcn),

  nodeApprove: (id: number, payload: { comment?: string; approverName?: string } = {}) =>
    http.post<EcnDoc>(`/ecn/${id}/node-approve`, payload).then(normalizeEcn),

  approveAll: (id: number, payload: { comment?: string; approverName?: string } = {}) =>
    http.post<EcnDoc>(`/ecn/${id}/approve`, payload).then(normalizeEcn),

  reject: (id: number, reason: string) => http.post<EcnDoc>(`/ecn/${id}/reject`, { reason }).then(normalizeEcn),

  withdraw: (id: number) => http.post<EcnDoc>(`/ecn/${id}/withdraw`).then(normalizeEcn),

  cancel: (id: number, reason = '') => http.post<EcnDoc>(`/ecn/${id}/cancel`, { reason }).then(normalizeEcn),

  /* ---- 影响分析 ---- */
  impacts: (id: number) =>
    http.get<ImpactResult>(`/ecn/${id}/impacts`).then(normalizeImpactResult),

  analyze: (id: number) => http.post<ImpactResult>(`/ecn/${id}/analyze`).then(normalizeImpactResult),

  handleImpact: (impactId: number, payload: { note?: string } = {}) =>
    http.post<EcnImpact>(`/ecn/impacts/${impactId}/handle`, payload),

  /* ---- 执行、核对、关闭 ---- */
  execute: (id: number) => http.post<EcnDoc>(`/ecn/${id}/execute`).then(normalizeEcn),

  verify: (id: number) =>
    http.post<VerifyResult>(`/ecn/${id}/verify`).then((data) => ({
      ...data,
      items: numericList(data?.items, IMPACT_NUMS),
    })),

  close: (id: number) => http.post<EcnDoc>(`/ecn/${id}/close`).then(normalizeEcn),
}
