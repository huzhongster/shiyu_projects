/**
 * 采购域接口封装（PUR-01 ~ PUR-06）。
 *
 * 约定：
 * * 所有查询走 `withFallback(real, mock)`，后端不可达时自动演示降级；
 * * 写操作不降级（业务错误必须让用户看到）；
 * * 后端以字符串返回 Decimal（`"25.0000"`），这里统一转成 number。
 */

import { http } from './http'
import { withFallback } from './resilient'
import * as mock from './purchaseMock'
import type {
  FulfillmentRow,
  FulfillmentSummary,
  GeneratePayload,
  GenerateResult,
  OrderPayload,
  OrderRemainingLine,
  PageData,
  PageQuery,
  PurchaseItem,
  PurchaseItemSummary,
  PurchaseOrder,
  PurchaseReceipt,
  PurchaseReturn,
  ReceiptPayload,
  ReplenishRow,
  ReplenishSummary,
  ReturnPayload,
  ReturnableView,
} from './purchaseTypes'

/* ------------------------------------------------------------------ 工具 */
const DOC_NUMS = ['totalQty', 'totalAmount', 'taxAmount', 'receivedQty', 'remainQty', 'progress', 'delayDays']
const LINE_NUMS = [
  'price', 'qty', 'amount', 'receivedQty', 'closedQty', 'remainQty', 'progress',
  'qualifiedQty', 'defectQty',
]
const ITEM_NUMS = [
  'qty', 'receivedQty', 'closedQty', 'remainQty', 'price', 'amount', 'progress',
]
const REPLENISH_NUMS = [
  'safetyStock', 'onHandQty', 'lockedQty', 'wipQty', 'demandQty', 'onWayQty',
  'supplyQty', 'suggestQty', 'suggestAmount', 'suggestPrice',
]
const FULFILL_NUMS = [
  'qty', 'receivedQty', 'closedQty', 'remainQty', 'remainAmount', 'price',
  'progress', 'delayDays',
]

export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

function numeric<T>(row: T, keys: string[], lineKeys?: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  if (lineKeys && Array.isArray(out.lines)) {
    out.lines = (out.lines as Record<string, unknown>[]).map((line) => numeric(line, lineKeys))
  }
  return out as T
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '' || value === false) return
    out[key] = value as string | number
  })
  return out
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

function keywordHit(row: Record<string, unknown>, keyword?: string): boolean {
  if (!keyword) return true
  const needle = String(keyword).toLowerCase()
  return Object.values(row).some(
    (value) => typeof value === 'string' && value.toLowerCase().includes(needle),
  )
}

function mockFiltered<T>(
  rows: T[],
  query: PageQuery,
  extra: Array<[string, string]> = [],
): PageData<T> {
  const asRecord = (row: T) => row as unknown as Record<string, unknown>
  let result = rows.filter((row) => keywordHit(asRecord(row), query.keyword))
  extra.forEach(([param, field]) => {
    const value = query[param]
    if (value === undefined || value === null || value === '') return
    result = result.filter((row) => String(asRecord(row)[field] ?? '') === String(value))
  })
  return mock.mockPage(result, query)
}

/** `2026-10-27T00:00:00` → `2026-10-27`。 */
export function formatDate(value: unknown): string {
  if (!value) return '—'
  const text = String(value)
  return text.length >= 10 ? text.slice(0, 10) : text
}

