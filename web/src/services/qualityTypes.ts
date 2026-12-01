/**
 * 质量与设备域类型与枚举字典。
 *
 * 枚举 code → 中文标签映射与后端 `/quality/meta`、`/devices/meta` 保持一致，
 * 在线时以后端返回为准，离线时用这里的内置字典兜底。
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

/** 状态 → AppTag 色调（AppTag 只接受有限的 tone）。 */
export type Tone = 'running' | 'idle' | 'done' | 'delay' | 'warning' | 'neutral'

/* ------------------------------------------------------------------ 不良记录 */
export interface DefectRecord {
  id: number
  woNo?: string | null
  taskId?: number | null
  reportId?: number | null
  processId?: number | null
  processName?: string | null
  productId?: number | null
  productName?: string | null
  defectItemId?: number | null
  defectItemName: string
  qty: number
  responsibility?: string | null
  handlerEmployeeId?: number | null
  handlerName?: string | null
  status: string
  handling?: string | null
  handledAt?: string | null
  source?: string | null
  finderId?: number | null
  finderName?: string | null
  occurredAt?: string | null
  photoUrls?: string[]
  voidedAt?: string | null
  voidReason?: string | null
  remark?: string | null
  statusLabel?: string
  handlingLabel?: string
  sourceLabel?: string
  reworks?: ReworkOrder[]
  createdAt?: string
  updatedAt?: string
}

export interface DefectPayload {
  woId?: number | null
  taskId?: number | null
  reportId?: number | null
  processId?: number | null
  productId?: number | null
  defectItemId?: number | null
  qty: number
  responsibility?: string | null
  finderId?: number | null
  occurredAt?: string | null
  handling?: string | null
  remark?: string | null
  handlerEmployeeId?: number | null
}

/* ------------------------------------------------------------------ 返工单 */
export interface ReworkProcess {
  id?: number
  seq?: number
  processId?: number | null
  processName?: string | null
  planQty?: number
  doneQty?: number
  status?: string
}

export interface ReworkOrder {
  id: number
  rwNo: string
  defectRecordId?: number | null
  woId?: number | null
  woNo?: string | null
  taskId?: number | null
  processId?: number | null
  processName?: string | null
  productId?: number | null
  productName?: string | null
  defectItemName?: string | null
  qty: number
  doneQty: number
  scrapQty: number
  status: string
  statusLabel?: string
  assigneeEmployeeId?: number | null
  assigneeName?: string | null
  reason?: string | null
  startedAt?: string | null
  finishedAt?: string | null
  planFinishAt?: string | null
  hours?: number
  cost?: number
  backfilled?: number
  backfilledAt?: string | null
  backfillReportId?: number | null
  processes?: ReworkProcess[]
  createdAt?: string
}

export interface ReworkPayload {
  defectRecordId?: number | null
  woId?: number | null
  woNo?: string | null
  taskId?: number | null
  processId?: number | null
  productId?: number | null
  qty: number
  assigneeEmployeeId?: number | null
  reason?: string | null
  planFinishAt?: string | null
  processes?: ReworkProcess[]
}

/* ------------------------------------------------------------------ 检验 */
export interface InspectionItem {
  seq?: number
  name: string
  standard?: string | null
  method?: string | null
  value?: string | null
  result?: string | null
}

