import service from '@/utils/request'
import { unwrapData } from '@/utils/payload'
// 空串 / null / undefined 不发给后端，见 `utils/query.js` 里的说明
import { clean } from '@/utils/query'

/**
 * 例行化巡检中心接口层（`/api/v1/inspect/*`，共 20 个端点）。
 *
 * ## 这一层刻意「什么都不补」
 *
 * 巡检的结论是后端算的，页面只负责如实转述。因此**禁止**在这一层或页面里：
 *
 * - 自己算达成率 / 顺序 / 严重度：`level`、`nextStatuses`、`stats` 全部由后端
 *   给，前端照着渲染。后端改了状态机，前端不用跟着改；
 * - 把 `skipped` 当失败：同一 cron 槽位只跑一次，手工点两下第二次必然
 *   `skipped`，这是**幂等成功**，不是错误；
 * - `occurCount` 涨了就自己改 `status`：巡检只更新观测列，人工状态永不覆盖。
 *
 * ## 写入一律「拿返回值覆盖行」
 *
 * `POST /alarms/{id}/ack|mute|dispatch|close` 与 `PATCH /plans/{id}` 返回的是
 * **改完之后的完整对象**，页面直接 `Object.assign` 到列表行上，不再补一次
 * GET，也不做乐观更新 —— 后端拒绝（非法跳转 40901）时就不会有假的界面变化。
 *
 * ## 例外：`meta` 单独留着
 *
 * `envelope.ok_page` 把数组放在 `data`、分页与 `stats` 放在 `meta`；板级接口
 * 的 `data` 是对象。分页接口因此返回 `{ items, total, page, size, pages, meta }`。
 */

// ==================== 类型 ====================

/** 巡检种类。与后端 `services.inspect_service.KINDS` 一一对应。 */
export type InspectKind = 'spc' | 'cpk' | 'plan' | 'downtime' | 'alarm_repeat' | 'spec_gap'

/** 告警等级。**顺序即严重度**，由后端 `LEVEL_RANK` 决定，不要在前端重排。 */
export type InspectLevel = '红灯' | '判异' | '预警'

/** 告警状态。终态是 `已闭环`（`nextStatuses` 为空）。 */
export type InspectStatus = '待处理' | '已确认' | '已静默' | '已派单' | '已闭环'

/** 执行状态。`skipped` 是幂等命中，不是失败。 */
export type RunStatus = 'ok' | 'skipped' | 'failed' | 'running'

/** 通知通道。 */
export type NotifyChannel = 'email' | 'sms' | 'webhook'

/** 调度器状态（`GET /inspect/scheduler`，也内嵌在 overview 里）。 */
export interface InspectScheduler {
  enabled: boolean
  running: boolean
  timezone: string
  workers: number
  syncSeconds: number
  startedAt: string | null
  error: string | null
  jobCount: number
  jobs: { jobId: string; taskId: string; name: string; nextRunAt: string | null }[]
  nextRunAt: string | null
}

/** 计划清单里的种类字典。 */
export interface KindOption {
  kind: InspectKind
  name: string
}

/** 巡检计划。`params` 是**整份替换**的自由字典，各 kind 的键不同。 */
export interface InspectPlan {
  taskId: string
  kind: InspectKind
  kindName: string
  name: string
  cron: string
  /** 写库前真解析过；`false` 说明是历史脏数据，页面必须标红。 */
  cronValid: boolean
  enabled: boolean
  params: Record<string, any>
  lastRunAt: string | null
  lastStatus: RunStatus | null
  lastHits: number
  lastError: string | null
  /**
   * 下次执行时间。**调度器在跑时是注册表的真值**；未启动时才是 cron 推算值。
   * `enabled=false` 时恒为 `null`。
   */
  nextRunAt: string | null
  revision: number
  createdAt: string
  updatedAt: string
}

