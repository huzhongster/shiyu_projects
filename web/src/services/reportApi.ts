/**
 * 报表域 API 客户端：统一报表协议 / 自定义报表 / 看板 / 大屏令牌 / 订阅。
 *
 * 全部走 `withFallback`：后端可达时用真实数据，不可达时回落到
 * `reportMock`（页面据 `offlineMode` 显示「演示数据」角标）。
 */

import { termFileName, termLabels } from '@/composables/useTerm'
import { http } from './http'
import { withFallback } from './resilient'
import { mockCatalog, mockReport } from './reportMock'
import type {
  Dashboard,
  DashboardWidget,
  ReportCatalogResponse,
  ReportDef,
  ReportDefMeta,
  ReportDefPreview,
  ReportExportResponse,
  ReportQueryRequest,
  ReportQueryResponse,
  ScreenToken,
  Subscription,
} from './reportTypes'

const BASE = '/reports'

function toQuery(request: ReportQueryRequest): Record<string, unknown> {
  const query: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(request)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) {
      if (value.length) query[key] = value.join(',')
      continue
    }
    query[key] = value === true ? 1 : value
  }
  return query
}

export const reportApi = {
  /** 报表引擎目录（8 张内置业务报表）。 */
  engineCatalog: (): Promise<ReportCatalogResponse> =>
    withFallback(
      () => http.get<ReportCatalogResponse>(`${BASE}/engine/catalog`),
      () => {
        const list = mockCatalog()
        return { list, total: list.length, groups: [...new Set(list.map((item) => item.group))] }
      },
    ),

  /** 统一查询：GET /reports/{code}/query。 */
  query: (code: string, request: ReportQueryRequest = {}): Promise<ReportQueryResponse> =>
    withFallback(
      () => http.get<ReportQueryResponse>(`${BASE}/${code}/query`, { query: toQuery(request) }),
      () => mockReport(code, request),
    ),

  /** 统一查询：POST（参数复杂/维度较多时使用）。 */
  search: (code: string, request: ReportQueryRequest = {}): Promise<ReportQueryResponse> =>
    withFallback(
      () => http.post<ReportQueryResponse>(`${BASE}/${code}/query`, request),
      () => mockReport(code, request),
    ),

  /** 完整行导出（前端转 CSV）。 */
  exportRows: (code: string, request: ReportQueryRequest = {}): Promise<ReportExportResponse> =>
    withFallback(
      () => http.get<ReportExportResponse>(`${BASE}/${code}/export`, { query: toQuery(request) }),
      () => {
        const mock = mockReport(code, request)
        return {
          code,
          fileName: `${mock.name}_${mock.meta.dateFrom ?? ''}.csv`,
          header: mock.columns.map((column) => column.label),
          fields: mock.columns.map((column) => column.key),
          rows: mock.rows,
          total: mock.total,
          generatedAt: mock.computedAt,
        }
      },
    ),

  catalog: (): Promise<Array<{ code: string; name: string; group: string }>> =>
    withFallback(() => http.get(`${BASE}/catalog`), () => mockCatalog()),
}

export const subscriptionApi = {
  list: (reportCode?: string): Promise<{ list: Subscription[] }> =>
    withFallback(
      () => http.get<{ list: Subscription[] }>(`${BASE}/subscriptions`, { query: { reportCode } }),
      () => ({ list: [] }),
    ),
  create: (payload: Partial<Subscription>) => http.post<Subscription>(`${BASE}/subscriptions`, payload),
  update: (id: number, payload: Partial<Subscription>) =>
    http.put<Subscription>(`${BASE}/subscriptions/${id}`, payload),
  remove: (id: number) => http.delete<{ id: number }>(`${BASE}/subscriptions/${id}`),
  toggle: (id: number, enabled: boolean) =>
    http.post<Subscription>(`${BASE}/subscriptions/${id}/toggle`, { enabled }),
  runNow: (id: number) => http.post<Subscription>(`${BASE}/subscriptions/${id}/run`),
}

