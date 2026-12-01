/**
 * 销售域接口封装（SAL-01 ~ SAL-06）。
 *
 * 约定：
 * * 所有查询走 `withFallback(real, mock)`，后端不可达时自动演示降级；
 * * 写操作不降级（业务错误必须让用户看到）；
 * * 后端以字符串返回 Decimal（`"25.0000"`），这里统一转成 number。
 */

import { http } from './http'
import { withFallback } from './resilient'
import * as mock from './salesMock'
import type {
  CreditView,
  FulfillmentRow,
  FulfillmentSummary,
  KittingView,
  OrderPayload,
  PageData,
  PageQuery,
  PriceList,
  PriceListPayload,
  RequirementView,
  ReturnPayload,
  ReturnableView,
  SalesItem,
  SalesOrder,
  SalesReturn,
  Shipment,
  ShipmentPayload,
} from './salesTypes'

/* ------------------------------------------------------------------ 工具 */
const ORDER_NUMS = ['totalQty', 'totalAmount', 'shippedQty']
const LINE_NUMS = ['price', 'qty', 'amount', 'shippedQty', 'remainQty']
const ITEM_NUMS = ['qty', 'shippedQty', 'remainQty', 'price', 'amount']
const FULFILL_NUMS = [
  'qty', 'shippedQty', 'remainQty', 'price', 'amount', 'onHandQty', 'safetyStock',
  'availableQty', 'shortageQty', 'plannedQty', 'goodQty', 'arrangeQty', 'progress',
]
const PRICE_NUMS = ['minQty', 'price', 'discount']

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
  if (Array.isArray(out.workOrders)) {
    out.workOrders = (out.workOrders as Record<string, unknown>[]).map((wo) =>
      numeric(wo, ['planQty', 'goodQty']),
    )
  }
  if (Array.isArray(out.items)) {
    out.items = (out.items as Record<string, unknown>[]).map((item) =>
      numeric(item, ['qtyPerUnit', 'lossRate', 'requireQty', 'onHandQty', 'shortageQty']),
    )
  }
  return out as T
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

/* ------------------------------------------------------------------ 订单 */
function orderRow(row: SalesOrder): SalesOrder {
  return numeric(row, ORDER_NUMS, LINE_NUMS)
}