/** 一次巡检执行。 */
export interface InspectRun {
  runId: string
  taskId: string
  kind: InspectKind
  kindName: string
  trigger: string
  scheduledAt: string | null
  startedAt: string | null
  finishedAt: string | null
  elapsedMs: number | null
  status: RunStatus
  scanned: number
  hits: number
  newHits: number
  resolved: number
  notified: number
  error: string | null
  meta: {
    levels?: Record<string, number>
    violationsWritten?: number
    resolved?: number
    notified?: number
    notifyFailed?: number
    suppressed?: number
    watermarkFrom?: string
    note?: string
    scanned?: number
    channels?: string[]
    [key: string]: any
  }
  /** 仅 `/runs/{run_id}` 带：本轮命中的告警。 */
  alarms?: InspectAlarm[]
}

/** 告警台账行。人工状态字段（`ack*`/`mute*`/`rectifyNo`/`closed*`）永不被巡检覆盖。 */
export interface InspectAlarm {
  alarmId: string
  fingerprint: string
  kind: InspectKind
  kindName: string
  level: InspectLevel
  status: InspectStatus
  source: string
  subject: string
  title: string
  detail: string
  metric: string
  value: string
  threshold: string
  unit: string
  ruleCode: string
  ruleName: string
  /** 去重桶：一般为**数据日期**（不是当前时间），冻结数据集才不会每天新开单。 */
  bucket: string
  occurCount: number
  firstSeenAt: string | null
  lastSeenAt: string | null
  ackBy: string
  ackAt: string | null
  ackNote: string
  muteUntil: string | null
  muteBy: string
  /** 整改号 `RW-INS-xxxxxxxx`，派单后才有。 */
  rectifyNo: string | null
  dispatchDept: string
  dispatchPerson: string
  dispatchMeasure: string
  planFinish: string
  dispatchedAt: string | null
  closedAt: string | null
  closedBy: string
  closeNote: string
  autoResolved: boolean
  notifyCount: number
  lastNotifyAt: string | null
  /** 后端给的状态机出口。**按钮直接照着渲染**，前端不要自己推导。 */
  nextStatuses: InspectStatus[]
  payload: any
  /** 仅 `/alarms/{id}` 带：只增不改的流转记录。 */
  actions?: InspectActionItem[]
}

/** 告警流转记录。 */
export interface InspectActionItem {
  id: number
  alarmId: string
  taskId: string
  action: string
  operator: string
  note: string
  at: string
  meta: any
}

/** 告警汇总。 */
export interface InspectStats {
  total: number
  pending: number
  byStatus: Record<string, number>
  byLevel: Record<string, number>
  byKind: Record<string, number>
  latestSeen: string | null
  generatedAt: string
}

/** 24h 执行统计。 */
export interface RunsWindow {
  hours: number
  since: string
  total: number
  ok: number
  failed: number
  skipped: number
  hits: number
  newHits: number
}

/** 总览（三个页面共用的头部 KPI）。 */
export interface InspectOverview {
  serverTime: string
  timezone: string
  scheduler: InspectScheduler
  tasks: {
    total: number
    enabled: number
    paused: number
    kinds: number
    invalidCron: string[]
  }
  lastRun: InspectRun | null
  nextRun: { taskId: string; name: string; at: string } | null
  runs24h: RunsWindow
  alarms: Omit<InspectStats, 'generatedAt'>
  trend: { date: string; runs: number; failed: number; hits: number; newHits: number }[]
  [key: string]: any
}

/** 试跑 / 全跑的单条结果。`dry-run` 与 `skipped` 都不是错误。 */
export interface RunResult {
  status: 'ok' | 'skipped' | 'failed' | 'dry-run'
  taskId: string
  kind?: InspectKind
  trigger?: string
  scheduledAt?: string
  runId?: string
  scanned?: number
  hits?: number
  newHits?: number
  resolved?: number
  notified?: number
  alarmIds?: string[]
  findings?: any[]
  note?: string
  error?: string
  elapsedMs?: number
  dryRun?: boolean
  meta?: any
}

/** 一键全跑结果：`ok + skipped + failed + dry == total`。 */
export interface RunAllResult {
  items: RunResult[]
  total: number
  ok: number
  skipped: number
  failed: number
  dry: number
  kinds: string[]
  message?: string
}

