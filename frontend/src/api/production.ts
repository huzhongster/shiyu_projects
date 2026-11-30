import service from '@/utils/request'
import { unwrapData } from '@/utils/payload'

/**
 * 生产计划达成 + 停机智能分析接口层（`/api/v1/plan/*`、`/api/v1/downtime/*`）。
 *
 * ## 这一层**不做任何推导**
 *
 * 后端把「算不出来」当成结论返回：`gapComparable=false` 时 `gapQty` 就是
 * `null`，`gates[].status='blocked'` 的指标 `value` 恒为 `null`。本模块的
 * 职责是如实转述，不允许：
 *
 * - 用 `planQty` 减 `actualPacks` 自己补出 `gapQty`（`plan_basis=takt` 下
 *   四站定额相同，分摊出来是两个一样的数字，差额没有业务含义）；
 * - 用 `capacityLoss.downtimePacks` 顶替 `split.downtime`（前者是「秒 ÷ 节拍」
 *   的折算产能，后者是欠产的按比例归集，两者口径不同，后端明确说「不做对账」）；
 * - 把 `unplannedSeconds` 与 `mergedUnplannedSeconds` 混用（前者逐条累加供
 *   Pareto 归因，后者是区间并集，与 OEE 页对齐）。
 *
 * ## `meta` 单独返回
 *
 * 板级接口的信封是 `{code, message, data, meta}`，`data` 里也抄了一份
 * `anchor`/`window`，但**只有 `meta.anchor.is_stale` 是路由层算的**（服务里
 * 那份在 `data.anchor` 上，两者一致，取 `meta` 更省心）。因此板级接口统一
 * 返回 `{ data, meta }`，列表接口直接返回数组。
 *
 * 接口文档见 `api_docs/` 与 `docs/api-reference.md`。
 */

// ==================== 公共壳 ====================

/** 统计窗口。`label` 已由后端格式化好（`2026-10-26 22:43 → 2026-11-25 22:43`）。 */
export interface ProdWindow {
  start: string
  stop: string
  seconds: number
  days: number
  hours: number
  label: string
  defaultDays: number
}

/**
 * 数据锚点。
 *
 * 演示库是**冻结**的（最新业务时间停在 2026-11-25），所以 `anchor=auto` 会把
 * 窗口整体平移到数据末尾。`is_stale=true` 表示「库里的最新数据比库时钟落后
 * 超过阈值」—— 这时页面顶部必须给出提示，否则用户会以为看到的是实时数据。
 */
export interface ProdAnchor {
  at: string
  source: 'auto' | 'now' | string
  db_now: string
  latest_data_at: string
  lag_seconds: number
  lag_text: string
  is_stale: boolean
}

/** 某个片段查询失败时的降级记录（页面据此显示「部分数据不可用」）。 */
export interface DegradedItem {
  section: string
  code?: number | string
  message: string
  hint?: string
}

/** 数据就绪度门禁：`blocked` 的项**不显示数值**，只显示缺什么、怎么解锁。 */
export interface GateItem {
  id: string
  name: string
  status: 'ready' | 'partial' | 'blocked'
  statusText: string
  source: string
  sourceText: string
  /** 实测值。`partial` / `blocked` 下恒为 `null`。 */
  value: number | null
  /** 代理值。只能显示为「推断」，不能当实测值。 */
  proxyValue: number | null
  formula: string
  needs: string
  have: string[]
  missing: string[]
  unlock: string[]
  caveats?: string[]
}

/** 口径说明条目（`label` + `formula` + `source`，前端只做展示）。 */
export interface CaliberItem {
  key: string
  label: string
  formula: string
  source: string
  note?: string
}

/** 板级信封的 `meta`。 */
export interface ProdMeta {
  anchor?: ProdAnchor
  window?: ProdWindow
  scope?: Record<string, any>
  cache_seconds?: number
  source?: string
  page?: number
  size?: number
  total?: number
}

/** 板级接口的返回：业务体 + 信封 meta。 */
export interface ProdEnvelope<T> {
  data: T
  meta: ProdMeta
}

/** 分页接口的返回。 */
export interface ProdPage<T> {
  items: T[]
  meta: ProdMeta
}

