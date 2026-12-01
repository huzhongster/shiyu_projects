/**
 * 库存域类型与枚举字典（INV-01 ~ INV-10）。
 *
 * 枚举 code → 中文标签与后端 `core/constants.py` 的 `LABELS` 保持一致；
 * 在线时优先使用接口返回的 `*Label` 字段，离线演示降级时用这里的字典兜底。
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
export const ORDER_TYPE: Dict = {
  IN: '入库',
  OUT: '出库',
  TRANSFER: '调拨',
  ADJUST: '调整',
}

export const ORDER_TYPE_TONE: Record<string, Tone> = {
  IN: 'running',
  OUT: 'idle',
  TRANSFER: 'warning',
  ADJUST: 'neutral',
}

export const ORDER_STATUS: Dict = {
  DRAFT: '草稿',
  CONFIRMED: '已审核',
  VOID: '已作废',
}

export const ORDER_STATUS_TONE: Record<string, Tone> = {
  DRAFT: 'neutral',
  CONFIRMED: 'done',
  VOID: 'delay',
}

export const BIZ_TYPE: Dict = {
  PROD_IN: '成品入库',
  PUR_IN: '采购入库',
  RETURN_IN: '退料入库',
  OTHER_IN: '其他入库',
  IN_MANUAL: '手工入库',
  PICK_OUT: '领料出库',
  SALES_OUT: '销售出库',
  OTHER_OUT: '其他出库',
  OUT_MANUAL: '手工出库',
  TRANSFER: '调拨',
  TRANSFER_MANUAL: '手工调拨',
  ADJUST: '库存调整',
  ADJUST_IN: '盘盈调整',
  ADJUST_OUT: '盘亏调整',
  ADJUST_MANUAL: '手工调整',
  STOCKTAKE: '盘点调整',
}

/** 各单据类型可选的业务类型（新建单据时的下拉）。 */
export const BIZ_TYPE_BY_ORDER: Record<string, string[]> = {
  IN: ['PUR_IN', 'PROD_IN', 'RETURN_IN', 'OTHER_IN', 'IN_MANUAL'],
  OUT: ['PICK_OUT', 'SALES_OUT', 'OTHER_OUT', 'OUT_MANUAL'],
  TRANSFER: ['TRANSFER', 'TRANSFER_MANUAL'],
  ADJUST: ['ADJUST_IN', 'ADJUST_OUT', 'ADJUST_MANUAL'],
}

export const DIRECTION: Dict = {
  '1': '入库',
  '-1': '出库',
}

export const ALERT_TYPE: Dict = {
  BELOW_SAFETY: '低于安全库存',
  SLOW_MOVING: '呆滞库存',
}

export const ALERT_LEVEL: Dict = {
  WARN: '警告',
  CRITICAL: '严重',
}

export const ALERT_LEVEL_TONE: Record<string, Tone> = {
  WARN: 'warning',
  CRITICAL: 'delay',
}

export const ALERT_STATUS: Dict = {
  OPEN: '未处理',
  CLOSED: '已关闭',
  IGNORED: '已忽略',
}

export const ALERT_STATUS_TONE: Record<string, Tone> = {
  OPEN: 'delay',
  CLOSED: 'done',
  IGNORED: 'neutral',
}

export const STOCKTAKE_STATUS: Dict = {
  DRAFT: '草稿',
  COUNTING: '盘点中',
  DONE: '已完成',
  VOID: '已作废',
}

export const STOCKTAKE_STATUS_TONE: Record<string, Tone> = {
  DRAFT: 'neutral',
  COUNTING: 'running',
  DONE: 'done',
  VOID: 'delay',
}

export const COUNT_MODE: Dict = {
  FULL: '全盘',
  PARTIAL: '抽盘',
  BY_PRODUCT: '按产品',
}

export const BATCH_STATUS: Dict = {
  ACTIVE: '正常',
  EXPIRED: '已过期',
  CONSUMED: '已用完',
}

export const BATCH_STATUS_TONE: Record<string, Tone> = {
  ACTIVE: 'done',
  EXPIRED: 'delay',
  CONSUMED: 'neutral',
}

export function toOptions(dict: Dict): Array<{ value: string; label: string }> {
  return Object.entries(dict).map(([value, label]) => ({ value, label }))
}

export function dictOf(value: unknown, dict: Dict): string {
  const key = String(value ?? '')
  return dict[key] ?? key ?? '—'
}