/** 通道自检条目。`ready=false` 时 `reason` 就是要展示给运维的下一步动作。 */
export interface ChannelInfo {
  channel: NotifyChannel
  name: string
  enabled: boolean
  ready: boolean
  reason: string
  minLevel: InspectLevel
  kinds: string[]
  recipients: string[]
  cc: string[]
}

/** 通知配置自检结果。 */
export interface ChannelReport {
  enabled: boolean
  dedupeMinutes: number
  maxPerRun: number
  channels: ChannelInfo[]
  routes: { kind: string; channels: string[]; min_level: string }[]
  ready: boolean
}

/** 自检发信结果。`sent=false` 不会抛 5xx，`reason` 说明卡在哪。 */
export interface NotifyTestResult {
  channel: NotifyChannel
  sent: boolean
  ready: boolean
  reason: string
  to: string[]
  elapsedMs?: number
  note?: string
}

/** `{ data, meta }`：板级接口用。 */
export interface InspectEnvelope<T> {
  data: T
  meta: Record<string, any>
}

/** 分页结果：`ok_page` 的 `data` 是数组，分页与 `stats` 在 `meta`。 */
export interface InspectPage<T> {
  items: T[]
  total: number
  page: number
  size: number
  pages: number
  meta: Record<string, any>
}

/**
 * 计划清单（非分页）：`data` 是对象，额外带 `enabled` 与种类字典。
 */
export interface InspectPlanList {
  items: InspectPlan[]
  total: number
  enabled: number
  kinds: KindOption[]
  meta: Record<string, any>
}

// ==================== 内部工具 ====================

/** 板级：取 `data` + `meta`。 */
const callData = async <T>(url: string, params: Record<string, any> = {}): Promise<InspectEnvelope<T>> => {
  const body: any = await service.get<any, any>(url, { params: clean(params) })
  return { data: unwrapData<T>(body, {} as T), meta: (body?.meta || {}) as Record<string, any> }
}

/**
 * 分页：`data` 是数组，分页信息在 `meta`。
 *
 * 兼容 `data` 为 `{ items: [...] }` 的写法：巡检的列表接口两种风格都有
 * （`/runs`、`/alarms` 是 `ok_page` 的裸数组，`/plans`、`/runs/latest` 是对象）。
 * 只认一种的话，另一种会变成「汇总 6 条、表格 0 行」—— 零异常、零日志，
 * 就是没数据，极难查。
 */
const callPage = async <T>(url: string, params: Record<string, any> = {}): Promise<InspectPage<T>> => {
  const body: any = await service.get<any, any>(url, { params: clean(params) })
  const meta = (body?.meta || {}) as Record<string, any>
  const data = body?.data
  const list: T[] = Array.isArray(data)
    ? (data as T[])
    : Array.isArray(data?.items)
      ? (data.items as T[])
      : []
  return {
    items: list,
    total: Number(meta.total ?? data?.total ?? list.length),
    page: Number(meta.page ?? 1),
    size: Number(meta.size ?? list.length),
    pages: Number(meta.pages ?? 1),
    meta,
  }
}

// ==================== 总览 / 调度器 ====================

/** 巡检中心总览：任务数、24h 执行、告警汇总、7 日趋势、下次执行。 */
export const getOverview = (): Promise<InspectEnvelope<InspectOverview>> =>
  callData<InspectOverview>('/api/v1/inspect/overview')

/** 调度器注册表。`running=false` 时 `error` 说明原因（或被杀开关关掉）。 */
export const getScheduler = (): Promise<InspectEnvelope<InspectScheduler>> =>
  callData<InspectScheduler>('/api/v1/inspect/scheduler')

// ==================== 计划 ====================

/**
 * 计划清单。
 *
 * **这个接口不是分页接口**：`data` 是对象 `{ items, total, enabled, kinds }`，
 * 不是 `ok_page` 的裸数组（计划条数固定、一次给全）。所以不能走 `callPage` ——
 * 按裸数组取会得到「汇总 6 条、表格 0 行」这种静默错位。
 */