export const reportDefsApi = {
  meta: (): Promise<ReportDefMeta> =>
    withFallback(() => http.get<ReportDefMeta>('/report-defs/meta'), () => ({
      sources: [],
      aggregates: ['SUM', 'AVG', 'COUNT', 'MAX', 'MIN'],
      limits: { dimensions: 3, metrics: 9, filters: 10, fields: 12 },
      channels: ['IN_APP', 'EMAIL', 'WECOM'],
    })),
  list: (query: Record<string, unknown> = {}) =>
    withFallback(
      () => http.get<{ list: ReportDef[]; total: number }>('/report-defs', { query }),
      () => ({ list: [] as ReportDef[], total: 0 }),
    ),
  detail: (id: number) => http.get<ReportDef>(`/report-defs/${id}`),
  preview: (payload: Partial<ReportDef>): Promise<ReportDefPreview> =>
    withFallback(
      () => http.post<ReportDefPreview>('/report-defs/preview', payload),
      () => ({
        columns: [],
        rows: [],
        total: 0,
        limit: 100,
        sqlPreview: '（演示数据：后端不可达，无法生成 SQL 预览）',
        dataSourceLabel: payload.dataSource ?? '',
      }),
    ),
  create: (payload: Partial<ReportDef>) => http.post<ReportDef>('/report-defs', payload),
  update: (id: number, payload: Partial<ReportDef>) => http.put<ReportDef>(`/report-defs/${id}`, payload),
  remove: (id: number) => http.delete<{ id: number }>(`/report-defs/${id}`),
  publish: (id: number, status: string) =>
    http.post<ReportDef>(`/report-defs/${id}/publish`, { status }),
}

export const dashboardsApi = {
  list: (query: Record<string, unknown> = {}) =>
    withFallback(
      () => http.get<{ list: Dashboard[]; total: number }>('/dashboards', { query }),
      () => ({ list: [] as Dashboard[], total: 0 }),
    ),
  detail: (id: number) => http.get<Dashboard>(`/dashboards/${id}`),
  create: (payload: Partial<Dashboard>) => http.post<Dashboard>('/dashboards', payload),
  update: (id: number, payload: Partial<Dashboard>) => http.put<Dashboard>(`/dashboards/${id}`, payload),
  remove: (id: number) => http.delete<{ id: number }>(`/dashboards/${id}`),
  saveCanvas: (id: number, payload: Record<string, unknown>) =>
    http.put<{ id: number; versionNo: number; widgetCount: number; savedAt: string }>(
      `/dashboards/${id}/canvas`,
      payload,
    ),
  widgets: (id: number) =>
    http.get<{ list: DashboardWidget[] }>(`/dashboards/${id}/widgets`),
  publish: (id: number) =>
    http.post<{ id: number; status: string; token?: string; url?: string }>(`/dashboards/${id}/publish`),
  offline: (id: number) => http.post<{ id: number; status: string }>(`/dashboards/${id}/offline`),
  duplicate: (id: number) => http.post<Dashboard>(`/dashboards/${id}/duplicate`),
  issueToken: (id: number, payload: { name?: string; expiresAt?: string } = {}) =>
    http.post<ScreenToken>(`/dashboards/${id}/tokens`, payload),
  tokens: () => http.get<{ list: ScreenToken[] }>('/dashboards/tokens'),
  revokeToken: (tokenId: number) => http.delete<{ id: number }>(`/dashboards/tokens/${tokenId}`),
}

export const screenApi = {
  /** 匿名播放：令牌解析。 */
  play: (token: string) => http.get<Record<string, unknown>>(`/screen/play/${token}`),
  /** 匿名播放：单组件取数。 */
  playData: (token: string, code: string, params: Record<string, unknown> = {}) =>
    http.post<ReportQueryResponse>(`/screen/play/${token}/data`, { code, params }),
}

/**
 * 前端把导出结果转成 CSV 并触发下载（金额/数量保持原样，不做本地化格式）。
 *
 * 表头统一过一层 `termLabels`：客户在「术语别名」里把「工单」改成「生产单」后，
 * 导出文件的表头跟着变，无需 22 个导出页各写一遍术语键；未定制时恒等。
 */
export function downloadCsv(fileName: string, header: string[], fields: string[], rows: Array<Record<string, unknown>>): void {
  const escape = (value: unknown): string => {
    const text = value === null || value === undefined ? '' : String(value)
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  const lines = [termLabels(header).map(escape).join(',')]
  for (const row of rows) lines.push(fields.map((field) => escape(row[field])).join(','))
  const blob = new Blob([`\ufeff${lines.join('\n')}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName.endsWith('.csv') ? termFileName(fileName) : termFileName(`${fileName}.csv`)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}
