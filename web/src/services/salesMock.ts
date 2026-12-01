/**
 * 销售域离线演示数据。
 *
 * 后端不可达时由 `salesApi` 回落到这里，结构严格对齐真实接口，
 * 页面无需区分在线/离线（仅顶部会显示接口不可用的提示）。
 */

import type {
  CreditView,
  FulfillmentRow,
  FulfillmentSummary,
  KittingView,
  PageQuery,
  PriceList,
  RequirementView,
  ReturnableView,
  SalesItem,
  SalesOrder,
  SalesOrderLine,
  SalesReturn,
  Shipment,
  ShipmentLine,
} from './salesTypes'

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

function dayOffset(days: number): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

function stamp(days: number, hour = 10): string {
  return `${dayOffset(days)} ${String(hour).padStart(2, '0')}:30:00`
}

const CUSTOMERS = [
  { id: 1, name: '华东机械' },
  { id: 2, name: '苏州精工机械有限公司' },
  { id: 3, name: '宁波海天塑机集团' },
  { id: 4, name: '广州南方电器股份' },
  { id: 5, name: '成都川力装备制造' },
]

const PRODUCTS = [
  { id: 4, code: 'P101', name: '铝合金端盖', unit: '件', price: 268 },
  { id: 5, code: 'P102', name: '不锈钢法兰', unit: '件', price: 415.5 },
  { id: 6, code: 'P103', name: '精密齿轮箱体', unit: '件', price: 1280 },
  { id: 7, code: 'P104', name: '液压阀块', unit: '件', price: 860 },
  { id: 8, code: 'P105', name: '钣金控制柜', unit: '件', price: 1980 },
  { id: 9, code: 'P106', name: '伺服安装座', unit: '件', price: 520 },
]

const STATUS_PLAN = [
  'DRAFT', 'DRAFT', 'PENDING_AUDIT', 'AUDITED', 'AUDITED', 'AUDITED',
  'PARTIALLY_EXECUTED', 'PARTIALLY_EXECUTED', 'CLOSED', 'CANCELLED',
]

const STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  PARTIALLY_EXECUTED: '部分执行',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}

const LINE_LABEL: Record<string, string> = {
  OPEN: '未执行',
  PARTIAL: '部分执行',
  DONE: '已执行',
  CLOSED: '已关闭',
}

/** 安全取数组元素（mock 数据长度固定且非空，规避 noUncheckedIndexedAccess 报错）。 */
function pick<T>(list: readonly T[], index: number): T {
  return list[((index % list.length) + list.length) % list.length] as T
}

/* ------------------------------------------------------------------ 订单 */
function buildOrders(): SalesOrder[] {
  const rows: SalesOrder[] = []
  for (let i = 1; i <= 18; i += 1) {
    const status = pick(STATUS_PLAN, i)
    const customer = pick(CUSTOMERS, i)
    const lineCount = 1 + (i % 3)
    const lines: SalesOrderLine[] = []
    let totalQty = 0
    let totalAmount = 0
    let shipped = 0
    for (let j = 0; j < lineCount; j += 1) {
      const product = pick(PRODUCTS, i + j)
      const qty = 15 + ((i * 7 + j * 11) % 70)
      const price = Number((product.price * (1 - j * 0.02)).toFixed(2))
      const shipQty =
        status === 'CLOSED' ? qty : status === 'PARTIALLY_EXECUTED' ? Math.round(qty * 0.6) : 0
      totalQty += qty
      totalAmount += qty * price
      shipped += shipQty
      lines.push({
        id: i * 100 + j,
        soLineId: i * 100 + j,
        seq: j + 1,
        productId: product.id,
        productCode: product.code,
        productName: product.name,
        unitId: 1,
        unitName: product.unit ?? null,
        price,
        qty,
        amount: Number((qty * price).toFixed(2)),
        shippedQty: shipQty,
        remainQty: qty - shipQty,
        status: shipQty >= qty ? 'DONE' : shipQty > 0 ? 'PARTIAL' : 'OPEN',
        statusLabel: LINE_LABEL[shipQty >= qty ? 'DONE' : shipQty > 0 ? 'PARTIAL' : 'OPEN'],
        deliveryDate: dayOffset((i % 9) - 3),
        isMakeToOrder: (i + j) % 5 === 0 ? 1 : 0,
      })
    }
    rows.push({
      id: i,
      soNo: `SO-MOCK-${String(i).padStart(3, '0')}`,
      customerId: customer.id,
      customerName: customer.name,
      status,
      statusLabel: STATUS_LABEL[status],
      orderDate: dayOffset(-(20 - i)),
      deliveryDate: dayOffset((i % 9) - 3),
      warehouseId: 2,
      totalQty,
      totalAmount: Number(totalAmount.toFixed(2)),
      shippedQty: shipped,
      salesmanId: 2,
      address: '江苏省苏州市工业园区星湖街 88 号',
      note: null,
      auditedAt: ['AUDITED', 'PARTIALLY_EXECUTED', 'CLOSED'].includes(status) ? stamp(-(20 - i), 10) : null,
      createdAt: stamp(-(20 - i), 9),
      lines,
    })
  }
  return rows
}