export const listPlans = async (
  params: { kind?: string; enabledOnly?: boolean } = {},
): Promise<InspectPlanList> => {
  const body: any = await service.get<any, any>('/api/v1/inspect/plans', {
    params: clean({
      kind: params.kind,
      enabled_only: params.enabledOnly ? true : undefined,
    }),
  })
  const data = body?.data || {}
  return {
    items: Array.isArray(data.items) ? (data.items as InspectPlan[]) : [],
    total: Number(data.total ?? 0),
    enabled: Number(data.enabled ?? 0),
    kinds: Array.isArray(data.kinds) ? (data.kinds as KindOption[]) : [],
    meta: (body?.meta || {}) as Record<string, any>,
  }
}

/** 单个计划。 */
export const getPlan = async (taskId: string): Promise<InspectPlan> => unwrapData<InspectPlan>(
  await service.get<any, any>(`/api/v1/inspect/plans/${encodeURIComponent(taskId)}`),
  {} as InspectPlan,
)

/**
 * 改计划。
 *
 * `cron` 后端**写库前真解析**，非法直接 `40001`，本层不做前置判断 —— 两边各
 * 算一份，不一致时以后端为准更安全。`params` 是整份替换，要回传完整对象。
 */
export const updatePlan = async (
  taskId: string,
  payload: { cron?: string; enabled?: boolean; params?: Record<string, any>; name?: string; operator?: string },
): Promise<InspectPlan> => unwrapData<InspectPlan>(
  await service.patch<any, any>(
    `/api/v1/inspect/plans/${encodeURIComponent(taskId)}`,
    clean(payload),
  ),
  {} as InspectPlan,
)

/**
 * 立即（或预览）跑一条计划。
 *
 * `dryRun=true` 零写入：不占槽位、不落库、不发通知，只返回 `findings`。
 */
export const runPlan = async (
  taskId: string,
  options: { trigger?: string; dryRun?: boolean; notify?: boolean } = {},
): Promise<RunResult> => unwrapData<RunResult>(
  await service.post<any, any>(
    `/api/v1/inspect/plans/${encodeURIComponent(taskId)}/run`,
    null,
    {
      params: clean({
        trigger: options.trigger || 'manual',
        dry_run: options.dryRun ? true : undefined,
        notify: options.notify === false ? false : undefined,
      }),
    },
  ),
  {} as RunResult,
)

/** 一键全跑（`kinds` 逗号分隔，留空全部启用计划）。 */
export const runAll = async (
  options: { kinds?: string; trigger?: string; dryRun?: boolean } = {},
): Promise<RunAllResult> => unwrapData<RunAllResult>(
  await service.post<any, any>('/api/v1/inspect/run-all', null, {
    params: clean({
      kinds: options.kinds,
      trigger: options.trigger || 'manual',
      dry_run: options.dryRun ? true : undefined,
    }),
  }),
  {} as RunAllResult,
)

// ==================== 执行台账 ====================

/** 执行台账（服务端分页，按 `scheduledAt` 降序）。 */
export const listRuns = (
  params: { taskId?: string; kind?: string; status?: string; page?: number; pageSize?: number } = {},
): Promise<InspectPage<InspectRun>> => callPage<InspectRun>('/api/v1/inspect/runs', {
  task_id: params.taskId,
  kind: params.kind,
  status: params.status,
  page: params.page,
  page_size: params.pageSize,
})

/**
 * 每条计划最近一次执行。
 *
 * `data` 同样是对象 `{ items, total }`，不是裸数组（和 `/plans` 一个风格）。
 */
export const latestRuns = async (): Promise<InspectEnvelope<InspectRun[]>> => {
  const body: any = await service.get<any, any>('/api/v1/inspect/runs/latest')
  const data = body?.data || {}
  const items = Array.isArray(data.items) ? (data.items as InspectRun[]) : []
  return { data: items, meta: (body?.meta || {}) as Record<string, any> }
}

/** 单次执行详情（含本轮命中的告警）。 */
export const getRun = async (runId: string): Promise<InspectRun> => unwrapData<InspectRun>(
  await service.get<any, any>(`/api/v1/inspect/runs/${encodeURIComponent(runId)}`),
  {} as InspectRun,
)

// ==================== 告警闭环 ====================

