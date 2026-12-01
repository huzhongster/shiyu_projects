/**
 * 销售域类型与枚举字典（SAL-01 ~ SAL-06）。
 *
 * 枚举 code → 中文标签映射与后端 `sales_service` / `sales_fulfillment_service`
 * 保持一致；在线时以后端返回的 `statusLabel` 为准，离线时用这里的字典兜底。
 */

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export type Dict = Record<string, string>
export type Tone = 'running' | 'idle' | 'done' | 'delay' | 'warning' | 'neutral'

/* ------------------------------------------------------------------ 字典 */
export const SO_STATUS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  PARTIALLY_EXECUTED: '部分执行',
  CLOSED: '已关闭',
  REJECTED: '已驳回',
  CANCELLED: '已取消',
  DELETED: '已删除',
}

export const SO_STATUS_TONE: Record<string, Tone> = {
  DRAFT: 'neutral',
  PENDING_AUDIT: 'warning',
  AUDITED: 'running',
  PARTIALLY_EXECUTED: 'idle',
  CLOSED: 'done',
  REJECTED: 'delay',
  CANCELLED: 'delay',
  DELETED: 'neutral',
}

export const LINE_STATUS: Dict = {
  OPEN: '未执行',
  NOT_EXECUTED: '未执行',
  PARTIAL: '部分执行',
  DONE: '已执行',
  CLOSED: '已关闭',
}

export const LINE_STATUS_TONE: Record<string, Tone> = {
  OPEN: 'neutral',
  NOT_EXECUTED: 'neutral',
  PARTIAL: 'warning',
  DONE: 'done',
  CLOSED: 'idle',
}

export const SHIPMENT_STATUS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  CANCELLED: '已取消',
  CLOSED: '已关闭',
}

export const RETURN_STATUS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  CANCELLED: '已取消',
}

export const RETURN_REASON: Dict = {
  QUALITY: '质量问题',
  DAMAGE: '运输破损',
  WRONG: '发错货',
  CANCEL: '客户取消',
  OTHER: '其他',
}

export const STOCK_STATE: Dict = { ENOUGH: '充足', SHORT: '短缺' }

export const KITTING_STATE: Dict = { READY: '齐套', SHORT: '缺料', NONE: '无 BOM' }

export const RISK: Dict = { NORMAL: '正常', WARN: '预警', OVERDUE: '逾期' }

export const RISK_TONE: Record<string, Tone> = {
  NORMAL: 'done',
  WARN: 'warning',
  OVERDUE: 'delay',
}

export const PRIORITY: Dict = { LOW: '低', NORMAL: '普通', HIGH: '高', URGENT: '紧急' }

export const WO_STATUS: Dict = {
  DRAFT: '待生产',
  RUNNING: '生产中',
  FINISHED: '已完工',
  CANCELLED: '已取消',
  SPLIT: '已拆分',
  MERGED: '已合并',
  DELETED: '已删除',
}

/** 风险判定规则（前端展示用，与后端 `_risk` 逻辑一致）。 */
export const RISK_RULES = [
  '交期已过 → 逾期',
  '库存短缺且（剩余天数 < 生产周期×1.2 或剩余天数 ≤ 3 天且无工艺路线）→ 预警',
  '其余 → 正常',
]

export function toOptions(dict: Dict): Array<{ value: string; label: string }> {
  return Object.entries(dict).map(([value, label]) => ({ value, label }))
}

export function dictOf(value: unknown, dict: Dict): string {
  const key = String(value ?? '')
  return dict[key] ?? (key || '—')
}

/* ------------------------------------------------------------------ 销售订单 */
export interface SalesOrderLine {
  id?: number
  soLineId?: number
  seq?: number
  productId?: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  price: number
  qty: number
  amount?: number
  shippedQty?: number
  remainQty?: number
  status?: string
  statusLabel?: string
  deliveryDate?: string | null
  isMakeToOrder?: number | boolean
}

export interface SalesOrder {
  id: number
  soNo: string
  customerId?: number | null
  customerName?: string | null
  status: string
  statusLabel?: string
  orderDate?: string | null
  deliveryDate?: string | null
  warehouseId?: number | null
  warehouseName?: string | null
  totalQty?: number
  totalAmount?: number
  shippedQty?: number
  salesmanId?: number | null
  salesmanName?: string | null
  address?: string | null
  note?: string | null
  auditedAt?: string | null
  closedAt?: string | null
  createdAt?: string
  lines?: SalesOrderLine[]
}

export interface OrderPayload {
  customerId?: number | null
  customerName?: string | null
  orderDate?: string | null
  deliveryDate?: string | null
  warehouseId?: number | null
  address?: string | null
  note?: string | null
  lines: Array<{
    productId: number
    productCode?: string | null
    productName?: string | null
    unitId?: number | null
    unitName?: string | null
    qty: number
    price: number
    deliveryDate?: string | null
    isMakeToOrder?: boolean | number
  }>
}

export interface CreditView {
  customerId?: number | null
  customerName?: string | null
  creditLimit: number
  creditUsed: number
  orderAmount: number
  projected: number
  available: number
  unlimited: boolean
  over: boolean
}

/* ------------------------------------------------------------------ 销售明细 */
export interface SalesItem {
  soLineId: number
  soId: number
  soNo: string
  customerId?: number | null
  customerName?: string | null
  orderStatus: string
  orderStatusLabel?: string
  orderDate?: string | null
  seq: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  qty: number
  shippedQty: number
  remainQty: number
  price: number
  amount: number
  deliveryDate?: string | null
  lineStatus: string
  lineStatusLabel?: string
  isMakeToOrder?: boolean
}

