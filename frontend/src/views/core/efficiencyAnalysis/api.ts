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

// 获取首屏总览数据。
export const getEfficiencyOverview = (params: Record<string, any>) => (
  service.get<any, any>(`${apiPrefix}/overview`, { params })
)

// 获取指定粒度的人效趋势。
export const getEfficiencyTimeline = (params: Record<string, any>) => (
  service.get<any, any>(`${apiPrefix}/timeline`, { params })
)

// 获取来源构成。
export const getEfficiencyBySource = (params: Record<string, any>) => (
  service.get<any, any>(`${apiPrefix}/by-source`, { params })
)

// 获取用户人效排行。
export const getEfficiencyByUser = (params: Record<string, any>) => (
  service.get<any, any>(`${apiPrefix}/by-user`, { params })
)

// 获取人效明细。
export const getEfficiencyRecords = (params: Record<string, any>) => (
  service.get<any, any>(`${apiPrefix}/records`, { params })
)

// 获取指定会话的人效构成。
export const getConversationEfficiency = (threadId: string) => (
  service.get<any, any>(`${apiPrefix}/conversation/${encodeURIComponent(threadId)}`)
)

// 获取当前人效核算配置。
export const getEfficiencyConfig = () => (
  service.get<any, any>(`${apiPrefix}/config`)
)
