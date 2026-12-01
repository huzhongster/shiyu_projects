/**
 * 报价链类型与字典（SAL-07 报价单 / SAL-08 报价工作台）。
 *
 * 后端以字符串返回 Decimal（`"1500.0000"`），`quotationApi` 里统一转 number，
 * 因此本文件的数值字段都是 number 语义。
 */

import type { Dict, PageData, PageQuery, Tone } from './salesTypes'

export type { Dict, PageData, PageQuery, Tone }

/* ------------------------------------------------------------------ 字典 */
export const QUOTE_STATUS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  PARTIALLY_EXECUTED: '部分转单',
  CLOSED: '已转单',
  EXPIRED: '已过期',
  REJECTED: '已驳回',
  CANCELLED: '已作废',
  DELETED: '已删除',
}

export const QUOTE_STATUS_TONES: Record<string, Tone> = {
  DRAFT: 'idle',
  PENDING_AUDIT: 'running',
  AUDITED: 'done',
  PARTIALLY_EXECUTED: 'done',
  CLOSED: 'neutral',
  EXPIRED: 'delay',
  REJECTED: 'warning',
  CANCELLED: 'neutral',
}

/** 可编辑（未锁定且未审核）的状态。 */
export const QUOTE_EDITABLE = new Set(['DRAFT', 'REJECTED'])
/** 可提交审核的状态。 */
export const QUOTE_SUBMITTABLE = new Set(['DRAFT', 'REJECTED'])
/** 可审核（通过 / 驳回）的状态。 */
export const QUOTE_AUDITABLE = new Set(['DRAFT', 'PENDING_AUDIT'])
/** 可转正式订单的状态。 */
export const QUOTE_CONVERTIBLE = new Set(['AUDITED', 'PARTIALLY_EXECUTED'])
/** 可调价的状态。 */
export const QUOTE_ADJUSTABLE = new Set([
  'DRAFT', 'PENDING_AUDIT', 'AUDITED', 'PARTIALLY_EXECUTED', 'REJECTED',
])

export const PRICE_SOURCE: Dict = {
  PRICE_LIST: '价目表',
  MANUAL: '手工价',
  MIXED: '混合取价',
}

export const COST_CATEGORY: Dict = {
  MATERIAL: '材料',
  LABOR: '人工',
  OUTSOURCE: '委外',
  PACK: '包装',
  OVERHEAD: '制造费用',
  OTHER: '其他',
}

export const COST_SOURCE: Dict = {
  PURCHASE: '最近采购价',
  STOCK_AVG: '库存均价',
  STD_COST: '标准成本',
  PRICE_CONFIG: '参数配置',
  DEFAULT_RATE: '默认费率',
  OUTSOURCE_HIS: '历史委外价',
  MANUAL: '人工覆盖',
}

/* ------------------------------------------------------------------ 实体 */
export interface QuoteCostLine {
  id?: number
  lineId?: number | null
  category: string
  itemName?: string | null
  itemCode?: string | null
  spec?: string | null
  qty: number
  unit?: string | null
  unitCost: number
  amount: number
  source?: string | null
  isManual?: number | boolean
  note?: string | null
}

export interface QuotePriceRef {
  id?: number
  lineId?: number | null
  productId: number
  refType: string
  refNo?: string | null
  refPrice: number
  refQty: number
  refDate?: string | null
  customerName?: string | null
  similarity: number
}

export interface QuoteLine {
  id?: number
  seq?: number
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  isTempProduct?: number | boolean
  qty: number
  unitId?: number | null
  unitName?: string | null
  price: number
  amount: number
  costUnit: number
  costAmount: number
  grossMargin: number
  marginAmount?: number
  leadDays?: number | null
  deliveryDate?: string | null
  priceListId?: number | null
  priceListLineId?: number | null
  remark?: string | null
  costLines?: QuoteCostLine[]
  priceRefs?: QuotePriceRef[]
}

export interface QuoteAdvice {
  price: number
  cost: number
  grossMargin: number
  grossAmount: number
  minMarginRate: number
  floorPrice: number
  ceilingPrice: number
  gapToFloor: number
  belowFloor: boolean
  historyMax: number
  historyMin: number
  historyAvg: number
  historyCount: number
  marginBlockEnabled: boolean
  lines?: Array<QuoteAdvice & { lineId: number; seq: number; productName?: string }>
  belowFloorLines?: number[]
}