/** 查询参数基类。`anchor='auto'` 表示窗口贴住数据末尾。 */
export interface ProdQuery {
  start?: string
  stop?: string
  /** 相对窗口，如 `-1d` / `-7d` / `-15d` / `-30d`；与 start 互斥。 */
  window?: string
  station?: string
  anchor?: 'auto' | 'now'
  bust?: boolean
}

// ==================== 生产计划达成 ====================

export type PlanBasis = 'wo' | 'takt'

export interface PlanAttainment {
  value: number | null
  /** 主 KPI 口径：当前为 Pack（OrderType=4）。 */
  scope?: string
  /** 已生产数：优先取 Factory_WorkOrder.ProducedQty。 */
  producedQty: number
  /** Pack 良品下线数；模组/电芯工单为 null（对应 MES 表没有良品判定）。 */
  goodQty: number | null
  requiredQty: number
  /** Pack NG 数；模组/电芯工单为 null。 */
  ngQty: number | null
  /** 有良品判定的工单数（当前仅 OrderType=4 的 Pack）。 */
  qualityOrderCount: number
  orderCount: number
  text: string
}

export interface PlanProgress {
  orderCode: string
  qtyProgress: number | null
  timeProgress: number | null
  producedQty: number
  goodQty: number | null
  requiredQty: number
  healthy: boolean
}

export interface PlanShortfall {
  value: number
  unit: string
  scope?: string
  orderCount: number
}

export interface PlanOnTimeClose {
  value: number | null
  onTime: number
  due: number
  avgOverdueMinutes: number | null
  text: string
}

export interface PlanTakt {
  lineSeconds: number | null
  theorySeconds: number | null
  attainment: number | null
  requiredSeconds: number | null
  text: string
}

export interface PlanKpis {
  attainment: PlanAttainment
  progress: PlanProgress
  shortfall: PlanShortfall
  onTimeClose: PlanOnTimeClose
  takt: PlanTakt
}

/** 生产日（08:00 → 次日 08:00，不是自然日）。 */
export interface PlanTrendPoint {
  day: string
  requiredQty: number
  /** 当日已生产数（各工单 ProducedQty 按 PlanStart 生产日归集）。 */
  producedQty: number
  /** Pack 良品数；模组/电芯日没有良品判定。 */
  goodQty: number
  ngQty: number
  attainment: number | null
  shortfallQty: number
  unplannedSec: number
  plannedSec: number
}

export interface PlanStation {
  station: string
  stationName: string
  /** 派生计划量：库里只有工单级 `RequiredQty`，工位级是推论。 */
  planQty: number | null
  planDerived: boolean
  planBasis: PlanBasis
  /** 分摊公式的原文，页面必须显示。 */
  planFormula: string
  /** `false` 时 `gapQty` 恒为 `null`，页面必须显示 `—`。 */
  gapComparable: boolean
  quotaSeconds: number | null
  quotaShare: number | null
  processCount: number
  actualPacks: number
  procPacks: number
  /** 只对齐 `[PlanStart, PlanEnd)`，不是「时间窗内产量」。 */
  gapQty: number | null
  loadVariance: number | null
  procRows: number
  ngRows: number
  ngRate: number | null
  runSeconds: number
  runText: string
  idleRatio: number | null
  idleText: string | null
  taktSeconds: number | null
  taktTheory: number | null
  taktAttainment: number | null
  packsIn: number
  packsOut: number
  crossPassRate: number | null
  flowPassRate: number | null
  flowNextPacks: number
  unplannedDownSec: number
  plannedDownSec: number
  downEvents: number
  firstAt: string | null
  lastAt: string | null
}

export interface PlanBottleneck {
  station: string
  stationName: string
  taktSeconds: number | null
  fastestStation: string
  fastestStationName: string
  fastestTaktSeconds: number | null
  imbalance: number | null
  lossEstimatePacks: number | null
  chain: string[]
  note: string
}

export type RiskLevel = 'high' | 'mid' | 'low' | 'unknown' | 'overdue' | 'onTime' | 'done'

/** 未到期（`open`）= 确定性外推；已到期（`closed`）= 实际收尾判定。 */
export interface PlanRiskItem {
  orderCode: string
  phase: 'open' | 'closed'
  planEnd: string
  requiredQty: number
  producedQty?: number
  productionQty?: number
  productionSource?: string
  goodQty: number | null
  qualityKnown?: boolean
  remainingQty: number
  ratePerHour: number | null
  projectedEnd: string | null
  actualEnd?: string | null
  delayMinutes: number | null
  level: RiskLevel
  reason: string
}

