import service from '@/utils/request.ts'

const Prefix = '/api/usage'

// 请求入口选项（请求审计筛选）。
// 后端只存在 /chat 与 /chat/stream 两个采集入口；
// 原清单里的 /api/approve 与 /recommended_questions 在长城后端**不存在**，已删除。
export const endpointOptions = [
  { label: 'chat（流式）', value: 'chat', i18nKey: '' },
  { label: 'chat_sync（同步）', value: 'chat_sync', i18nKey: '' },
]

// 请求状态选项（请求审计筛选）
export const requestStatusOptions = [
  { label: 'ok', value: 'ok', i18nKey: '' },
  { label: 'failed', value: 'failed', i18nKey: '' },
]

/* ------------------------------------------------------------------
 * 华翔后端 → 长城页面 的字段适配层
 *
 * 本目录 4 个组件（Overview / UsageDetail / RequestAudit / Pricing）是长城
 * `views/agentCenter/**` 的逐字副本，读的是长城后端字段；华翔的 `/api/usage/*`
 * 由 `routes/usage_routes.py` 提供，语义等价但命名不同：
 *
 *   长城                华翔
 *   request_count       requests
 *   success_count       ok_count
 *   error_count         failed_count
 *   llm_call_count      llm_calls
 *   stat_date           period
 *   cost.total_cost     cost（裸数字）
 *   prompt_per_million  input（元 / 1M tokens）
 *
 * 归一化只做在这一层：组件不用改，后端 `/api/usage/*` 的既有文档也不用动。
 * ------------------------------------------------------------------ */

