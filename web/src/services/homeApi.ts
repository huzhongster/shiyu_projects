/**
 * 首页驾驶舱 API：`/reports/home/{overview,todos,trends}`。
 *
 * 三个接口都是**标量聚合**，不返回明细行；后端按租户 + 区间做 20 秒缓存，
 * 传 `refresh: 1` 可强制重算。
 *
 * 与其它域一致走 `withFallback`：后端不可达时回落到本地演示数据，
 * 页面据 `offlineMode` 显示「演示数据」角标。
 */

import { http } from './http'
import { withFallback } from './resilient'

const BASE = '/reports/home'

export type HomeScopeKey =
  | 'today'
  | 'yesterday'
  | 'delivery3'
  | 'batch'
  | 'month'
  | 'custom'
export type HomeTodoLevel = 'info' | 'warn' | 'danger'

/** 快捷时间区间的 AI 角标类型：`due_soon` 临期 / `running` 在产。 */
export type TimeScopeBadge = 'due_soon' | 'running' | null

export interface TimeScope {
  key: HomeScopeKey
  label: string
  dateFrom: string
  dateTo: string
  hint: string
  badge: TimeScopeBadge
  badgeLabel: string | null
  recommended: boolean
}

export interface TimeScopes {
  asOf: string
  /** AI 推荐的时间口径（默认落在推荐项上）。 */
  recommended: HomeScopeKey
  /** 推荐理由（一句话，可直接展示）。 */
  reason: string
  items: TimeScope[]
}

export interface HomeSparkPoint {
  date: string
  goodQty: number
  defectQty: number
  reportCount: number
}

export interface HomeProduction {
  woOpen: number
  woRunning: number
  woDelayed: number
  woDueSoon: number
  avgProgress: number
  planQty: number
  goodQty: number
  defectQty: number
  defectRate: number
  reportCount: number
  todayGoodQty: number
  todayDefectQty: number
  todayDefectRate: number
  todayReportCount: number
  yesterdayGoodQty: number
  last7GoodQty: number
  last7DefectQty: number
  last7DefectRate: number
  last7ReportCount: number
  spark: HomeSparkPoint[]
}

export interface HomeInventory {
  skuCount: number
  zeroSkuCount: number
  belowSafetyCount: number
  openAlertCount: number
  warehouseCount: number
  totalQty: number
  totalAmount: number
  todayInQty: number
  todayOutQty: number
}

export interface HomePurchase {
  openOrders: number
  pendingQty: number
  amount: number
  overdueLines: number
}

export interface HomeSales {
  openOrders: number
  pendingQty: number
  amount: number
  overdue: number
}

export interface HomeQuality {
  defectQty: number
  defectRate: number
  topItem: string
  topItemQty: number
  openDefects: number
  reworkOpen: number
}

export interface HomeWage {
  periodMonth: string
  isCurrentPeriod: boolean
  payableAmount: number
  employeeCount: number
  locked: boolean
}

export interface HomeScope {
  key: HomeScopeKey
  dateFrom: string
  dateTo: string
}

export interface HomeOverview {
  asOf: string
  scope: HomeScope
  production: HomeProduction
  inventory: HomeInventory
  purchase: HomePurchase
  sales: HomeSales
  quality: HomeQuality
  wage: HomeWage
  cacheHit: boolean
}

export interface HomeTodoItem {
  key: string
  label: string
  count: number
  level: HomeTodoLevel
  link: string
  hint: string
  /** 0~100 的**确定性**优先级（后端公式：等级基础分 + 条数饱和 + 逾期加成）。 */
  priority?: number
  /** 该待办最早一条逾期了几天（非逾期类为 0）。 */
  overdueDays?: number
  /** 建议处置时限（ISO 字符串，后端按 SLA 算出）。 */
  slaDueAt?: string
  /** 0~1 的延误风险经验值，只用来决定红色深浅，不是概率。 */
  estDelayRisk?: number
  /** 历史上最常处置该待办的同事姓名；为空表示没有历史。 */
  recommendAssignee?: string | null
  recommendReason?: string
}

export interface HomeTodos {
  asOf: string
  kinds: number
  total: number
  items: HomeTodoItem[]
  cacheHit: boolean
}

export interface HomeTrendSeries {
  name: string
  type?: string
  data: number[]
  unit?: string
  axis?: number
}

