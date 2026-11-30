import service from '@/utils/request'
import { unwrapData } from '@/utils/payload'

/**
 * OEE 与停机接口层（`/api/oee/*`，共 7 个 GET）。
 *
 * 重要：这组接口**会返回 OEE 整值，但可能是代理值**。
 * - 报警表可用时，可用率是实测停机；
 * - 报警表为空时，可用率来自工序间隔推断，`oee.proxy=true`；
 * - 性能率原始值 >100% 时会截断为 100%，并写进 `proxyReason`。
 *
 * 因此本模块的职责是**如实转述**，不允许做下面这些事：
 *
 * - 用 `elements[].proxyValue` 乘出 `oee.value`；
 * - 用 `impact.lostCycles`（按中位循环时间折算的损失模次）反推性能率；
 * - 用中位循环时间 94.387 s 冒充 `takt_time_s` 去算节拍达成率；
 * - 把 `source === 'inferred'` 的停机写成「设备故障」。
 *
 * 接口文档见 `api_docs/oee_api.md`。
 */

// ==================== 类型 ====================

/** 三要素状态：`ready` 实测 / `partial` 部分就绪（多为代理）/ `blocked` 阻塞。 */
export type OeeElementStatus = 'ready' | 'partial' | 'blocked'

/** 数据来源。`proxy` 表示代理推断，`none` 表示完全没数据源。 */
export type OeeSourceKind = 'measured' | 'proxy' | 'none' | 'inferred' | 'mes' | string

/** 三要素之一。 */
export interface OeeElement {
  /** `oee.availability` / `oee.performance` / `oee.quality` */
  id: string
  name: string
  status: OeeElementStatus
  statusText: string
  source: OeeSourceKind
  sourceText: string
  /** 实测值；`partial` / `blocked` 下恒为 `null`（不要拿 proxyValue 顶替）。 */
  value: number | null
  /** 代理值（当前只有可用率有）。只能显示为「推断」，不能当实测值。 */
  proxyValue: number | null
  formula: string
  needs: string
  have: string[]
  missing: string[]
  unlock: string[]
  caveats?: string[]
  note?: string
}

/** 整值门禁。`allowed=false` 时前端不得渲染任何 OEE 百分比。 */
export interface OeeGate {
  value: number | null
  text: string
  allowed: boolean
  proxy?: boolean
  proxyReason?: string
  reason: string
  elementsReady: number
  elementsMeasured: number
  elementsProxied?: number
  elementsTotal: number
  blockers: Array<string | Record<string, unknown>>
}

/** 可用率的循环时间代理。分母是「首个到末个有效读数」的跨度，不是 24 h。 */
export interface OeeAvailability {
  value: number | null
  runSec: number
  downSec: number
  windowSec: number
  expr: string
  source: string
  confidence: string
  note: string
}

/** 六大损失中的一项。`quantified` 能不能算出量，`attributed` 知不知道原因。 */
export interface OeeLossNode {
  no: number
  code: string
  name: string
  element: string
  elementName: string
  quantified: boolean
  attributed: boolean
  sec: number | null
  hours: number | null
  text: string | null
  count: number | null
  reason: string | null
}

/** 按要素分组后的损失结构。 */
export interface OeeLossGroup {
  element: string
  name: string
  sec: number
  hours: number
  text: string
  nodes: OeeLossNode[]
}

/** 六大损失总表。 */
export interface OeeLossTree {
  ok: boolean
  nodes: OeeLossNode[]
  groups: OeeLossGroup[]
  quantifiedCount: number
  attributedCount: number
  quantifiedHours: number | null
  coverage: number | null
  source: string
  caveat: string
}

/** 停机分档（长停/中停/短停/瞬时停）。 */
export interface OeeDowntimeBucket {
  code: string
  label: string
  count: number
  sec: number
}

/** 停机分班次。 */
export interface OeeDowntimeShift {
  shift: string
  label: string
  count: number
  sec: number
}

/** 停机分档明细（`impact.byBucket` 带损失模次折算）。 */
export interface OeeImpactBucket extends OeeDowntimeBucket {
  lostCycles?: number
}