/** 后端可能回 null / 字符串，统一收敛成有限数字，避免 `.toLocaleString()` 抛错。 */
const num = (value: any): number => {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

/** 长城页面把费用写成 `cost.total_cost`（对象），华翔回裸数字。 */
const toCost = (value: any): { total_cost: number } => (
  value && typeof value === 'object'
    ? { total_cost: num((value as any).total_cost) }
    : { total_cost: num(value) }
)

/** 日 / 周 / 月统计行归一化。 */
const toPeriodRow = (row: any) => ({
  ...row,
  period: row?.period ?? row?.stat_date ?? '',
  stat_date: row?.stat_date ?? row?.period ?? '',
  request_count: num(row?.request_count ?? row?.requests),
  success_count: num(row?.success_count ?? row?.ok_count),
  error_count: num(row?.error_count ?? row?.failed_count),
  llm_call_count: num(row?.llm_call_count ?? row?.llm_calls),
  tool_call_count: num(row?.tool_call_count ?? row?.tool_calls),
  prompt_tokens: num(row?.prompt_tokens),
  completion_tokens: num(row?.completion_tokens),
  total_tokens: num(row?.total_tokens),
  cache_hit_tokens: num(row?.cache_hit_tokens),
  elapsed_ms: num(row?.elapsed_ms),
  avg_elapsed_ms: num(row?.avg_elapsed_ms),
  cost: toCost(row?.cost),
})

/** 三种粒度接口共用的取数 + 归一化流程。 */
const getPeriodRows = async (path: string, params: any) => {
  const body = (await service.get<any, any>(`${Prefix}/${path}`, { params })) || {}
  return {
    ...body,
    data: (body.data || []).map((row: any) => ({
      ...toPeriodRow(row),
      pricing_configured: body.pricing_configured !== false,
    })),
  }
}

// 日统计（默认近 30 天）
export const getUsageDaily = (params: any = {}) => getPeriodRows('daily', params)

// 周统计（默认近 8 周）
export const getUsageWeekly = (params: any = {}) => getPeriodRows('weekly', params)

// 月统计（默认近 12 个月）
export const getUsageMonthly = (params: any = {}) => getPeriodRows('monthly', params)

// 汇总 + Top 用户排行
export const getUsageSummary = async (params: any = {}) => {
  const body = (await service.get<any, any>(`${Prefix}/summary`, { params })) || {}
  const row = body.data || {}
  const totals = {
    request_count: num(row.requests ?? row.request_count),
    success_count: num(row.ok_count ?? row.success_count),
    error_count: num(row.failed_count ?? row.error_count),
    llm_call_count: num(row.llm_calls ?? row.llm_call_count),
    tool_call_count: num(row.tool_calls ?? row.tool_call_count),
    prompt_tokens: num(row.prompt_tokens),
    completion_tokens: num(row.completion_tokens),
    total_tokens: num(row.total_tokens),
    cache_hit_tokens: num(row.cache_hit_tokens),
    elapsed_ms: num(row.elapsed_ms),
    cost: toCost(row.cost),
  }
  // 华翔没有账号体系，全部用量都记在匿名用户头上：用总量合成唯一一行，
  // 排行卡片才不会空白（占比 100%，语义上就是「全部用量」）。
  const userRows = row.top_users || row.by_user || []
  const topUsers = userRows.length
    ? userRows.map((user: any) => ({
      user_id: user.user_id ?? 0,
      username: String(user.username || '匿名用户'),
      request_count: num(user.request_count ?? user.requests),
      total_tokens: num(user.total_tokens),
      cost: toCost(user.cost),
    }))
    : (totals.request_count
      ? [{
        user_id: 0,
        username: '匿名用户',
        request_count: totals.request_count,
        total_tokens: totals.total_tokens,
        cost: totals.cost,
      }]
      : [])
  return {
    ...body,
    data: {
      totals,
      pricing_configured: row.pricing_configured !== false,
      pricing_note: row.pricing_note || '',
      top_users: topUsers,
      by_model: (row.by_model || []).map((item: any) => ({
        ...item,
        request_count: num(item.requests ?? item.request_count),
        llm_call_count: num(item.llm_calls ?? item.llm_call_count),
        cost: toCost(item.cost),
      })),
    },
  }
}

// 请求明细分页审计
export const getUsageRequests = async (params: any = {}) => {
  const body = (await service.get<any, any>(`${Prefix}/requests`, { params })) || {}
  const rows = (body.data || []).map((row: any) => ({
    ...row,
    // 后端没有采集用户名，表格需要一列可读文本。
    username: String(row.username || '匿名用户'),
    model: String(row.model || '—'),
    intent: String(row.intent || '—'),
    llm_call_count: num(row.llm_call_count ?? row.llm_calls),
    tool_call_count: num(row.tool_call_count ?? row.tool_calls),
    prompt_tokens: num(row.prompt_tokens),
    completion_tokens: num(row.completion_tokens),
    total_tokens: num(row.total_tokens),
    cache_hit_tokens: num(row.cache_hit_tokens),
    elapsed_ms: num(row.elapsed_ms),
    cost: toCost(row.cost),
    pricing_configured: body.pricing_configured !== false,
  }))
  return { ...body, data: rows, total: num(body.total) }
}

// 计费单价表（无需鉴权）
export const getUsagePricing = async () => {
  const body = (await service.get<any, any>(`${Prefix}/pricing`)) || {}
  const row = body.data || {}
  // 华翔回 `models: [{model, input, output, cache_hit, is_default}]`（数组、元 / 1M tokens），
  // 长城页面要的是 `{模型名: {prompt_per_million, completion_per_million, cache_hit_per_million}}`。
  const toPrice = (item: any) => ({
    prompt_per_million: num(item?.prompt_per_million ?? item?.input),
    completion_per_million: num(item?.completion_per_million ?? item?.output),
    cache_hit_per_million: num(item?.cache_hit_per_million ?? item?.cache_hit),
  })
  const models: Record<string, any> = {}
  let defaultPrice: any = row.default
  for (const item of row.models || []) {
    if (item?.is_default) {
      defaultPrice = item
      continue
    }
    if (item?.model) models[item.model] = toPrice(item)
  }
  return {
    ...body,
    data: {
      currency: row.currency || 'CNY',
      unit: row.unit || 'per_1m_tokens',
      models,
      default: defaultPrice ? toPrice(defaultPrice) : undefined,
      configured: Boolean(row.configured),
    },
  }
}

// 注：原 `getUsageQuota()`（`/api/usage/quota`）在长城后端没有对应路由，已删除。
