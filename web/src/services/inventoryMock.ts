/**
 * 库存域离线演示数据。
 *
 * 后端不可达时由 `inventoryApi` 回落到这里；结构与真实接口严格对齐，
 * 页面不需要区分在线/离线（仅顶部显示接口不可用提示）。
 */

import type {
  InvAlert,
  InvBalanceOfProduct,
  InvBalanceRow,
  InvBatch,
  InvKittingResult,
  InvKittingWo,
  InvOrder,
  InvOrderLine,
  InvOverview,
  InvStocktake,
  InvStocktakeLine,
  InvSummary,
  InvTraceResult,
  InvTxnIdentity,
  InvTxnRow,
  PageQuery,
} from './inventoryTypes'

interface MockPage<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export function mockPage<T>(rows: T[], query: PageQuery = {}): MockPage<T> {
  const page = Number(query.page ?? 1) || 1
  const pageSize = Number(query.pageSize ?? 20) || 20
  const start = (page - 1) * pageSize
  return {
    list: rows.slice(start, start + pageSize),
    total: rows.length,
    page,
    pageSize,
    totalPages: Math.max(1, Math.ceil(rows.length / pageSize)),
  }
}

/* ------------------------------------------------------------------ 基础 */
export const MOCK_PRODUCTS = [
  { id: 11, code: 'RM-DEMO-101', name: '304 不锈钢板', spec: '1.5×1219×2438', unit: '千克', price: 18.6 },
  { id: 12, code: 'RM-DEMO-102', name: '6061 铝棒', spec: 'Φ60×3000', unit: '千克', price: 24.5 },
  { id: 13, code: 'RM-DEMO-103', name: 'M8×25 内六角螺钉', spec: 'M8×25 / 12.9 级', unit: '件', price: 0.35 },
  { id: 14, code: 'RM-DEMO-104', name: '深沟球轴承', spec: '6204-2RS', unit: '件', price: 12.8 },
  { id: 15, code: 'RM-DEMO-105', name: '工业润滑脂', spec: '2# 锂基 / 15kg', unit: '桶', price: 268 },
  { id: 16, code: 'RM-DEMO-106', name: '瓦楞纸箱', spec: '600×400×300', unit: '个', price: 3.9 },
]

export const MOCK_WAREHOUSES = [
  { id: 1, code: 'WH01', name: '原料仓' },
  { id: 2, code: 'WH02', name: '成品仓' },
  { id: 3, code: 'WH-DEMO-WIP', name: '半成品仓' },
  { id: 4, code: 'WH-DEMO-DEFECT', name: '不良品仓' },
]

const SAFETY: Record<number, number> = { 11: 800, 12: 600, 13: 2000, 14: 500, 15: 40, 16: 300 }

/* ------------------------------------------------------------------ 结存 */
export const mockBalances: InvBalanceRow[] = [
  { productId: 11, warehouseId: 1, qty: 1240.5, avgCost: 18.42, batchNo: null },
  { productId: 12, warehouseId: 1, qty: 420, avgCost: 24.1, batchNo: null },
  { productId: 13, warehouseId: 1, qty: 8600, avgCost: 0.34, batchNo: null },
  { productId: 14, warehouseId: 1, qty: 268, avgCost: 12.65, batchNo: 'B2026-0301' },
  { productId: 15, warehouseId: 1, qty: 12, avgCost: 262, batchNo: 'B2026-0405' },
  { productId: 16, warehouseId: 1, qty: 0, avgCost: 3.9, batchNo: null },
].map((row, index) => {
  const product = MOCK_PRODUCTS.find((item) => item.id === row.productId)
  const warehouse = MOCK_WAREHOUSES.find((item) => item.id === row.warehouseId)
  const safety = SAFETY[row.productId] ?? 0
  const available = row.qty
  return {
    id: index + 1,
    locationId: null,
    locationCode: null,
    locationName: null,
    lockedQty: 0,
    availableQty: available,
    amount: Number((row.qty * row.avgCost).toFixed(2)),
    safetyStock: safety,
    belowSafety: safety > 0 && row.qty < safety,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    productSpec: product?.spec ?? null,
    specification: product?.spec ?? null,
    category: '原材料',
    unit: product?.unit ?? null,
    unitName: product?.unit ?? null,
    warehouseName: warehouse?.name ?? null,
    ...row,
  } as InvBalanceRow
})

/* ------------------------------------------------------------------ 单据 */
function line(
  id: number,
  orderId: number,
  seq: number,
  productId: number,
  qty: number,
  price: number,
  batchNo: string | null = null,
): InvOrderLine {
  const product = MOCK_PRODUCTS.find((item) => item.id === productId)
  return {
    id,
    orderId,
    seq,
    productId,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    unitName: product?.unit ?? null,
    qty,
    price,
    amount: Number((qty * price).toFixed(2)),
    warehouseId: 1,
    batchNo,
  }
}

