import service from '@/utils/request'

const apiPrefix = '/api/ai-efficiency'

// 页面日期粒度选项。
export const granularityOptions = [
  { label: '按日', value: 'day', i18nKey: '' },
  { label: '按周', value: 'week', i18nKey: '' },
  { label: '按月', value: 'month', i18nKey: '' },
]

// 聚合维度公共字段。
export interface EfficiencyDimension {
  dimension_value: string
  event_count: number
  ai_elapsed_ms: number
  saved_hours: number
  saved_value: number
}

// 总览核心指标。
export interface EfficiencySummary {
  total_events: number
  total_ai_elapsed_ms: number
  total_ai_hours: number
  total_saved_hours: number
  total_saved_value: number
  avg_multiplier: number
  currency: string
}

// 趋势数据点。
export interface TimelineItem {
  period: string
  event_count: number
  ai_elapsed_ms: number
  saved_hours: number
  saved_value: number
}

// 用户排行数据。
export interface UserEfficiency extends Omit<EfficiencyDimension, 'dimension_value'> {
  user_id: number
  username: string
  is_anonymous: boolean
}

// 人效明细记录。
export interface EfficiencyRecord {
  id: number
  source_type: string
  username: string
  intent: string
  skill_name: string
  thread_id: string
  ai_elapsed_ms: number
  multiplier: number
  saved_hours: number
  saved_value: number
  capped: boolean
  status: string
  created_at: string
}

// 当前核算配置。
export interface EfficiencyConfig {
  enabled: boolean
  currency: string
  default_multiplier: number
  min_elapsed_ms: number
  max_saved_hours: number
  multipliers: {
    default: number
    by_intent: Record<string, number>
    by_endpoint: Record<string, number>
    by_skill: Record<string, number>
  }
  labor_rate: {
    default_hourly_rate: number
    rates: Record<string, number>
  }
  dedupe_tool_under_conversation: boolean
  formula: string
}

/* ------------------------------------------------------------------
 * 华翔后端 → 长城页面 的字段适配层
 *
 * 页面组件是长城 `views/core/efficiencyAnalysis/**` 的逐字副本，读取的是长城
 * 后端（Python 服务 `ai_efficiency` 模块）的字段名；华翔的 `/api/ai-efficiency/*`
 * 由 `routes/ai_efficiency_routes.py` + `ai_efficiency/` 提供，语义等价但命名不同：
 *
 *   长城                华翔
 *   total_events        event_count
 *   total_ai_elapsed_ms total_elapsed_ms
 *   dimension_value     label（无 label 时回落到 key）
 *   items[].ai_elapsed_ms  items[].total_elapsed_ms
 *
 * 直接改后端会破坏 `api_docs/ai_efficiency_api.md` 里已登记的契约，因此在
 * 这一层做归一化：页面拿到手的永远是长城的形状，后端保持原有文档不变。
 * ------------------------------------------------------------------ */

