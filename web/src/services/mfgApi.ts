/**
 * 排产甘特 + 安灯异常 API 客户端（MF-011~016 / MF-055~059）。
 *
 * 与 `rdApi` 同一约定：不做离线 mock，后端不可达时由页面 `CfgLayout` 展示错误态；
 * 后端 Decimal 以字符串返回，本层统一转 number。
 */

import { http } from './http'
import type { Tone } from './qualityTypes'

/* ------------------------------------------------------------------ 通用 */
export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

function dict(value: unknown): Record<string, string> {
  return (value ?? {}) as Record<string, string>
}

/* ------------------------------------------------------------------ 排产 */
export interface ScheduleMeta {
  laneBy: Record<string, string>
  scopeType: Record<string, string>
  exceptionKind: Record<string, string>
  rule: Record<string, string>
  mode: Record<string, string>
  taskStatus: Record<string, string>
  dayHours: number
  changeoverMinutes: number
  capacityBlock: boolean
  aiRequiresConfirm: boolean
  calendarCount: number
  defaultCalendar: string | null
}

export interface GanttBar {
  taskId: number
  woId: number
  woNo: string
  productName?: string | null
  processName?: string | null
  seq?: number | null
  planQty: number
  goodQty: number
  status: string
  statusLabel?: string | null
  tone?: string | null
  laneKey: string
  laneLabel: string
  deviceId?: number | null
  startAt: string | null
  endAt: string | null
  hours: number
  priority?: string | null
  dueAt?: string | null
  delayed: boolean
}

export interface CapacityDay {
  date: string
  used: number
  available: number
  overload: boolean
  [key: string]: unknown
}

export interface GanttLane {
  key: string
  label: string
  bars: number
  hours: number
  capacity: CapacityDay[]
  overloaded?: boolean
}

export interface ScheduleRun {
  id: number
  runNo: string
  mode: string
  rule: string
  apply?: boolean | number
  affectedCount?: number | null
  overloadCount?: number | null
  operatorName?: string | null
  createdAt?: string | null
  note?: string | null
}

export interface GanttData {
  from: string
  to: string
  laneBy: string
  days: string[]
  lanes: GanttLane[]
  bars: GanttBar[]
  unscheduled: GanttBar[]
  overload: Array<{ laneKey: string; laneLabel: string; date: string; used: number; available: number }>
  totals: { bars: number; hours: number; unscheduled: number; days: number }
  runs: ScheduleRun[]
}

export interface LoadData {
  from: string
  to: string
  days: CapacityDay[]
  totals: Record<string, number>
  overload: Array<{ laneKey?: string; laneLabel?: string; date: string; used: number; available: number }>
}

export interface AiSuggestion {
  taskId: number
  woId: number
  woNo: string
  processName?: string | null
  score: number
  reasons: string[]
  [key: string]: unknown
}

export interface AiSuggestResult {
  from: string
  suggestions: AiSuggestion[]
  affected: number
  requiresConfirm: boolean
  summary: string
}

export interface Calendar {
  id: number
  code: string
  name: string
  scopeType: string
  scopeTypeLabel?: string | null
  scopeId?: number | null
  scopeName?: string | null
  workdays: unknown
  shifts: unknown
  dailyHours: number
  isDefault: boolean
  enabled: boolean
  status: string
  remark?: string | null
  exceptionCount?: number
  exceptions?: CapacityException[]
}

export interface CapacityException {
  id: number
  calendarId: number
  scopeType: string
  scopeTypeLabel?: string | null
  scopeId?: number | null
  startDate: string
  endDate: string
  kind: string
  kindLabel?: string | null
  hours?: number | null
  deviceId?: number | null
  reason?: string | null
  remark?: string | null
}

export const scheduleApi = {
  meta: () => http.get<ScheduleMeta>('/schedule/meta'),
  gantt: (query: PageQuery) => http.get<GanttData>('/schedule/gantt', { query: clean(query) }),
  load: (query: PageQuery) => http.get<LoadData>('/schedule/load', { query: clean(query) }),
  runs: (query: PageQuery = {}) => http.get<PageData<ScheduleRun>>('/schedule/runs', { query: clean(query) }),
  drag: (taskId: number, body: Record<string, unknown>) => http.post<{ bar: GanttBar }>(`/schedule/tasks/${taskId}/drag`, body),
  autoOrder: (body: Record<string, unknown> = {}) => http.post<Record<string, unknown>>('/schedule/auto-order', body),
  apply: (body: Record<string, unknown>) => http.post<Record<string, unknown>>('/schedule/apply', body),
  insert: (body: Record<string, unknown>) => http.post<Record<string, unknown>>('/schedule/insert', body),
  aiSuggest: (query: PageQuery = {}) => http.get<AiSuggestResult>('/schedule/ai-suggest', { query: clean(query) }),
  calendars: (query: PageQuery = {}) => http.get<PageData<Calendar>>('/schedule/calendars', { query: clean(query) }),
  calendar: (id: number) => http.get<Calendar>(`/schedule/calendars/${id}`),
  createCalendar: (body: Record<string, unknown>) => http.post<Calendar>('/schedule/calendars', body),
  updateCalendar: (id: number, body: Record<string, unknown>) => http.put<Calendar>(`/schedule/calendars/${id}`, body),
  deleteCalendar: (id: number) => http.delete<{ deleted: boolean }>(`/schedule/calendars/${id}`),
  exceptions: (query: PageQuery = {}) => http.get<PageData<CapacityException>>('/schedule/exceptions', { query: clean(query) }),
  createException: (body: Record<string, unknown>) => http.post<CapacityException>('/schedule/exceptions', body),
  updateException: (id: number, body: Record<string, unknown>) => http.put<CapacityException>(`/schedule/exceptions/${id}`, body),
  deleteException: (id: number) => http.delete<{ deleted: boolean }>(`/schedule/exceptions/${id}`),
}