/* ------------------------------------------------------------------ 单据 */
export interface InvOrderLine {
  id: number
  orderId: number
  seq: number
  productId: number
  productCode?: string | null
  productName?: string | null
  unitId?: number | null
  unitName?: string | null
  qty: number
  price: number
  amount: number
  warehouseId?: number | null
  toWarehouseId?: number | null
  locationId?: number | null
  toLocationId?: number | null
  batchNo?: string | null
  serialNos?: string[] | null
  srcLineId?: number | null
}

export interface InvOrder {
  id: number
  orderNo: string
  orderType: string
  orderTypeLabel?: string | null
  bizType: string
  bizTypeLabel?: string | null
  status: string
  statusLabel?: string | null
  warehouseId?: number | null
  warehouseName?: string | null
  toWarehouseId?: number | null
  toWarehouseName?: string | null
  partnerId?: number | null
  partnerName?: string | null
  srcDocType?: string | null
  srcDocId?: number | null
  srcDocNo?: string | null
  woId?: number | null
  totalQty: number
  totalAmount: number
  confirmedAt?: string | null
  voidedAt?: string | null
  voidReason?: string | null
  /** 过期批次出库的覆盖原因（F-PLT-003） */
  expiryOverrideReason?: string | null
  remark?: string | null
  createdAt?: string | null
  createdBy?: number | null
  lines?: InvOrderLine[]
  allowedEvents?: string[]
}

export interface InvOrderPayload {
  orderType: string
  bizType?: string
  warehouseId: number
  toWarehouseId?: number | null
  partnerId?: number | null
  partnerName?: string | null
  srcDocType?: string | null
  srcDocId?: number | null
  srcDocNo?: string | null
  woId?: number | null
  remark?: string | null
  /** 过期批次出库的覆盖原因（F-PLT-003），填写后才允许出库 */
  expiryOverrideReason?: string | null
  lines: Array<{
    productId: number
    qty: number
    price?: number
    locationId?: number | null
    toLocationId?: number | null
    batchNo?: string | null
    /** 到期日 YYYY-MM-DD（选填，留空按产品保质期推算） */
    expireAt?: string | null
    serialNos?: string[]
    srcLineId?: number | null
  }>
}

/* ------------------------------------------------------------------ 结存与流水 */
export interface InvBalanceRow {
  id: number
  productId: number
  warehouseId: number
  locationId?: number | null
  locationCode?: string | null
  locationName?: string | null
  batchNo?: string | null
  qty: number
  lockedQty: number
  availableQty: number
  avgCost: number
  amount: number
  safetyStock: number
  belowSafety: boolean
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  specification?: string | null
  category?: string | null
  unit?: string | null
  unitName?: string | null
  warehouseName?: string | null
}

export interface InvBalanceOfProduct {
  productId: number
  productCode?: string | null
  productName?: string | null
  totalQty: number
  totalAmount: number
  list: InvBalanceRow[]
}

export interface InvTxnRow {
  id: number
  txnNo?: string | null
  productId: number
  productCode?: string | null
  productName?: string | null
  warehouseId: number
  warehouseName?: string | null
  locationId?: number | null
  locationCode?: string | null
  batchNo?: string | null
  direction: number
  directionLabel?: string | null
  qty: number
  unitCost: number
  amount: number
  bizType: string
  bizTypeLabel?: string | null
  bizId?: number | null
  bizNo?: string | null
  balanceAfter: number
  operatorId?: number | null
  occurredAt: string
  remark?: string | null
}

export interface InvTxnIdentity {
  productId: number
  productCode?: string | null
  productName?: string | null
  warehouseId?: number | null
  dateFrom?: string | null
  dateTo?: string | null
  openingQty: number
  inQty: number
  outQty: number
  closingQty: number
  balanceQty: number
  diffQty: number
  ok: boolean
}

export interface InvOverviewWarehouse {
  warehouseId: number
  warehouseName?: string | null
  skuCount: number
  qty: number
  amount: number
}

export interface InvOverview {
  skuCount: number
  totalQty: number
  totalAmount: number
  zeroSkuCount: number
  belowSafetyCount: number
  openAlertCount: number
  warehouseCount: number
  todayInQty: number
  todayOutQty: number
  byWarehouse: InvOverviewWarehouse[]
}

