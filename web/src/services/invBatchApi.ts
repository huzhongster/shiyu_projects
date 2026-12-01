/**
 * 库存第三批（WM-019 / WM-022 / WM-031 / WM-034）接口封装。
 *
 * 与 `costApi` / `mrpApi` 一致：**直连后端、不做离线降级**——
 * 账龄分解、呆滞判定与选批结果都依赖真实库存流水，编造的演示数据只会误导。
 * 后端 Decimal 以字符串返回，这里统一转成 number。
 */

import { http } from './http'
import { toNumber } from './inventoryApi'
import type { Dict, PageData, PageQuery, Tone } from './inventoryTypes'

/* ------------------------------------------------------------------ 字典 */
export type InvTier = 'EXPIRED' | 'D7' | 'D15' | 'WARN' | 'FRESH'

export const TIER_LABEL: Dict = {
  EXPIRED: '已过期',
  D7: '7 天内到期',
  D15: '15 天内到期',
  WARN: '临期预警',
  FRESH: '正常',
}

export const TIER_TONE: Record<string, Tone> = {
  EXPIRED: 'delay',
  D7: 'warning',
  D15: 'warning',
  WARN: 'neutral',
  FRESH: 'done',
}

export const TIER_ORDER: InvTier[] = ['EXPIRED', 'D7', 'D15', 'WARN', 'FRESH']

export const TIER_OPTIONS = TIER_ORDER.map((value) => ({
  value,
  label: TIER_LABEL[value],
}))

/** 选批/锁定原因 */
export const EXCLUDE_LABEL: Dict = {
  LOCKED: '批次已锁定',
  EXPIRED: '批次已过期',
  QC_UNQUALIFIED: '质检不合格',
  QC_PENDING: '质检待检',
  NO_QTY: '无可用数量',
}

export const PICK_POLICY: Dict = {
  AUTO: '自动判定',
  FEFO: '先到期先出',
  FIFO: '先进先出',
  NONE: '不按批次',
}

export const PICK_POLICY_TONE: Record<string, Tone> = {
  AUTO: 'running',
  FEFO: 'warning',
  FIFO: 'idle',
  NONE: 'neutral',
}

/* ------------------------------------------------------------------ 类型 */
export interface InvChartSeries {
  name: string
  type: string
  data: number[]
  unit?: string
  axis?: number
}

export interface InvChart {
  type: string
  categories: string[]
  series: InvChartSeries[]
  yAxis?: Array<{ unit: string }>
}

/* ------------------------------------------------------- 库龄 / 呆滞 */
export interface InvAgingBucket {
  key: string
  label: string
  lower: number
  upper: number | null
  qty: number
  amount: number
  percent: number
  amountPercent: number
}

export interface InvAgingLot {
  batchNo?: string | null
  qty: number
  unitCost: number
  amount: number
  occurredAt?: string | null
  ageDays: number
  bucket: string
}

export interface InvAgingRow {
  productId: number
  productCode: string
  productName: string
  productSpec: string
  unitName: string
  qty: number
  amount: number
  avgCost: number
  oldestDays: number
  avgAgeDays: number
  slowFlag: boolean
  bucketQty: Record<string, number>
  bucketAmount: Record<string, number>
  lots: InvAgingLot[]
}

export interface InvAgingSummary {
  asOf: string
  productCount: number
  totalQty: number
  totalAmount: number
  avgAgeDays: number
  maxAgeDays: number
  slowCount: number
}

export interface InvAgingResult extends PageData<InvAgingRow> {
  buckets: InvAgingBucket[]
  summary: InvAgingSummary
  chart: InvChart
}

export interface InvSlowMovingRow {
  productId: number
  productCode: string
  productName: string
  productSpec: string
  unitName: string
  qty: number
  amount: number
  avgCost: number
  safetyStock: number
  lastOutAt?: string | null
  firstInAt?: string | null
  daysNoOut: number
  neverOut: boolean
  suggestAction: string
}

export interface InvSlowMovingSummary {
  days: number
  minQty: number
  asOf: string
  count: number
  neverOutCount: number
  totalQty: number
  totalAmount: number
  maxDaysNoOut: number
}

export interface InvSlowMovingResult extends PageData<InvSlowMovingRow> {
  summary: InvSlowMovingSummary
  chart: InvChart
}