export interface Inspection {
  id: number
  insNo: string
  type: string
  status: string
  woId?: number | null
  woNo?: string | null
  receiptId?: number | null
  receiptNo?: string | null
  processId?: number | null
  processName?: string | null
  productId?: number | null
  productName?: string | null
  batchNo?: string | null
  sampleQty: number
  defectQty: number
  qualifiedQty: number
  result?: string | null
  disposal?: string | null
  dispositionNote?: string | null
  inspectorId?: number | null
  inspectorName?: string | null
  inspectedAt?: string | null
  items?: InspectionItem[]
  attachmentUrls?: string[]
  templateId?: number | null
  voidedAt?: string | null
  voidReason?: string | null
  note?: string | null
  /* ---- AQL 抽样（QM-003）---- */
  lotSize?: number | null
  samplingLevel?: string | null
  aql?: number | null
  sampleSize?: number | null
  ac?: number | null
  re?: number | null
  judgementSource?: string | null
  keyFailed?: boolean
  concessionId?: number | null
  sampling?: {
    lotSize?: string | number | null
    samplingPlanId?: number | null
    samplingLevel?: string | null
    samplingLevelLabel?: string | null
    aql?: string | number | null
    sampleSize?: number | null
    ac?: number | null
    re?: number | null
    judgementSource?: string | null
    keyFailed?: boolean
  } | null
  statusLabel?: string
  resultLabel?: string
  disposalLabel?: string
  typeLabel?: string
}

export interface InspectionPayload {
  type: string
  woId?: number | null
  receiptId?: number | null
  processId?: number | null
  productId?: number | null
  batchNo?: string | null
  sampleQty: number
  defectQty: number
  qualifiedQty: number
  result?: string | null
  disposal?: string | null
  dispositionNote?: string | null
  inspectorId?: number | null
  inspectedAt?: string | null
  items?: InspectionItem[]
  templateId?: number | null
  note?: string | null
  /* ---- AQL 抽样（QM-003）---- */
  useSampling?: boolean
  lotSize?: number | null
  samplingLevel?: string | null
  aql?: number | null
  samplingPlanId?: number | null
  ac?: number | null
  re?: number | null
  judgementSource?: string | null
}

export interface InspectionTemplateItem {
  id?: number
  seq?: number
  itemName: string
  method?: string | null
  standard?: string | null
  minValue?: number | null
  maxValue?: number | null
  isKey?: boolean
}

export interface InspectionTemplate {
  id: number
  code: string
  name: string
  type: string
  productId?: number | null
  productName?: string | null
  processId?: number | null
  processName?: string | null
  sampleRule?: string | null
  status?: string | null
  note?: string | null
  items?: InspectionTemplateItem[]
}

/* ------------------------------------------------------------------ 追溯 */
export interface TraceNode {
  type: string
  nodeType?: string
  typeLabel?: string
  id: number
  code?: string | null
  title: string
  subtitle?: string | null
  qty?: number | null
  defectQty?: number | null
  status?: string | null
  statusLabel?: string | null
  time?: string | null
  ref?: Record<string, unknown> | null
}

export interface TraceCatalogItem {
  type: string
  label: string
  icon: string
  color: string
}

export interface TraceSummary {
  batchNo: string
  productName?: string | null
  goodQty: number
  defectQty: number
  nodeCount: number
  hasInspection: boolean
  hasRework: boolean
  hasShipment: boolean
}

export interface TraceTimeline {
  code: string
  batchNo: string
  direction: string
  degraded: boolean
  degradedReason?: string | null
  nodeTypes: string[]
  catalog: TraceCatalogItem[]
  summary: TraceSummary
  total: number
  nodes: TraceNode[]
  groups: Array<{ date: string; nodes: TraceNode[] }>
}

/* ------------------------------------------------------------------ 设备 */
export interface Device {
  id: number
  code: string
  name: string
  type?: string | null
  model?: string | null
  deptId?: number | null
  deptName?: string | null
  processId?: number | null
  processName?: string | null
  ownerId?: number | null
  ownerName?: string | null
  status: string
  statusLabel?: string
  statusColor?: string
  purchaseDate?: string | null
  maintenanceCycleDays?: number
  nextMaintenanceDate?: string | null
  lastMaintainAt?: string | null
  utilizationMode?: string
  availableHours?: number
  maintenanceDue?: boolean
  maintenanceWarn?: boolean
  daysToMaintenance?: number | null
  utilization?: number
}

export interface DeviceDay {
  date: string
  runMinutes: number
  downMinutes: number
  outputQty: number
  utilization: number
}

