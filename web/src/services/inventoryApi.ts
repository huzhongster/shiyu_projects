/**
 * 库存域接口封装（INV-01 ~ INV-10）。
 *
 * 约定（与 `purchaseApi` 一致）：
 * * 查询走 `withFallback(real, mock)`，后端不可达时自动演示降级；
 * * 写操作不降级（业务错误必须让用户看到）；
 * * 后端 Decimal 以字符串返回，这里统一转成 number。
 */

import { http } from './http'
import { withFallback } from './resilient'
import * as mock from './inventoryMock'
import type {
  InvAlert,
  InvAlertBatchResult,
  InvBalanceOfProduct,
  InvBalanceRow,
  InvBatch,
  InvExpiryResult,
  InvBatchActionResult,
  InvKittingResult,
  InvKittingWo,
  InvOrder,
  InvOrderPayload,
  InvOverview,
  InvStocktake,
  InvStocktakeLine,
  InvSummary,
  InvTraceResult,
  InvTxnIdentity,
  InvTxnRow,
  PageData,
  PageQuery,
} from './inventoryTypes'

/* ------------------------------------------------------------------ 工具 */
const ORDER_NUMS = ['totalQty', 'totalAmount']
const LINE_NUMS = ['qty', 'price', 'amount']
const BALANCE_NUMS = ['qty', 'lockedQty', 'availableQty', 'avgCost', 'amount', 'safetyStock']
const TXN_NUMS = ['qty', 'unitCost', 'amount', 'balanceAfter', 'direction']
const ALERT_NUMS = ['threshold', 'currentQty', 'gapQty']
const STOCKTAKE_NUMS = [
  'lineCount', 'diffCount', 'profitQty', 'lossQty', 'bookQty', 'diffQty', 'diffAmount',
  'diffRate', 'countedLines',
]
const STOCKTAKE_LINE_NUMS = ['bookQty', 'countQty', 'diffQty', 'diffAmount', 'avgCost']
const KITTING_NUMS = ['qtyPer', 'lossRate', 'needQty', 'stockQty', 'allocatedQty',
  'availableQty', 'onTheWayQty', 'shortageQty']

export function toNumber(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value))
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
    out[key] = typeof value === 'boolean' ? String(value) : (value as string | number)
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
  if (query.onlyOpen) result = result.filter((row) => asRecord(row).status === 'OPEN')
  return mock.mockPage(result, query)
}

/* ------------------------------------------------------------------ 格式化 */
export function formatDate(value: unknown): string {
  if (!value) return '—'
  const text = String(value)
  return text.length >= 10 ? text.slice(0, 10) : text
}

