/**
 * 报价链 API 客户端（SAL-07 / SAL-08，SM-005~014 / AI-023~028）。
 *
 * 约定与 `costApi` / `mrpApi` 一致：**不做离线 mock 降级**，后端不可达时由页面
 * 的 `CfgLayout` 展示错误态 + 重试按钮，避免演示数据掩盖真实业务错误。
 * 所有 Decimal 字符串在此层统一转 number。
 */

import { http } from './http'
import type {
  AiExplainResult,
  HistoryPrice,
  InquiryParseResult,
  PriceLookup,
  QuoteAdvice,
  QuoteCostLine,
  QuoteLine,
  QuotePayload,
  QuotePreview,
  QuotePriceRef,
  QuoteStats,
  QuoteVersion,
  Quotation,
  SimilarResult,
} from './quotationTypes'
import type { PageData, PageQuery } from './quotationTypes'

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

const QUOTE_NUMS = [
  'taxRate', 'totalQty', 'totalAmount', 'costTotal', 'grossMargin', 'grossAmount',
  'amountExTax', 'taxAmount', 'minMarginRate',
]
const LINE_NUMS = ['qty', 'price', 'amount', 'costUnit', 'costAmount', 'grossMargin', 'marginAmount']
const COST_NUMS = ['qty', 'unitCost', 'amount']
const REF_NUMS = ['refPrice', 'refQty', 'similarity']