export interface DeviceGauge {
  utilization: number
  runMinutes: number
  downMinutes: number
  capacityMinutes: number
}

export interface DeviceUtilization {
  deviceId: number
  mode: string
  dayCount: number
  availableMinutesPerDay: number
  days: DeviceDay[]
  gauge: DeviceGauge
}

export interface DeviceMaintenancePlan {
  id: number
  planNo?: string
  deviceId: number
  deviceCode?: string
  deviceName?: string
  planDate?: string | null
  doneDate?: string | null
  kind?: string | null
  kindLabel?: string
  status: string
  statusLabel?: string
  cycleDays?: number | null
  items?: Array<Record<string, unknown>> | null
  ownerName?: string | null
  executorName?: string | null
  cost?: number | string
  content?: string | null
  note?: string | null
  doneAt?: string | null
  remark?: string | null
}

export interface DeviceCheck {
  id: number
  deviceId: number
  deviceCode?: string
  deviceName?: string
  checkDate?: string | null
  shift?: string | null
  result: string
  items?: Array<{ name: string; result?: string }>
  abnormalDesc?: string | null
  reported?: number
  checkerName?: string | null
  photoUrls?: string[]
}

export interface DeviceOverview extends Device {
  trend: DeviceDay[]
  gauge: DeviceGauge
  recentPlans: DeviceMaintenancePlan[]
  recentChecks: DeviceCheck[]
}

/* ------------------------------------------------------------------ E-SOP */
export interface SopDoc {
  id: number
  code: string
  name: string
  processId?: number | null
  processName?: string | null
  productId?: number | null
  productName?: string | null
  versionNo: string
  content?: string | null
  fileUrl?: string | null
  status: string
  targetType?: string | null
  docType?: string | null
  effectiveDate?: string | null
  expireDate?: string | null
  requiredBeforeReport?: boolean | number
  versionGroup?: string | null
  isCurrent?: boolean
  prevVersionId?: number | null
  expired?: boolean
}

export interface SopResolve {
  found: boolean
  doc: SopDoc | null
  versions: SopDoc[]
  required: boolean
}

/* ------------------------------------------------------------------ 字典 */
export const DEFECT_STATUS: Dict = { OPEN: '待处理', HANDLING: '处理中', CLOSED: '已关闭', VOID: '已作废' }
export const DEFECT_HANDLING: Dict = { REWORK: '返工', SCRAP: '报废', CONCESSION: '让步接收', RETURN: '退货' }
export const DEFECT_SOURCE: Dict = { REPORT: '报工产生', MANUAL: '手工登记', REWORK: '返工产生' }
export const DEFECT_RESPONSIBILITY: Dict = { SELF: '本工序自致', PROCESS: '上工序流入', SUPPLIER: '供应商来料', DESIGN: '设计原因' }

export const REWORK_STATUS: Dict = { PENDING: '待开始', IN_PROGRESS: '返工中', COMPLETED: '已完成', SCRAPPED: '已报废' }
export const INSPECTION_STATUS: Dict = { DRAFT: '草稿', ARCHIVED: '已归档', VOID: '已作废' }
export const INSPECTION_TYPE: Dict = { IQC: '来料检验', IPQC: '过程检验', FQC: '成品检验', OQC: '出货检验' }
export const INSPECTION_RESULT: Dict = { PASS: '合格', FAIL: '不合格', CONCESSION: '让步接收' }
export const INSPECTION_DISPOSAL: Dict = { ACCEPT: '接收', REJECT: '拒收', SORT: '全检挑拣', SCRAP: '报废' }