/**
 * 已逾期列表的行（`risk.overdue`）。
 *
 * 注意它**不是** `PlanRiskItem`：后端逾期表没有 `level`、`reason`。
 * 早期版本把它当成 `PlanRiskItem[]` 声明，模板取 `row.level` 会拿到
 * `undefined`，再送进 `LEVEL_META[...]` 就是一次运行时崩溃。
 */
export interface PlanOverdueItem {
  orderCode: string
  planStart?: string | null
  planEnd: string
  actualEnd: string | null
  overdueMinutes: number | null
  requiredQty?: number
  producedQty?: number
  productionQty?: number
  productionSource?: string
  goodQty?: number | null
  qualityKnown?: boolean
  remainingQty: number
}

export interface PlanRiskBlock {
  counts: {
    high: number
    mid: number
    low: number
    overdue: number
    onTime: number
    done: number
    unknown: number
  }
  openCount: number
  items: PlanRiskItem[]
  overdue: PlanOverdueItem[]
  model: string
  caveats: string[]
}

/**
 * 工单行内嵌的风险摘要（`orders[].risk`）。
 *
 * 它**比 `PlanRiskItem` 少字段**：只有 `level / phase / reason / actualEnd /
 * delayMinutes / remainingQty / ratePerHour`，没有 `planEnd`、`orderCode`、
 * `goodQty`、`requiredQty`。所以不能把 `orders[].risk` 声明成 `PlanRiskItem`。
 */
export interface PlanOrderRisk {
  level: RiskLevel
  phase: 'open' | 'closed'
  reason: string
  actualEnd?: string | null
  delayMinutes?: number | null
  remainingQty?: number
  ratePerHour?: number | null
}

export interface PlanOrder {
  orderCode: string
  /** 1=电芯 / 2=模组 1P19S / 3=模组 1P14S / 4=Pack */
  orderType: number
  orderTypeLabel: string
  customerPartNo: string
  planStart: string
  planEnd: string
  requiredQty: number
  /** ERP 回写的已生产数。 */
  producedQty: number
  /** 对应 MES 源表的记录数（用于对账）。 */
  mesQty: number
  /** 计划达成实际使用的数量：ProducedQty；ERP 为 0 时回退 mesQty。 */
  productionQty: number
  productionSource: 'erp' | 'pack_info' | 'module_info' | 'cell_incoming' | string
  productionSourceLabel: string
  /** 只有 Pack 工单有 MES 良品/NG 判定。 */
  qualityKnown: boolean
  qtyMismatch: boolean
  goodQty: number | null
  ngQty: number | null
  shortfallQty: number
  attainment: number | null
  qtyProgress: number | null
  timeProgress: number | null
  actualStart: string | null
  actualEnd: string | null
  overdueMinutes: number | null
  onTime: boolean
  orderStatus: string
  planner: string
  stationPacks: Record<string, number>
  bottleneckTakt: number | null
  risk: PlanOrderRisk | null
}

export interface PlanSplit {
  total: number
  /** false = 报警源为空，三项无法归集；此时 downtime/scrap/material 为 null。 */
  available?: boolean
  downtime: number | null
  scrap: number | null
  material: number | null
  basis: {
    downtimeSeconds: number
    scrapPacks: number
    scrapSeconds: number
    materialSeconds: number
  }
  /** 「按权重比例归集，三项之和严格等于欠产总量；不是因果归因。」 */
  method: string
  reconcile: string
}

export interface PlanCapacityLoss {
  downtimePacks: number | null
  scrapPacks: number
  totalPacks: number | null
  taktSeconds: number | null
  note: string
}

export interface PlanScope {
  station: string
  stationName: string
  planBasis: PlanBasis
  parts: string[]
  productiveSeconds: number
  productiveText: string
  dayCount: number
  workMinutesPerDay: number
  orderCount: number
  woPacks: Record<string, number>
  flowNext: Record<string, number>
}

