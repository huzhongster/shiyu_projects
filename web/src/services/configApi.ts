/**
 * `/api/v1/config/*` 的类型化封装。
 *
 * 每个资源的字段名与后端响应严格一致；列表类接口在后端不可达时回落到
 * `configMock.ts` 的演示数据（写操作同样落到内存演示库，保证离线也能点通）。
 */

import { http } from './http'
import { mockList, mockRemove, mockSave } from './configMock'
import type { MockResource } from './configMock'
import { withFallback } from './resilient'

export type Query = Record<string, unknown>

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface AuditFields {
  id: number
  status?: string
  createdAt?: string
  updatedAt?: string
  version?: number
}

export interface CustomField extends AuditFields {
  entity: string
  fieldKey: string
  label: string
  fieldType: string
  options: unknown
  required: boolean
  defaultValue: unknown
  sortNo: number
  enabled: boolean
  /** 存储分层：HOT=真实列 / WARM=JSON 列 / COLD=行存值表。 */
  layer?: string | null
  /** 进报表（可聚合分组）。 */
  reportable?: boolean
  /** 可筛选（含 `cf.<key>` 关键词检索）。 */
  searchable?: boolean
  hotColumn?: string | null
}

/** `PUT /config/custom-fields/{id}/layer` 的返回。 */
export interface FieldLayerResult {
  id: number
  entity: string
  fieldKey: string
  layer: string
  layerLabel: string
  reportable: boolean
  searchable: boolean
  hotSaturated: boolean
  job: unknown
}

export interface FormLayout extends AuditFields {
  entity: string
  scene: string
  name: string
  layout: unknown
  isDefault: boolean
}

export interface NumberRule extends AuditFields {
  ruleKey: string
  name?: string
  entity?: string
  prefix: string
  separator?: string
  datePattern: string
  digits: number
  resetCycle: string
  sample?: string
  inherited?: boolean
  enabled?: boolean
}

export interface ValidateRule extends AuditFields {
  entity: string
  code: string
  name: string
  trigger: string
  expression: string
  message: string
  level: string
  enabled: boolean
}

export interface PrintTemplate extends AuditFields {
  code: string
  name: string
  entity: string
  paper: string
  content: unknown
  variables: unknown
  isDefault: boolean
}

export interface CustomEvent extends AuditFields {
  code: string
  name: string
  event: string
  action: string
  config: unknown
  enabled: boolean
}

export interface EventLog extends AuditFields {
  event: string
  entity: string
  entityId: number
  payload: unknown
  result: string
  message: string
  firedAt: string
}

export interface ViewConfig extends AuditFields {
  entity: string
  name: string
  columns: unknown
  sort: unknown
  filters: unknown
  isDefault: boolean
  isShared: boolean
  userId?: number
}

export interface FilterScheme extends AuditFields {
  entity: string
  name: string
  filters: unknown
  isDefault: boolean
  isShared: boolean
  userId?: number
}

export interface MobileCardConfig extends AuditFields {
  entity: string
  fields: unknown
  actions: unknown
  style: unknown
}

type Payload = Record<string, unknown>

/** 分页接口：`pageSize` 上限 200。 */
function paged<T>(path: string) {
  return (query: Query = {}): Promise<PageData<T>> =>
    withFallback(
      () => http.get<PageData<T>>(path, { query: { page: 1, pageSize: 200, ...query } }),
      () => {
        const rows = mockList(resourceOf(path), query) as unknown as T[]
        return { list: rows, total: rows.length, page: 1, pageSize: rows.length, totalPages: 1 }
      },
    )
}

/** 非分页接口：后端直接返回数组。 */
function arrayed<T>(path: string) {
  return (query: Query = {}): Promise<T[]> =>
    withFallback(
      () => http.get<T[]>(path, { query }),
      () => mockList(resourceOf(path), query) as unknown as T[],
    )
}