function order(
  id: number,
  orderNo: string,
  orderType: string,
  bizType: string,
  status: string,
  lines: InvOrderLine[],
  extra: Partial<InvOrder> = {},
): InvOrder {
  const totalQty = lines.reduce((sum, item) => sum + item.qty, 0)
  const totalAmount = lines.reduce((sum, item) => sum + item.amount, 0)
  return {
    id,
    orderNo,
    orderType,
    bizType,
    status,
    warehouseId: 1,
    warehouseName: '原料仓',
    totalQty: Number(totalQty.toFixed(4)),
    totalAmount: Number(totalAmount.toFixed(2)),
    createdAt: '2026-10-27T09:20:00',
    remark: null,
    lines,
    ...extra,
  }
}

export const mockOrders: InvOrder[] = [
  order(101, 'IN20261027001', 'IN', 'PUR_IN', 'CONFIRMED', [
    line(1001, 101, 1, 11, 500, 18.4),
    line(1002, 101, 2, 12, 200, 24.2),
  ], { partnerName: '苏州恒昌金属材料有限公司', confirmedAt: '2026-10-27T10:05:00' }),
  order(102, 'IN20261027002', 'IN', 'PROD_IN', 'CONFIRMED', [
    line(1003, 102, 1, 14, 120, 12.6, 'B2026-0301'),
  ], { warehouseId: 2, warehouseName: '成品仓', confirmedAt: '2026-10-27T11:30:00' }),
  order(103, 'OUT20261027001', 'OUT', 'PICK_OUT', 'CONFIRMED', [
    line(1004, 103, 1, 13, 800, 0.34),
  ], { srcDocType: 'WORK_ORDER', srcDocNo: 'WO20261027003', confirmedAt: '2026-10-27T13:10:00' }),
  order(104, 'OUT20261027002', 'OUT', 'SALES_OUT', 'DRAFT', [
    line(1005, 104, 1, 14, 40, 12.65, 'B2026-0301'),
  ], { warehouseId: 2, warehouseName: '成品仓' }),
  order(105, 'TR20261027001', 'TRANSFER', 'TRANSFER_MANUAL', 'CONFIRMED', [
    line(1006, 105, 1, 15, 6, 262, 'B2026-0405'),
  ], {
    toWarehouseId: 3,
    toWarehouseName: '半成品仓',
    confirmedAt: '2026-10-27T14:00:00',
  }),
  order(106, 'ADJ20261027001', 'ADJUST', 'ADJUST_OUT', 'CONFIRMED', [
    line(1007, 106, 1, 16, 25, 3.9),
  ], { voidReason: null, confirmedAt: '2026-10-27T15:20:00' }),
  order(107, 'IN20261027003', 'IN', 'OTHER_IN', 'VOID', [
    line(1008, 107, 1, 11, 60, 18.5),
  ], { voidedAt: '2026-10-27T16:00:00', voidReason: '重复录入' }),
]

/* ------------------------------------------------------------------ 流水 */
export const mockTxns: InvTxnRow[] = [
  { id: 1, txnNo: 'TX0001', productId: 11, direction: 1, qty: 500, unitCost: 18.4, bizType: 'PUR_IN', bizNo: 'IN20261027001', balanceAfter: 1240.5 },
  { id: 2, txnNo: 'TX0002', productId: 11, direction: -1, qty: 120, unitCost: 18.4, bizType: 'PICK_OUT', bizNo: 'OUT20261027001', balanceAfter: 1120.5 },
  { id: 3, txnNo: 'TX0003', productId: 12, direction: 1, qty: 200, unitCost: 24.2, bizType: 'PUR_IN', bizNo: 'IN20261027001', balanceAfter: 420 },
  { id: 4, txnNo: 'TX0004', productId: 14, direction: 1, qty: 120, unitCost: 12.6, bizType: 'PROD_IN', bizNo: 'IN20261027002', balanceAfter: 268 },
  { id: 5, txnNo: 'TX0005', productId: 13, direction: -1, qty: 800, unitCost: 0.34, bizType: 'PICK_OUT', bizNo: 'OUT20261027001', balanceAfter: 8600 },
  { id: 6, txnNo: 'TX0006', productId: 15, direction: -1, qty: 6, unitCost: 262, bizType: 'TRANSFER', bizNo: 'TR20261027001', balanceAfter: 12 },
  { id: 7, txnNo: 'TX0007', productId: 16, direction: -1, qty: 25, unitCost: 3.9, bizType: 'ADJUST_OUT', bizNo: 'ADJ20261027001', balanceAfter: 0 },
].map((row, index) => {
  const product = MOCK_PRODUCTS.find((item) => item.id === row.productId)
  return {
    ...row,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    warehouseId: 1,
    warehouseName: '原料仓',
    locationCode: null,
    batchNo: null,
    directionLabel: row.direction > 0 ? '入库' : '出库',
    bizTypeLabel: null,
    amount: Number((row.qty * row.unitCost).toFixed(2)),
    operatorId: 1,
    occurredAt: `2026-10-27T${String(9 + index).padStart(2, '0')}:15:00`,
    remark: null,
  } as InvTxnRow
})

