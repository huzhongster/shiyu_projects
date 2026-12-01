/**
 * 采购域类型与枚举字典（PUR-01 ~ PUR-06）。
 *
 * 枚举 code → 中文标签映射与后端 `purchase_service` / `purchase_insight_service`
 * 保持一致；在线时以后端返回的 `statusLabel` / `lineStatusLabel` 为准，
 * 离线时用这里的字典兜底。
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
export const PO_STATUS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  AUDITED: '已审核',
  PARTIALLY_EXECUTED: '部分执行',
  CLOSED: '已关闭',
  REJECTED: '已驳回',
  CANCELLED: '已取消',
  DELETED: '已删除',
}

export const PO_STATUS_TONE: Record<string, Tone> = {
  DRAFT: 'neutral',
  PENDING_AUDIT: 'warning',
  AUDITED: 'running',
  PARTIALLY_EXECUTED: 'idle',
  CLOSED: 'done',
  REJECTED: 'delay',
  CANCELLED: 'delay',
  DELETED: 'neutral',
}

/** 采购订单行状态（后端：NOT_EXECUTED / PARTIAL / DONE / CLOSED） */
export const LINE_STATUS: Dict = {
  NOT_EXECUTED: '未到货',
  OPEN: '未到货',
  PARTIAL: '部分到货',
  DONE: '已到货',
  CLOSED: '已关闭',
}

export const LINE_STATUS_TONE: Record<string, Tone> = {
  NOT_EXECUTED: 'neutral',
  OPEN: 'neutral',
  PARTIAL: 'warning',
  DONE: 'done',
  CLOSED: 'idle',
}

