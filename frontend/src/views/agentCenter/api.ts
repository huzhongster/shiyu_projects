import service from '@/utils/request.ts'

const Prefix = '/api/usage'

// 请求入口选项（请求审计筛选）。
// 后端只存在 /chat 与 /chat/stream 两个采集入口；
// 原清单里的 /api/approve 与 /recommended_questions 在长城后端**不存在**，已删除。
export const endpointOptions = [
  { label: '/chat', value: '/chat', i18nKey: '' },
  { label: '/chat/stream', value: '/chat/stream', i18nKey: '' },
]

// 请求状态选项（请求审计筛选）
export const requestStatusOptions = [
  { label: 'ok', value: 'ok', i18nKey: '' },
  { label: 'error', value: 'error', i18nKey: '' },
]

// 日统计（默认近 30 天）
export const getUsageDaily = (params: any = {}) => service.get<any, any>(`${Prefix}/daily`, { params })

// 周统计（默认近 8 周）
export const getUsageWeekly = (params: any = {}) => service.get<any, any>(`${Prefix}/weekly`, { params })

// 月统计（默认近 12 个月）
export const getUsageMonthly = (params: any = {}) => service.get<any, any>(`${Prefix}/monthly`, { params })

// 汇总 + Top 用户排行
export const getUsageSummary = (params: any = {}) => service.get<any, any>(`${Prefix}/summary`, { params })

// 请求明细分页审计
export const getUsageRequests = (params: any = {}) => service.get<any, any>(`${Prefix}/requests`, { params })

// 计费单价表（无需鉴权）
export const getUsagePricing = () => service.get<any, any>(`${Prefix}/pricing`)

// 注：原 `getUsageQuota()`（`/api/usage/quota`）在长城后端没有对应路由，已删除。