export interface Quotation {
  id: number
  quoteNo: string
  inquiryNo?: string | null
  customerId?: number | null
  customerName?: string | null
  status: string
  statusLabel?: string
  versionNo: number
  versionGroup?: string | null
  isFinal?: number | boolean
  validFrom?: string | null
  validUntil?: string | null
  currency?: string
  taxRate: number
  totalQty: number
  totalAmount: number
  costTotal: number
  grossMargin: number
  grossAmount?: number
  amountExTax?: number
  taxAmount?: number
  minMarginRate: number
  priceSource?: string | null
  applicantName?: string | null
  auditedAt?: string | null
  rejectedReason?: string | null
  convertedOrderId?: number | null
  convertedOrderNo?: string | null
  convertedAt?: string | null
  lockedAt?: string | null
  expired?: boolean
  note?: string | null
  createdAt?: string
  lines?: QuoteLine[]
  commonCosts?: QuoteCostLine[]
  priceRefs?: QuotePriceRef[]
  advice?: QuoteAdvice | null
}

export interface QuoteStatsBucket {
  status: string
  statusLabel: string
  count: number
  amount: number
}

export interface QuoteStats {
  total: number
  buckets: QuoteStatsBucket[]
  quotedAmount: number
  quotedCost: number
  quotedMargin: number
  expiringIn7Days: number
  expiredCount: number
}

export interface PriceLookup {
  price: number
  source: string
  priceListId?: number | null
  priceListCode?: string | null
  priceListLineId?: number | null
  minQty?: number | null
  discount?: number
  currency?: string | null
  matched?: boolean
  reason?: string | null
}

export interface HistoryPrice {
  refType: string
  refId?: number | null
  refNo?: string | null
  refPrice: number
  refQty?: number
  refDate?: string | null
  customerName?: string | null
  similarity?: number
}

export interface PreviewCost {
  unitCost: number
  total: number
  leadDays: number
  items: QuoteCostLine[]
}

export interface QuotePreview {
  productId: number
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  unitName?: string | null
  qty: number
  resolve: PriceLookup
  price: number
  history: HistoryPrice[]
  cost: PreviewCost
  advice: QuoteAdvice
}

export interface AiExplainResult {
  scope: 'QUOTE' | 'PREVIEW'
  basis: Record<string, unknown>
  narrative: string
  degraded: boolean
  degradedReason?: string
  generatedAt?: string
}

export interface InquiryLine {
  productName?: string | null
  spec?: string | null
  qty: number
  unitName?: string | null
  remark?: string | null
  raw?: string
  candidates: SimilarProduct[]
  matchedProductId?: number | null
  matchScore?: number
  suggestPrice?: number
  priceSource?: string
}

export interface SimilarProduct {
  productId: number
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  category?: string | null
  unitName?: string | null
  standardCost: number
  score: number
  reasons?: string[]
  recentPrices?: HistoryPrice[]
}

export interface InquiryParseResult {
  customerName?: string | null
  lines: InquiryLine[]
  degraded: boolean
  degradedReason?: string
  parsedAt?: string
}

export interface SimilarResult {
  keyword: string
  category?: string | null
  items: SimilarProduct[]
  narrative: string
  degraded: boolean
}

export interface QuoteVersion {
  id: number
  quoteNo: string
  versionNo: number
  isFinal: number | boolean
  status: string
  totalAmount: number
  createdAt?: string
}

export interface QuoteLinePayload {
  lineId?: number
  productId?: number | null
  productName?: string | null
  productCode?: string | null
  spec?: string | null
  qty: number | string
  price?: number | string | null
  unitId?: number | null
  unitName?: string | null
  remark?: string | null
}

export interface QuotePayload {
  customerId?: number | null
  customerName?: string | null
  inquiryNo?: string | null
  currency?: string
  taxRate?: number | string
  validFrom?: string | null
  validUntil?: string | null
  validDays?: number | null
  minMarginRate?: number | string
  note?: string | null
  lines: QuoteLinePayload[]
}

/* ------------------------------------------------------------ 打印视图 */
export interface QuotePrintHeader {
  quoteNo?: string | null
  inquiryNo?: string | null
  customerName?: string | null
  statusLabel?: string | null
  validFrom?: string | null
  validUntil?: string | null
  currency?: string | null
  taxRate?: number | string | null
  versionNo?: number | null
  applicantName?: string | null
  auditedAt?: string | null
  note?: string | null
}

export interface QuotePrintLine {
  seq?: number | null
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  qty?: number | string | null
  unitName?: string | null
  price?: number | string | null
  amount?: number | string | null
  remark?: string | null
}

export interface QuotePrintTotals {
  totalQty?: number | string | null
  totalAmount?: number | string | null
  amountExTax?: number | string | null
  taxAmount?: number | string | null
}

export interface QuotePrintData {
  header: QuotePrintHeader
  lines: QuotePrintLine[]
  totals: QuotePrintTotals
  footer?: { note?: string | null } | null
}