export const RECEIPT_STATUS: Dict = {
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

/** 不良品处置方式（BR-PUR-011） */
export const DISPOSAL: Dict = {
  RETURN: '退货',
  CONCESSION: '让步接收',
  REWORK: '返工',
}

export const DISPOSAL_TONE: Record<string, Tone> = {
  RETURN: 'delay',
  CONCESSION: 'warning',
  REWORK: 'idle',
}

export const RETURN_REASON: Dict = {
  QUALITY: '来料不合格',
  SIZE: '尺寸超差',
  SHORT: '数量短装',
  DAMAGE: '包装破损',
  WRONG: '发错货',
  OTHER: '其他',
}

export const RISK: Dict = { normal: '正常', warn: '预警', overdue: '逾期' }

export const RISK_TONE: Record<string, Tone> = {
  normal: 'done',
  warn: 'warning',
  overdue: 'delay',
}

/** 履约风险判定规则（与后端 `_risk_of` 一致） */
export const RISK_RULES = [
  '剩余天数 < 0 → 逾期',
  '剩余天数 ≤ 3 天且仍有未到货 → 预警',
  '其余 → 正常',
]

export function toOptions(dict: Dict): Array<{ value: string; label: string }> {
  return Object.entries(dict).map(([value, label]) => ({ value, label }))
}

export function dictOf(value: unknown, dict: Dict): string {
  const key = String(value ?? '')
  return dict[key] ?? (key || '—')
}

/* ------------------------------------------------------------------ 采购订单 */
export interface PurchaseOrderLine {
  id?: number
  poLineId?: number
  seq?: number
  productId?: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  price: number
  qty: number
  amount?: number
  receivedQty?: number
  closedQty?: number
  remainQty?: number
  progress?: number
  status?: string
  statusLabel?: string
  lineStatusLabel?: string
  expectDate?: string | null
  remark?: string | null
}

export interface PurchaseOrder {
  id: number
  poNo: string
  supplierId?: number | null
  supplierName?: string | null
  status: string
  statusLabel?: string
  orderDate?: string | null
  expectDate?: string | null
  warehouseId?: number | null
  totalQty?: number
  totalAmount?: number
  taxAmount?: number
  receivedQty?: number
  remainQty?: number
  progress?: number
  delayDays?: number
  buyerId?: number | null
  note?: string | null
  auditedAt?: string | null
  auditedBy?: number | null
  closedAt?: string | null
  createdAt?: string
  allowedEvents?: string[]
  lines?: PurchaseOrderLine[]
}

export interface OrderPayload {
  supplierId?: number | null
  orderDate?: string | null
  expectDate?: string | null
  warehouseId?: number | null
  buyerId?: number | null
  note?: string | null
  lines: Array<{
    productId: number
    qty: number
    price: number
    unitId?: number | null
    expectDate?: string | null
  }>
}

/** 订单可收货行（`GET /purchase/orders/{id}/remaining`） */
export interface OrderRemainingLine {
  poLineId: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  qty: number
  price: number
  expectDate?: string | null
}

/* ------------------------------------------------------------------ 采购入库 */
export interface ReceiptLine {
  id?: number
  receiptLineId?: number
  poLineId?: number | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  qty: number
  price: number
  amount?: number
  qualifiedQty?: number
  defectQty?: number
  disposal?: string | null
  disposalLabel?: string | null
  defectItemId?: number | null
  batchNo?: string | null
  hasDefect?: boolean
}

export interface PurchaseReceipt {
  id: number
  receiptNo: string
  poId?: number | null
  poNo?: string | null
  supplierId?: number | null
  supplierName?: string | null
  status: string
  statusLabel?: string
  warehouseId?: number | null
  receiptDate?: string | null
  totalQty?: number
  totalAmount?: number
  stockOrderId?: number | null
  hasDefect?: boolean
  note?: string | null
  auditedAt?: string | null
  auditedBy?: number | null
  createdAt?: string
  allowedEvents?: string[]
  lines?: ReceiptLine[]
}

export interface ReceiptPayload {
  poId: number
  warehouseId?: number | null
  receiptDate?: string | null
  note?: string | null
  lines: Array<{
    productId: number
    poLineId?: number | null
    qty: number
    price: number
    unitId?: number | null
    qualifiedQty?: number
    defectQty?: number
    disposal?: string | null
    defectItemId?: number | null
    batchNo?: string | null
    /** 到期日 YYYY-MM-DD（选填，留空按产品保质期推算） */
    expireAt?: string | null
    locationId?: number | null
  }>
}

/* ------------------------------------------------------------------ 采购退货 */
export interface ReturnLine {
  id?: number
  receiptLineId?: number | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  qty: number
  price: number
  amount?: number
  batchNo?: string | null
}

export interface PurchaseReturn {
  id: number
  returnNo: string
  supplierId?: number | null
  supplierName?: string | null
  status: string
  statusLabel?: string
  warehouseId?: number | null
  returnDate?: string | null
  reason?: string | null
  totalQty?: number
  totalAmount?: number
  receiptId?: number | null
  receiptNo?: string | null
  poId?: number | null
  poNo?: string | null
  stockOrderId?: number | null
  remark?: string | null
  auditedAt?: string | null
  auditedBy?: number | null
  createdAt?: string
  allowedEvents?: string[]
  lines?: ReturnLine[]
}

export interface ReturnPayload {
  receiptId?: number | null
  supplierId?: number | null
  warehouseId?: number | null
  returnDate?: string | null
  reason?: string | null
  note?: string | null
  lines: Array<{
    productId: number
    receiptLineId?: number | null
    qty: number
    price?: number
    unitId?: number | null
    batchNo?: string | null
  }>
}

/** 入库单可退明细（`GET /purchase/receipts/{id}/returnable`） */
export interface ReturnableLine {
  receiptLineId: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  qty: number
  returnedQty: number
  returnableQty: number
  price: number
  batchNo?: string | null
}

export interface ReturnableView {
  receiptId: number
  receiptNo: string
  poId?: number | null
  poNo?: string | null
  supplierId?: number | null
  supplierName?: string | null
  warehouseId?: number | null
  lines: ReturnableLine[]
}

/* ------------------------------------------------------------------ 采购明细 */
export interface PurchaseItem {
  poLineId: number
  poId: number
  poNo: string
  status: string
  statusLabel?: string
  lineStatus: string
  lineStatusLabel?: string
  supplierId?: number | null
  supplierName?: string | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  receivedQty: number
  closedQty: number
  remainQty: number
  price: number
  amount: number
  orderDate?: string | null
  expectDate?: string | null
  remainDays: number | null
  overdue: boolean
  progress: number
  buyerId?: number | null
}

export interface PurchaseItemSummary {
  lineCount: number
  openLineCount: number
  overdueLineCount: number
  totalQty: number
  receivedQty: number
  remainQty: number
  remainAmount: number
  updatedAt?: string
}

/* ------------------------------------------------------------------ 智能补货 */
export interface ReplenishRow {
  productId: number
  productCode?: string | null
  productName?: string | null
  spec?: string | null
  unitId?: number | null
  unitName?: string | null
  category?: string | null
  safetyStock: number
  onHandQty: number
  lockedQty: number
  wipQty: number
  demandQty: number
  onWayQty: number
  supplyQty: number
  suggestQty: number
  suggestAmount: number
  suggestSupplierId?: number | null
  suggestSupplierName?: string | null
  suggestPrice: number
  lastOrderDate?: string | null
  shortage: boolean
}

export interface ReplenishSummary {
  productCount: number
  shortageCount: number
  suggestQty: number
  suggestAmount: number
  wipQty: number
  onWayQty: number
  updatedAt?: string
}

export interface GeneratePayload {
  items?: Array<{
    productId: number
    qty: number
    price?: number
    supplierId?: number | null
  }>
  productIds?: number[]
  warehouseId?: number | null
  expectDate?: string | null
  note?: string | null
}

export interface GenerateResult {
  created: Array<{
    poId: number
    poNo: string
    supplierId: number
    supplierName?: string | null
    lineCount: number
    totalQty: number
    totalAmount: number
  }>
  skipped: Array<{ productId?: number | null; reason: string }>
}

/* ------------------------------------------------------------------ 履约跟踪 */
export interface FulfillmentRow {
  poLineId: number
  poId: number
  poNo: string
  supplierId?: number | null
  supplierName?: string | null
  productId: number
  productCode?: string | null
  productName?: string | null
  unitName?: string | null
  qty: number
  receivedQty: number
  closedQty: number
  remainQty: number
  remainAmount: number
  price: number
  orderDate?: string | null
  expectDate?: string | null
  remainDays: number | null
  delayDays: number
  risk: string
  riskLabel?: string
  status: string
  statusLabel?: string
  progress: number
}

export interface FulfillmentSummary {
  lineCount: number
  supplierCount: number
  remainQty: number
  remainAmount: number
  normal: number
  warn: number
  overdue: number
  updatedAt?: string
}
