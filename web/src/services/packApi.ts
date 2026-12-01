/**
 * 配置包（F-PLT-006）与定制健康度（F-PLT-007）。
 *
 * 配置包导出前会校验健康分（`EXPORT_LIMIT = 60`）；安装支持
 * `SKIP_EXISTING` / `OVERWRITE` 两种模式，预检返回三方值对比。
 */

import { http } from './http'

export type Query = Record<string, unknown>

export interface PackRow {
  id: number
  code: string
  name: string
  industryCode?: string | null
  status?: string
  latestVersion?: string | null
  platformVersion?: string | null
  remark?: string | null
}

export interface PackVersionRow {
  version: string
  healthScore?: number | null
  tier?: string | null
  checksum?: string | null
  manifest?: Record<string, unknown>
  createdAt?: string | null
}

export interface PackDetail extends PackRow {
  versions: PackVersionRow[]
}

export interface PackPreflightItem {
  assetType: string
  key: string
  action: 'CREATE' | 'UPDATE' | 'SAME' | 'CONFLICT'
  packDefault?: unknown
  tenantOverride?: unknown
  effective?: unknown
}

export interface PackPreflight {
  packId: number
  version: string
  checksum?: string | null
  platformVersion?: string | null
  currentPlatformVersion?: string | null
  platformCompatible: boolean
  summary: { create: number; update: number; same: number; conflict: number }
  list: PackPreflightItem[]
  total: number
}

export interface PackJob {
  id: number
  jobNo: string
  packId: number
  version: string
  mode: string
  status: string
  summary?: Record<string, number> | null
  message?: string | null
}

export interface PackInstalled {
  packId: number
  version: string
  mode: string
  status: string
  installedAt?: string | null
}

export interface PackOverride {
  id: number
  module: string
  bizKey: string
  fieldKey: string
  packDefault?: unknown
  tenantOverride?: unknown
  effective?: unknown
  sourcePackId?: number | null
  sourceVersion?: string | null
}

export interface HealthBreakdownItem {
  key: string
  label: string
  count: number
  weight: number
  score: number
}

export interface HealthResult {
  score: number
  tier: string
  tierLabel: string
  breakdown: HealthBreakdownItem[]
  exportable: boolean
  exportLimit: number
  suggestions: string[]
  weights?: Array<{ key: string; label: string; weight: number }>
  tiers?: Array<{ code: string; label: string; upper: number | null }>
}

export interface PackExportResult {
  packId: number
  version: string
  healthScore: number
  tier: string
  [key: string]: unknown
}

export const packsApi = {
  list: (): Promise<{ list: PackRow[]; total: number }> =>
    http.get<{ list: PackRow[]; total: number }>('/packs'),
  detail: (id: number): Promise<PackDetail> => http.get<PackDetail>(`/packs/${id}`),
  installed: (): Promise<{ list: PackInstalled[]; total: number }> =>
    http.get<{ list: PackInstalled[]; total: number }>('/packs/installed'),
  jobs: (limit = 20): Promise<{ list: PackJob[]; total: number }> =>
    http.get<{ list: PackJob[]; total: number }>('/packs/jobs', { query: { limit } }),
  overrides: (module?: string): Promise<{ list: PackOverride[]; total: number }> =>
    http.get<{ list: PackOverride[]; total: number }>(
      '/packs/overrides',
      module ? { query: { module } } : {},
    ),
  exportPack: (payload: Query): Promise<PackExportResult> =>
    http.post<PackExportResult>('/packs/export', payload),
  preflight: (payload: Query): Promise<PackPreflight> =>
    http.post<PackPreflight>('/packs/preflight', payload),
  install: (packId: number, payload: Query): Promise<Record<string, unknown>> =>
    http.post<Record<string, unknown>>(`/packs/${packId}/install`, payload),
  payload: (packId: number, version: string): Promise<Record<string, unknown>> =>
    http.get<Record<string, unknown>>(`/packs/${packId}/versions/${version}/payload`),
}

export const healthApi = {
  compute: (): Promise<HealthResult> => http.get<HealthResult>('/health'),
  refresh: (): Promise<HealthResult> => http.post<HealthResult>('/health/refresh'),
  history: (days = 30): Promise<{ list: Array<Record<string, unknown>>; total: number }> =>
    http.get<{ list: Array<Record<string, unknown>>; total: number }>('/health/history', {
      query: { days },
    }),
}