export interface PlanCaliber {
  stationNaming?: {
    source: string
    /** 库内名 vs 方案文档名。字段名就是 `db` / `doc`，不是 `dbName`。 */
    differs: Array<{ code: string; db: string; doc: string }>
    note: string
    names: Record<string, string>
  }
  items: CaliberItem[]
  planBasis: Record<string, string>
  productiveWindow: string
  shiftDefinition: Record<string, any>
}

export interface PlanBoard {
  anchor: ProdAnchor
  window: ProdWindow
  scope: PlanScope
  caliber: PlanCaliber
  gates: GateItem[]
  caveats: string[]
  degraded: DegradedItem[]
  kpis: PlanKpis
  trend: PlanTrendPoint[]
  stations: PlanStation[]
  bottleneck: PlanBottleneck
  risk: PlanRiskBlock
  orders: PlanOrder[]
  split: PlanSplit
  capacityLoss: PlanCapacityLoss
  cache?: Record<string, any>
}

// ==================== 停机智能分析 ====================

export type DowntimeKind = 'planned' | 'unplanned'
export type Severity = 'critical' | 'high' | 'mid' | 'low' | 'unknown'

export interface DtKpis {
  unplannedSeconds: number
  unplannedText: string
  unplannedEvents: number
  plannedSeconds: number
  plannedText: string
  plannedEvents: number
  totalSeconds: number
  totalText: string
  totalEvents: number
  /** 区间并集（与 OEE 页对齐），**不是** `unplannedSeconds` 的另一写法。 */
  mergedSeconds: number
  mergedText: string
  mergedUnplannedSeconds: number
  mergedUnplannedText: string
  mergedUnplannedShare: number | null
  overlapSeconds: number
  overlapShare: number | null
  unplannedShare: number | null
  plannedShare: number | null
  shareOfWindow: number | null
  runSeconds: number
  runText: string
  productiveSeconds: number
  productiveText: string
  taktSeconds: number
  /** 「秒 ÷ 节拍」的折算值，不等于真实少产。 */
  lossPacks: number
  mttrSeconds: number | null
  mttrText: string
  mttrMedianSeconds: number | null
  mttrMedianText: string
  mtbfSeconds: number | null
  mtbfText: string
  mtbfHours: number | null
  eventsPerDay: number
  unplannedPerDayText: string
  callCount: number
  callPerKPack: number | null
  callAlignedRate: number | null
  dayCount: number
}

export interface DtBucket {
  key: 'long' | 'mid' | 'short' | 'micro'
  name: string
  count: number
  sec: number
  secText: string
  share: number
}

/** Pareto 行。`share` 是占总停机秒数的比例，`cumulative` 已累计。 */
export interface DtParetoRow {
  key: string
  name: string
  events: number
  sec: number
  secText: string
  share: number
  cumulative: number
}

export interface DtPareto {
  byCode: DtParetoRow[]
  byGroup: DtParetoRow[]
  byStation: DtParetoRow[]
  byHour: DtParetoRow[]
  byKind: DtParetoRow[]
  bySeverity: DtParetoRow[]
}

export interface DtStation {
  station: string
  stationName: string
  events: number
  unplannedEvents: number
  plannedEvents: number
  sec: number
  secText: string
  mergedSec: number
  unplannedSec: number
  unplannedText: string
  plannedSec: number
  plannedText: string
  share: number
  shareOfWindow: number | null
  perDaySec: number
  mttrSeconds: number | null
  mttrText: string
  taktSeconds: number | null
  lossPacks: number | null
  topCode: string
  topCodeName: string
  topCodeSec: number
  topCodeShare: number | null
  empty: boolean
}

/** 重复故障：同工位同码 ≥3 次且平均间隔 ≤72 h。**没有 `stationName`。** */
export interface DtRepeatItem {
  station: string
  code: string
  name: string
  group: string
  groupName: string
  severity: Severity
  severityText: string
  count: number
  sec: number
  secText: string
  avgGapHours: number
  minGapHours: number
  firstAt: string
  lastAt: string
  rule: string
}

export interface DtRepeat {
  items: DtRepeatItem[]
  count: number
  rule: string
}

/** 停机事件（`/downtime/events` 与 `eventsPreview` 同形）。 */
export interface DtEvent {
  startAt: string
  endAt: string
  station: string
  code: string
  name: string
  group: string
  groupName: string
  planned: boolean
  kind: DowntimeKind
  severity: Severity
  severityText: string
  bucket: string
  bucketName: string
  sec: number
  secText: string
  rawSec: number
  prodDay: string
  hour: number
}