/* ------------------------------------------------------- 批次 / 效期 */
export interface InvBatchRow {
  id: number
  batchNo: string
  productId: number
  woId?: number | null
  qty: number
  producedAt?: string | null
  expireAt?: string | null
  status: string
  statusLabel?: string | null
  qcStatus?: string | null
  qcStatusLabel?: string | null
  lockReason?: string | null
  lockedAt?: string | null
  lockSource?: string | null
  lockSourceLabel?: string | null
  locked: boolean
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  unitName?: string | null
  tier: string
  tierLabel: string
  tierTone?: string
  daysLeft?: number | null
  warningDays?: number
}

export interface InvTierStat {
  tier: string
  label: string
  tone: string
  count: number
  qty: number
  locked?: number
}

export interface InvBatchSummary {
  tiers: InvTierStat[]
  lockedCount: number
  batchCount: number
}

export interface InvBatchPage extends PageData<InvBatchRow> {
  summary: InvBatchSummary
}

export interface InvExpiryRow {
  batchId: number
  batchNo: string
  productId: number
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  unitName?: string | null
  qty: number
  producedAt?: string | null
  expireAt?: string | null
  daysLeft?: number | null
  warningDays?: number
  tier: string
  tierLabel: string
  tierTone?: string
  state: string
  stateLabel: string
  locked: boolean
  lockReason?: string | null
  lockSource?: string | null
  lockSourceLabel?: string | null
  lockedAt?: string | null
  qcStatus?: string | null
  qcStatusLabel?: string | null
  status: string
  statusLabel: string
}

export interface InvExpiryPage extends PageData<InvExpiryRow> {
  summary: Record<string, number>
  tiers: InvTierStat[]
  settings: { d7: number; d15: number; autoLock: boolean }
}

/* ------------------------------------------------------- 选批 */
export interface InvPick {
  batchNo: string
  qty: number
  available: number
  expireAt?: string | null
  producedAt?: string | null
  daysLeft?: number | null
  tier: string
  tierLabel: string
  unitCost: number
  locationId?: number | null
  warehouseId: number
  locked: boolean
  qcStatus?: string | null
}

export interface InvPickExcluded {
  batchNo: string
  qty?: number
  reason: string
  reasonLabel?: string
  expireAt?: string | null
}

export interface InvRecommendation {
  productId: number
  productCode?: string | null
  productName?: string | null
  warehouseId: number
  policy: string
  policyLabel: string
  policySource: string
  policySourceLabel: string
  requiredQty: number
  pickedQty: number
  shortQty: number
  complete: boolean
  picks: InvPick[]
  excluded: InvPickExcluded[]
  warnings: string[]
}

export interface InvAutoPickLine {
  lineId?: number
  productId: number
  productCode?: string | null
  productName?: string | null
  batchNo?: string | null
  qty: number
  picks?: InvPick[]
}

export interface InvAutoPickResult {
  orderId: number
  orderNo: string
  policy: string
  policyLabel: string
  policySource: string
  splitLines: number
  lineCount: number
  lines: InvAutoPickLine[]
  pickResult?: Record<string, unknown> | null
}

export interface InvBatchAction {
  locked?: number
  unlocked?: number
  skipped: Array<{ batchNo: string; reason: string }>
  count: number
  lockSourceLabel?: string
}

export interface InvScanItem {
  batchId: number
  batchNo: string
  productId: number
  productCode?: string | null
  productName?: string | null
  qty: number
  expireAt?: string | null
  daysLeft?: number | null
  tier: string
  tierLabel: string
  alreadyLocked: boolean
  locked: boolean
}

export interface InvScanResult {
  scanned: number
  matched: number
  locked: number
  dryRun: boolean
  autoLock: boolean
  tiers: string[]
  byTier: Record<string, number>
  items: InvScanItem[]
}

/* ------------------------------------------------------------------ 工具 */
const AGG_NUMS = ['qty', 'amount', 'avgCost', 'oldestDays', 'avgAgeDays']
const SLOW_NUMS = ['qty', 'amount', 'avgCost', 'safetyStock', 'daysNoOut']
const BATCH_NUMS = ['qty', 'daysLeft']
const PICK_NUMS = ['qty', 'available', 'unitCost', 'daysLeft', 'days']

function num(value: unknown): number {
  return toNumber(value)
}

function clean(query: Record<string, unknown>): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '' || value === false) return
    out[key] = typeof value === 'boolean' ? String(value) : (value as string | number)
  })
  return out
}