export const DEVICE_STATUS: Dict = { RUNNING: '运行中', IDLE: '待机', REPAIR: '维修中', DISABLED: '停用' }
export const MAINTENANCE_KIND: Dict = { PREVENTIVE: '预防保养', PREDICTIVE: '预测保养', CALIBRATION: '校准' }
export const PLAN_STATUS: Dict = { PENDING: '待执行', DONE: '已完成', OVERDUE: '已逾期', SKIPPED: '已跳过' }
export const CHECK_RESULT: Dict = { OK: '正常', NG: '异常' }
export const CHECK_SHIFT: Dict = { DAY: '白班', NIGHT: '夜班' }
export const SOP_STATUS: Dict = { ACTIVE: '生效中', DRAFT: '草稿', ARCHIVED: '已归档' }
export const SOP_TARGET: Dict = { PROCESS: '按工序', PRODUCT: '按产品' }

export const TRACE_NODE_TYPES: Array<{ type: string; label: string; color: string }> = [
  { type: 'RECEIPT', label: '采购到货', color: '#2f9e44' },
  { type: 'PICK', label: '领料出库', color: '#1c7ed6' },
  { type: 'REPORT', label: '生产报工', color: '#7048e8' },
  { type: 'INSPECTION', label: '质量检验', color: '#f08c00' },
  { type: 'REWORK', label: '返工处理', color: '#e8590c' },
  { type: 'INBOUND', label: '完工入库', color: '#0c8599' },
  { type: 'SHIPMENT', label: '销售出货', color: '#c2255c' },
]

/** 各类状态的色调映射。 */
export const DEFECT_STATUS_TONE: Record<string, Tone> = {
  OPEN: 'warning', HANDLING: 'running', CLOSED: 'done', VOID: 'neutral',
}
export const REWORK_STATUS_TONE: Record<string, Tone> = {
  PENDING: 'warning', IN_PROGRESS: 'running', COMPLETED: 'done', SCRAPPED: 'delay',
}
export const INSPECTION_STATUS_TONE: Record<string, Tone> = {
  DRAFT: 'idle', ARCHIVED: 'done', VOID: 'neutral',
}
export const INSPECTION_RESULT_TONE: Record<string, Tone> = {
  PASS: 'done', FAIL: 'delay', CONCESSION: 'warning',
}
export const DEVICE_STATUS_TONE: Record<string, Tone> = {
  RUNNING: 'running', IDLE: 'idle', REPAIR: 'delay', DISABLED: 'neutral',
}
export const PLAN_STATUS_TONE: Record<string, Tone> = {
  PENDING: 'idle', DONE: 'done', OVERDUE: 'delay', SKIPPED: 'neutral',
}
export const CHECK_RESULT_TONE: Record<string, Tone> = { OK: 'done', NG: 'delay' }
export const SOP_STATUS_TONE: Record<string, Tone> = {
  ACTIVE: 'done', DRAFT: 'warning', ARCHIVED: 'neutral',
}

export function labelOf(dict: Dict, code?: string | null, fallback = '—'): string {
  if (!code) return fallback
  return dict[code] ?? code
}

/** 追溯节点状态字典（离线 mock 与后端兜底共用） */
export const TRACE_STATUS_LABELS: Dict = {
  DRAFT: '草稿',
  PENDING_AUDIT: '待审核',
  PENDING: '待审核',
  AUDITED: '已审核',
  APPROVED: '已审核',
  REJECTED: '已驳回',
  CANCELLED: '已取消',
  CLOSED: '已关闭',
  PARTIALLY_EXECUTED: '部分执行',
  DONE: '已完成',
  COMPLETED: '已完成',
  ACTIVE: '启用',
  ARCHIVED: '已归档',
  VOID: '已作废',
  IN_PROGRESS: '返工中',
  SCRAPPED: '已报废',
  PASS: '合格',
  FAIL: '不合格',
  CONCESSION: '让步接收',
  PICK: '领料出库',
  WORK_ORDER_IN: '完工入库',
}

export function traceStatusLabel(status?: string | null): string {
  if (!status) return ''
  return TRACE_STATUS_LABELS[status] ?? status
}

export function toOptions(dict: Dict): Array<{ label: string; value: string }> {
  return Object.entries(dict).map(([value, label]) => ({ label, value }))
}