function resourceOf(path: string): MockResource {
  const key = path.replace(/^\//, '').split('?')[0] ?? ''
  const map: Record<string, MockResource> = {
    'config/custom-fields': 'customFields',
    'config/custom-fields/active': 'customFields',
    'config/layouts': 'layouts',
    'config/number-rules': 'numberRules',
    'config/validate-rules': 'validateRules',
    'config/print-templates': 'printTemplates',
    'config/custom-events': 'customEvents',
    'config/custom-events/logs': 'eventLogs',
    'config/views': 'views',
    'config/filter-schemes': 'filterSchemes',
    'config/mobile-cards': 'mobileCards',
  }
  return map[key] ?? 'customFields'
}

/** 写操作：后端失败时才降级到内存演示库。 */
function write<T>(method: 'POST' | 'PUT', path: string) {
  return (payload: Payload): Promise<T> =>
    withFallback(
      () => (method === 'POST' ? http.post<T>(path, payload) : http.put<T>(path, payload)),
      () => mockSave(resourceOf(path), payload) as unknown as T,
    )
}

function drop(path: string) {
  return (id: number): Promise<void> =>
    withFallback(
      async () => {
        await http.delete<unknown>(`${path}/${id}`)
      },
      () => {
        mockRemove(resourceOf(path), id)
      },
    )
}

/* ------------------------------------------------------------------ 自定义字段 */
export const customFieldsApi = {
  list: paged<CustomField>('/config/custom-fields'),
  active: arrayed<CustomField>('/config/custom-fields/active'),
  create: write<CustomField>('POST', '/config/custom-fields'),
  update: (id: number, payload: Payload) =>
    withFallback(
      () => http.put<CustomField>(`/config/custom-fields/${id}`, payload),
      () => mockSave('customFields', { ...payload, id }) as unknown as CustomField,
    ),
  remove: drop('/config/custom-fields'),
  /** 声明字段用途（进报表 / 可筛选），命中热层会排队升列。 */
  declare: (id: number, payload: { reportable?: boolean; searchable?: boolean }) =>
    withFallback(
      () => http.put<FieldLayerResult>(`/config/custom-fields/${id}/layer`, payload),
      () =>
        ({
          id,
          entity: '',
          fieldKey: '',
          layer: payload.reportable && payload.searchable ? 'WARM' : 'COLD',
          layerLabel: payload.reportable && payload.searchable ? '温层' : '冷层',
          reportable: Boolean(payload.reportable),
          searchable: Boolean(payload.searchable),
          hotSaturated: false,
          job: null,
        }) as FieldLayerResult,
    ),
}

/* ------------------------------------------------------------------ 表单布局 */
export const layoutsApi = {
  list: arrayed<FormLayout>('/config/layouts'),
  save: write<FormLayout>('POST', '/config/layouts'),
  remove: drop('/config/layouts'),
}

/* ------------------------------------------------------------------ 编号规则 */
export const numberRulesApi = {
  list: arrayed<NumberRule>('/config/number-rules'),
  save: write<NumberRule>('POST', '/config/number-rules'),
  preview: (ruleKey: string) =>
    withFallback(
      () => http.get<string>('/config/number-rules/preview', { query: { rule_key: ruleKey } }),
      () => `${ruleKey.toUpperCase()}${new Date().toISOString().slice(0, 10).replace(/-/g, '')}0001`,
    ),
}

/* ------------------------------------------------------------------ 校验规则 */
export const validateRulesApi = {
  list: paged<ValidateRule>('/config/validate-rules'),
  create: write<ValidateRule>('POST', '/config/validate-rules'),
  update: (id: number, payload: Payload) =>
    withFallback(
      () => http.put<ValidateRule>(`/config/validate-rules/${id}`, payload),
      () => mockSave('validateRules', { ...payload, id }) as unknown as ValidateRule,
    ),
  remove: drop('/config/validate-rules'),
}

/* ------------------------------------------------------------------ 打印模板 */
export const printTemplatesApi = {
  list: paged<PrintTemplate>('/config/print-templates'),
  detail: (id: number) => http.get<PrintTemplate>(`/config/print-templates/${id}`),
  save: write<PrintTemplate>('POST', '/config/print-templates'),
  remove: drop('/config/print-templates'),
}

/* ------------------------------------------------------------------ 自定义事件 */
export const customEventsApi = {
  list: paged<CustomEvent>('/config/custom-events'),
  save: write<CustomEvent>('POST', '/config/custom-events'),
  remove: drop('/config/custom-events'),
  logs: paged<EventLog>('/config/custom-events/logs'),
}

/* ------------------------------------------------------------------ 列表视图 */
export const viewsApi = {
  list: arrayed<ViewConfig>('/config/views'),
  save: write<ViewConfig>('POST', '/config/views'),
  remove: drop('/config/views'),
}

/* ------------------------------------------------------------------ 筛选方案 */
export const filterSchemesApi = {
  list: arrayed<FilterScheme>('/config/filter-schemes'),
  save: write<FilterScheme>('POST', '/config/filter-schemes'),
  remove: drop('/config/filter-schemes'),
}

/* ------------------------------------------------------------------ 移动端卡片 */
export const mobileCardsApi = {
  list: arrayed<MobileCardConfig>('/config/mobile-cards'),
  save: write<MobileCardConfig>('POST', '/config/mobile-cards'),
}

/** 供 `AppTable` 使用：把接口对象数组转成通用行数组。 */
export function toRows<T extends object>(rows: T[]): Record<string, unknown>[] {
  return rows as unknown as Record<string, unknown>[]
}

/** 把后端 ISO 时间裁成 `YYYY-MM-DD HH:mm`。 */export function formatDateTime(value: unknown): string {
  if (typeof value !== 'string' || !value) return '-'
  const text = value.replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

/** JSON 列的美化输出。 */
export function prettyJson(value: unknown): string {
  if (value === null || value === undefined) return ''
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