export function calendarDict(meta: ScheduleMeta | null): Record<string, string> {
  return dict(meta?.laneBy)
}

/* ------------------------------------------------------------------ 安灯 */
export interface AndonCall {
  id: number
  andonNo: string
  type: string
  typeLabel?: string | null
  title: string
  description?: string | null
  level: string
  levelLabel?: string | null
  status: string
  statusLabel?: string | null
  statusTone?: string | null
  woId?: number | null
  woNo?: string | null
  taskId?: number | null
  processId?: number | null
  processName?: string | null
  deviceId?: number | null
  deviceName?: string | null
  teamId?: number | null
  teamName?: string | null
  deptId?: number | null
  deptName?: string | null
  reporterId?: number | null
  reporterName?: string | null
  reportedAt?: string | null
  responseDueAt?: string | null
  resolveDueAt?: string | null
  ackedAt?: string | null
  handledAt?: string | null
  resolvedAt?: string | null
  closedAt?: string | null
  handlerId?: number | null
  handlerName?: string | null
  escalated: boolean
  escalateTo?: string | null
  isLineStop: boolean
  lineStopAt?: string | null
  lineResumeAt?: string | null
  rootCause?: string | null
  solution?: string | null
  downtimeMinutes?: number | null
  affectQty?: number | null
  pendingMinutes?: number
  overdue?: boolean
  allowedEvents: string[]
  actions?: AndonAction[]
}

export interface AndonAction {
  id: number
  andonId: number
  action: string
  actionLabel?: string | null
  fromStatus?: string | null
  toStatus?: string | null
  userName?: string | null
  note?: string | null
  createdAt?: string | null
}

export interface AndonMeta {
  type: Record<string, string>
  level: Record<string, string>
  status: Record<string, string>
  statusTones: Record<string, Tone>
  action: Record<string, string>
  defaultSlaMinutes: number
  autoEscalate: boolean
  escalateRole: string
}

export interface AndonBoardCard {
  key: string
  label: string
  value: number
  tone?: string | null
}

export interface AndonBoard {
  cards: AndonBoardCard[]
  calls: AndonCall[]
  byType: Array<{ key: string; label: string; value: number }>
  byLevel: Array<{ key: string; label: string; value: number }>
  byDept: Array<{ deptName: string; total: number; lineStop: number; overdue: number }>
  avgResponseMinutes: number
  recentClosed: AndonCall[]
}

export interface AndonStats {
  from: string
  to: string
  total: number
  open: number
  escalated: number
  lineStop: number
  downtimeMinutes: number
  avgResponseMinutes: number
  avgResolveMinutes: number
  byStatus: Array<{ key: string; label: string; value: number }>
  byType: Array<{ key: string; label: string; value: number }>
  byLevel: Array<{ key: string; label: string; value: number }>
  byDay: Array<{ date: string; total: number; closed: number }>
}

export interface AndonSlaRule {
  id: number
  type: string
  typeLabel?: string | null
  level: string
  levelLabel?: string | null
  responseMinutes: number
  resolveMinutes: number
  escalateRole?: string | null
  enabled: boolean
  status?: string | null
  remark?: string | null
}

export const andonApi = {
  meta: () => http.get<AndonMeta>('/andon/meta'),
  page: (query: PageQuery) => http.get<PageData<AndonCall>>('/andon', { query: clean(query) }),
  detail: (id: number) => http.get<AndonCall>(`/andon/${id}`),
  create: (body: Record<string, unknown>) => http.post<AndonCall>('/andon', body),
  act: (id: number, event: string, body: Record<string, unknown> = {}) =>
    http.post<AndonCall>(`/andon/${id}/${event.toLowerCase()}`, body),
  escalate: (id: number, body: Record<string, unknown> = {}) =>
    http.post<AndonCall>(`/andon/${id}/escalate`, body),
  escalateScan: () => http.post<{ enabled: boolean; escalated: number; items: AndonCall[] }>('/andon/escalate-scan', {}),
  board: () => http.get<AndonBoard>('/andon/board'),
  stats: (query: PageQuery = {}) => http.get<AndonStats>('/andon/stats', { query: clean(query) }),
  actions: (query: PageQuery = {}) => http.get<PageData<AndonAction>>('/andon/actions', { query: clean(query) }),
  slaRules: (query: PageQuery = {}) => http.get<PageData<AndonSlaRule>>('/andon/sla-rules', { query: clean(query) }),
  createSla: (body: Record<string, unknown>) => http.post<AndonSlaRule>('/andon/sla-rules', body),
  updateSla: (id: number, body: Record<string, unknown>) => http.put<AndonSlaRule>(`/andon/sla-rules/${id}`, body),
  deleteSla: (id: number) => http.delete<{ deleted: boolean }>(`/andon/sla-rules/${id}`),
}
