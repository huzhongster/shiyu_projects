/**
 * 报表统一查询状态机：筛选 / 排序 / 分页 / 刷新（忽略缓存）。
 *
 * 页面只需给报表编码与初始筛选，其余（loading、error、离线降级、
 * 合计行、缓存命中提示）都由这里维护。
 */

import { computed, reactive, ref, type Ref } from 'vue'
import { reportApi } from '../../../services/reportApi'
import { offlineMode } from '../../../services/resilient'
import type {
  ReportColumnMeta,
  ReportKpi,
  ReportQueryRequest,
  ReportQueryResponse,
  ReportRow,
} from '../../../services/reportTypes'

export interface ReportQueryOptions {
  pageSize?: number
  /** 初始筛选（日期范围通常由页面按「本月 1 日 → 今天」给出）。 */
  initial?: ReportQueryRequest
}

export interface SortState {
  field: string
  direction: 'asc' | 'desc'
}

export function useReportQuery(code: string, options: ReportQueryOptions = {}) {
  const filters = reactive<ReportQueryRequest>({ ...(options.initial ?? {}) })
  const data = ref<ReportQueryResponse | null>(null) as Ref<ReportQueryResponse | null>
  const loading = ref(false)
  const error = ref<unknown>(null)
  const page = ref(1)
  const pageSize = ref(options.pageSize ?? 50)
  const sort = ref<SortState | null>(null)
  const lastQueryAt = ref<string>('')
  let token = 0

  const rows = computed<ReportRow[]>(() => data.value?.rows ?? [])
  const columns = computed<ReportColumnMeta[]>(() => data.value?.columns ?? [])
  const kpis = computed<ReportKpi[]>(() => data.value?.kpis ?? [])
  const totals = computed<Record<string, number>>(() => data.value?.totals ?? {})
  const total = computed(() => data.value?.total ?? 0)
  const pageCount = computed(() => data.value?.pageCount ?? 1)
  const isEmpty = computed(() => !loading.value && rows.value.length === 0)
  const isDemo = computed(() => offlineMode.value)

  function request(overrides: Partial<ReportQueryRequest> = {}): ReportQueryRequest {
    return {
      ...filters,
      ...(sort.value ? { sort: sort.value.field, order: sort.value.direction } : {}),
      page: page.value,
      pageSize: pageSize.value,
      ...overrides,
    } as ReportQueryRequest
  }

  async function query(overrides: Partial<ReportQueryRequest> = {}): Promise<void> {
    const current = ++token
    loading.value = true
    error.value = null
    try {
      const result = await reportApi.query(code, request(overrides))
      if (current !== token) return
      data.value = result
      lastQueryAt.value = result.computedAt
    } catch (err) {
      if (current !== token) return
      error.value = err
      data.value = null
    } finally {
      if (current === token) loading.value = false
    }
  }

  /** 跳过服务端缓存重算（工具条「刷新」按钮）。 */
  async function refresh(): Promise<void> {
    await query({ refresh: 1 })
  }

  function applyFilters(next: Partial<ReportQueryRequest> = {}): void {
    Object.assign(filters, next)
    page.value = 1
    void query()
  }

  function resetFilters(next: Partial<ReportQueryRequest> = {}): void {
    for (const key of Object.keys(filters)) delete filters[key as keyof ReportQueryRequest]
    Object.assign(filters, next)
    page.value = 1
    sort.value = null
    void query()
  }

  function toggleSort(field: string): void {
    if (sort.value?.field !== field) {
      sort.value = { field, direction: 'desc' }
    } else if (sort.value.direction === 'desc') {
      sort.value = { field, direction: 'asc' }
    } else {
      sort.value = null
    }
    void query()
  }

  function setPage(next: number): void {
    page.value = Math.max(1, next)
    void query()
  }

  function setPageSize(next: number): void {
    pageSize.value = next
    page.value = 1
    void query()
  }

  return {
    code,
    filters,
    data,
    rows,
    columns,
    kpis,
    totals,
    total,
    page,
    pageSize,
    pageCount,
    sort,
    loading,
    error,
    isEmpty,
    isDemo,
    lastQueryAt,
    query,
    refresh,
    applyFilters,
    resetFilters,
    toggleSort,
    setPage,
    setPageSize,
  }
}

/** 生成「本月 1 日 → 今天」的默认区间（YYYY-MM-DD）。 */
export function defaultMonthRange(today = new Date()): { dateFrom: string; dateTo: string } {
  const pad = (value: number) => String(value).padStart(2, '0')
  const to = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`
  const from = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-01`
  return { dateFrom: from, dateTo: to }
}