/** 停机事件。时刻字段后端已格式化为 `MM-DD HH:MM:SS`。 */
export interface OeeDowntimeEvent {
  seq: number
  startMs: number
  endMs: number
  start: string
  end: string
  /** 原始读数间隔（含一个正常循环）。 */
  readSec: number
  /** 扣掉正常循环后的净停机秒数 —— 统计口径用的是这个。 */
  idleSec: number
  idleText: string
  ratioToMedian: number
  samples: number
  bucket: string
  bucketLabel: string
  loss: string
  /** 是否进入 MTBF 统计（长停 + 中停）。 */
  counted: boolean
  bucketCounts: boolean
  shift: string
  shiftSplit: Array<{ shift: string; sec: number }>
  reasonCode: string | null
  reasonLabel: string
  source: string
  confidence: string
  note: string
}

/** 停机汇总。 */
export interface OeeDowntimeTotals {
  count: number
  allCount: number
  seconds: number
  hours: number
  text: string
  byBucket: OeeDowntimeBucket[]
  byShift: OeeDowntimeShift[]
}

/** 数据质量说明（去重前后的对比就在这里）。 */
export interface OeeDowntimeQuality {
  rawCount: number
  droppedZero: number
  belowFloor: number
  dedupedFrom: number
  cappedByRatio: number
  windowSec: number
  ratioNote: string
}

/** 各数据源可用性。 */
export interface OeeDowntimeSourceState {
  available: boolean
  rows?: number
  label: string
  confidence?: string
  status?: string
  reason?: string
  caveat?: string
  bias?: string
}

/** MTBF / MTTR。分母是有效读数窗口，不是 24 h。 */
export interface OeeMtbf {
  ok: boolean
  /** 只统计 `counted=true` 的分档（长停 + 中停）。 */
  count: number
  downSec: number
  runSec: number
  windowSec: number
  mtbfSec: number
  mttrSec: number
  mtbfHours: number
  mttrMin: number
  source: string
  confidence: string
  device?: string | null
}

/** 停机影响（损失模次按循环基准折算，**不是产量计数**）。 */
export interface OeeImpact {
  basis: string
  /** 基准的中文说明：中位循环 / 30天P5节拍 / 配置节拍 */
  basisLabel?: string
  basisSec: number
  downSec: number
  lostCycles: number
  byBucket: OeeImpactBucket[]
}

/** 停机事件清单。 */
export interface OeeDowntimeEvents {
  source: string
  sourceRequested: string
  sourceFallback: string | null
  device: string | null
  deviceName?: string | null
  param: string | null
  medianCycleSec: number | null
  events: OeeDowntimeEvent[]
  totals: OeeDowntimeTotals
  quality: OeeDowntimeQuality
  prepare: Record<string, unknown>
  sources: Record<string, OeeDowntimeSourceState>
  truncated?: boolean
  note?: string
}

/** 停机总览。 */
export interface OeeDowntimeSummary extends Omit<OeeDowntimeEvents, 'events'> {
  mtbf: OeeMtbf
  impact: OeeImpact
  lossTree: OeeLossTree
}

/** 统计窗口。 */
export interface OeeWindow {
  start: string
  stop: string
  windowSec: number
  hours: number
}

/** `/api/oee/readiness` 的返回。 */
export interface OeeReadiness {
  oee: OeeGate
  elements: OeeElement[]
  availability: OeeAvailability
  lossTree: OeeLossTree
  downtime: Pick<OeeDowntimeEvents, 'source' | 'device' | 'param' | 'totals' | 'quality' | 'sources'> & {
    events?: OeeDowntimeEvent[]
    medianCycleSec?: number | null
    /** 取数失败时后端会塞一个占位符（正常不会再出现，服务层已改成 404）。 */
    error?: string
  }
  window: OeeWindow
  device: string | null
  source: string
  caveats: string[]
  staleWarning: string | null
}

/** 解锁清单里的一行。 */
export interface OeeUnlockElement {
  id: string
  name: string
  status: OeeElementStatus
  need?: string
  missing?: string[]
  unlock?: string[]
  [key: string]: unknown
}

/** `/api/oee/unlock` 的返回。 */
export interface OeeUnlock {
  oeeAllowed: boolean
  reason: string
  elements: OeeUnlockElement[]
  order: unknown[]
  orderNote: string
  note: string
}

/** 缺口矩阵里的一条采集项。 */
export interface OeeGapRequirement {
  no: number
  cat: string
  sub: string
  name: string
  pri: string
  status: string
  readiness: string
  severity: string
  reason: string
  action: string
  freq?: string
  channel?: string
}