export interface InvSummary {
  skuCount: number
  totalQty: number
  totalAmount: number
  warehouses: InvOverviewWarehouse[]
}

/* ------------------------------------------------------------------ 预警 */
export interface InvAlert {
  id: number
  productId: number
  productCode?: string | null
  productName?: string | null
  specification?: string | null
  unit?: string | null
  warehouseId?: number | null
  warehouseName?: string | null
  alertType: string
  alertTypeLabel?: string | null
  threshold: number
  currentQty: number
  gapQty: number
  level: string
  levelLabel?: string | null
  status: string
  statusLabel?: string | null
  handledAt?: string | null
  note?: string | null
  createdAt?: string | null
}

export interface InvAlertBatchResult {
  success: number[]
  failed: Array<{ id: number; code: number; message: string }>
}

/* ------------------------------------------------------------------ 盘点 */
export interface InvStocktakeLine {
  id: number
  stocktakeId: number
  productId: number
  productCode?: string | null
  productName?: string | null
  warehouseId: number
  locationId?: number | null
  batchNo?: string | null
  bookQty: number
  countQty?: number | null
  diffQty?: number | null
  diffAmount?: number | null
  avgCost: number
  countedAt?: string | null
}

export interface InvStocktake {
  id: number
  stNo: string
  warehouseId: number
  warehouseName?: string | null
  status: string
  statusLabel?: string | null
  countMode: string
  countModeLabel?: string | null
  startedAt?: string | null
  finishedAt?: string | null
  lineCount: number
  diffCount: number
  profitQty?: number | null
  lossQty?: number | null
  bookQty?: number | null
  diffQty?: number | null
  diffAmount?: number | null
  diffRate?: number | null
  countedLines?: number
  remark?: string | null
  createdAt?: string | null
  lines?: InvStocktakeLine[]
}

/* ------------------------------------------------------------------ 齐套与追溯 */
export interface InvKittingLine {
  id: string
  levelNo: string
  parentLevelNo?: string | null
  productId: number
  productCode?: string | null
  productName?: string | null
  specification?: string | null
  unit?: string | null
  qtyPer: number
  lossRate: number
  needQty: number
  stockQty: number
  allocatedQty: number
  availableQty: number
  onTheWayQty: number
  shortageQty: number
  isKey: boolean
  kitted: boolean
  arrangedType?: string | null
}

export interface InvKittingResult {
  computedAt: string
  jobId?: string | null
  rootProductId?: number | null
  rootProductName?: string | null
  summary: { totalLines: number; shortageLines: number; kitted: boolean }
  lines: InvKittingLine[]
}

export interface InvKittingWoItem {
  materialId?: number | string
  materialCode?: string | null
  materialName?: string | null
  requireQty?: number | string
  productId: number
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  specification?: string | null
  unit?: string | null
  stockQty: number
  availableQty: number
  shortageQty: number
}

export interface InvKittingWo {
  woId: number
  woNo: string
  ready: boolean
  items: InvKittingWoItem[]
}

export interface InvTraceRow {
  id: number
  productId: number
  productCode?: string | null
  productName?: string | null
  warehouseId: number
  batchNo?: string | null
  direction: number
  qty: number
  bizType: string
  bizNo?: string | null
  balanceAfter: number
  occurredAt: string
}

export interface InvTraceResult {
  productId: number
  batchNo?: string | null
  serialNo?: string | null
  direction: string
  list: InvTraceRow[]
}

export interface InvBatch {
  id: number
  batchNo: string
  productId: number
  woId?: number | null
  qty: number
  producedAt?: string | null
  expireAt?: string | null
  status: string
  statusLabel?: string | null
}

/** 单据操作结果（批量确认/批量预警）。 */
export interface InvBatchActionResult {
  success: number[]
  failed: Array<{ id: number; code: number; message: string }>
}

/** 效期状态：已过期 / 临期 / 正常。 */
export type InvExpiryState = 'EXPIRED' | 'NEAR' | 'FRESH'

/** 效期清单行（F-PLT-003）。 */
export interface InvExpiryRow {
  batchNo: string
  productId: number
  productCode: string
  productName: string
  spec?: string | null
  qty: number
  expireAt: string
  daysLeft: number
  warningDays: number
  state: InvExpiryState
  stateLabel: string
}

/** 效期清单返回体。 */
export interface InvExpiryResult {
  list: InvExpiryRow[]
  total: number
  summary: Record<InvExpiryState, number>
}
