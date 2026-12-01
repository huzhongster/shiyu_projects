/**
 * 报表模块的前端契约类型（与后端 `/api/v1/reports/*` 返回结构一一对应）。
 *
 * 页面只依赖这一层，不再直接摸 `any`；后端字段调整时只改这里。
 */

export type ReportColumnType =
  | 'string'
  | 'number'
  | 'money'
  | 'percent'
  | 'date'
  | 'datetime'
  | 'tag'
  | 'progress'

export type Tone = 'default' | 'brand' | 'danger' | 'warn' | 'success' | 'muted'

export interface ReportColumnMeta {
  key: string
  label: string
  type: ReportColumnType
  unit?: string | null
  width?: number
  align?: 'left' | 'right' | 'center'
  summable?: boolean
  fixed?: boolean
  tag?: string | null
}

export interface ReportKpi {
  key: string
  label: string
  value: number | string
  unit?: string
  tone?: Tone
  clickable?: boolean
  action?: string
  tip?: string
  /** 指标下的补充说明。 */
  hint?: string
}

export interface ReportChartSeries {
  name: string
  type?: 'line' | 'bar'
  data: Array<number | null>
  unit?: string
  axis?: 0 | 1
  stack?: string
  /** 折线图是否填充面积。 */
  area?: boolean
}

export interface ReportChart {
  type: 'line' | 'bar' | 'donut' | 'dual' | 'heatmap'
  categories?: string[]
  series?: ReportChartSeries[]
  /** 环形图数据：{ name, value } */
  items?: Array<{ name: string; value: number }>
  /** 热力矩阵：{ xAxis, yAxis, data: [[x, y, value]], max } */
  matrix?: {
    xAxis: string[]
    yAxis: string[]
    data: Array<[number, number, number]>
    max?: number
  }
}

export type ReportRow = Record<string, unknown>

export interface ReportQueryRequest {
  dateFrom?: string
  dateTo?: string
  granularity?: 'DAY' | 'WEEK' | 'MONTH'
  dimensions?: string[]
  sort?: string
  page?: number
  pageSize?: number
  refresh?: boolean | 0 | 1
  month?: string
  view?: string
  [key: string]: unknown
}

export interface ReportQueryResponse {
  code: string
  name: string
  group: string
  columns: ReportColumnMeta[]
  rows: ReportRow[]
  list?: ReportRow[]
  total: number
  page: number
  pageSize: number
  pageCount: number
  totals: Record<string, number>
  summary: Record<string, unknown>
  kpis: ReportKpi[]
  chart: ReportChart | null
  meta: {
    sortDefault?: string
    dateFrom?: string
    dateTo?: string
    granularity?: string
    dimensions?: string[]
    sort?: { field: string | null; direction: 'asc' | 'desc' }
    pageSizeOptions?: number[]
    cacheTtlSeconds?: number
    [key: string]: unknown
  }
  cacheHit: boolean
  computedAt: string
  refreshedAt: string | null
}

export interface ReportCatalogItem {
  code: string
  name: string
  group: string
}

export interface ReportCatalogResponse {
  list: ReportCatalogItem[]
  total: number
  groups: string[]
}

export interface ReportExportResponse {
  code: string
  fileName: string
  header: string[]
  fields: string[]
  rows: ReportRow[]
  total: number
  generatedAt: string
}

// ------------------------------------------------------------ 自定义报表
export interface ReportDefField {
  key: string
  label: string
  type: string
  numeric?: boolean
  time?: boolean
}

export interface ReportDefDataSource {
  key: string
  label: string
  fields: ReportDefField[]
}

export interface ReportDefMeta {
  sources: ReportDefDataSource[]
  aggregates: string[]
  limits: { dimensions: number; metrics: number; filters: number; fields: number }
  channels: string[]
}

export interface ReportDefDim {
  field: string
  label?: string
  grain?: 'DAY' | 'WEEK' | 'MONTH'
}

export interface ReportDefMetric {
  field: string
  agg: 'SUM' | 'AVG' | 'COUNT' | 'MAX' | 'MIN'
  label?: string
}

export interface ReportDef {
  id?: number
  code: string
  name: string
  group?: string
  description?: string
  dataSource: string
  dims: ReportDefDim[]
  metrics: ReportDefMetric[]
  filters: unknown[]
  chart?: Record<string, unknown> | null
  sort?: Record<string, unknown> | null
  permissions?: Record<string, unknown> | null
  pushEnabled?: boolean
  pushCron?: string | null
  quotaPlan?: string
  status?: string
  isBuiltin?: boolean
  isShared?: boolean
  remark?: string | null
}

export interface ReportDefPreview {
  columns: ReportColumnMeta[]
  rows: ReportRow[]
  total: number
  limit: number
  sqlPreview: string
  dataSourceLabel: string
  warning?: string | null
}

// ------------------------------------------------------------------ 看板
export interface Dashboard {
  id: number
  code: string
  name: string
  kind?: string
  canvasW?: number
  canvasH?: number
  canvasWidth?: number
  canvasHeight?: number
  grid?: number
  theme?: string
  refreshInterval?: number
  layout?: Record<string, unknown> | null
  status?: string
  publishedAt?: string | null
  version?: number
  versionNo?: number
  widgets?: DashboardWidget[]
  createdAt?: string
  updatedAt?: string
}

export interface DashboardWidget {
  id?: number
  widgetType: string
  title?: string
  x: number
  y: number
  w: number
  h: number
  z?: number
  locked?: boolean
  visible?: boolean
  dataSource?: { code?: string; params?: Record<string, unknown>; metric?: string } | null
  style?: Record<string, unknown> | null
  interaction?: Record<string, unknown> | null
  sortNo?: number
}

export interface ScreenToken {
  id: number
  name?: string | null
  token?: string
  tokenPrefix?: string
  url?: string
  dashboardId?: number
  expiresAt?: string | null
  revoked?: boolean
  lastUsedAt?: string | null
  requestCount?: number
  createdAt?: string
}

export interface Subscription {
  id: number
  reportCode?: string
  reportDefId?: number | null
  name?: string
  cron: string
  channels: string[]
  recipients?: string | null
  withChart?: boolean
  enabled?: boolean
  lastRunAt?: string | null
}

// ------------------------------------------------------------------ 图表
export interface ChartSeriesInput {
  name: string
  data: Array<number | null>
  type?: 'line' | 'bar'
  axis?: 0 | 1
  stack?: string
  color?: string
  area?: boolean
}