export interface DtTrendPoint {
  date: string
  events: number
  unplannedSec: number
  unplannedText: string
  plannedSec: number
  plannedText: string
}

/** 声明式口径（`conf/downtime_classification.json`），页面必须原样展示免责。 */
export interface DtClassification {
  source: string
  version: number
  plannedCodes: string[]
  planned: Array<{ code: string; name: string; reason: string; owner: string }>
  disclaimer: string
  measured: string
  unplannedHint: string
  notes: string[]
}

export interface DtScope {
  station: string
  stationName: string
  parts: string[]
  eventCount: number
  unplannedEvents: number
  plannedEvents: number
  productiveSeconds: number
  productiveText: string
  dayCount: number
  callCount: number
}

export interface DtDataSources {
  alarmTable: string
  /** 整表行数，不受时间窗影响；0 表示报警事件源为空。 */
  alarmRows: number
  callTable: string
  /** 整表行数，不受时间窗影响。 */
  callRows: number
  available: boolean
  note?: string
}

export interface DtBoard {
  anchor: ProdAnchor
  window: ProdWindow
  scope: DtScope
  dataSources?: DtDataSources
  kpis: DtKpis
  classification: DtClassification
  buckets: DtBucket[]
  pareto: DtPareto
  stations: DtStation[]
  repeat: DtRepeat
  trend: DtTrendPoint[]
  eventsPreview: DtEvent[]
  caliber: { classification: DtClassification; items: CaliberItem[] }
  gates: GateItem[]
  caveats: string[]
  degraded: DegradedItem[]
  cache?: Record<string, any>
}

// ==================== 改善建议 ====================

export type AdviceStatus = 'new' | 'accepted' | 'doing' | 'done' | 'rejected'

export interface AdviceItem {
  /** 确定性 id：`{rule}:{station|*}:{code|key|*}`。 */
  id: string
  rule: string
  title: string
  detail: string
  severity: Severity
  severityText: string
  priority: number
  station: string
  stationName: string
  code: string
  codeName: string
  metric: { label: string; value: number; text: string }
  evidence: Array<{ label: string; value: string }>
  actions: string[]
  expected: {
    basis: string
    savedSec: number
    savedText: string
    savedPacks: number
    note: string
  }
  owner: string
  status: AdviceStatus
  statusText: string
  note: string
  updatedAt: string
  /** 是否已在 `conf/improvement_advices.json` 里被人工处理过。 */
  tracked: boolean
}

export interface AdviceSummary {
  count: number
  bySeverity: Record<Severity, number>
  byStatus: Record<AdviceStatus, number>
  trackedCount: number
  /** 情景测算值，**不能相加**（多条建议可能指向同一段停机）。 */
  potentialSavedSec: number
  potentialSavedText: string
  potentialSavedPacks: number
  nettedNote: string
}

export interface AdviceStore {
  revision: number
  updatedAt: string
  tracked: number
  counts: Record<AdviceStatus, number>
  countsText: Record<string, number>
  path: string
}

export interface AdviceCaliber {
  rules: Array<{ id: string; name: string; trigger: string; saveRatio: number }>
  note: string
}

export interface AdviceBoard {
  anchor: ProdAnchor
  window: ProdWindow
  scope: {
    station: string
    anchorMode: string
    taktSeconds: number | null
    adviceCount: number
  }
  items: AdviceItem[]
  summary: AdviceSummary
  store: AdviceStore
  caliber: AdviceCaliber
  caveats: string[]
  degraded: DegradedItem[]
}

/** 状态流转的返回（`/status` 与 `/review` 同形）。 */
export interface AdviceMutation {
  id: string
  title: string
  status: AdviceStatus
  statusText: string
  owner: string
  note: string
  updatedAt: string
  changed: boolean
  revision: number
}

/** 账本历史条目。 */
export interface AdviceHistoryItem {
  at: string
  by: string
  id: string
  title: string
  before: { status: string; note?: string }
  after: { status: string; note?: string }
  revision: number
}

// ==================== 内部工具 ====================