function numbers<T>(row: T, keys: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = num(out[key])
  })
  return out as T
}

function numberMap(source?: Record<string, unknown> | null): Record<string, number> {
  const out: Record<string, number> = {}
  Object.entries(source ?? {}).forEach(([key, value]) => {
    out[key] = num(value)
  })
  return out
}

function agingRow(row: InvAgingRow): InvAgingRow {
  const out = numbers(row, AGG_NUMS)
  return {
    ...out,
    slowFlag: Boolean(row.slowFlag),
    bucketQty: numberMap(row.bucketQty as unknown as Record<string, unknown>),
    bucketAmount: numberMap(row.bucketAmount as unknown as Record<string, unknown>),
    lots: (row.lots ?? []).map((lot) => numbers(lot, ['qty', 'unitCost', 'amount', 'ageDays'])),
  }
}

function agingPage(data: InvAgingResult): InvAgingResult {
  return {
    ...data,
    list: (data?.list ?? []).map(agingRow),
    buckets: (data?.buckets ?? []).map((item) =>
      numbers(item, ['qty', 'amount', 'percent', 'amountPercent']),
    ),
  }
}

function slowPage(data: InvSlowMovingResult): InvSlowMovingResult {
  return { ...data, list: (data?.list ?? []).map((row) => numbers(row, SLOW_NUMS)) }
}

function batchRow(row: InvBatchRow): InvBatchRow {
  const out = numbers(row, BATCH_NUMS)
  out.locked = Boolean(row.lockReason)
  return out
}

function batchPage(data: InvBatchPage): InvBatchPage {
  return { ...data, list: (data?.list ?? []).map(batchRow) }
}

function expiryRow(row: InvExpiryRow): InvExpiryRow {
  const out = numbers(row, BATCH_NUMS)
  out.locked = Boolean(row.locked ?? row.lockReason)
  return out
}

function expiryPage(data: InvExpiryPage): InvExpiryPage {
  return { ...data, list: (data?.list ?? []).map(expiryRow) }
}

function recommendation(data: InvRecommendation): InvRecommendation {
  return {
    ...data,
    requiredQty: num(data?.requiredQty),
    pickedQty: num(data?.pickedQty),
    shortQty: num(data?.shortQty),
    picks: (data?.picks ?? []).map((row) => numbers(row, PICK_NUMS)),
    excluded: data?.excluded ?? [],
    warnings: data?.warnings ?? [],
  }
}

/* ------------------------------------------------------------------ 接口 */
export const invBatchApi = {
  /* ------------------------------------------------------- 库龄分析 */
  aging: (query: PageQuery = {}) =>
    http
      .get<InvAgingResult>('/stock/aging', { query: clean(query) })
      .then(agingPage),

  slowMoving: (query: PageQuery = {}) =>
    http
      .get<InvSlowMovingResult>('/stock/slow-moving', { query: clean(query) })
      .then(slowPage),

  /* ------------------------------------------------------- 批次台账 */
  batches: (query: PageQuery = {}) =>
    http
      .get<InvBatchPage>('/stock/batches', { query: clean(query) })
      .then(batchPage),

  expiry: (query: PageQuery = {}) =>
    http
      .get<InvExpiryPage>('/stock/expiry', { query: clean(query) })
      .then(expiryPage),

  lock: (payload: { ids?: number[]; batchNos?: string[]; reason: string; source?: string }) =>
    http.post<InvBatchAction>('/stock/batches/lock', payload),

  unlock: (payload: { ids?: number[]; batchNos?: string[] }) =>
    http.post<InvBatchAction>('/stock/batches/unlock', payload),

  expiryScan: (payload: { tiers?: string[]; dryRun?: boolean; autoLock?: boolean } = {}) =>
    http.post<InvScanResult>('/stock/batches/expiry/scan', payload),

  recommend: (payload: {
    productId: number
    warehouseId: number
    qty: number
    policy?: string
    orderId?: number
    allowExpired?: boolean
    expiryOverrideReason?: string
    locationId?: number
  }) =>
    http
      .post<InvRecommendation>('/stock/batches/recommend', payload)
      .then(recommendation),

  autoPick: (orderId: number, payload: { force?: boolean } = {}) =>
    http.post<InvAutoPickResult>(`/stock/orders/${orderId}/auto-pick`, payload),
}

export default invBatchApi