export const mockOrders: SalesOrder[] = buildOrders()

export function mockItems(): SalesItem[] {
  const rows: SalesItem[] = []
  mockOrders.forEach((order) => {
    ;(order.lines ?? []).forEach((line) => {
      rows.push({
        soLineId: Number(line.soLineId ?? line.id ?? 0),
        soId: order.id,
        soNo: order.soNo,
        customerId: order.customerId ?? null,
        customerName: order.customerName ?? null,
        orderStatus: order.status,
        orderStatusLabel: order.statusLabel,
        orderDate: order.orderDate ?? null,
        seq: Number(line.seq ?? 1),
        productId: Number(line.productId ?? 0),
        productCode: line.productCode ?? null,
        productName: line.productName ?? null,
        unitId: line.unitId ?? null,
        unitName: line.unitName ?? null,
        qty: line.qty,
        shippedQty: Number(line.shippedQty ?? 0),
        remainQty: Number((line.qty - Number(line.shippedQty ?? 0)).toFixed(4)),
        price: line.price,
        amount: Number(line.amount ?? 0),
        deliveryDate: line.deliveryDate ?? null,
        lineStatus: String(line.status ?? 'OPEN'),
        lineStatusLabel: LINE_LABEL[String(line.status ?? 'OPEN')],
        isMakeToOrder: Boolean(Number(line.isMakeToOrder ?? 0)),
      })
    })
  })
  return rows
}

/* ------------------------------------------------------------------ 发货 / 退货 */
function buildShipments(): Shipment[] {
  const rows: Shipment[] = []
  const targets = mockOrders.filter((order) => ['PARTIALLY_EXECUTED', 'CLOSED'].includes(order.status))
  targets.forEach((order, index) => {
    const lines: ShipmentLine[] = (order.lines ?? [])
      .filter((line) => Number(line.shippedQty ?? 0) > 0)
      .map((line) => ({
        soLineId: Number(line.soLineId ?? 0),
        productId: Number(line.productId ?? 0),
        productCode: line.productCode ?? null,
        productName: line.productName ?? null,
        unitName: line.unitName ?? null,
        qty: Number(line.shippedQty ?? 0),
        price: line.price,
        amount: Number(line.amount ?? 0),
        batchNo: `B${dayOffset(-3).replace(/-/g, '').slice(2)}0${index + 1}`,
      }))
    rows.push({
      id: index + 1,
      shipmentNo: `DN-MOCK-${String(index + 1).padStart(3, '0')}`,
      soId: order.id,
      soNo: order.soNo,
      customerId: order.customerId ?? null,
      customerName: order.customerName ?? null,
      status: 'AUDITED',
      warehouseId: 2,
      shipmentDate: dayOffset(-(3 + index)),
      totalQty: lines.reduce((sum, line) => sum + line.qty, 0),
      totalAmount: Number(lines.reduce((sum, line) => sum + Number(line.amount ?? 0), 0).toFixed(2)),
      logisticsNo: `SF${1100000 + index}`,
      carrier: ['顺丰速运', '德邦物流', '中通快运'][index % 3],
      contactName: '收货部',
      contactPhone: '400-800-1234',
      address: order.address ?? null,
      auditedAt: stamp(-(3 + index), 11),
      createdAt: stamp(-(4 + index), 9),
      lines,
    })
  })
  // 草稿发货单
  const draftTargets = mockOrders.filter((order) => order.status === 'AUDITED').slice(0, 2)
  draftTargets.forEach((order, index) => {
    rows.push({
      id: rows.length + 1,
      shipmentNo: `DN-MOCK-${String(rows.length + 1).padStart(3, '0')}`,
      soId: order.id,
      soNo: order.soNo,
      customerId: order.customerId ?? null,
      customerName: order.customerName ?? null,
      status: 'DRAFT',
      warehouseId: 2,
      shipmentDate: dayOffset(1),
      totalQty: 0,
      totalAmount: 0,
      carrier: '待定',
      contactName: '收货部',
      contactPhone: '400-800-1234',
      address: order.address ?? null,
      note: '待确认物流后提交审核',
      createdAt: stamp(-index, 15),
      lines: [],
    })
  })
  return rows
}