/** 丢掉空串 / null / undefined，避免后端把 `station=` 当成筛选条件。 */
const clean = (params: Record<string, any> = {}): Record<string, any> => {
  const out: Record<string, any> = {}
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value
  })
  return out
}

/** 板级接口：取 `data` + `meta`。 */
const callBoard = async <T>(url: string, params: Record<string, any>): Promise<ProdEnvelope<T>> => {
  const body: any = await service.get<any, any>(url, { params: clean(params) })
  return {
    data: unwrapData<T>(body, {} as T),
    meta: (body?.meta || {}) as ProdMeta,
  }
}

/** 列表接口：`envelope.ok_page` 把数组放在 `data` 里，分页信息在 `meta`。 */
const callPage = async <T>(url: string, params: Record<string, any>): Promise<ProdPage<T>> => {
  const body: any = await service.get<any, any>(url, { params: clean(params) })
  const data = body?.data
  return {
    items: Array.isArray(data) ? (data as T[]) : [],
    meta: (body?.meta || {}) as ProdMeta,
  }
}

// ==================== 接口 ====================

/** 计划达成总板。`parts` 可裁剪（默认全量）。 */
export const getPlanBoard = async (
  params: ProdQuery & { plan_basis?: PlanBasis; parts?: string } = {},
): Promise<ProdEnvelope<PlanBoard>> => callBoard<PlanBoard>('/api/v1/plan/board', params)

/** 工单列表（服务端分页，`size` 上限 500）。 */
export const getPlanOrders = async (
  params: ProdQuery & { page?: number; size?: number } = {},
): Promise<ProdPage<PlanOrder>> => callPage<PlanOrder>('/api/v1/plan/orders', params)

/** 口径字典（静态，不查库）。 */
export const getPlanCaliber = async (): Promise<PlanCaliber> => unwrapData<PlanCaliber>(
  await service.get<any, any>('/api/v1/plan/caliber'),
  {} as PlanCaliber,
)

/** 停机分析总板。 */
export const getDowntimeBoard = async (
  params: ProdQuery & { parts?: string } = {},
): Promise<ProdEnvelope<DtBoard>> => callBoard<DtBoard>('/api/v1/downtime/board', params)

/** 停机事件明细（服务端分页 + 过滤）。 */
export const getDowntimeEvents = async (
  params: ProdQuery & {
    group?: string
    code?: string
    kind?: DowntimeKind
    severity?: Severity
    page?: number
    size?: number
  } = {},
): Promise<ProdPage<DtEvent>> => callPage<DtEvent>('/api/v1/downtime/events', params)

/** 改善建议（8 条固定规则现算 + 账本状态合并）。 */
export const getAdviceBoard = async (params: ProdQuery = {}): Promise<ProdEnvelope<AdviceBoard>> =>
  callBoard<AdviceBoard>('/api/v1/downtime/advice', params)

/** 状态流转历史。 */
export const getAdviceHistory = async (
  params: { advice_id?: string; limit?: number } = {},
): Promise<ProdPage<AdviceHistoryItem>> =>
  callPage<AdviceHistoryItem>('/api/v1/downtime/advice/history', params)

/**
 * 改建议状态。
 *
 * 非法跳转会由后端返回 `40001`（`error.hint` 列出允许的下一状态），本层不
 * 做前置判断 —— 前端算一份、后端算一份，两边不一致时以后端为准更安全。
 */
export const updateAdviceStatus = async (
  adviceId: string,
  payload: { status: AdviceStatus; note?: string; owner?: string; actor?: string; title?: string },
): Promise<AdviceMutation> => unwrapData<AdviceMutation>(
  await service.post<any, any>(
    `/api/v1/downtime/advice/${encodeURIComponent(adviceId)}/status`,
    clean(payload),
  ),
  {} as AdviceMutation,
)

/** 提交评审结论（状态可不改，只写结论 / 责任人）。 */
export const reviewAdvice = async (
  adviceId: string,
  payload: { status: AdviceStatus; note?: string; owner?: string; actor?: string; title?: string },
): Promise<AdviceMutation> => unwrapData<AdviceMutation>(
  await service.post<any, any>(
    `/api/v1/downtime/advice/${encodeURIComponent(adviceId)}/review`,
    clean(payload),
  ),
  {} as AdviceMutation,
)