export const salesApi = {
  /** 订单列表 */
  orders: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<SalesOrder>>('/sales/orders', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map(orderRow),
        })),
      () =>
        mockFiltered(
          mock.mockOrders.map(orderRow),
          query,
          [['status', 'status'], ['customerId', 'customerId']],
        ),
    ),

  orderDetail: (id: number) =>
    withFallback(
      () => http.get<SalesOrder>(`/sales/orders/${id}`).then(orderRow),
      () => orderRow(mock.mockOrders.find((row) => row.id === id) ?? (mock.mockOrders[0] as SalesOrder)),
    ),

  /** 订单可发货行（剩余明细） */
  orderRemaining: (id: number) =>
    withFallback(
      () =>
        http
          .get<Array<Record<string, unknown>>>(`/sales/orders/${id}/remaining`)
          .then((rows) =>
            (rows ?? []).map((row) => numeric(row, LINE_NUMS)),
          ),
      () =>
        (mock.mockOrders.find((row) => row.id === id)?.lines ?? []).map((line) =>
          numeric(
            {
              soLineId: line.soLineId ?? line.id,
              productId: line.productId,
              productCode: line.productCode,
              productName: line.productName,
              unitId: line.unitId,
              unitName: line.unitName,
              qty: Number(line.remainQty ?? line.qty),
              orderQty: line.qty,
              shippedQty: Number(line.shippedQty ?? 0),
              price: line.price,
              deliveryDate: line.deliveryDate,
            },
            LINE_NUMS,
          ),
        ),
    ),

  orderCredit: (id: number) =>
    withFallback(
      () => http.get<CreditView>(`/sales/orders/${id}/credit`).then((data) => numeric(data, ['creditLimit', 'creditUsed', 'orderAmount', 'projected', 'available'])),
      () => mock.mockCredit(id),
    ),

  createOrder: (payload: OrderPayload) => http.post<SalesOrder>('/sales/orders', payload),

  updateOrder: (id: number, payload: Partial<OrderPayload>) =>
    http.put<SalesOrder>(`/sales/orders/${id}`, payload),

  deleteOrder: (id: number) => http.delete<Record<string, unknown>>(`/sales/orders/${id}`),

  submitOrder: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<SalesOrder>(`/sales/orders/${id}/submit`, payload),

  auditOrder: (id: number) => http.post<SalesOrder>(`/sales/orders/${id}/audit`),

  rejectOrder: (id: number, payload: { reason?: string } = {}) =>
    http.post<SalesOrder>(`/sales/orders/${id}/reject`, payload),

  closeOrder: (id: number) => http.post<SalesOrder>(`/sales/orders/${id}/close`),

  cancelOrder: (id: number, reason: string) =>
    http.post<SalesOrder>(`/sales/orders/${id}/cancel`, { reason }),

  /** 由订单行生成生产工单 */
  generateWorkOrders: (id: number, payload: Record<string, unknown> = {}) =>
    http.post<Record<string, unknown>>(`/sales/orders/${id}/generate-work-orders`, payload),

  /* ---- 明细 ---- */
  items: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<SalesItem>>('/sales/items', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, ITEM_NUMS)),
        })),
      () => mockFiltered(mock.mockItems(), query, [['lineStatus', 'lineStatus'], ['customerId', 'customerId']]),
    ),

  closeItem: (soLineId: number) =>
    http.post<Record<string, unknown>>(`/sales/items/${soLineId}/close`),

  /* ---- 发货 ---- */
  shipments: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<Shipment>>('/sales/shipments', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, ORDER_NUMS)),
        })),
      () => mockFiltered(mock.mockShipments, query, [['status', 'status'], ['customerId', 'customerId']]),
    ),

  shipmentDetail: (id: number) =>
    withFallback(
      () => http.get<Shipment>(`/sales/shipments/${id}`).then((data) => numeric(data, ORDER_NUMS, ['qty', 'price', 'amount'])),
      () => numeric(mock.mockShipments.find((row) => row.id === id) ?? mock.mockShipments[0], ORDER_NUMS, ['qty', 'price', 'amount']),
    ),

  createShipment: (payload: ShipmentPayload) =>
    http.post<Shipment>('/sales/shipments', payload),

  auditShipment: (id: number) => http.post<Shipment>(`/sales/shipments/${id}/audit`),

  deleteShipment: (id: number) => http.delete<Record<string, unknown>>(`/sales/shipments/${id}`),

  /** 发货单可退明细 */
  shipmentReturnable: (id: number) =>
    withFallback(
      () =>
        http
          .get<ReturnableView>(`/sales/shipments/${id}/returnable`)
          .then((data) => numeric(data, [], ['shippedQty', 'returnedQty', 'returnableQty', 'price', 'amount'])),
      () => mock.mockReturnable(id),
    ),

  /* ---- 退货 ---- */
  returns: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<SalesReturn>>('/sales/returns', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => numeric(row, ORDER_NUMS)),
        })),
      () => mockFiltered(mock.mockReturns, query, [['status', 'status'], ['customerId', 'customerId']]),
    ),

  returnDetail: (id: number) =>
    withFallback(
      () => http.get<SalesReturn>(`/sales/returns/${id}`).then((data) => numeric(data, ORDER_NUMS, ['qty', 'price', 'amount'])),
      () => numeric(mock.mockReturns.find((row) => row.id === id) ?? mock.mockReturns[0], ORDER_NUMS, ['qty', 'price', 'amount']),
    ),

  createReturn: (payload: ReturnPayload) => http.post<SalesReturn>('/sales/returns', payload),

  auditReturn: (id: number) => http.post<SalesReturn>(`/sales/returns/${id}/audit`),

  deleteReturn: (id: number) => http.delete<Record<string, unknown>>(`/sales/returns/${id}`),

  /* ---- 履约助手 ---- */
  fulfillment: (query: PageQuery = {}) =>
    withFallback(
      async () => {
        const data = await http.get<{ items?: FulfillmentRow[]; total?: number; page?: number; pageSize?: number }>(
          '/sales/fulfillment',
          { query: clean(query) },
        )
        const items = (data?.items ?? []).map((row) => numeric(row, FULFILL_NUMS))
        const total = data?.total ?? items.length
        const page = data?.page ?? 1
        const pageSize = data?.pageSize ?? 20
        return {
          list: items,
          total,
          page,
          pageSize,
          totalPages: Math.max(1, Math.ceil(total / pageSize)),
        } as PageData<FulfillmentRow>
      },
      () => {
        let rows = mock.mockFulfillmentRows
        if (query.risk) rows = rows.filter((row) => row.risk === String(query.risk))
        if (query.stockState) rows = rows.filter((row) => row.stockState === String(query.stockState))
        if (query.kittingState) rows = rows.filter((row) => row.kittingState === String(query.kittingState))
        rows = rows.filter((row) => keywordHit(row as unknown as Record<string, unknown>, query.keyword))
        return mock.mockPage(rows, query)
      },
    ),

  fulfillmentSummary: () =>
    withFallback(
      () => http.get<FulfillmentSummary>('/sales/fulfillment/summary'),
      () => mock.mockSummary(),
    ),

  requirement: (soLineId: number) =>
    withFallback(
      () =>
        http
          .get<RequirementView>(`/sales/fulfillment/${soLineId}/requirement`)
          .then((data) =>
            numeric(data, ['remainQty', 'safetyStock', 'wipDemand', 'lockedQty', 'onHandQty', 'availableQty', 'onWayQty', 'netDemand']),
          ),
      () => mock.mockRequirement(soLineId),
    ),

  arrange: (soLineId: number, payload: { qty?: number } = {}) =>
    http.post<Record<string, unknown>>(`/sales/fulfillment/${soLineId}/arrange`, payload),

  arrangeBatch: (payload: { soLineIds: number[]; qtys?: Record<string, number> }) =>
    http.post<{ created: number; skipped: number; skippedDetail?: unknown[] }>(
      '/sales/fulfillment/arrange-batch',
      payload,
    ),

  kittingCalc: (soLineId: number) =>
    withFallback(
      () =>
        http
          .get<KittingView>(`/sales/fulfillment/${soLineId}/kitting`)
          .then((data) => numeric(data, ['demandQty'])),
      () => mock.mockKitting(soLineId),
    ),

  /* ---- 价目表 ---- */
  priceLists: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<PriceList>>('/sales/price-lists/effective', { query: clean(query) }).then((data) => ({
          ...data,
          list: data?.list ?? [],
        })),
      () => mockFiltered(mock.mockPriceLists, query, [['status', 'status']]),
    ),

  priceListDetail: (id: number) =>
    withFallback(
      () => http.get<PriceList>(`/sales/price-lists/${id}/lines`).then((data) => numeric(data, [], PRICE_NUMS)),
      () => numeric(mock.mockPriceLists.find((row) => row.id === id) ?? mock.mockPriceLists[0], [], PRICE_NUMS),
    ),

  createPriceList: (payload: PriceListPayload) => http.post<PriceList>('/master/price-lists', payload),

  updatePriceList: (id: number, payload: Partial<PriceListPayload>) =>
    http.put<PriceList>(`/master/price-lists/${id}`, payload),

  deletePriceList: (id: number) => http.delete<Record<string, unknown>>(`/master/price-lists/${id}`),
}

/** 通用下拉选项（客户 / 产品 / 仓库 / 业务员），复用统一的 `/options/{entity}`。 */
export { fetchOptions } from './qualityApi'
export type { ApiOption } from './qualityApi'
