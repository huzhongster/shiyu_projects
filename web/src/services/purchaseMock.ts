/**
 * 采购域离线演示数据。
 *
 * 后端不可达时由 `purchaseApi` 回落到这里，结构严格对齐真实接口，
 * 页面无需区分在线/离线（仅顶部会显示接口不可用的提示）。
 */

import type {
  FulfillmentRow,
  FulfillmentSummary,
  PageQuery,
  PurchaseItem,
  PurchaseItemSummary,
  PurchaseOrder,
  PurchaseOrderLine,
  PurchaseReceipt,
  PurchaseReturn,
  ReceiptLine,
  ReplenishRow,
  ReplenishSummary,
  ReturnableView,
  ReturnLine,
} from './purchaseTypes'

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
const SUPPLIERS = [
  { id: 1, name: '苏州恒昌金属材料有限公司' },
  { id: 2, name: '宁波东升紧固件制造' },
  { id: 3, name: '常州华鑫包装科技' },
  { id: 4, name: '佛山南方电子元件' },
  { id: 5, name: '上海精工轴承贸易' },
  { id: 6, name: '青岛远洋润滑油品' },
]

const PRODUCTS = [
  { id: 11, code: 'RM-DEMO-101', name: '304 不锈钢板', unit: '千克', price: 18.6 },
  { id: 12, code: 'RM-DEMO-102', name: '6061 铝棒', unit: '千克', price: 24.5 },
  { id: 13, code: 'RM-DEMO-103', name: 'M8×25 内六角螺钉', unit: '件', price: 0.35 },
  { id: 14, code: 'RM-DEMO-104', name: '深沟球轴承', unit: '件', price: 12.8 },
  { id: 15, code: 'RM-DEMO-105', name: '耐油橡胶密封圈', unit: '件', price: 2.4 },
  { id: 16, code: 'RM-DEMO-106', name: '瓦楞纸箱', unit: '件', price: 6.8 },
  { id: 17, code: 'RM-DEMO-107', name: '工业润滑脂', unit: '千克', price: 168 },
  { id: 18, code: 'RM-DEMO-108', name: '贴片电阻', unit: '件', price: 0.02 },
]

const DAY = 86_400_000
const TODAY = new Date()

function day(offset: number): string {
  return new Date(TODAY.getTime() + offset * DAY).toISOString().slice(0, 10)
}

function round(value: number, digits = 4): number {
  return Number(value.toFixed(digits))
}

/* ------------------------------------------------------------------ 订单 */
interface SeedSpec {
  status: string
  supplier: number
  orderOffset: number
  expectOffset: number
  lines: Array<{ product: number; qty: number; receivedRatio: number }>
}