/* ------------------------------------------------------------------ 预警 */
export const mockAlerts: InvAlert[] = [
  {
    id: 1,
    productId: 15,
    alertType: 'BELOW_SAFETY',
    threshold: 40,
    currentQty: 12,
    level: 'CRITICAL',
    status: 'OPEN',
    note: null,
  },
  {
    id: 2,
    productId: 14,
    alertType: 'BELOW_SAFETY',
    threshold: 500,
    currentQty: 268,
    level: 'WARN',
    status: 'OPEN',
    note: null,
  },
  {
    id: 3,
    productId: 16,
    alertType: 'BELOW_SAFETY',
    threshold: 300,
    currentQty: 0,
    level: 'CRITICAL',
    status: 'CLOSED',
    note: '演示数据：已下达采购计划，预警关闭',
  },
].map((row, index) => {
  const product = MOCK_PRODUCTS.find((item) => item.id === row.productId)
  return {
    ...row,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    specification: product?.spec ?? null,
    unit: product?.unit ?? null,
    warehouseId: 1,
    warehouseName: '原料仓',
    alertTypeLabel: '低于安全库存',
    levelLabel: row.level === 'CRITICAL' ? '严重' : '警告',
    statusLabel: row.status === 'OPEN' ? '未处理' : '已关闭',
    gapQty: Number(Math.max(0, row.threshold - row.currentQty).toFixed(4)),
    handledAt: row.status === 'OPEN' ? null : '2026-10-27T18:00:00',
    createdAt: `2026-10-27T0${8 + index}:00:00`,
  } as InvAlert
})

/* ------------------------------------------------------------------ 盘点 */
function stLine(
  id: number,
  stocktakeId: number,
  productId: number,
  bookQty: number,
  countQty: number | null,
  avgCost: number,
): InvStocktakeLine {
  const product = MOCK_PRODUCTS.find((item) => item.id === productId)
  const diff = countQty === null ? null : Number((countQty - bookQty).toFixed(4))
  return {
    id,
    stocktakeId,
    productId,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    warehouseId: 1,
    batchNo: null,
    bookQty,
    countQty,
    diffQty: diff,
    diffAmount: diff === null ? null : Number((Math.abs(diff) * avgCost).toFixed(2)),
    avgCost,
    countedAt: countQty === null ? null : '2026-10-27T17:00:00',
  }
}

export const mockStocktakes: InvStocktake[] = [
  {
    id: 201,
    stNo: 'ST20261027001',
    warehouseId: 1,
    status: 'DONE',
    countMode: 'FULL',
    lineCount: 3,
    diffCount: 1,
    remark: '盘点发现渗漏损耗',
    lines: [
      stLine(2001, 201, 11, 1240.5, 1240.5, 18.42),
      stLine(2002, 201, 12, 420, 415, 24.1),
      stLine(2003, 201, 13, 8600, 8600, 0.34),
    ],
  },
  {
    id: 202,
    stNo: 'ST20261027002',
    warehouseId: 1,
    status: 'COUNTING',
    countMode: 'PARTIAL',
    lineCount: 2,
    diffCount: 0,
    remark: null,
    lines: [
      stLine(2004, 202, 14, 268, 268, 12.65),
      stLine(2005, 202, 15, 12, null, 262),
    ],
  },
  {
    id: 203,
    stNo: 'ST20261027003',
    warehouseId: 2,
    status: 'DRAFT',
    countMode: 'BY_PRODUCT',
    lineCount: 1,
    diffCount: 0,
    remark: null,
    lines: [stLine(2006, 203, 16, 0, null, 3.9)],
  },
].map((row, index) => {
  const warehouse = MOCK_WAREHOUSES.find((item) => item.id === row.warehouseId)
  const bookQty = (row.lines ?? []).reduce((sum, item) => sum + item.bookQty, 0)
  const diffQty = (row.lines ?? []).reduce((sum, item) => sum + Math.abs(item.diffQty ?? 0), 0)
  const diffAmount = (row.lines ?? []).reduce((sum, item) => sum + (item.diffAmount ?? 0), 0)
  return {
    ...row,
    warehouseName: warehouse?.name ?? null,
    statusLabel: { DRAFT: '草稿', COUNTING: '盘点中', DONE: '已完成', VOID: '已作废' }[row.status],
    countModeLabel: { FULL: '全盘', PARTIAL: '抽盘', BY_PRODUCT: '按产品' }[row.countMode],
    startedAt: row.status === 'DRAFT' ? null : '2026-10-27T16:00:00',
    finishedAt: row.status === 'DONE' ? '2026-10-27T18:00:00' : null,
    profitQty: 0,
    lossQty: 5,
    bookQty: Number(bookQty.toFixed(4)),
    diffQty: Number(diffQty.toFixed(4)),
    diffAmount: Number(diffAmount.toFixed(2)),
    diffRate: bookQty > 0 ? Number((diffQty / bookQty).toFixed(4)) : 0,
    countedLines: (row.lines ?? []).filter((item) => item.countQty !== null).length,
    createdAt: `2026-10-2${7 - index}T15:30:00`,
  } as InvStocktake
})