/** `2026-10-27T14:05:00` → `2026-10-27 14:05`。 */
export function formatDateTime(value: unknown): string {
  if (!value) return '—'
  const text = String(value).replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

/** 数量：去掉无意义尾随 0（`25.0000` → `25`）。 */
export function formatQty(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  return String(Number(num.toFixed(4)))
}

/** 金额：千分位 + 两位小数。 */
export function formatMoney(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  return num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function orderRow(row: PurchaseOrder): PurchaseOrder {
  return numeric(row, DOC_NUMS, LINE_NUMS)
}

/* ------------------------------------------------------------------ 采购订单 */
export const purchaseApi = {
  orders: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<PurchaseOrder>>('/purchase/orders', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map(orderRow),
        })),
      () =>
        mockFiltered(mock.mockOrders.map(orderRow), query, [
          ['status', 'status'],
          ['supplierId', 'supplierId'],
        ]),
    ),

  orderDetail: (id: number) =>
    withFallback(
      () => http.get<PurchaseOrder>(`/purchase/orders/${id}`).then(orderRow),
      () => orderRow(mock.mockOrders.find((row) => row.id === id) ?? (mock.mockOrders[0] as PurchaseOrder)),
    ),

  orderRemaining: (id: number) =>
    withFallback<OrderRemainingLine[]>(
      () =>
        http
          .get<Array<Record<string, unknown>>>(`/purchase/orders/${id}/remaining`)
          .then(
            (rows) =>
              (rows ?? []).map(
                (row) => numeric(row, LINE_NUMS) as unknown as OrderRemainingLine,
              ),
          ),
      () => mock.mockOrderRemaining(id) as unknown as OrderRemainingLine[],
    ),

  createOrder: (payload: OrderPayload) => http.post<PurchaseOrder>('/purchase/orders', payload),

  updateOrder: (id: number, payload: Partial<OrderPayload>) =>
    http.put<PurchaseOrder>(`/purchase/orders/${id}`, payload),

  deleteOrder: (id: number) => http.delete<Record<string, unknown>>(`/purchase/orders/${id}`),

  submitOrder: (id: number) => http.post<PurchaseOrder>(`/purchase/orders/${id}/submit`),

  auditOrder: (id: number) => http.post<PurchaseOrder>(`/purchase/orders/${id}/audit`),

  closeOrder: (id: number) => http.post<PurchaseOrder>(`/purchase/orders/${id}/close`),

  cancelOrder: (id: number, reason: string) =>
    http.post<PurchaseOrder>(`/purchase/orders/${id}/cancel`, { reason }),

  /* ---------------------------------------------------------------- 采购入库 */
  receipts: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<PurchaseReceipt>>('/purchase/receipts', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, DOC_NUMS)),
        })),
      () =>
        mockFiltered(mock.mockReceipts.map((row) => numeric(row, DOC_NUMS)), query, [
          ['status', 'status'],
          ['supplierId', 'supplierId'],
          ['poId', 'poId'],
        ]),
    ),

  receiptDetail: (id: number) =>
    withFallback(
      () => http.get<PurchaseReceipt>(`/purchase/receipts/${id}`).then((data) => numeric(data, DOC_NUMS, LINE_NUMS)),
      () => numeric(
        mock.mockReceipts.find((row) => row.id === id) ?? mock.mockReceipts[0],
        DOC_NUMS,
        LINE_NUMS,
      ),
    ),

  createReceipt: (payload: ReceiptPayload) => http.post<PurchaseReceipt>('/purchase/receipts', payload),

  auditReceipt: (id: number) => http.post<PurchaseReceipt>(`/purchase/receipts/${id}/audit`),

  deleteReceipt: (id: number) => http.delete<Record<string, unknown>>(`/purchase/receipts/${id}`),

  receiptReturnable: (id: number) =>
    withFallback(
      () =>
        http
          .get<ReturnableView>(`/purchase/receipts/${id}/returnable`)
          .then((data) => numeric(data, [], ['qty', 'returnedQty', 'returnableQty', 'price'])),
      () => mock.mockReturnable(id),
    ),

  /* ---------------------------------------------------------------- 采购退货 */
  returns: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<PurchaseReturn>>('/purchase/returns', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, DOC_NUMS)),
        })),
      () =>
        mockFiltered(mock.mockReturns.map((row) => numeric(row, DOC_NUMS)), query, [
          ['status', 'status'],
          ['supplierId', 'supplierId'],
          ['receiptId', 'receiptId'],
        ]),
    ),

  returnDetail: (id: number) =>
    withFallback(
      () => http.get<PurchaseReturn>(`/purchase/returns/${id}`).then((data) => numeric(data, DOC_NUMS, LINE_NUMS)),
      () => numeric(
        mock.mockReturns.find((row) => row.id === id) ?? mock.mockReturns[0],
        DOC_NUMS,
        LINE_NUMS,
      ),
    ),

  createReturn: (payload: ReturnPayload) => http.post<PurchaseReturn>('/purchase/returns', payload),

  auditReturn: (id: number) => http.post<PurchaseReturn>(`/purchase/returns/${id}/audit`),

  deleteReturn: (id: number) => http.delete<Record<string, unknown>>(`/purchase/returns/${id}`),

  /* ---------------------------------------------------------------- 采购明细 */
  items: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<PurchaseItem>>('/purchase/items', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, ITEM_NUMS)),
        })),
      () => {
        let rows = mock.mockItems.map((row) => numeric(row, ITEM_NUMS))
        const status = query.status
        if (status) rows = rows.filter((row) => row.status === String(status))
        const lineStatus = query.lineStatus
        if (lineStatus) rows = rows.filter((row) => row.lineStatus === String(lineStatus))
        if (query.onlyOpen) rows = rows.filter((row) => row.remainQty > 0)
        if (query.onlyOverdue) rows = rows.filter((row) => row.overdue)
        return mockFiltered(rows, query, [['supplierId', 'supplierId'], ['poId', 'poId']])
      },
    ),

  itemsSummary: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http
          .get<PurchaseItemSummary>('/purchase/items/summary', { query: clean(query) })
          .then((data) => numeric(data, ITEM_NUMS)),
      () => mock.mockItemSummary(),
    ),

  closeItem: (poLineId: number, payload: { reason?: string } = {}) =>
    http.post<PurchaseOrder>(`/purchase/items/${poLineId}/close`, payload),

  /* ---------------------------------------------------------------- 智能补货 */
  replenishment: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<ReplenishRow>>('/purchase/replenishment', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, REPLENISH_NUMS)),
        })),
      () => {
        let rows = mock.mockReplenishment.map((row) => numeric(row, REPLENISH_NUMS))
        if (query.onlyShortage === undefined || query.onlyShortage === true
          || query.onlyShortage === 'true') {
          rows = rows.filter((row) => row.shortage)
        }
        const category = query.category
        if (category) rows = rows.filter((row) => row.category === String(category))
        return mockFiltered(rows, query, [['supplierId', 'suggestSupplierId']])
      },
    ),

  replenishmentSummary: () =>
    withFallback(
      () => http.get<ReplenishSummary>('/purchase/replenishment/summary').then((data) => numeric(data, REPLENISH_NUMS)),
      () => mock.mockReplenishSummary(),
    ),

  generatePurchase: (payload: GeneratePayload) =>
    http.post<GenerateResult>('/purchase/replenishment/generate', payload),

  /* ---------------------------------------------------------------- 履约跟踪 */
  fulfillment: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<FulfillmentRow>>('/purchase/fulfillment', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, FULFILL_NUMS)),
        })),
      () => {
        let rows = mock.mockFulfillmentRows.map((row) => numeric(row, FULFILL_NUMS))
        const risk = query.risk
        if (risk) rows = rows.filter((row) => row.risk === String(risk))
        return mockFiltered(rows, query, [['supplierId', 'supplierId']])
      },
    ),

  fulfillmentSummary: () =>
    withFallback(
      () => http.get<FulfillmentSummary>('/purchase/fulfillment/summary').then((data) => numeric(data, FULFILL_NUMS)),
      () => mock.mockFulfillmentSummary(),
    ),
}

/** 通用下拉选项（供应商 / 产品 / 仓库 / 员工），复用统一的 `/options/{entity}`。 */
export { fetchOptions } from './qualityApi'
export type { ApiOption } from './qualityApi'