export function formatDateTime(value: unknown): string {
  if (!value) return '—'
  const text = String(value).replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

export function formatQty(value: unknown): string {
  const num = toNumber(value)
  return String(Number(num.toFixed(4)))
}

export function formatMoney(value: unknown): string {
  const num = toNumber(value)
  return num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function formatPercent(value: unknown, digits = 2): string {
  const num = toNumber(value)
  return `${(num * 100).toFixed(digits)}%`
}

/* ------------------------------------------------------------------ 行规整 */
function orderRow(row: InvOrder): InvOrder {
  return numeric(row, ORDER_NUMS, LINE_NUMS)
}

function balanceRow(row: InvBalanceRow): InvBalanceRow {
  const out = numeric(row, BALANCE_NUMS)
  if (out.specification === undefined) out.specification = out.productSpec ?? null
  return out
}

function stocktakeRow(row: InvStocktake): InvStocktake {
  return numeric(row, STOCKTAKE_NUMS, STOCKTAKE_LINE_NUMS)
}

/** 工单齐套结果：明细在 `items`（而非 `lines`）。 */
function kittingWoRow(row: InvKittingWo): InvKittingWo {
  const items = (row.items ?? []).map((item) => {
    const source = item as unknown as Record<string, unknown>
    return {
      ...item,
      requireQty: toNumber(source.requireQty),
      stockQty: toNumber(source.stockQty),
      availableQty: toNumber(source.availableQty),
      shortageQty: toNumber(source.shortageQty),
    }
  })
  return { ...row, items }
}

/** 追溯结果：明细在 `list`。 */
function traceRow(row: InvTraceResult): InvTraceResult {
  return {
    ...row,
    list: (row.list ?? []).map((item) => numeric(item, TXN_NUMS)),
  }
}

/* ------------------------------------------------------------------ 接口 */
export const inventoryApi = {
  /* ---------------------------------------------------------------- 总览 */
  overview: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<InvOverview>('/stock/overview', { query: clean(query) })
        .then((data) => numeric(data, ['skuCount', 'totalQty', 'totalAmount', 'zeroSkuCount',
          'belowSafetyCount', 'openAlertCount', 'warehouseCount', 'todayInQty', 'todayOutQty'])),
      () => mock.mockOverview(query.warehouseId ? Number(query.warehouseId) : undefined),
    ),

  summary: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<InvSummary>('/stock/summary', { query: clean(query) })
        .then((data) => numeric(data, ['skuCount', 'totalQty', 'totalAmount'])),
      () => mock.mockSummary(query.warehouseId ? Number(query.warehouseId) : undefined),
    ),

  /* ---------------------------------------------------------------- 结存 */
  balances: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvBalanceRow>>('/stock/balances', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map(balanceRow) })),
      () => mockFiltered(mock.mockBalances.map(balanceRow), query, [
        ['warehouseId', 'warehouseId'],
        ['productId', 'productId'],
        ['category', 'category'],
      ]),
    ),

  balanceOfProduct: (productId: number) =>
    withFallback(
      () => http.get<InvBalanceOfProduct>(`/stock/balances/product/${productId}`)
        .then((data) => numeric(data, ['totalQty', 'totalAmount'], BALANCE_NUMS)),
      () => mock.mockBalanceOfProduct(productId),
    ),

  /* ---------------------------------------------------------------- 单据 */
  orders: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvOrder>>('/stock/orders', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map(orderRow) })),
      () => mockFiltered(mock.mockOrders.map(orderRow), query, [
        ['orderType', 'orderType'],
        ['status', 'status'],
        ['warehouseId', 'warehouseId'],
      ]),
    ),

  orderDetail: (id: number) =>
    withFallback(
      () => http.get<InvOrder>(`/stock/orders/${id}`).then(orderRow),
      () => orderRow(mock.mockOrders.find((row) => row.id === id) ?? mock.mockOrders[0]!),
    ),

  createOrder: (payload: InvOrderPayload, confirm = false) =>
    http.post<InvOrder>(`/stock/orders${confirm ? '?confirm=true' : ''}`, payload),

  updateOrder: (id: number, payload: Partial<InvOrderPayload>) =>
    http.put<InvOrder>(`/stock/orders/${id}`, payload),

  deleteOrder: (id: number) => http.delete<Record<string, unknown>>(`/stock/orders/${id}`),

  confirmOrder: (id: number) => http.post<InvOrder>(`/stock/orders/${id}/confirm`),

  voidOrder: (id: number, reason: string) =>
    http.post<InvOrder>(`/stock/orders/${id}/void`, { reason }),

  batchConfirm: (ids: number[]) =>
    http.post<InvBatchActionResult>('/stock/batches/confirm', { ids }),

  /* ---------------------------------------------------------------- 流水 */
  transactions: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvTxnRow>>('/stock/transactions', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map((row) => numeric(row, TXN_NUMS)) })),
      () => {
        let rows = mock.mockTxns.map((row) => numeric(row, TXN_NUMS))
        const direction = query.direction
        if (direction !== undefined && direction !== '' && direction !== null) {
          const sign = String(direction).toUpperCase() === 'IN' ? 1 : -1
          rows = rows.filter((row) => Number(row.direction) === sign)
        }
        return mockFiltered(rows, query, [
          ['warehouseId', 'warehouseId'],
          ['productId', 'productId'],
          ['bizType', 'bizType'],
        ])
      },
    ),

  txnIdentity: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<InvTxnIdentity>('/stock/transactions/identity', { query: clean(query) })
        .then((data) => numeric(data, ['openingQty', 'inQty', 'outQty', 'closingQty',
          'balanceQty', 'diffQty'])),
      () => mock.mockTxnIdentity(
        Number(query.productId),
        query.warehouseId ? Number(query.warehouseId) : undefined,
      ),
    ),

  /* ---------------------------------------------------------------- 预警 */
  alerts: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvAlert>>('/stock/alerts', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map((row) => numeric(row, ALERT_NUMS)) })),
      () => mockFiltered(mock.mockAlerts.map((row) => numeric(row, ALERT_NUMS)), query, [
        ['status', 'status'],
        ['level', 'level'],
        ['warehouseId', 'warehouseId'],
      ]),
    ),

  handleAlert: (id: number, payload: { status?: string; note?: string }) =>
    http.post<InvAlert>(`/stock/alerts/${id}/handle`, payload),

  handleAlertsBatch: (payload: { ids: number[]; status?: string; note?: string }) =>
    http.post<InvAlertBatchResult>('/stock/alerts/handle-batch', payload),

  /* ---------------------------------------------------------------- 盘点 */
  stocktakes: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvStocktake>>('/stock/stocktakes', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map((row) => numeric(row, STOCKTAKE_NUMS)) })),
      () => mockFiltered(mock.mockStocktakes.map((row) => numeric(row, STOCKTAKE_NUMS)), query, [
        ['status', 'status'],
        ['warehouseId', 'warehouseId'],
      ]),
    ),

  stocktakeDetail: (id: number) =>
    withFallback(
      () => http.get<InvStocktake>(`/stock/stocktakes/${id}`).then(stocktakeRow),
      () => stocktakeRow(
        mock.mockStocktakes.find((row) => row.id === id) ?? mock.mockStocktakes[0]!,
      ),
    ),

  createStocktake: (payload: {
    warehouseId: number
    countMode?: string
    productIds?: number[]
    remark?: string
  }) => http.post<InvStocktake>('/stock/stocktakes', payload),

  saveStocktakeCounts: (id: number, lines: Array<{ lineId: number; countQty: number }>) =>
    http.put<InvStocktake & { lines: InvStocktakeLine[] }>(`/stock/stocktakes/${id}/counts`, {
      lines,
    }),

  finishStocktake: (id: number, payload: { reason?: string } = {}) =>
    http.post<InvStocktake>(`/stock/stocktakes/${id}/finish`, payload),

  cancelStocktake: (id: number, payload: { reason?: string } = {}) =>
    http.post<InvStocktake>(`/stock/stocktakes/${id}/cancel`, payload),

  /* ---------------------------------------------------------------- 齐套与追溯 */
  kittingOfWo: (woId: number) =>
    withFallback(
      () => http.get<InvKittingWo>(`/stock/kitting/${woId}`).then(kittingWoRow),
      () => kittingWoRow(mock.mockKittingWo(woId)),
    ),

  kittingCalc: (payload: Record<string, unknown>) =>
    withFallback(
      () => http.post<InvKittingResult>('/stock/kitting', payload)
        .then((data) => numeric(data, [], KITTING_NUMS)),
      () => numeric(mock.mockKittingResult(payload), [], KITTING_NUMS),
    ),

  trace: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<InvTraceResult>('/stock/trace', { query: clean(query) })
        .then(traceRow),
      () => traceRow(mock.mockTrace(Number(query.productId), query.batchNo ? String(query.batchNo) : undefined)),
    ),

  batches: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<InvBatch>>('/stock/batches', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map((row) => numeric(row, ['qty'])) })),
      () => mockFiltered(mock.mockBatches.map((row) => numeric(row, ['qty'])), query, [
        ['productId', 'productId'],
        ['status', 'status'],
      ]),
    ),

  /** 效期清单：已过期 / 临期 / 正常（F-PLT-003）。 */
  expiry: (query: { productId?: string | number; state?: string } = {}) =>
    withFallback(
      () => http.get<InvExpiryResult>('/stock/expiry', { query: clean(query) })
        .then((data) => ({
          list: data?.list ?? [],
          total: data?.total ?? 0,
          summary: data?.summary ?? { EXPIRED: 0, NEAR: 0, FRESH: 0 },
        })),
      () => ({ list: [], total: 0, summary: { EXPIRED: 0, NEAR: 0, FRESH: 0 } }) as InvExpiryResult,
    ),

  /* ---------------------------------------------------------------- 枚举 */
  optionTypes: () =>
    withFallback(
      () => http.get<Array<{ value: string; label: string }>>('/stock/option-types'),
      () => [
        { value: 'IN', label: '入库' },
        { value: 'OUT', label: '出库' },
        { value: 'TRANSFER', label: '调拨' },
        { value: 'ADJUST', label: '调整' },
      ],
    ),
}

/** 通用下拉选项（产品 / 仓库 / 供应商 / 员工），复用统一的 `/options/{entity}`。 */
export { fetchOptions } from './qualityApi'
export type { ApiOption } from './qualityApi'