/** `/api/oee/gap` 的返回。 */
export interface OeeGap {
  kpi: {
    id: string
    label: string
    status: string
    source: string
    integer_output_allowed: boolean
    integer_output_reason: string
  }
  /** 还缺的采集项。 */
  requirements: OeeGapRequirement[]
  /** 已满足的采集项（要让用户看到「还差多少」，两者都要展示）。 */
  satisfied: Array<{ no: number; name: string; status: string }>
  unlock: unknown[]
  blocking_components: Record<string, unknown>
}

/** 各接口共用的查询参数。 */
export interface OeeQuery {
  /** 设备号。缺省时后端按数据量自动选（当前即 SP-YZ-JQ0443）。 */
  device?: string
  /** ISO8601 或 `YYYY-MM-DD`；传 `YYYY-MM-DD` 时 stop 会补成当天 23:59:59。 */
  start?: string
  stop?: string
}

// ==================== 工具 ====================

/** 去掉 `undefined` / `null` / 空串参数，避免后端把 `device=''` 当成未知设备。 */
const clean = (params: object): Record<string, unknown> => {
  const out: Record<string, unknown> = {}
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value
  })
  return out
}

/**
 * 百分比文案。**只接受已确认是「比率」的字段**（`availability.value`、`proxyValue`），
 * 不接受任何推导出来的整值。
 */
export const ratioText = (ratio: number | null | undefined, digits = 1): string => (
  typeof ratio === 'number' && Number.isFinite(ratio)
    ? `${(ratio * 100).toFixed(digits)} %`
    : '—'
)

/** 秒 → 人类可读时长。 */
export const durationText = (sec: number | null | undefined): string => {
  if (typeof sec !== 'number' || !Number.isFinite(sec)) return '—'
  if (sec < 60) return `${sec.toFixed(0)} s`
  if (sec < 3600) return `${(sec / 60).toFixed(1)} min`
  return `${(sec / 3600).toFixed(2)} h`
}

/** 三要素状态的展示色（与 `element-plus` 语义色对齐）。 */
export const ELEMENT_STATUS_TYPE: Record<OeeElementStatus, 'success' | 'warning' | 'danger'> = {
  ready: 'success',
  partial: 'warning',
  blocked: 'danger',
}

// ==================== 接口 ====================

/** 三要素就绪度 + 整值门禁 + 六大损失 + 统计窗口。 */
export const getOeeReadiness = async (
  params: OeeQuery & { with_proxy?: boolean } = {},
): Promise<OeeReadiness> => unwrapData<OeeReadiness>(
  await service.get<any, any>('/api/oee/readiness', { params: clean(params) }),
)

/** 六大损失结构。`takt` 缺省读配置（当前为 null）。 */
export const getOeeLossTree = async (
  params: OeeQuery & { takt?: number } = {},
): Promise<OeeLossTree> => unwrapData<OeeLossTree>(
  await service.get<any, any>('/api/oee/loss-tree', { params: clean(params) }),
)

/** 「补到哪些数据就能出整值」的清单。 */
export const getOeeUnlock = async (): Promise<OeeUnlock> => unwrapData<OeeUnlock>(
  await service.get<any, any>('/api/oee/unlock'),
)

/** 停机事件清单（当前 23 次 / 14,777 s，`source` 恒为 inferred）。 */
export const getDowntimeEvents = async (
  params: OeeQuery & { source?: string } = {},
): Promise<OeeDowntimeEvents> => unwrapData<OeeDowntimeEvents>(
  await service.get<any, any>('/api/oee/downtime/events', { params: clean(params) }),
)

/** 停机总览：事件 + 分档分班次 + MTBF/MTTR + 损失影响 + 六大损失映射。 */
export const getDowntimeSummary = async (
  params: OeeQuery & { source?: string; takt?: number } = {},
): Promise<OeeDowntimeSummary> => unwrapData<OeeDowntimeSummary>(
  await service.get<any, any>('/api/oee/downtime/summary', { params: clean(params) }),
)

/** MTBF / MTTR。 */
export const getDowntimeMtbf = async (params: OeeQuery = {}): Promise<OeeMtbf> => unwrapData<OeeMtbf>(
  await service.get<any, any>('/api/oee/downtime/mtbf', { params: clean(params) }),
)

/** 某个 KPI 被哪些缺失采集项卡住（默认 `oee`）。 */
export const getOeeGap = async (params: { kpi?: string } = {}): Promise<OeeGap> => unwrapData<OeeGap>(
  await service.get<any, any>('/api/oee/gap', { params: clean(params) }),
)