export const mockShipments: Shipment[] = buildShipments()

export const mockReturns: SalesReturn[] = [
  {
    id: 1,
    returnNo: 'SR-MOCK-001',
    customerId: 2,
    customerName: '苏州精工机械有限公司',
    status: 'AUDITED',
    returnDate: dayOffset(-6),
    reason: '外观划伤',
    totalQty: 5,
    totalAmount: 1340,
    sourceShipmentId: 1,
    sourceShipmentNo: 'DN-MOCK-001',
    isRework: 0,
    auditedAt: stamp(-6, 15),
    lines: [
      { productId: 4, productCode: 'P101', productName: '铝合金端盖', unitName: '件', qty: 5, price: 268, amount: 1340 },
    ],
  },
  {
    id: 2,
    returnNo: 'SR-MOCK-002',
    customerId: 3,
    customerName: '宁波海天塑机集团',
    status: 'DRAFT',
    returnDate: dayOffset(-2),
    reason: '尺寸超差',
    totalQty: 3,
    totalAmount: 1246.5,
    sourceShipmentId: 2,
    sourceShipmentNo: 'DN-MOCK-002',
    isRework: 1,
    lines: [
      { productId: 5, productCode: 'P102', productName: '不锈钢法兰', unitName: '件', qty: 3, price: 415.5, amount: 1246.5 },
    ],
  },
]