const SPECS: SeedSpec[] = [
  { status: 'DRAFT', supplier: 0, orderOffset: -3, expectOffset: 12, lines: [{ product: 0, qty: 300, receivedRatio: 0 }, { product: 1, qty: 200, receivedRatio: 0 }] },
  { status: 'DRAFT', supplier: 2, orderOffset: -2, expectOffset: 15, lines: [{ product: 5, qty: 800, receivedRatio: 0 }] },
  { status: 'DRAFT', supplier: 5, orderOffset: -1, expectOffset: 20, lines: [{ product: 6, qty: 60, receivedRatio: 0 }] },
  { status: 'PENDING_AUDIT', supplier: 1, orderOffset: -5, expectOffset: 10, lines: [{ product: 2, qty: 5000, receivedRatio: 0 }, { product: 4, qty: 1200, receivedRatio: 0 }] },
  { status: 'PENDING_AUDIT', supplier: 3, orderOffset: -4, expectOffset: 9, lines: [{ product: 7, qty: 20000, receivedRatio: 0 }] },
  { status: 'PENDING_AUDIT', supplier: 4, orderOffset: -4, expectOffset: 18, lines: [{ product: 3, qty: 400, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 0, orderOffset: -20, expectOffset: -3, lines: [{ product: 0, qty: 500, receivedRatio: 0 }, { product: 1, qty: 300, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 1, orderOffset: -18, expectOffset: 2, lines: [{ product: 2, qty: 6000, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 2, orderOffset: -16, expectOffset: 6, lines: [{ product: 5, qty: 1000, receivedRatio: 0 }, { product: 4, qty: 1500, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 3, orderOffset: -15, expectOffset: -8, lines: [{ product: 7, qty: 30000, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 4, orderOffset: -12, expectOffset: 12, lines: [{ product: 3, qty: 500, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 5, orderOffset: -10, expectOffset: 20, lines: [{ product: 6, qty: 80, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 0, orderOffset: -8, expectOffset: 1, lines: [{ product: 0, qty: 260, receivedRatio: 0 }, { product: 2, qty: 4000, receivedRatio: 0 }] },
  { status: 'AUDITED', supplier: 1, orderOffset: -6, expectOffset: 14, lines: [{ product: 4, qty: 900, receivedRatio: 0 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 2, orderOffset: -25, expectOffset: -5, lines: [{ product: 5, qty: 1200, receivedRatio: 1 }, { product: 6, qty: 40, receivedRatio: 0.5 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 3, orderOffset: -22, expectOffset: 3, lines: [{ product: 7, qty: 15000, receivedRatio: 0.6 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 4, orderOffset: -21, expectOffset: 7, lines: [{ product: 3, qty: 600, receivedRatio: 0.3 }, { product: 4, qty: 800, receivedRatio: 0.75 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 5, orderOffset: -19, expectOffset: -2, lines: [{ product: 6, qty: 100, receivedRatio: 0.5 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 0, orderOffset: -17, expectOffset: 9, lines: [{ product: 1, qty: 400, receivedRatio: 0.6 }, { product: 0, qty: 150, receivedRatio: 1 }] },
  { status: 'PARTIALLY_EXECUTED', supplier: 1, orderOffset: -14, expectOffset: 5, lines: [{ product: 2, qty: 8000, receivedRatio: 0.45 }] },
  { status: 'CLOSED', supplier: 2, orderOffset: -40, expectOffset: -18, lines: [{ product: 5, qty: 900, receivedRatio: 1 }, { product: 4, qty: 700, receivedRatio: 1 }] },
  { status: 'CLOSED', supplier: 3, orderOffset: -38, expectOffset: -15, lines: [{ product: 7, qty: 25000, receivedRatio: 1 }] },
  { status: 'CLOSED', supplier: 4, orderOffset: -35, expectOffset: -10, lines: [{ product: 3, qty: 300, receivedRatio: 1 }] },
  { status: 'CANCELLED', supplier: 5, orderOffset: -30, expectOffset: -4, lines: [{ product: 6, qty: 50, receivedRatio: 0 }] },
]

function buildLine(spec: SeedSpec, index: number, seq: number, orderId: number): PurchaseOrderLine {
  const material = PRODUCTS[spec.lines[index]?.product ?? 0] ?? PRODUCTS[0]!
  const qty = spec.lines[index]?.qty ?? 100
  const ratio = spec.lines[index]?.receivedRatio ?? 0
  const received = round(qty * ratio)
  const remain = round(qty - received)
  const status = received <= 0 ? 'NOT_EXECUTED' : ratio >= 1 ? 'DONE' : 'PARTIAL'
  const labels: Record<string, string> = {
    NOT_EXECUTED: '未到货',
    PARTIAL: '部分到货',
    DONE: '已到货',
    CLOSED: '已关闭',
  }
  return {
    id: orderId * 10 + seq,
    poLineId: orderId * 10 + seq,
    seq,
    productId: material.id,
    productCode: material.code,
    productName: material.name,
    unitId: 1,
    unitName: material.unit,
    price: material.price,
    qty,
    amount: round(qty * material.price, 2),
    receivedQty: received,
    closedQty: 0,
    remainQty: remain,
    progress: qty > 0 ? Math.round((received / qty) * 100) : 0,
    status,
    statusLabel: labels[status],
    lineStatusLabel: labels[status],
    expectDate: day(spec.expectOffset),
  }
}

export const mockOrders: PurchaseOrder[] = SPECS.map((spec, index) => {
  const orderId = index + 1
  const lines = spec.lines.map((_, lineIndex) => buildLine(spec, lineIndex, lineIndex + 1, orderId))
  const totalQty = round(lines.reduce((sum, line) => sum + line.qty, 0))
  const totalAmount = round(lines.reduce((sum, line) => sum + Number(line.amount ?? 0), 0), 2)
  const receivedQty = round(lines.reduce((sum, line) => sum + Number(line.receivedQty ?? 0), 0))
  const remainQty = round(totalQty - receivedQty)
  const supplier = SUPPLIERS[spec.supplier] ?? SUPPLIERS[0]!
  const labels: Record<string, string> = {
    DRAFT: '草稿',
    PENDING_AUDIT: '待审核',
    AUDITED: '已审核',
    PARTIALLY_EXECUTED: '部分执行',
    CLOSED: '已关闭',
    CANCELLED: '已取消',
  }
  const delayDays = spec.status === 'CLOSED' || spec.status === 'CANCELLED'
    ? 0
    : Math.max(0, -spec.expectOffset)
  return {
    id: orderId,
    poNo: `PO-DEMO-${String(orderId).padStart(3, '0')}`,
    supplierId: supplier.id,
    supplierName: supplier.name,
    status: spec.status,
    statusLabel: labels[spec.status],
    orderDate: day(spec.orderOffset),
    expectDate: day(spec.expectOffset),
    warehouseId: 1,
    totalQty,
    totalAmount,
    taxAmount: 0,
    receivedQty,
    remainQty,
    progress: totalQty > 0 ? Math.round((receivedQty / totalQty) * 100) : 0,
    delayDays,
    buyerId: 1,
    note: '演示数据',
    auditedAt: spec.status === 'DRAFT' || spec.status === 'PENDING_AUDIT' ? null : `${day(spec.orderOffset + 1)} 09:30:00`,
    closedAt: spec.status === 'CLOSED' ? `${day(spec.expectOffset)} 16:00:00` : null,
    createdAt: `${day(spec.orderOffset)} 08:00:00`,
    lines,
  }
})

/* ------------------------------------------------------------------ 入库单 */
export const mockReceipts: PurchaseReceipt[] = mockOrders
  .filter((order) => Number(order.receivedQty ?? 0) > 0)
  .map((order, index) => {
    const lines: ReceiptLine[] = (order.lines ?? [])
      .filter((line) => Number(line.receivedQty ?? 0) > 0)
      .map((line, lineIndex) => {
        const hasDefect = index % 5 === 0 && lineIndex === 0
        const defect = hasDefect ? round(Number(line.receivedQty ?? 0) * 0.2) : 0
        const qualified = round(Number(line.receivedQty ?? 0) - defect)
        return {
          id: (index + 1) * 10 + lineIndex + 1,
          receiptLineId: (index + 1) * 10 + lineIndex + 1,
          poLineId: line.id ?? null,
          productId: Number(line.productId ?? 0),
          productCode: line.productCode ?? null,
          productName: line.productName ?? null,
          unitId: line.unitId ?? null,
          unitName: line.unitName ?? null,
          qty: Number(line.receivedQty ?? 0),
          price: Number(line.price ?? 0),
          amount: round(Number(line.receivedQty ?? 0) * Number(line.price ?? 0), 2),
          qualifiedQty: qualified,
          defectQty: defect,
          disposal: hasDefect ? (index % 10 === 0 ? 'RETURN' : 'CONCESSION') : null,
          disposalLabel: hasDefect ? (index % 10 === 0 ? '退货' : '让步接收') : null,
          batchNo: `B${String(order.id).padStart(2, '0')}${lineIndex + 1}`,
          hasDefect,
        }
      })
    return {
      id: index + 1,
      receiptNo: `PR-DEMO-${String(order.id).padStart(3, '0')}`,
      poId: order.id,
      poNo: order.poNo,
      supplierId: order.supplierId ?? null,
      supplierName: order.supplierName ?? null,
      status: 'AUDITED',
      statusLabel: '已审核',
      warehouseId: 1,
      receiptDate: order.expectDate ?? null,
      totalQty: round(lines.reduce((sum, line) => sum + line.qty, 0)),
      totalAmount: round(lines.reduce((sum, line) => sum + Number(line.amount ?? 0), 0), 2),
      stockOrderId: null,
      hasDefect: lines.some((line) => line.hasDefect),
      note: '演示数据',
      auditedAt: `${(order.expectDate ?? '').slice(0, 10)} 11:00:00`,
      createdAt: `${(order.expectDate ?? '').slice(0, 10)} 10:00:00`,
      lines,
    }
  })

/** 3 张草稿入库单（尚未审核，不影响库存）。 */
mockReceipts.push(...mockOrders
  .filter((order) => order.status === 'AUDITED')
  .slice(0, 3)
  .map((order, index) => {
    const line = order.lines?.[0]
    const qty = round(Number(line?.qty ?? 0) * 0.5)
    return {
      id: 900 + index,
      receiptNo: `PR-DEMO-D${String(index + 1).padStart(2, '0')}`,
      poId: order.id,
      poNo: order.poNo,
      supplierId: order.supplierId ?? null,
      supplierName: order.supplierName ?? null,
      status: 'DRAFT',
      statusLabel: '草稿',
      warehouseId: 1,
      receiptDate: day(0),
      totalQty: qty,
      totalAmount: round(qty * Number(line?.price ?? 0), 2),
      stockOrderId: null,
      hasDefect: false,
      note: '演示数据（草稿）',
      createdAt: `${day(0)} 09:00:00`,
      lines: [{
        id: (900 + index) * 10 + 1,
        receiptLineId: (900 + index) * 10 + 1,
        poLineId: line?.id ?? null,
        productId: Number(line?.productId ?? 0),
        productCode: line?.productCode ?? null,
        productName: line?.productName ?? null,
        unitId: line?.unitId ?? null,
        unitName: line?.unitName ?? null,
        qty,
        price: Number(line?.price ?? 0),
        amount: round(qty * Number(line?.price ?? 0), 2),
        qualifiedQty: qty,
        defectQty: 0,
        disposal: null,
        batchNo: null,
        hasDefect: false,
      }],
    } as PurchaseReceipt
  }))

/* ------------------------------------------------------------------ 退货单 */
const RETURN_REASONS = ['来料尺寸超差', '表面划伤', '数量短装', '来料检验不合格', '包装破损']

export const mockReturns: PurchaseReturn[] = mockReceipts
  .filter((receipt) => receipt.status === 'AUDITED')
  .slice(0, 6)
  .map((receipt, index) => {
    const status = index < 2 ? 'DRAFT' : 'AUDITED'
    const lines: ReturnLine[] = (receipt.lines ?? []).slice(0, 2).map((line, lineIndex) => {
      const qty = round(Number(line.qualifiedQty ?? line.qty) * 0.4)
      return {
        id: (index + 1) * 10 + lineIndex + 1,
        receiptLineId: line.receiptLineId ?? line.id ?? null,
        productId: line.productId,
        productCode: line.productCode ?? null,
        productName: line.productName ?? null,
        unitId: line.unitId ?? null,
        unitName: line.unitName ?? null,
        qty,
        price: line.price,
        amount: round(qty * line.price, 2),
        batchNo: line.batchNo ?? null,
      }
    })
    return {
      id: index + 1,
      returnNo: `PT-DEMO-${String(index + 1).padStart(3, '0')}`,
      supplierId: receipt.supplierId ?? null,
      supplierName: receipt.supplierName ?? null,
      status,
      statusLabel: status === 'DRAFT' ? '草稿' : '已审核',
      warehouseId: 1,
      returnDate: day(-1 - index),
      reason: RETURN_REASONS[index % RETURN_REASONS.length] ?? '其他',
      totalQty: round(lines.reduce((sum, line) => sum + line.qty, 0)),
      totalAmount: round(lines.reduce((sum, line) => sum + Number(line.amount ?? 0), 0), 2),
      receiptId: receipt.id,
      receiptNo: receipt.receiptNo,
      poId: receipt.poId ?? null,
      poNo: receipt.poNo ?? null,
      stockOrderId: null,
      remark: '演示数据',
      auditedAt: status === 'AUDITED' ? `${day(-1 - index)} 15:00:00` : null,
      createdAt: `${day(-2 - index)} 10:00:00`,
      lines,
    }
  })

export function mockReturnable(receiptId: number): ReturnableView {
  const receipt = mockReceipts.find((row) => row.id === receiptId) ?? mockReceipts[0]
  const lines = (receipt?.lines ?? []).map((line, index) => {
    const returned = index === 0 ? round(Number(line.qualifiedQty ?? line.qty) * 0.4) : 0
    const qualified = Number(line.qualifiedQty ?? line.qty)
    return {
      receiptLineId: line.receiptLineId ?? line.id ?? index + 1,
      productId: line.productId,
      productCode: line.productCode ?? null,
      productName: line.productName ?? null,
      unitId: line.unitId ?? null,
      qty: qualified,
      returnedQty: returned,
      returnableQty: round(qualified - returned),
      price: line.price,
      batchNo: line.batchNo ?? null,
    }
  })
  return {
    receiptId: receipt?.id ?? 0,
    receiptNo: receipt?.receiptNo ?? '',
    poId: receipt?.poId ?? null,
    poNo: receipt?.poNo ?? null,
    supplierId: receipt?.supplierId ?? null,
    supplierName: receipt?.supplierName ?? null,
    warehouseId: receipt?.warehouseId ?? null,
    lines,
  }
}

/* ------------------------------------------------------------------ 采购明细 */
export const mockItems: PurchaseItem[] = mockOrders
  .filter((order) => !['CANCELLED', 'DELETED', 'REJECTED'].includes(order.status))
  .flatMap((order) => (order.lines ?? []).map((line) => ({
    poLineId: Number(line.poLineId ?? line.id ?? 0),
    poId: order.id,
    poNo: order.poNo,
    status: order.status,
    statusLabel: order.statusLabel,
    lineStatus: String(line.status ?? 'NOT_EXECUTED'),
    lineStatusLabel: line.lineStatusLabel ?? line.statusLabel,
    supplierId: order.supplierId ?? null,
    supplierName: order.supplierName ?? null,
    productId: Number(line.productId ?? 0),
    productCode: line.productCode ?? null,
    productName: line.productName ?? null,
    unitName: line.unitName ?? null,
    qty: line.qty,
    receivedQty: Number(line.receivedQty ?? 0),
    closedQty: Number(line.closedQty ?? 0),
    remainQty: Number(line.remainQty ?? 0),
    price: line.price,
    amount: Number(line.amount ?? 0),
    orderDate: order.orderDate ?? null,
    expectDate: line.expectDate ?? order.expectDate ?? null,
    remainDays: Math.round(((new Date(String(line.expectDate ?? order.expectDate)).getTime()) - TODAY.getTime()) / DAY),
    overdue: Number(line.remainQty ?? 0) > 0
      && new Date(String(line.expectDate ?? order.expectDate)).getTime() < TODAY.getTime(),
    progress: Number(line.progress ?? 0),
    buyerId: order.buyerId ?? null,
  })))

export function mockItemSummary(): PurchaseItemSummary {
  const rows = mockItems
  const open = rows.filter((row) => row.remainQty > 0)
  return {
    lineCount: rows.length,
    openLineCount: open.length,
    overdueLineCount: open.filter((row) => row.overdue).length,
    totalQty: round(rows.reduce((sum, row) => sum + row.qty, 0)),
    receivedQty: round(rows.reduce((sum, row) => sum + row.receivedQty, 0)),
    remainQty: round(rows.reduce((sum, row) => sum + row.remainQty, 0)),
    remainAmount: round(rows.reduce((sum, row) => sum + row.remainQty * row.price, 0), 2),
    updatedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
  }
}

/* ------------------------------------------------------------------ 智能补货 */
const SAFETY: Record<number, number> = {
  11: 300, 12: 220, 13: 5000, 14: 400, 15: 1200, 16: 800, 17: 60, 18: 20000,
}

const ON_HAND: Record<number, number> = {
  11: 180, 12: 260, 13: 4200, 14: 120, 15: 1500, 16: 300, 17: 88, 18: 26000,
}

const WIP: Record<number, number> = { 11: 120, 12: 80, 13: 2600, 14: 90 }
const ON_WAY: Record<number, number> = { 11: 500, 13: 4000, 15: 600, 18: 30000 }
const LOCKED: Record<number, number> = { 16: 120 }

export const mockReplenishment: ReplenishRow[] = PRODUCTS.map((material, index) => {
  const safety = SAFETY[material.id] ?? 0
  const onHand = ON_HAND[material.id] ?? 0
  const locked = LOCKED[material.id] ?? 0
  const wip = WIP[material.id] ?? 0
  const onWay = ON_WAY[material.id] ?? 0
  const demand = round(safety + wip + locked)
  const supply = round(onHand + onWay)
  const suggest = round(Math.max(0, demand - supply))
  const supplier = SUPPLIERS[index % SUPPLIERS.length]!
  return {
    productId: material.id,
    productCode: material.code,
    productName: material.name,
    spec: '—',
    unitId: 1,
    unitName: material.unit,
    category: 'RM',
    safetyStock: safety,
    onHandQty: onHand,
    lockedQty: locked,
    wipQty: wip,
    demandQty: demand,
    onWayQty: onWay,
    supplyQty: supply,
    suggestQty: suggest,
    suggestAmount: round(suggest * material.price, 2),
    suggestSupplierId: supplier.id,
    suggestSupplierName: supplier.name,
    suggestPrice: material.price,
    lastOrderDate: day(-14 - index * 3),
    shortage: suggest > 0,
  }
})

export function mockReplenishSummary(): ReplenishSummary {
  const rows = mockReplenishment.filter((row) => row.shortage)
  return {
    productCount: mockReplenishment.length,
    shortageCount: rows.length,
    suggestQty: round(rows.reduce((sum, row) => sum + row.suggestQty, 0)),
    suggestAmount: round(rows.reduce((sum, row) => sum + row.suggestAmount, 0), 2),
    wipQty: round(rows.reduce((sum, row) => sum + row.wipQty, 0)),
    onWayQty: round(rows.reduce((sum, row) => sum + row.onWayQty, 0)),
    updatedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
  }
}

/* ------------------------------------------------------------------ 履约跟踪 */
export const mockFulfillmentRows: FulfillmentRow[] = mockItems
  .filter((row) => row.remainQty > 0 && ['AUDITED', 'PARTIALLY_EXECUTED'].includes(row.status))
  .map((row) => {
    const remainDays = Number(row.remainDays ?? 0)
    const risk = remainDays < 0 ? 'overdue' : remainDays <= 3 ? 'warn' : 'normal'
    return {
      poLineId: row.poLineId,
      poId: row.poId,
      poNo: row.poNo,
      supplierId: row.supplierId ?? null,
      supplierName: row.supplierName ?? null,
      productId: row.productId,
      productCode: row.productCode ?? null,
      productName: row.productName ?? null,
      unitName: row.unitName ?? null,
      qty: row.qty,
      receivedQty: row.receivedQty,
      closedQty: row.closedQty,
      remainQty: row.remainQty,
      remainAmount: round(row.remainQty * row.price, 2),
      price: row.price,
      orderDate: row.orderDate ?? null,
      expectDate: row.expectDate ?? null,
      remainDays,
      delayDays: Math.max(0, -remainDays),
      risk,
      riskLabel: risk === 'overdue' ? '逾期' : risk === 'warn' ? '预警' : '正常',
      status: row.status,
      statusLabel: row.statusLabel,
      progress: row.progress,
    }
  })

export function mockFulfillmentSummary(): FulfillmentSummary {
  const rows = mockFulfillmentRows
  return {
    lineCount: rows.length,
    supplierCount: new Set(rows.map((row) => row.supplierId)).size,
    remainQty: round(rows.reduce((sum, row) => sum + row.remainQty, 0)),
    remainAmount: round(rows.reduce((sum, row) => sum + row.remainAmount, 0), 2),
    normal: rows.filter((row) => row.risk === 'normal').length,
    warn: rows.filter((row) => row.risk === 'warn').length,
    overdue: rows.filter((row) => row.risk === 'overdue').length,
    updatedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
  }
}

/* ------------------------------------------------------------------ 订单可收货行 */
export function mockOrderRemaining(orderId: number) {
  const order = mockOrders.find((row) => row.id === orderId) ?? mockOrders[0]
  return (order?.lines ?? [])
    .filter((line) => Number(line.remainQty ?? 0) > 0)
    .map((line) => ({
      poLineId: Number(line.poLineId ?? line.id ?? 0),
      productId: Number(line.productId ?? 0),
      productCode: line.productCode ?? null,
      productName: line.productName ?? null,
      unitId: line.unitId ?? null,
      unitName: line.unitName ?? null,
      qty: Number(line.remainQty ?? 0),
      price: line.price,
      expectDate: line.expectDate ?? null,
    }))
}