/** 告警台账（服务端分页 + 过滤）；`meta.stats` 是同一套汇总。 */
export const listAlarms = (
  params: {
    kind?: string
    level?: string
    status?: string
    subject?: string
    keyword?: string
    taskId?: string
    page?: number
    pageSize?: number
  } = {},
): Promise<InspectPage<InspectAlarm> & { stats: InspectStats | null }> => callPage<InspectAlarm>(
  '/api/v1/inspect/alarms',
  {
    kind: params.kind,
    level: params.level,
    status: params.status,
    subject: params.subject,
    keyword: params.keyword,
    task_id: params.taskId,
    page: params.page,
    page_size: params.pageSize,
  },
).then((page) => ({ ...page, stats: (page.meta.stats || null) as InspectStats | null }))

/** 告警汇总（不受列表筛选影响）。 */
export const getAlarmStats = (): Promise<InspectEnvelope<InspectStats>> =>
  callData<InspectStats>('/api/v1/inspect/alarms/stats')

/** 告警详情（带 `actions` 流转时间线）。 */
export const getAlarm = async (alarmId: string): Promise<InspectAlarm> => unwrapData<InspectAlarm>(
  await service.get<any, any>(`/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}`),
  {} as InspectAlarm,
)

/** 某条告警的流转记录。 */
export const listAlarmActions = async (
  alarmId: string,
  limit = 200,
): Promise<InspectActionItem[]> => {
  const body: any = await service.get<any, any>(
    `/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}/actions`,
    { params: { limit } },
  )
  const data = body?.data
  return Array.isArray(data) ? (data as InspectActionItem[]) : []
}

/** 确认：表示「人已经看到了」，**不闭环**。 */
export const ackAlarm = async (
  alarmId: string,
  payload: { operator?: string; note?: string } = {},
): Promise<InspectAlarm> => unwrapData<InspectAlarm>(
  await service.post<any, any>(
    `/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}/ack`,
    clean(payload),
  ),
  {} as InspectAlarm,
)

/** 静默 N 分钟；`minutes=0` 合法，表示立即解除。 */
export const muteAlarm = async (
  alarmId: string,
  payload: { minutes?: number; operator?: string; note?: string } = {},
): Promise<InspectAlarm> => unwrapData<InspectAlarm>(
  await service.post<any, any>(
    `/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}/mute`,
    clean({ ...payload, minutes: payload.minutes ?? 60 }),
  ),
  {} as InspectAlarm,
)

/** 派单：`person` 必填，后端生成 `RW-INS-` 整改号。 */
export const dispatchAlarm = async (
  alarmId: string,
  payload: {
    dept?: string
    person: string
    measure?: string
    planFinish?: string
    operator?: string
    note?: string
  },
): Promise<InspectAlarm> => unwrapData<InspectAlarm>(
  await service.post<any, any>(
    `/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}/dispatch`,
    clean(payload),
  ),
  {} as InspectAlarm,
)

/** 闭环：终态，同一指纹后续再命中会更新观测值但**保持已闭环**。 */
export const closeAlarm = async (
  alarmId: string,
  payload: { operator?: string; note?: string } = {},
): Promise<InspectAlarm> => unwrapData<InspectAlarm>(
  await service.post<any, any>(
    `/api/v1/inspect/alarms/${encodeURIComponent(alarmId)}/close`,
    clean(payload),
  ),
  {} as InspectAlarm,
)

// ==================== 通知 ====================

/** 通道自检。返回的 `reason` 不含任何密钥，可直接展示。 */
export const getChannels = (): Promise<InspectEnvelope<ChannelReport>> =>
  callData<ChannelReport>('/api/v1/inspect/notify/channels')

/** 发一条测试通知。**绕过通道启用开关**，所以可以「先配好再打开」。 */
export const testNotify = async (
  payload: { channel?: NotifyChannel; to?: string; note?: string } = {},
): Promise<NotifyTestResult> => unwrapData<NotifyTestResult>(
  await service.post<any, any>('/api/v1/inspect/notify/test', clean(payload)),
  {} as NotifyTestResult,
)