export interface HomeTrendKpi {
  key: string
  label: string
  value: number
  unit?: string
  tone?: string
}

export interface HomeTrends {
  asOf: string
  days: number
  granularity: string
  dateFrom: string
  dateTo: string
  categories: string[]
  series: HomeTrendSeries[]
  kpis: HomeTrendKpi[]
  summary: Record<string, number | undefined>
  cacheHit: boolean
}

export interface HomeOverviewQuery {
  scope?: HomeScopeKey
  dateFrom?: string
  dateTo?: string
  refresh?: boolean
}

function dayKey(offset: number): string {
  return new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10)
}

/** 演示数据：与真实接口同结构，数字固定可预期（不随刷新抖动）。 */
function mockOverview(query: HomeOverviewQuery): HomeOverview {
  const scope = query.scope ?? 'today'
  const spark: HomeSparkPoint[] = Array.from({ length: 7 }, (_, index) => {
    const weight = [0.9, 0.62, 0.71, 0.45, 0.28, 0, 0][index] ?? 0.4
    return {
      date: dayKey(index - 6),
      goodQty: Math.round(2680 * weight * 10) / 10,
      defectQty: Math.round(52 * weight * 10) / 10,
      reportCount: Math.round(24 * weight),
    }
  })
  const last7Good = Math.round(spark.reduce((sum, row) => sum + row.goodQty, 0) * 10) / 10
  const last7Defect = Math.round(spark.reduce((sum, row) => sum + row.defectQty, 0) * 10) / 10
  const today = spark[6] ?? { goodQty: 0, defectQty: 0, reportCount: 0 }
  const yesterday = spark[5] ?? { goodQty: 0, defectQty: 0, reportCount: 0 }
  const ratio = scope === 'yesterday' ? 0.62 : scope === 'month' ? 9.4 : 1
  const periodGood = Math.round(today.goodQty * ratio * 10) / 10
  const periodDefect = Math.round(today.defectQty * ratio * 10) / 10
  const periodTotal = periodGood + periodDefect
  return {
    asOf: new Date().toLocaleString('zh-CN', { hour12: false }),
    scope: {
      key: scope,
      dateFrom: query.dateFrom ?? (scope === 'yesterday' ? dayKey(-1) : dayKey(0)),
      dateTo: query.dateTo ?? (scope === 'month' ? dayKey(0) : scope === 'yesterday' ? dayKey(-1) : dayKey(0)),
    },
    production: {
      woOpen: 26,
      woRunning: 19,
      woDelayed: 12,
      woDueSoon: 5,
      avgProgress: 35.4,
      planQty: 10360,
      goodQty: periodGood,
      defectQty: periodDefect,
      defectRate: periodTotal ? Math.round((periodDefect / periodTotal) * 10000) / 100 : 0,
      reportCount: Math.round(today.reportCount * ratio),
      todayGoodQty: today.goodQty,
      todayDefectQty: today.defectQty,
      todayDefectRate: today.goodQty + today.defectQty
        ? Math.round((today.defectQty / (today.goodQty + today.defectQty)) * 10000) / 100
        : 0,
      todayReportCount: today.reportCount,
      yesterdayGoodQty: yesterday.goodQty,
      last7GoodQty: last7Good,
      last7DefectQty: last7Defect,
      last7DefectRate: last7Good + last7Defect
        ? Math.round((last7Defect / (last7Good + last7Defect)) * 10000) / 100
        : 0,
      last7ReportCount: spark.reduce((sum, row) => sum + row.reportCount, 0),
      spark,
    },
    inventory: {
      skuCount: 23,
      zeroSkuCount: 2,
      belowSafetyCount: 1,
      openAlertCount: 1,
      warehouseCount: 3,
      totalQty: 19369.2533,
      totalAmount: 564082.61,
      todayInQty: 0,
      todayOutQty: 0,
    },
    purchase: { openOrders: 16, pendingQty: 4849, amount: 187733, overdueLines: 21 },
    sales: { openOrders: 15, pendingQty: 1114, amount: 1464339.55, overdue: 5 },
    quality: {
      defectQty: periodDefect,
      defectRate: periodTotal ? Math.round((periodDefect / periodTotal) * 10000) / 100 : 0,
      topItem: '尺寸超差',
      topItemQty: 2,
      openDefects: 0,
      reworkOpen: 0,
    },
    wage: {
      periodMonth: dayKey(0).slice(0, 7),
      isCurrentPeriod: false,
      payableAmount: 94766.48,
      employeeCount: 3,
      locked: false,
    },
    cacheHit: false,
  }
}

