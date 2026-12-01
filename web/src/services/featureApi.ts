/**
 * 阶段 B：能力开关（feature gate）与行业能力矩阵。
 *
 * - `GET  /api/v1/features`                能力目录 + 本租户有效状态
 * - `PUT  /api/v1/tenant/features/{CODE}`  开关切换（行业必选能力关闭需工单号）
 * - `POST /api/v1/feature-requests`        提交开通/关闭申请（进入 PENDING 审批）
 * - `GET  /api/v1/industry-matrix`         行业推荐矩阵
 */

import { http } from './http'

export interface FeatureItem {
  featureCode: string
  name: string
  group: string
  description: string
  dependsOn: string[]
  enabled: boolean
  configured: boolean
  quota?: number | null
  used?: number | null
  expireAt?: string | null
  reason?: string | null
  ticketNo?: string | null
  enabledAt?: string | null
  industryRecommended: boolean
  industryRequired: boolean
}

export interface FeatureCatalog {
  industry?: string | null
  industryCode?: string | null
  list: FeatureItem[]
  total: number
  disabledCount: number
}

export interface IndustryMatrixRow {
  industryCode: string
  industryName: string
  features: Array<{
    featureCode: string
    name: string
    defaultEnabled: boolean
    required: boolean
  }>
}

export interface FeatureTogglePayload {
  enabled: boolean
  reason?: string | null
  ticketNo?: string | null
  quota?: number | null
  used?: number | null
  expireAt?: string | null
}

export interface FeatureRequestPayload {
  featureCode: string
  reason: string
  action?: 'ENABLE' | 'DISABLE'
  ticketNo?: string | null
}

export const featuresApi = {
  catalog: (): Promise<FeatureCatalog> => http.get<FeatureCatalog>('/features'),
  toggle: (code: string, payload: FeatureTogglePayload): Promise<Record<string, unknown>> =>
    http.put<Record<string, unknown>>(`/tenant/features/${code}`, payload),
  request: (payload: FeatureRequestPayload): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>('/feature-requests', payload),
  matrix: (industryCode?: string): Promise<{ list: IndustryMatrixRow[]; total: number }> =>
    http.get<{ list: IndustryMatrixRow[]; total: number }>(
      '/industry-matrix',
      industryCode ? { query: { industryCode } } : {},
    ),
}