/* ------------------------------------------------------------------ 发货单 */
export interface ShipmentLine {
  id?: number
  soLineId?: number | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  price: number
  amount?: number
  batchNo?: string | null
}

export interface Shipment {
  id: number
  shipmentNo: string
  soId?: number | null
  soNo?: string | null
  customerId?: number | null
  customerName?: string | null
  status: string
  warehouseId?: number | null
  shipmentDate?: string | null
  totalQty?: number
  totalAmount?: number
  logisticsNo?: string | null
  carrier?: string | null
  contactName?: string | null
  contactPhone?: string | null
  address?: string | null
  note?: string | null
  auditedAt?: string | null
  createdAt?: string
  lines?: ShipmentLine[]
}

export interface ShipmentPayload {
  soId: number
  warehouseId?: number | null
  shipmentDate?: string | null
  carrier?: string | null
  logisticsNo?: string | null
  contactName?: string | null
  contactPhone?: string | null
  address?: string | null
  note?: string | null
  lines: Array<{ soLineId?: number | null; productId: number; qty: number; price?: number; unitId?: number | null; batchNo?: string | null }>
}

/* ------------------------------------------------------------------ 退货单 */
export interface ReturnLine {
  id?: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  price: number
  amount?: number
  batchNo?: string | null
}

export interface SalesReturn {
  id: number
  returnNo: string
  customerId?: number | null
  customerName?: string | null
  status: string
  returnDate?: string | null
  reason?: string | null
  totalQty?: number
  totalAmount?: number
  sourceShipmentId?: number | null
  sourceShipmentNo?: string | null
  isRework?: number | boolean
  note?: string | null
  auditedAt?: string | null
  createdAt?: string
  lines?: ReturnLine[]
}

export interface ReturnPayload {
  customerId?: number | null
  customerName?: string | null
  returnDate?: string | null
  reason?: string | null
  warehouseId?: number | null
  sourceShipmentId?: number | null
  isRework?: boolean | number
  note?: string | null
  lines: Array<{ productId: number; qty: number; price?: number; unitId?: number | null; batchNo?: string | null }>
}

export interface ReturnableLine {
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  shippedQty: number
  returnedQty: number
  returnableQty: number
  price: number
  amount: number
  batchNo?: string | null
}

export interface ReturnableView {
  shipmentId: number
  shipmentNo: string
  soNo?: string | null
  customerId?: number | null
  customerName?: string | null
  lines: ReturnableLine[]
}

/* ------------------------------------------------------------------ 履约助手 */
export interface FulfillmentWorkOrder {
  id: number
  woNo: string
  status: string
  statusLabel?: string
  planQty: number
  goodQty: number
  planEndAt?: string | null
}

export interface FulfillmentRow {
  soLineId: number
  soId: number
  soNo: string
  customerId?: number | null
  customerName?: string | null
  status: string
  statusLabel?: string
  orderDate?: string | null
  seq: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  shippedQty: number
  remainQty: number
  price: number
  amount: number
  deliveryDate?: string | null
  remainDays: number
  onHandQty: number
  safetyStock: number
  availableQty: number
  shortageQty: number
  stockState: string
  stockStateLabel?: string
  kittingState: string
  kittingLabel?: string
  workOrders: FulfillmentWorkOrder[]
  workOrderNos: string[]
  plannedQty: number
  goodQty: number
  progress: number
  expectedFinish?: string | null
  leadDays?: number | null
  arrangeQty: number
  isMakeToOrder?: boolean
  risk: string
  riskLabel?: string
}

export interface FulfillmentSummary {
  total: number
  normal: number
  warn: number
  overdue: number
  shortageRows: number
  noWorkOrderRows: number
  pendingQty: number
  updatedAt?: string
}

export interface RequirementView {
  soLineId: number
  soNo?: string | null
  customerName?: string | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  remainQty: number
  safetyStock: number
  wipDemand: number
  lockedQty: number
  onHandQty: number
  availableQty: number
  onWayQty: number
  netDemand: number
  deliveryDate?: string | null
  remainDays: number
  leadDays?: number | null
  formula?: string
}

export interface KittingItem {
  materialId: number
  materialCode?: string | null
  materialName?: string | null
  unitName?: string | null
  qtyPerUnit: number
  lossRate: number
  requireQty: number
  onHandQty: number
  shortageQty: number
  enough: boolean
}

export interface KittingView {
  soLineId: number
  demandQty: number
  bomId?: number | null
  bomCode?: string | null
  state: string
  stateLabel?: string
  itemTotal: number
  itemReady: number
  items: KittingItem[]
}

/* ------------------------------------------------------------------ 价目表 */
export interface PriceListLine {
  id?: number
  productId: number
  productCode?: string | null
  productName?: string | null
  minQty: number
  price: number
  discount?: number
  unitName?: string | null
}

export interface PriceList {
  id: number
  code: string
  name: string
  type?: string
  partnerId?: number | null
  partnerName?: string | null
  currency?: string
  effectiveFrom?: string | null
  effectiveTo?: string | null
  status?: string
  lineCount?: number
  lines?: PriceListLine[]
  createdAt?: string
}

export interface PriceListPayload {
  code: string
  name: string
  type?: string
  partnerId?: number | null
  currency?: string
  effectiveFrom?: string | null
  effectiveTo?: string | null
  status?: string
  lines?: Array<{ productId: number; minQty: number; price: number; discount?: number }>
}