/* ------------------------------------------------------------------ 汇总 / 总览 */
export function mockOverview(warehouseId?: number): InvOverview {
  const rows = mockBalances.filter((row) => !warehouseId || row.warehouseId === warehouseId)
  const totalQty = rows.reduce((sum, row) => sum + row.qty, 0)
  const totalAmount = rows.reduce((sum, row) => sum + row.amount, 0)
  const byWarehouse = MOCK_WAREHOUSES.map((warehouse) => {
    const bucket = mockBalances.filter((row) => row.warehouseId === warehouse.id)
    return {
      warehouseId: warehouse.id,
      warehouseName: warehouse.name,
      skuCount: bucket.length,
      qty: Number(bucket.reduce((sum, row) => sum + row.qty, 0).toFixed(4)),
      amount: Number(bucket.reduce((sum, row) => sum + row.amount, 0).toFixed(2)),
    }
  }).filter((item) => item.skuCount > 0)
  return {
    skuCount: rows.length,
    totalQty: Number(totalQty.toFixed(4)),
    totalAmount: Number(totalAmount.toFixed(2)),
    zeroSkuCount: rows.filter((row) => row.qty <= 0).length,
    belowSafetyCount: rows.filter((row) => row.belowSafety).length,
    openAlertCount: mockAlerts.filter((row) => row.status === 'OPEN').length,
    warehouseCount: byWarehouse.length,
    todayInQty: 820,
    todayOutQty: 926,
    byWarehouse,
  }
}

export function mockSummary(warehouseId?: number): InvSummary {
  const overview = mockOverview(warehouseId)
  return {
    skuCount: overview.skuCount,
    totalQty: overview.totalQty,
    totalAmount: overview.totalAmount,
    warehouses: overview.byWarehouse,
  }
}

export function mockBalanceOfProduct(productId: number): InvBalanceOfProduct {
  const list = mockBalances.filter((row) => row.productId === productId)
  const product = MOCK_PRODUCTS.find((item) => item.id === productId)
  return {
    productId,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    totalQty: Number(list.reduce((sum, row) => sum + row.qty, 0).toFixed(4)),
    totalAmount: Number(list.reduce((sum, row) => sum + row.amount, 0).toFixed(2)),
    list,
  }
}

export function mockTxnIdentity(productId: number, warehouseId?: number): InvTxnIdentity {
  const rows = mockTxns.filter(
    (row) => row.productId === productId && (!warehouseId || row.warehouseId === warehouseId),
  )
  const inQty = rows.filter((row) => row.direction > 0).reduce((sum, row) => sum + row.qty, 0)
  const outQty = rows.filter((row) => row.direction < 0).reduce((sum, row) => sum + row.qty, 0)
  const balanceQty = mockBalances
    .filter((row) => row.productId === productId && (!warehouseId || row.warehouseId === warehouseId))
    .reduce((sum, row) => sum + row.qty, 0)
  const closing = inQty - outQty
  const product = MOCK_PRODUCTS.find((item) => item.id === productId)
  return {
    productId,
    productCode: product?.code ?? null,
    productName: product?.name ?? null,
    warehouseId: warehouseId ?? null,
    dateFrom: null,
    dateTo: null,
    openingQty: 0,
    inQty: Number(inQty.toFixed(4)),
    outQty: Number(outQty.toFixed(4)),
    closingQty: Number(closing.toFixed(4)),
    balanceQty: Number(balanceQty.toFixed(4)),
    diffQty: Number((balanceQty - closing).toFixed(4)),
    ok: Math.abs(balanceQty - closing) < 0.0001,
  }
}