/** 后端可能回 `null`/字符串，统一成有限数字，避免 `.toFixed()` 抛错。 */
const num = (value: any): number => {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

/** 华翔的各维度行 → 长城 `EfficiencyDimension`。 */
const toDimension = (row: any): EfficiencyDimension => ({
  dimension_value: String(row?.label || row?.key || row?.skill_name || row?.dimension_value || '未分类'),
  event_count: num(row?.event_count),
  ai_elapsed_ms: num(row?.total_elapsed_ms ?? row?.ai_elapsed_ms),
  saved_hours: num(row?.total_saved_hours ?? row?.saved_hours),
  saved_value: num(row?.total_saved_value ?? row?.saved_value),
})

/** 华翔总览行 → 长城 `EfficiencySummary`。 */
const toSummary = (row: any, currency: string): EfficiencySummary => {
  const elapsedMs = num(row?.total_elapsed_ms ?? row?.total_ai_elapsed_ms)
  return {
    total_events: num(row?.event_count ?? row?.total_events),
    total_ai_elapsed_ms: elapsedMs,
    total_ai_hours: num(row?.total_ai_hours) || elapsedMs / 3600000,
    total_saved_hours: num(row?.total_saved_hours),
    total_saved_value: num(row?.total_saved_value),
    avg_multiplier: num(row?.avg_multiplier),
    currency,
  }
}

// 获取首屏总览数据（总览 + 两个维度分布，一次性返回）。
export const getEfficiencyOverview = async (params: Record<string, any>) => {
  const [overview, intents, skills] = await Promise.all([
    service.get<any, any>(`${apiPrefix}/overview`, { params }),
    // 维度接口失败不该把整页打挂，降级为空数组。
    service.get<any, any>(`${apiPrefix}/by-intent`, { params }).catch(() => null),
    service.get<any, any>(`${apiPrefix}/by-skill`, { params }).catch(() => null),
  ])
  const body = overview || {}
  const currency = body.currency || body.data?.currency || 'CNY'
  return {
    data: {
      summary: toSummary(body.data, currency),
      by_intent: (intents?.data || []).map(toDimension),
      by_skill: (skills?.data || []).map(toDimension),
    },
    start_date: body.start_date,
    end_date: body.end_date,
  }
}

// 获取指定粒度的人效趋势。
export const getEfficiencyTimeline = async (params: Record<string, any>) => {
  const body = await service.get<any, any>(`${apiPrefix}/timeline`, { params }) || {}
  const data: TimelineItem[] = (body.data || []).map((row: any) => ({
    period: String(row?.period ?? ''),
    event_count: num(row?.event_count),
    ai_elapsed_ms: num(row?.total_elapsed_ms ?? row?.ai_elapsed_ms),
    saved_hours: num(row?.total_saved_hours ?? row?.saved_hours),
    saved_value: num(row?.total_saved_value ?? row?.saved_value),
  }))
  return { ...body, data }
}

// 获取来源构成。
export const getEfficiencyBySource = async (params: Record<string, any>) => {
  const body = await service.get<any, any>(`${apiPrefix}/by-source`, { params }) || {}
  return { ...body, data: (body.data || []).map(toDimension) }
}

// 获取用户人效排行。
export const getEfficiencyByUser = async (params: Record<string, any>) => {
  const body = await service.get<any, any>(`${apiPrefix}/by-user`, { params }) || {}
  const data: UserEfficiency[] = (body.data || []).map((row: any) => ({
    ...toDimension(row),
    user_id: num(row?.user_id),
    username: String(row?.username || '未知用户'),
    is_anonymous: Boolean(row?.is_anonymous),
  }))
  return { ...body, data }
}

// 获取人效明细（华翔已按 `{items,total}` 分页，与长城页面一致）。
export const getEfficiencyRecords = async (params: Record<string, any>) => {
  const body = await service.get<any, any>(`${apiPrefix}/records`, { params }) || {}
  const items: EfficiencyRecord[] = (body.items || []).map((row: any) => ({
    ...row,
    ai_elapsed_ms: num(row?.ai_elapsed_ms),
    multiplier: num(row?.multiplier),
    saved_hours: num(row?.saved_hours),
    saved_value: num(row?.saved_value),
  }))
  return { ...body, items, total: num(body.total) }
}

// 获取指定会话的人效构成。
export const getConversationEfficiency = async (threadId: string) => {
  const body = await service.get<any, any>(
    `${apiPrefix}/conversation/${encodeURIComponent(threadId)}`,
  ) || {}
  const row = body.data || {}
  // 华翔回的是 records 明细；溯源弹窗要的是按技能聚合后的样子。
  const grouped = new Map<string, { skill_name: string; event_count: number; saved_hours: number }>()
  for (const item of row.records || []) {
    const name = String(item?.skill_name || '未分类')
    const bucket = grouped.get(name) || { skill_name: name, event_count: 0, saved_hours: 0 }
    bucket.event_count += 1
    bucket.saved_hours += num(item?.saved_hours)
    grouped.set(name, bucket)
  }
  const elapsedMs = num(row.ai_elapsed_ms)
  return {
    ...body,
    data: {
      thread_id: String(row.thread_id || threadId),
      total_events: num(row.event_count),
      total_ai_elapsed_ms: elapsedMs,
      total_ai_hours: elapsedMs / 3600000,
      total_saved_hours: num(row.saved_hours),
      total_saved_value: num(row.saved_value),
      avg_multiplier: num(row.avg_multiplier),
      currency: String(row.currency || 'CNY'),
      by_skill: [...grouped.values()],
    },
  }
}

// 获取当前人效核算配置。
export const getEfficiencyConfig = async () => {
  const body = await service.get<any, any>(`${apiPrefix}/config`) || {}
  const row = body.data || {}
  const config: EfficiencyConfig = {
    enabled: Boolean(row.enabled),
    currency: String(row.currency || 'CNY'),
    default_multiplier: num(row.default_multiplier),
    min_elapsed_ms: num(row.min_elapsed_ms),
    max_saved_hours: num(row.max_saved_hours),
    multipliers: {
      default: num(row.default_multiplier),
      by_intent: row.by_intent || {},
      by_endpoint: row.by_endpoint || {},
      by_skill: row.by_skill || {},
    },
    labor_rate: {
      default_hourly_rate: num(row.default_hourly_rate),
      // 华翔把「按类型的工时单价」放在 intent_hourly_rates。
      rates: row.intent_hourly_rates || row.labor_rate?.rates || {},
    },
    dedupe_tool_under_conversation: Boolean(
      row.aggregation?.dedupe_tool_under_conversation ?? row.dedupe_tool_under_conversation,
    ),
    formula: String(row.formula || row.disclaimer || ''),
  }
  return { ...body, enabled: Boolean(body.enabled ?? row.enabled), data: config }
}