function pickNums(
  row: Record<string, unknown> | undefined | null,
  keys: string[],
): Record<string, unknown> {
  const out: Record<string, unknown> = { ...(row ?? {}) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  return out
}

function quoteRow(row: Quotation): Quotation {
  const out = pickNums(row as unknown as Record<string, unknown>, QUOTE_NUMS) as unknown as Quotation
  out.lines = (row.lines ?? []).map((line) => {
    const item = pickNums(line as unknown as Record<string, unknown>, LINE_NUMS) as unknown as QuoteLine
    item.costLines = (line.costLines ?? []).map(
      (cost) => pickNums(cost as unknown as Record<string, unknown>, COST_NUMS) as unknown as QuoteCostLine,
    )
    item.priceRefs = (line.priceRefs ?? []).map(
      (ref) => pickNums(ref as unknown as Record<string, unknown>, REF_NUMS) as unknown as QuotePriceRef,
    )
    return item
  })
  out.commonCosts = (row.commonCosts ?? []).map(
    (cost) => pickNums(cost as unknown as Record<string, unknown>, COST_NUMS) as unknown as QuoteCostLine,
  )
  out.priceRefs = (row.priceRefs ?? []).map(
    (ref) => pickNums(ref as unknown as Record<string, unknown>, REF_NUMS) as unknown as QuotePriceRef,
  )
  out.advice = row.advice ? adviceRow(row.advice) : null
  return out
}

const ADVICE_NUMS = [
  'price', 'cost', 'grossMargin', 'grossAmount', 'minMarginRate', 'floorPrice',
  'ceilingPrice', 'gapToFloor', 'historyMax', 'historyMin', 'historyAvg', 'historyCount',
]

function adviceRow(advice: QuoteAdvice): QuoteAdvice {
  const out = pickNums(advice as unknown as Record<string, unknown>, ADVICE_NUMS) as unknown as QuoteAdvice
  out.lines = (advice.lines ?? []).map(
    (line) => pickNums(line as unknown as Record<string, unknown>, ADVICE_NUMS) as unknown as QuoteAdvice & {
      lineId: number
      seq: number
      productName?: string
    },
  )
  return out
}

function statsRow(row: QuoteStats): QuoteStats {
  const out = pickNums(row as unknown as Record<string, unknown>, [
    'quotedAmount', 'quotedCost', 'quotedMargin',
  ]) as unknown as QuoteStats
  out.buckets = (row.buckets ?? []).map(
    (bucket) => pickNums(bucket as unknown as Record<string, unknown>, ['amount']) as unknown as QuoteStats['buckets'][number],
  )
  return out
}

function previewRow(row: QuotePreview): QuotePreview {
  const out = pickNums(row as unknown as Record<string, unknown>, ['qty', 'price']) as unknown as QuotePreview
  out.resolve = pickNums(row.resolve as unknown as Record<string, unknown>, [
    'price', 'minQty', 'discount',
  ]) as unknown as PriceLookup
  out.cost = {
    ...pickNums(row.cost as unknown as Record<string, unknown>, ['unitCost', 'total', 'leadDays']),
    items: (row.cost?.items ?? []).map(
      (cost) => pickNums(cost as unknown as Record<string, unknown>, COST_NUMS) as unknown as QuoteCostLine,
    ),
  } as unknown as QuotePreview['cost']
  out.history = (row.history ?? []).map(
    (ref) => pickNums(ref as unknown as Record<string, unknown>, REF_NUMS) as unknown as HistoryPrice,
  )
  out.advice = adviceRow(row.advice)
  return out
}

/* ------------------------------------------------------------------ 接口 */
export const quotationApi = {
  /* ---- 查询 ---- */
  list: (query: PageQuery = {}) =>
    http
      .get<PageData<Quotation>>('/sales/quotations', { query: clean(query) })
      .then((data) => ({ ...data, list: (data?.list ?? []).map(quoteRow) })),

  stats: (query: Record<string, unknown> = {}) =>
    http
      .get<QuoteStats>('/sales/quotations/stats', { query: clean(query) })
      .then(statsRow),

  detail: (id: number) =>
    http.get<Quotation>(`/sales/quotations/${id}`).then(quoteRow),

  versions: (id: number) =>
    http.get<QuoteVersion[]>(`/sales/quotations/${id}/versions`),

  advice: (id: number) =>
    http.get<QuoteAdvice>(`/sales/quotations/${id}/advice`).then(adviceRow),

  print: (id: number) => http.get<Record<string, unknown>>(`/sales/quotations/${id}/print`),

  /* ---- 写操作 ---- */
  create: (payload: QuotePayload) =>
    http.post<Quotation>('/sales/quotations', payload).then(quoteRow),

  update: (id: number, payload: Partial<QuotePayload>) =>
    http.put<Quotation>(`/sales/quotations/${id}`, payload).then(quoteRow),

  remove: (id: number) => http.delete<Record<string, unknown>>(`/sales/quotations/${id}`),

  recalculate: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<Quotation>(`/sales/quotations/${id}/recalculate`, payload).then(quoteRow),

  submit: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<Quotation>(`/sales/quotations/${id}/submit`, payload).then(quoteRow),

  audit: (id: number) =>
    http.post<Quotation>(`/sales/quotations/${id}/audit`, {}).then(quoteRow),

  reject: (id: number, reason: string) =>
    http.post<Quotation>(`/sales/quotations/${id}/reject`, { reason }).then(quoteRow),

  cancel: (id: number, reason: string) =>
    http.post<Quotation>(`/sales/quotations/${id}/cancel`, { reason }).then(quoteRow),

  expire: (id: number) =>
    http.post<Quotation>(`/sales/quotations/${id}/expire`, {}).then(quoteRow),

  expireScan: (payload: Record<string, unknown> = {}) =>
    http.post<{ scannedAt: string; count: number; items: Array<Record<string, unknown>> }>(
      '/sales/quotations/expire-scan', payload,
    ),

  adjustPrice: (id: number, payload: Record<string, unknown>) =>
    http.post<Quotation>(`/sales/quotations/${id}/adjust-price`, payload).then(quoteRow),

  newVersion: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<Quotation>(`/sales/quotations/${id}/new-version`, payload).then(quoteRow),

  markFinal: (id: number) =>
    http.post<Quotation>(`/sales/quotations/${id}/mark-final`, {}).then(quoteRow),

  convert: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<Quotation & { order?: Record<string, unknown> }>(
      `/sales/quotations/${id}/convert`, payload,
    ).then((data) => quoteRow(data)),

  /* ---- 取价 / 成本 / AI ---- */
  preview: (payload: Record<string, unknown>) =>
    http.post<QuotePreview>('/sales/quotations/preview', payload).then(previewRow),

  priceLookup: (payload: Record<string, unknown>) =>
    http
      .post<PriceLookup>('/sales/quotations/price-lookup', payload)
      .then((data) => pickNums(data as unknown as Record<string, unknown>, [
        'price', 'minQty', 'discount',
      ]) as unknown as PriceLookup),

  priceHistory: (query: Record<string, unknown>) =>
    http
      .get<HistoryPrice[]>('/sales/quotations/price-history', { query: clean(query) })
      .then((rows) => (rows ?? []).map(
        (ref) => pickNums(ref as unknown as Record<string, unknown>, REF_NUMS) as unknown as HistoryPrice,
      )),

  aiExplain: (payload: Record<string, unknown>) =>
    http.post<AiExplainResult>('/sales/quotations/ai/explain', payload),

  aiParseInquiry: (payload: Record<string, unknown>) =>
    http
      .post<InquiryParseResult>('/sales/quotations/ai/parse-inquiry', payload)
      .then((data) => ({
        ...data,
        lines: (data?.lines ?? []).map((line) => {
          const item = pickNums(line as unknown as Record<string, unknown>, [
            'qty', 'matchScore', 'suggestPrice',
          ]) as unknown as InquiryParseResult['lines'][number]
          item.candidates = (line.candidates ?? []).map(
            (row) => pickNums(row as unknown as Record<string, unknown>, [
              'standardCost', 'score',
            ]) as unknown as InquiryParseResult['lines'][number]['candidates'][number],
          )
          return item
        }),
      })),

  aiSimilarProducts: (query: Record<string, unknown>) =>
    http
      .get<SimilarResult>('/sales/quotations/ai/similar-products', { query: clean(query) })
      .then((data) => ({
        ...data,
        items: (data?.items ?? []).map(
          (row) => pickNums(row as unknown as Record<string, unknown>, [
            'standardCost', 'score',
          ]) as unknown as SimilarResult['items'][number],
        ),
      })),
}