/* ------------------------------------------------------------------ 履约 */
function buildFulfillment(): FulfillmentRow[] {
  const rows: FulfillmentRow[] = []
  mockOrders
    .filter((order) => ['AUDITED', 'PARTIALLY_EXECUTED'].includes(order.status))
    .forEach((order, index) => {
      ;(order.lines ?? []).forEach((line, lineIndex) => {
        const remainQty = Number((line.qty - Number(line.shippedQty ?? 0)).toFixed(4))
        const onHandQty = pick([520, 130, 35, 12, 48, 65], line.productId ?? 4)
        const safetyStock = pick([40, 30, 25, 30, 10, 100], line.productId ?? 4)
        const availableQty = Math.max(onHandQty - safetyStock, 0)
        const shortageQty = Math.max(remainQty - availableQty, 0)
        const remainDays = ((index * 3 + lineIndex) % 11) - 3
        const risk = remainDays < 0 ? 'OVERDUE' : shortageQty > 0 && remainDays <= 4 ? 'WARN' : 'NORMAL'
        rows.push({
          soLineId: Number(line.soLineId ?? 0),
          soId: order.id,
          soNo: order.soNo,
          customerId: order.customerId ?? null,
          customerName: order.customerName ?? null,
          status: order.status,
          statusLabel: order.statusLabel,
          orderDate: order.orderDate ?? null,
          seq: Number(line.seq ?? 1),
          productId: Number(line.productId ?? 0),
          productCode: line.productCode ?? null,
          productName: line.productName ?? null,
          unitName: line.unitName ?? null,
          qty: line.qty,
          shippedQty: Number(line.shippedQty ?? 0),
          remainQty,
          price: line.price,
          amount: Number(line.amount ?? 0),
          deliveryDate: line.deliveryDate ?? null,
          remainDays,
          onHandQty,
          safetyStock,
          availableQty,
          shortageQty,
          stockState: shortageQty > 0 ? 'SHORT' : 'ENOUGH',
          stockStateLabel: shortageQty > 0 ? '短缺' : '充足',
          kittingState: index % 4 === 0 ? 'SHORT' : 'READY',
          kittingLabel: index % 4 === 0 ? '缺料 1/2' : '齐套',
          workOrders: index % 3 === 0
            ? [
                {
                  id: 900 + index,
                  woNo: `WO-MOCK-${String(index + 1).padStart(3, '0')}`,
                  status: 'RUNNING',
                  statusLabel: '生产中',
                  planQty: remainQty,
                  goodQty: Number((remainQty * 0.4).toFixed(4)),
                  planEndAt: stamp(remainDays, 18),
                },
              ]
            : [],
          workOrderNos: index % 3 === 0 ? [`WO-MOCK-${String(index + 1).padStart(3, '0')}`] : [],
          plannedQty: index % 3 === 0 ? remainQty : 0,
          goodQty: index % 3 === 0 ? Number((remainQty * 0.4).toFixed(4)) : 0,
          progress: index % 3 === 0 ? 0.4 : 0,
          expectedFinish: index % 3 === 0 ? stamp(remainDays, 18) : null,
          leadDays: 4,
          arrangeQty: remainQty,
          isMakeToOrder: Boolean(Number(line.isMakeToOrder ?? 0)),
          risk,
          riskLabel: risk === 'OVERDUE' ? '逾期' : risk === 'WARN' ? '预警' : '正常',
        })
      })
    })
  return rows
}

export const mockFulfillmentRows: FulfillmentRow[] = buildFulfillment()

export function mockSummary(): FulfillmentSummary {
  const rows = mockFulfillmentRows
  return {
    total: rows.length,
    normal: rows.filter((row) => row.risk === 'NORMAL').length,
    warn: rows.filter((row) => row.risk === 'WARN').length,
    overdue: rows.filter((row) => row.risk === 'OVERDUE').length,
    shortageRows: rows.filter((row) => row.stockState === 'SHORT').length,
    noWorkOrderRows: rows.filter((row) => !row.workOrders.length).length,
    pendingQty: Number(rows.reduce((sum, row) => sum + row.remainQty, 0).toFixed(2)),
    updatedAt: stamp(0, new Date().getHours()),
  }
}

export function mockRequirement(soLineId: number): RequirementView {
  const row = mockFulfillmentRows.find((item) => item.soLineId === soLineId) ?? pick(mockFulfillmentRows, 0)
  return {
    soLineId: row.soLineId,
    soNo: row.soNo,
    customerName: row.customerName,
    productId: row.productId,
    productCode: row.productCode,
    productName: row.productName,
    unitName: row.unitName,
    remainQty: row.remainQty,
    safetyStock: row.safetyStock,
    wipDemand: 20,
    lockedQty: 0,
    onHandQty: row.onHandQty,
    availableQty: row.availableQty,
    onWayQty: 10,
    netDemand: Math.max(row.remainQty - row.availableQty - 10, 0),
    deliveryDate: row.deliveryDate,
    remainDays: row.remainDays,
    leadDays: row.leadDays,
    formula: '净需求 = 未发数量 - 可用库存 + 安全库存 - 在途数量',
  }
}