function mockTodos(): HomeTodos {
  const items: HomeTodoItem[] = [
    { key: 'approval', label: '待审批报工', count: 1, level: 'warn', link: '/rpt/RPT-01', hint: '提交后需审批才计入产量与工资' },
    { key: 'dispatch', label: '待派工任务', count: 6, level: 'info', link: '/wo/WO-05', hint: 'PENDING / READY 状态的工序任务' },
    { key: 'overdueWo', label: '逾期未完工工单', count: 12, level: 'danger', link: '/rs/RS-01', hint: '计划完工已过但仍未结案' },
    { key: 'dueSoonWo', label: '3 天内到期工单', count: 5, level: 'warn', link: '/rs/RS-01', hint: '含今天，不含已逾期' },
    { key: 'pendingAudit', label: '待审核单据', count: 5, level: 'warn', link: '/pur/PUR-01', hint: '采购 / 销售 / 库存单据处于待审核' },
    { key: 'overduePurchase', label: '逾期采购行', count: 21, level: 'danger', link: '/pur/PUR-06', hint: '交期已过且仍有未收货数量' },
    { key: 'overdueDelivery', label: '逾期未发货订单', count: 5, level: 'danger', link: '/sal/SAL-03', hint: '交货日期已过、仍有未发货数量' },
    { key: 'stockAlert', label: '库存预警', count: 1, level: 'warn', link: '/inv/INV-10', hint: '低于安全库存或呆滞未处理' },
    { key: 'device', label: '设备保养到期', count: 1, level: 'info', link: '/qc/EQ-02', hint: '下次保养日期已到或已过' },
  ]
  return {
    asOf: new Date().toLocaleString('zh-CN', { hour12: false }),
    kinds: items.length,
    total: items.reduce((sum, item) => sum + item.count, 0),
    items,
    cacheHit: false,
  }
}

function mockTrends(days: number, granularity: string, dateTo?: string): HomeTrends {
  const anchor = dateTo ? new Date(`${dateTo}T00:00:00`).getTime() : Date.now()
  const categories = Array.from({ length: days }, (_, index) =>
    new Date(anchor + (index - days + 1) * 86_400_000).toISOString().slice(0, 10),
  )
  const good = categories.map((_, index) => Math.round(2100 + 620 * Math.sin(index / 2.2) + index * 9))
  const defect = categories.map((_, index) => Math.max(6, Math.round(38 + 22 * Math.cos(index / 1.7))))
  const rate = good.map((value, index) => {
    const bad = defect[index] ?? 0
    return value + bad ? Math.round((bad / (value + bad)) * 10000) / 100 : 0
  })
  const totalGood = good.reduce((sum, value) => sum + value, 0)
  const totalDefect = defect.reduce((sum, value) => sum + value, 0)
  return {
    asOf: new Date().toLocaleString('zh-CN', { hour12: false }),
    days,
    granularity,
    dateFrom: categories[0] ?? dayKey(0),
    dateTo: categories[categories.length - 1] ?? dayKey(0),
    categories,
    series: [
      { name: '良品数', type: 'bar', data: good, unit: '件', axis: 0 },
      { name: '不良数', type: 'bar', data: defect, unit: '件', axis: 0 },
      { name: '不良率', type: 'line', data: rate, unit: '%', axis: 1 },
    ],
    kpis: [
      { key: 'totalQty', label: '总产量', value: totalGood + totalDefect, unit: '件', tone: 'brand' },
      { key: 'goodQty', label: '良品数', value: totalGood, unit: '件' },
      { key: 'defectQty', label: '不良数', value: totalDefect, unit: '件', tone: 'danger' },
      {
        key: 'defectRate',
        label: '不良率',
        value: totalGood + totalDefect
          ? Math.round((totalDefect / (totalGood + totalDefect)) * 10000) / 100
          : 0,
        unit: '%',
        tone: 'warn',
      },
    ],
    summary: { goodQty: totalGood, defectQty: totalDefect },
    cacheHit: false,
  }
}