/* ------------------------------------------------------------------ 齐套 */
export function mockKittingWo(woId: number): InvKittingWo {
  const items = [
    { productId: 11, need: 320, stock: 1240.5, unit: '千克' },
    { productId: 12, need: 180, stock: 420, unit: '千克' },
    { productId: 13, need: 2400, stock: 8600, unit: '件' },
    { productId: 14, need: 300, stock: 268, unit: '件' },
    { productId: 15, need: 8, stock: 12, unit: '桶' },
  ].map((item) => {
    const product = MOCK_PRODUCTS.find((row) => row.id === item.productId)
    const shortage = Math.max(0, item.need - item.stock)
    return {
      materialId: item.productId,
      materialCode: product?.code ?? null,
      materialName: product?.name ?? null,
      requireQty: item.need,
      productId: item.productId,
      productCode: product?.code ?? null,
      productName: product?.name ?? null,
      productSpec: product?.spec ?? null,
      specification: product?.spec ?? null,
      unit: item.unit,
      stockQty: item.stock,
      availableQty: item.stock,
      shortageQty: Number(shortage.toFixed(4)),
    }
  })
  return {
    woId,
    woNo: 'WO20261027003',
    ready: items.every((item) => item.shortageQty === 0),
    items,
  }
}

export function mockKittingResult(payload: Record<string, unknown>): InvKittingResult {
  const productId = Number(payload.productId ?? 11)
  const qty = Number(payload.qty ?? 1)
  const product = MOCK_PRODUCTS.find((item) => item.id === productId)
  const lines = [
    { levelNo: '1', productId: 11, qtyPer: 0.8, need: 0.8 * qty, stock: 1240.5 },
    { levelNo: '1', productId: 13, qtyPer: 6, need: 6 * qty, stock: 8600 },
    { levelNo: '1.1', productId: 14, qtyPer: 2, need: 2 * qty, stock: 268 },
    { levelNo: '1.2', productId: 15, qtyPer: 0.02, need: 0.02 * qty, stock: 12 },
  ].map((item, index) => {
    const row = MOCK_PRODUCTS.find((entry) => entry.id === item.productId)
    const shortage = Math.max(0, item.need - item.stock)
    return {
      id: `L${index + 1}`,
      levelNo: item.levelNo,
      parentLevelNo: index === 0 ? null : '1',
      productId: item.productId,
      productCode: row?.code ?? null,
      productName: row?.name ?? null,
      specification: row?.spec ?? null,
      unit: row?.unit ?? null,
      qtyPer: item.qtyPer,
      lossRate: 0.02,
      needQty: Number(item.need.toFixed(4)),
      stockQty: Number(item.stock.toFixed(4)),
      allocatedQty: Number(Math.min(item.stock, item.need).toFixed(4)),
      availableQty: Number(item.stock.toFixed(4)),
      onTheWayQty: 0,
      shortageQty: Number(shortage.toFixed(4)),
      isKey: false,
      kitted: shortage <= 0,
      arrangedType: null,
    }
  })
  const shortageLines = lines.filter((item) => !item.kitted).length
  return {
    computedAt: new Date().toISOString(),
    jobId: null,
    rootProductId: productId,
    rootProductName: product?.name ?? null,
    summary: { totalLines: lines.length, shortageLines, kitted: shortageLines === 0 },
    lines,
  }
}

/* ------------------------------------------------------------------ 追溯 */
export function mockTrace(productId: number, batchNo?: string): InvTraceResult {
  return {
    productId,
    batchNo: batchNo ?? null,
    serialNo: null,
    direction: 'BACKWARD',
    list: mockTxns.filter((row) => row.productId === productId) as never,
  }
}

/* ------------------------------------------------------------------ 批次 */
export const mockBatches: InvBatch[] = [
  {
    id: 1,
    batchNo: 'B2026-0301',
    productId: 14,
    qty: 268,
    producedAt: '2026-03-01T08:00:00',
    expireAt: '2027-03-01T00:00:00',
    status: 'ACTIVE',
    statusLabel: '正常',
  },
  {
    id: 2,
    batchNo: 'B2026-0405',
    productId: 15,
    qty: 12,
    producedAt: '2026-04-05T08:00:00',
    expireAt: '2026-10-05T00:00:00',
    status: 'EXPIRED',
    statusLabel: '已过期',
  },
]

export { MOCK_PRODUCTS as mockProducts }