export function mockKitting(soLineId: number): KittingView {
  const row = mockFulfillmentRows.find((item) => item.soLineId === soLineId) ?? pick(mockFulfillmentRows, 0)
  const demand = row.remainQty
  const items = [
    { materialId: 3, materialCode: 'M001', materialName: '冷轧钢板', unitName: '千克', qtyPerUnit: 1.8, lossRate: 0.02, onHandQty: 12000 },
    { materialId: 10, materialCode: 'P107', materialName: '标准紧固件包', unitName: '件', qtyPerUnit: 5, lossRate: 0.01, onHandQty: 300 },
  ].map((item) => {
    const requireQty = Number((demand * item.qtyPerUnit * (1 + item.lossRate)).toFixed(4))
    const shortageQty = Number(Math.max(requireQty - item.onHandQty, 0).toFixed(4))
    return { ...item, requireQty, shortageQty, enough: shortageQty <= 0 }
  })
  const ready = items.filter((item) => item.enough).length
  return {
    soLineId: row.soLineId,
    demandQty: demand,
    bomId: row.productId,
    bomCode: `BOM-${row.productCode}`,
    state: ready === items.length ? 'READY' : 'SHORT',
    stateLabel: ready === items.length ? '齐套' : `缺料 ${ready}/${items.length}`,
    itemTotal: items.length,
    itemReady: ready,
    items,
  }
}

/* ------------------------------------------------------------------ 价目表 */
function buildPriceLists(): PriceList[] {
  const lists: PriceList[] = [
    { id: 1, code: 'PL-MOCK-01', name: '国内标准销售价（2026 版）', partnerId: null, partnerName: null, effectiveFrom: '2026-01-01', effectiveTo: '2026-12-31', status: 'ACTIVE' },
    { id: 2, code: 'PL-MOCK-02', name: '华东区协议价', partnerId: 2, partnerName: '苏州精工机械有限公司', effectiveFrom: '2026-01-01', effectiveTo: '2026-06-30', status: 'ACTIVE' },
    { id: 3, code: 'PL-MOCK-03', name: '战略客户阶梯价', partnerId: 5, partnerName: '成都川力装备制造', effectiveFrom: '2026-03-01', effectiveTo: '2026-12-31', status: 'ACTIVE' },
  ]
  const factor = [1, 0.95, 0.88]
  return lists.map((list, index) => {
    const lines = PRODUCTS.map((product) => ({
      productId: product.id,
      productCode: product.code,
      productName: product.name,
      unitName: product.unit ?? null,
      minQty: 1,
      price: Number((product.price * (factor[index] ?? 1)).toFixed(2)),
      discount: Number(((1 - (factor[index] ?? 1)) * 100).toFixed(2)),
    }))
    return { ...list, type: 'SALES', currency: 'CNY', lineCount: lines.length, lines }
  })
}

export const mockPriceLists: PriceList[] = buildPriceLists()

export function mockCredit(orderId: number): CreditView {
  const order = mockOrders.find((row) => row.id === orderId) ?? pick(mockOrders, 0)
  const creditLimit = 800000
  const creditUsed = 320000
  const orderAmount = Number(order.totalAmount ?? 0)
  const projected = creditUsed + orderAmount
  return {
    customerId: order.customerId ?? null,
    customerName: order.customerName ?? null,
    creditLimit,
    creditUsed,
    orderAmount,
    projected,
    available: Math.max(creditLimit - projected, 0),
    unlimited: false,
    over: projected > creditLimit,
  }
}

export function mockReturnable(shipmentId: number): ReturnableView {
  const shipment = mockShipments.find((row) => row.id === shipmentId) ?? pick(mockShipments, 0)
  const lines = (shipment.lines ?? []).map((line) => {
    const returnedQty = 0
    return {
      productId: Number(line.productId),
      productCode: line.productCode ?? null,
      productName: line.productName ?? null,
      unitId: 1,
      shippedQty: line.qty,
      returnedQty,
      returnableQty: Number((line.qty - returnedQty).toFixed(4)),
      price: line.price,
      amount: Number(line.amount ?? 0),
      batchNo: line.batchNo ?? null,
    }
  })
  return {
    shipmentId: shipment.id,
    shipmentNo: shipment.shipmentNo,
    soNo: shipment.soNo ?? null,
    customerId: shipment.customerId ?? null,
    customerName: shipment.customerName ?? null,
    lines,
  }
}