function mockTimeScopes(): TimeScopes {
  const now = new Date()
  const monthStart = new Date(now.getFullYear(), now.getMonth(), 1).toISOString().slice(0, 10)
  const items: TimeScope[] = [
    {
      key: 'today',
      label: '今天',
      dateFrom: dayKey(0),
      dateTo: dayKey(0),
      hint: '只看今天 0 点到现在，适合早会快速过一遍',
      badge: null,
      badgeLabel: null,
      recommended: false,
    },
    {
      key: 'yesterday',
      label: '昨天',
      dateFrom: dayKey(-1),
      dateTo: dayKey(-1),
      hint: '和昨天对比，判断今天的节奏对不对',
      badge: null,
      badgeLabel: null,
      recommended: false,
    },
    {
      key: 'delivery3',
      label: '近 3 天交付',
      dateFrom: dayKey(-2),
      dateTo: dayKey(2),
      hint: '前后各 2 天的交付窗口，临期与逾期一起看',
      badge: 'due_soon',
      badgeLabel: '演示：5 张临期',
      recommended: true,
    },
    {
      key: 'batch',
      label: '本批次周期',
      dateFrom: dayKey(-6),
      dateTo: dayKey(0),
      hint: '在产工单最早开工日至今，复盘一个批次更完整',
      badge: 'running',
      badgeLabel: '演示：6 张在产',
      recommended: false,
    },
    {
      key: 'month',
      label: '本月',
      dateFrom: monthStart,
      dateTo: dayKey(0),
      hint: '本月至今累计，适合月度经营复盘',
      badge: null,
      badgeLabel: null,
      recommended: false,
    },
  ]
  return {
    asOf: now.toLocaleString('zh-CN', { hour12: false }),
    recommended: 'delivery3',
    reason: '演示数据：有交付压力，建议先看近 3 天交付窗口',
    items,
  }
}

export const homeApi = {
  /** 快捷时间区间与 AI 推荐（首页 pills 的数据源）。 */
  timeScopes: (options: { refresh?: boolean } = {}): Promise<TimeScopes> =>
    withFallback(
      () =>
        http.get<TimeScopes>(`${BASE}/time-scopes`, {
          query: { refresh: options.refresh ? 1 : undefined },
        }),
      () => mockTimeScopes(),
    ),
  /** 首页全部 KPI 卡片（生产 / 库存 / 采购 / 销售 / 质量 / 工资）。 */
  overview: (query: HomeOverviewQuery = {}): Promise<HomeOverview> =>
    withFallback(
      () =>
        http.get<HomeOverview>(`${BASE}/overview`, {
          query: {
            scope: query.scope,
            dateFrom: query.dateFrom,
            dateTo: query.dateTo,
            refresh: query.refresh ? 1 : undefined,
          },
        }),
      () => mockOverview(query),
    ),

  /** 待办清单（只含 count > 0 的项，每项自带深链）。 */
  todos: (options: { refresh?: boolean } = {}): Promise<HomeTodos> =>
    withFallback(
      () => http.get<HomeTodos>(`${BASE}/todos`, { query: { refresh: options.refresh ? 1 : undefined } }),
      () => mockTodos(),
    ),

  /** 产量趋势（按日/周/月聚合，返回可直接喂图表的序列；可指定区间）。 */
  trends: (
    options: {
      days?: number
      granularity?: 'DAY' | 'WEEK' | 'MONTH'
      dateFrom?: string
      dateTo?: string
      refresh?: boolean
    } = {},
  ): Promise<HomeTrends> => {
    const days =
      options.dateFrom || options.dateTo
        ? Math.max(
            1,
            Math.round(
              (new Date(`${options.dateTo ?? dayKey(0)}T00:00:00`).getTime() -
                new Date(`${options.dateFrom ?? dayKey(-29)}T00:00:00`).getTime()) /
                86_400_000,
            ) + 1,
          )
        : options.days ?? 30
    return withFallback(
      () =>
        http.get<HomeTrends>(`${BASE}/trends`, {
          query: {
            days: options.days,
            dateFrom: options.dateFrom,
            dateTo: options.dateTo,
            granularity: options.granularity,
            refresh: options.refresh ? 1 : undefined,
          },
        }),
      () => mockTrends(days, options.granularity ?? 'DAY', options.dateTo),
    )
  },
}
