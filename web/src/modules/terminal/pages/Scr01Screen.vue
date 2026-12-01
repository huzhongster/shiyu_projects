<script setup lang="ts">
/**
 * SCR-01 数据大屏·播放态。
 *
 * 凭 `?token=` 匿名解析已发布看板（`/screen/play/{token}`），
 * 按组件声明的数据源逐块取数（`/screen/play/{token}/data`），
 * 10s 轮询 + 离线降级 + 全屏 + 无人值守光标隐藏。
 * 全程无弹窗：令牌失效、离线、延迟均以整页态或角标呈现。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { BaseChart } from '@/components/charts'
import { screenApi } from '@/services/reportApi'
import type { ReportQueryResponse } from '@/services/reportTypes'

interface ScreenWidget {
  id?: number
  widgetType?: string
  title?: string
  dataSource?: { code?: string; metric?: string; params?: Record<string, unknown> } | null
  style?: { color?: string; fontSize?: number; theme?: string; background?: string } | null
  interaction?: { drill?: boolean; target?: string; carousel?: boolean } | null
  x?: number
  y?: number
  w?: number
  h?: number
  z?: number
  visible?: boolean
}

interface ScreenSnapshot {
  dashboardId?: number
  code?: string
  name?: string
  canvasW?: number
  canvasH?: number
  grid?: number
  theme?: string
  refreshInterval?: number
  carouselInterval?: number
  versionNo?: number
  widgets?: ScreenWidget[]
}

type PageState = 'loading' | 'ready' | 'invalid' | 'offline'

const PALETTE = ['#F2681F', '#00C3E9', '#FA8C16', '#FF433A', '#722ED1', '#EB2F96', '#13C2C2']
const REFRESH_MIN = 10

const route = useRoute()
const token = computed(() => {
  const value = route.query.token
  return typeof value === 'string' ? value : ''
})

const state = ref<PageState>('loading')
const message = ref('')
const snapshot = ref<ScreenSnapshot | null>(null)
const datasets = ref<Record<string, ReportQueryResponse>>({})
const loading = ref(false)
const failedFetch = ref(false)
const lastUpdated = ref<Date | null>(null)
const clock = ref(new Date())
const cursorHidden = ref(false)
const scale = ref(1)

let pollTimer: number | null = null
let clockTimer: number | null = null
let cursorTimer: number | null = null
let refreshSeconds = 30

const canvasW = computed(() => snapshot.value?.canvasW ?? 1920)
const canvasH = computed(() => snapshot.value?.canvasH ?? 1080)
const widgets = computed<ScreenWidget[]>(() =>
  (snapshot.value?.widgets ?? [])
    .filter((item) => item.visible !== false)
    .slice()
    .sort((a, b) => (a.z ?? 0) - (b.z ?? 0)),
)
const boardName = computed(() => snapshot.value?.name ?? '车间生产看板')

const invalidText = computed(() => {
  const guidance = '请管理员在「数据大屏·设计态」重新发布，并更新投放链接'
  if (!message.value) return guidance
  if (message.value.includes('播放链接无效')) return guidance
  return message.value
})

const secondsAgo = computed(() => {
  if (!lastUpdated.value) return 0
  return Math.max(0, Math.floor((clock.value.getTime() - lastUpdated.value.getTime()) / 1000))
})

const statusKind = computed<'ok' | 'delay' | 'offline'>(() => {
  if (state.value === 'offline' || failedFetch.value) return 'offline'
  if (secondsAgo.value > 30) return 'delay'
  return 'ok'
})

const statusText = computed(() => {
  if (statusKind.value === 'offline') {
    return lastUpdated.value
      ? `离线快照 · 数据更新于 ${formatTime(lastUpdated.value)}`
      : '离线快照 · 尚未取到数据'
  }
  if (statusKind.value === 'delay') return `数据延迟 ${secondsAgo.value}s`
  return lastUpdated.value ? `更新于 ${formatTime(lastUpdated.value)}` : '正在取数'
})

const dateText = computed(() => {
  const now = clock.value
  const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][now.getDay()] ?? ''
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${week} ${pad(now.getHours())}:${pad(now.getMinutes())}`
})

const canvasStyle = computed(() => ({
  width: `${canvasW.value}px`,
  height: `${canvasH.value}px`,
  transform: `scale(${scale.value})`,
}))

const lastError = ref('')

// ------------------------------------------------------------------ 工具
function formatTime(value: Date): string {
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`
}

function formatNumber(value: unknown, format?: string): string {
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return '—'
  if (format === '百分比') return `${parsed.toFixed(1)}%`
  if (format === '1 位小数') return parsed.toFixed(1)
  if (format === '2 位小数') return parsed.toFixed(2)
  return parsed.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
}

function compact(value: unknown): string {
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return '—'
  if (Math.abs(parsed) >= 10000) return `${(parsed / 10000).toFixed(1)}万`
  return parsed.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
}

function isNumericColumn(type: string): boolean {
  return type === 'number' || type === 'money' || type === 'percent'
}

function numericKeys(code: string): string[] {
  const data = datasets.value[code]
  if (!data) return []
  return (data.columns ?? []).filter((column) => isNumericColumn(column.type)).map((column) => column.key)
}

/** 排行/占比的「名称列」：优先标签列（工序、状态），否则取取值种类最少的文本列。 */
function labelKey(code: string): string {
  const data = datasets.value[code]
  if (!data) return ''
  const rows = data.rows ?? []
  const texts = (data.columns ?? []).filter((item) => !isNumericColumn(item.type))
  if (!texts.length) return data.columns?.[0]?.key ?? ''
  const tagged = texts.find((item) => item.type === 'tag')
  if (tagged) return tagged.key
  let best = texts[0]?.key ?? ''
  let bestCount = Number.POSITIVE_INFINITY
  for (const column of texts) {
    const count = new Set(rows.map((row) => String(row[column.key] ?? ''))).size
    if (count < bestCount) {
      bestCount = count
      best = column.key
    }
  }
  return best
}

// ------------------------------------------------------------------ 取数
function widgetCode(widget: ScreenWidget): string {
  return String(widget.dataSource?.code ?? '')
}

const dataCodes = computed(() => {
  const set = new Set<string>()
  for (const widget of widgets.value) {
    const code = widgetCode(widget)
    if (code) set.add(code)
  }
  return [...set]
})

async function fetchAll(): Promise<void> {
  if (!token.value) return
  loading.value = true
  try {
    const board = await screenApi.play(token.value)
    snapshot.value = board as ScreenSnapshot
    const configured = Number(snapshot.value.refreshInterval ?? 30)
    refreshSeconds = Number.isFinite(configured) && configured > 0 ? Math.max(REFRESH_MIN, configured) : 30

    const results = await Promise.all(
      dataCodes.value.map(async (code) => {
        try {
          const data = await screenApi.playData(token.value, code, { pageSize: 50 })
          return [code, data] as const
        } catch {
          return [code, null] as const
        }
      }),
    )
    const next: Record<string, ReportQueryResponse> = {}
    let failures = 0
    for (const [code, data] of results) {
      if (data) next[code] = data
      else failures += 1
    }
    datasets.value = next
    failedFetch.value = results.length > 0 && failures === results.length
    state.value = failedFetch.value && !Object.keys(next).length ? 'offline' : 'ready'
    lastUpdated.value = new Date()
    lastError.value = ''
  } catch (error) {
    const text = error instanceof Error ? error.message : '播放链接无效或已失效'
    if (!snapshot.value) {
      state.value = 'invalid'
      message.value = text
    } else {
      state.value = 'offline'
      failedFetch.value = true
      lastError.value = text
    }
  } finally {
    loading.value = false
  }
}

function schedule(): void {
  if (pollTimer) window.clearInterval(pollTimer)
  pollTimer = window.setInterval(() => {
    if (document.hidden) return
    void fetchAll()
  }, refreshSeconds * 1000)
}

async function retry(): Promise<void> {
  state.value = snapshot.value ? 'ready' : 'loading'
  await fetchAll()
  if (state.value === 'ready') failedFetch.value = false
  schedule()
}

// ------------------------------------------------------------------ 视图
function onResize(): void {
  scale.value = Math.min(window.innerWidth / canvasW.value, window.innerHeight / canvasH.value)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'f' || event.key === 'F') {
    void toggleFullscreen()
  }
}

async function toggleFullscreen(): Promise<void> {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch {
    /* 浏览器策略拦截：无动作、无报错 */
  }
}

function onPointerMove(): void {
  cursorHidden.value = false
  if (cursorTimer) window.clearTimeout(cursorTimer)
  cursorTimer = window.setTimeout(() => {
    cursorHidden.value = true
  }, 3000)
}

function authorize(): void {
  const current = new URL(window.location.href)
  const value = current.searchParams.get('token') ?? ''
  if (!value) {
    message.value = '缺少播放令牌，请管理员重新生成看板码'
    return
  }
  state.value = 'loading'
  message.value = ''
  void fetchAll().then(schedule)
}

// ------------------------------------------------------------------ 图表
interface SeriesLike {
  name: string
  type: string
  data: unknown[]
  axis?: number
  stack?: string
  area?: boolean
}

function columnLabel(code: string, key: string): string {
  const data = datasets.value[code]
  const column = (data?.columns ?? []).find((item) => item.key === key)
  return column?.label ?? key
}

/** 后端给了 chart 就用 chart；否则从明细前 8 行 + 数值列现搭一个。 */
function chartSeries(code: string): { categories: string[]; series: SeriesLike[] } {
  const data = datasets.value[code]
  const chart = data?.chart
  if (chart?.series?.length) {
    return {
      categories: (chart.categories ?? []).map((item) => String(item)),
      series: chart.series.map((item) => ({
        name: item.name,
        type: item.type === 'bar' ? 'bar' : 'line',
        data: [...item.data],
        axis: item.axis,
        stack: item.stack,
        area: item.area,
      })),
    }
  }
  const rows = data?.rows ?? []
  const key = labelKey(code)
  const numeric = numericKeys(code).slice(0, 2)
  if (!rows.length || !numeric.length) return { categories: [], series: [] }
  const sliced = rows.slice(0, 8)
  return {
    categories: sliced.map((row) => String(row[key] ?? '—')),
    series: numeric.map((field, index) => ({
      name: columnLabel(code, field),
      type: index === 0 ? 'line' : 'bar',
      data: sliced.map((row) => Number(row[field] ?? 0)),
      axis: 0,
    })),
  }
}

function lineOption(code: string): Record<string, unknown> {
  const { categories, series: raw } = chartSeries(code)
  if (!raw.length) return {}
  const series = raw.map((item, index) => ({
    name: item.name,
    type: item.type,
    yAxisIndex: item.axis === 1 ? 1 : 0,
    data: item.data,
    smooth: true,
    symbol: 'circle',
    symbolSize: 5,
    lineStyle: { width: 2, type: index === 1 ? 'dashed' : 'solid' },
    areaStyle: item.area || index === 0 ? { opacity: 0.16 } : undefined,
    itemStyle: { color: PALETTE[index % PALETTE.length] },
  }))
  const dual = raw.some((item) => item.axis === 1)
  return {
    color: PALETTE,
    grid: { left: 12, right: 12, top: 28, bottom: 8, containLabel: true },
    tooltip: { show: false },
    legend: {
      show: raw.length > 1,
      right: 8,
      top: 0,
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: 'rgba(255,255,255,0.6)', fontSize: 12 },
    },
    xAxis: {
      type: 'category',
      data: categories,
      boundaryGap: false,
      axisLine: { lineStyle: { color: 'rgba(255,255,255,0.16)' } },
      axisTick: { show: false },
      axisLabel: { color: 'rgba(255,255,255,0.5)', fontSize: 12 },
    },
    yAxis: dual
      ? [
          { type: 'value', axisLabel: { color: 'rgba(255,255,255,0.4)', fontSize: 12 }, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } } },
          { type: 'value', axisLabel: { color: 'rgba(255,255,255,0.4)', fontSize: 12 }, splitLine: { show: false } },
        ]
      : {
          type: 'value',
          axisLabel: { color: 'rgba(255,255,255,0.4)', fontSize: 12 },
          splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } },
        },
    series,
  }
}

function barOption(code: string): Record<string, unknown> {
  const { categories, series: raw } = chartSeries(code)
  if (!raw.length) return {}
  return {
    color: PALETTE,
    grid: { left: 12, right: 12, top: 28, bottom: 8, containLabel: true },
    tooltip: { show: false },
    legend: {
      show: raw.length > 1,
      right: 8,
      top: 0,
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: 'rgba(255,255,255,0.6)', fontSize: 12 },
    },
    xAxis: {
      type: 'category',
      data: categories,
      axisLine: { lineStyle: { color: 'rgba(255,255,255,0.16)' } },
      axisTick: { show: false },
      axisLabel: { color: 'rgba(255,255,255,0.5)', fontSize: 12, interval: 0 },
    },
    yAxis: {
      type: 'value',
      axisLabel: { color: 'rgba(255,255,255,0.4)', fontSize: 12 },
      splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } },
    },
    series: raw.map((item, index) => ({
      name: item.name,
      type: 'bar',
      stack: item.stack,
      barMaxWidth: 18,
      data: item.data,
      itemStyle: { color: PALETTE[index % PALETTE.length], borderRadius: [2, 2, 0, 0] },
    })),
  }
}

function pieItems(code: string): Array<{ name: string; value: number }> {
  const data = datasets.value[code]
  if (!data) return []
  if (data.chart?.items?.length) return data.chart.items.slice(0, 6)
  const series = (data.chart?.series ?? [])[0] as { data?: unknown } | undefined
  const points = Array.isArray(series?.data) ? series.data : []
  const fromSeries = points
    .map((point) => {
      if (!point || typeof point !== 'object') return null
      const item = point as { name?: unknown; value?: unknown }
      const value = Number(item.value)
      return Number.isFinite(value) ? { name: String(item.name ?? '—'), value } : null
    })
    .filter((item): item is { name: string; value: number } => item !== null)
  if (fromSeries.length) return fromSeries.slice(0, 6)
  const rows = data.rows ?? []
  const numeric = numericKeys(code)
  const key = labelKey(code)
  const valueKey = numeric[0]
  if (!valueKey) return []
  return rows
    .slice(0, 6)
    .map((row) => ({
      name: String(row[key] ?? '—'),
      value: Number(row[valueKey] ?? 0),
    }))
    .filter((item) => Number.isFinite(item.value))
}

function pieOption(code: string): Record<string, unknown> {
  const items = pieItems(code)
  if (!items.length) return {}
  return {
    color: [...PALETTE, 'rgba(255,255,255,0.24)'],
    tooltip: { show: false },
    legend: {
      show: true,
      orient: 'vertical',
      right: 8,
      top: 'center',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: 'rgba(255,255,255,0.66)', fontSize: 12 },
    },
    series: [
      {
        type: 'pie',
        radius: ['58%', '88%'],
        center: ['32%', '50%'],
        avoidLabelOverlap: false,
        label: { show: false },
        labelLine: { show: false },
        data: items,
      },
    ],
  }
}

function kpiOf(widget: ScreenWidget): { label: string; value: string; unit: string; hint: string } {
  const code = widgetCode(widget)
  const data = datasets.value[code]
  const kpis = data?.kpis ?? []
  const title = widget.title ?? ''
  const norm = (text: string): string => text.replace(/\s/g, '')
  const matched = kpis.find(
    (item) =>
      norm(title) !== '' &&
      (norm(title).includes(norm(item.label)) || norm(item.label).includes(norm(title))),
  )
  const kpi = matched ?? kpis[0]
  const label = title || kpi?.label || data?.name || '—'
  const value = kpi ? formatNumber(kpi.value, widget.dataSource?.metric) : '—'
  // 组件标题与指标名重复时不再复述一遍，改标「当前值」
  const same = !kpi?.label || norm(label) === norm(kpi.label) || norm(title) === norm(kpi.label)
  return { label: same ? '当前值' : label, value, unit: kpi?.unit ?? '', hint: kpi?.hint ?? '' }
}

function rankRows(widget: ScreenWidget): Array<{ name: string; value: number; ratio: number; color: string }> {
  const code = widgetCode(widget)
  const data = datasets.value[code]
  if (!data) return []
  const key = labelKey(code)
  const numeric = numericKeys(code)
  const valueKey =
    numeric.find((field) => /good|qty|amount|count|num/i.test(field)) ?? numeric[0]
  if (!valueKey) return []
  // 明细按名称列聚合成排行（同一工序多张工单合并计）
  const buckets = new Map<string, number>()
  for (const row of data.rows ?? []) {
    const name = String(row[key] ?? '—')
    const value = Number(row[valueKey] ?? 0)
    if (!Number.isFinite(value)) continue
    buckets.set(name, (buckets.get(name) ?? 0) + value)
  }
  const rows = [...buckets.entries()]
    .map(([name, value]) => ({ name, value }))
    .filter((item) => item.value > 0)
    .sort((a, b) => b.value - a.value)
    .slice(0, 5)
  const max = rows.reduce((best, item) => Math.max(best, item.value), 0) || 1
  return rows.map((item, index) => ({
    ...item,
    ratio: item.value / max,
    color: PALETTE[index % PALETTE.length] ?? '#F2681F',
  }))
}

function listRows(widget: ScreenWidget): Array<{ key: string; cells: string[] }> {
  const code = widgetCode(widget)
  const data = datasets.value[code]
  if (!data) return []
  const columns = (data.columns ?? []).slice(0, 3)
  return (data.rows ?? []).slice(0, 7).map((row, index) => ({
    key: `${index}`,
    cells: columns.map((column) => {
      const raw = row[column.key]
      return isNumericColumn(column.type) ? compact(raw) : String(raw ?? '—')
    }),
  }))
}

function widgetColor(widget: ScreenWidget): string {
  return widget.style?.color ?? '#F2681F'
}

// ------------------------------------------------------------------ 生命周期
onMounted(async () => {
  onResize()
  window.addEventListener('resize', onResize)
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('pointermove', onPointerMove)
  cursorTimer = window.setTimeout(() => {
    cursorHidden.value = true
  }, 3000)
  clockTimer = window.setInterval(() => {
    clock.value = new Date()
  }, 1000)
  if (!token.value) {
    state.value = 'invalid'
    message.value = '链接缺少播放令牌，请投放前从看板设计页重新生成'
    return
  }
  await fetchAll()
  schedule()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('pointermove', onPointerMove)
  if (pollTimer) window.clearInterval(pollTimer)
  if (clockTimer) window.clearInterval(clockTimer)
  if (cursorTimer) window.clearTimeout(cursorTimer)
})
</script>

<template>
  <div class="scr" :class="{ 'is-cursor-hidden': cursorHidden }" data-testid="scr-root">
    <!-- 令牌失效 / 缺少令牌 -->
    <div v-if="state === 'invalid'" class="scr__invalid" data-testid="scr-invalid">
      <div class="scr__invalid-card">
        <p class="scr__invalid-title">播放链接无效或已失效</p>
        <p class="scr__invalid-text">{{ invalidText }}</p>
        <button type="button" class="scr__primary" @click="authorize">重新授权</button>
        <router-link class="scr__link" to="/rs/RS-11">返回看板设计</router-link>
      </div>
    </div>

    <template v-else>
      <div class="scr__stage">
        <div class="scr__canvas" :style="canvasStyle">
          <!-- ① 标题条 -->
          <header class="scr__topbar">
            <div class="scr__brand">
              <span class="scr__factory">CS-演示工厂</span>
              <span class="scr__dot">·</span>
              <span class="scr__screen-name" data-testid="scr-name">{{ boardName }}</span>
            </div>
            <div class="scr__meta">
              <span class="scr__page"><i class="scr__page-dot" />1/1</span>
              <span class="scr__date">{{ dateText }}</span>
              <span class="scr__fresh">
                <i class="scr__fresh-dot" :class="`is-${statusKind}`" />
                {{ statusText }}
              </span>
            </div>
          </header>

          <!-- 组件区 -->
          <div class="scr__grid">
            <div
              v-for="widget in widgets"
              :key="widget.id ?? `${widget.widgetType}-${widget.x}-${widget.y}`"
              class="scr__panel"
              :style="{
                left: `${widget.x ?? 0}px`,
                top: `${widget.y ?? 0}px`,
                width: `${widget.w ?? 320}px`,
                height: `${widget.h ?? 160}px`,
                zIndex: widget.z ?? 1,
                '--panel-color': widgetColor(widget),
              }"
            >
              <div class="scr__panel-head">
                <span class="scr__panel-title">{{ widget.title || '未命名组件' }}</span>
                <span class="scr__panel-tag">{{ widget.widgetType }}</span>
              </div>
              <div class="scr__panel-body">
                <!-- KPI -->
                <template v-if="widget.widgetType === 'KPI'">
                  <span class="scr__kpi-label">{{ kpiOf(widget).label }}</span>
                  <span class="scr__kpi-value">
                    {{ kpiOf(widget).value }}
                    <i v-if="kpiOf(widget).unit" class="scr__kpi-unit">{{ kpiOf(widget).unit }}</i>
                  </span>
                  <span v-if="kpiOf(widget).hint" class="scr__kpi-hint">{{ kpiOf(widget).hint }}</span>
                </template>

                <!-- RANK -->
                <div v-else-if="widget.widgetType === 'RANK'" class="scr__rank">
                  <div v-for="(row, index) in rankRows(widget)" :key="row.name" class="scr__rank-row">
                    <span class="scr__rank-no" :class="{ 'is-first': index === 0 }">{{ index + 1 }}</span>
                    <span class="scr__rank-name">{{ row.name }}</span>
                    <span class="scr__rank-bar">
                      <i :style="{ width: `${Math.max(4, row.ratio * 100)}%`, background: row.color }" />
                    </span>
                    <span class="scr__rank-value">{{ compact(row.value) }}</span>
                  </div>
                  <p v-if="!rankRows(widget).length" class="scr__empty">暂无数据</p>
                </div>

                <!-- PIE -->
                <BaseChart
                  v-else-if="widget.widgetType === 'PIE'"
                  :option="pieOption(widgetCode(widget))"
                  :height="Math.max(120, (widget.h ?? 320) - 64)"
                  :empty="!pieItems(widgetCode(widget)).length"
                  empty-text="暂无数据"
                />

                <!-- BAR / LINE -->
                <BaseChart
                  v-else-if="widget.widgetType === 'BAR'"
                  :option="barOption(widgetCode(widget))"
                  :height="Math.max(120, (widget.h ?? 320) - 64)"
                  :empty="!barOption(widgetCode(widget)).series"
                  empty-text="暂无数据"
                />
                <BaseChart
                  v-else-if="widget.widgetType === 'LINE'"
                  :option="lineOption(widgetCode(widget))"
                  :height="Math.max(120, (widget.h ?? 320) - 64)"
                  :empty="!lineOption(widgetCode(widget)).series"
                  empty-text="暂无数据"
                />

                <!-- LIST -->
                <div v-else-if="widget.widgetType === 'LIST'" class="scr__list">
                  <div v-for="row in listRows(widget)" :key="row.key" class="scr__list-row">
                    <span v-for="(cell, index) in row.cells" :key="index" class="scr__list-cell">{{ cell }}</span>
                  </div>
                  <p v-if="!listRows(widget).length" class="scr__empty">暂无数据</p>
                </div>

                <!-- CLOCK -->
                <div v-else-if="widget.widgetType === 'CLOCK'" class="scr__clock">
                  <span class="scr__clock-time">{{ formatTime(clock) }}</span>
                  <span class="scr__clock-date">{{ dateText }}</span>
                </div>

                <!-- 占位类 -->
                <div v-else class="scr__placeholder">
                  {{ widget.widgetType === 'VIDEO' ? '视频流占位' : '图片 / Logo 占位' }}
                </div>
              </div>
            </div>

            <p v-if="!widgets.length && state === 'ready'" class="scr__empty-canvas">
              该看板尚未配置组件
            </p>
            <p v-if="state === 'loading'" class="scr__empty-canvas">正在加载看板…</p>
          </div>

          <!-- ⑧ 离线快照角标 -->
          <button
            v-if="statusKind === 'offline'"
            type="button"
            class="scr__offline"
            :title="lastError"
            @click="retry"
          >
            <span class="scr__offline-text">{{ statusText }}</span>
            <span class="scr__offline-action">点击重试</span>
          </button>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.scr {
  position: fixed;
  inset: 0;
  background: #0f0a06;
  overflow: hidden;
}

.scr.is-cursor-hidden {
  cursor: none;
}

.scr__stage {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.scr__canvas {
  position: relative;
  transform-origin: center center;
  background: #0f0a06;
  color: #fff;
  overflow: hidden;
  flex: none;
}

/* ① 标题条 */
.scr__topbar {
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  height: 72px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.scr__brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 20px;
}

.scr__factory {
  font-weight: 600;
  color: #fff;
}

.scr__dot {
  color: rgba(255, 255, 255, 0.3);
}

.scr__screen-name {
  color: rgba(255, 255, 255, 0.75);
}

.scr__meta {
  display: flex;
  align-items: center;
  gap: 24px;
  font-variant-numeric: tabular-nums;
}

.scr__page {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}

.scr__page-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #F2681F;
}

.scr__date {
  font-size: 16px;
  color: rgba(255, 255, 255, 0.75);
}

.scr__fresh {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}

.scr__fresh-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #F2681F;
}

.scr__fresh-dot.is-delay {
  background: #e0a100;
}

.scr__fresh-dot.is-offline {
  background: #d92d20;
}

/* 组件区 */
.scr__grid {
  position: absolute;
  left: 24px;
  top: 88px;
  right: 24px;
  bottom: 24px;
}

.scr__panel {
  position: absolute;
  display: flex;
  flex-direction: column;
  padding: 16px 20px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 4px;
  background: #1a1209;
  overflow: hidden;
}

.scr__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 32px;
  flex: none;
}

.scr__panel-title {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}

.scr__panel-tag {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.35);
  letter-spacing: 0.5px;
}

.scr__panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
}

/* KPI */
.scr__kpi-label {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.62);
}

.scr__kpi-value {
  font-size: 40px;
  font-weight: 600;
  line-height: 1;
  color: #fff;
  font-variant-numeric: tabular-nums;
}

.scr__kpi-unit {
  margin-left: 6px;
  font-size: 16px;
  font-style: normal;
  font-weight: 400;
  color: rgba(255, 255, 255, 0.5);
}

.scr__kpi-hint {
  font-size: 13px;
  color: var(--panel-color, #F2681F);
}

/* 排行 */
.scr__rank {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.scr__rank-row {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 36px;
}

.scr__rank-no {
  width: 24px;
  font-size: 20px;
  font-weight: 600;
  color: rgba(255, 255, 255, 0.5);
}

.scr__rank-no.is-first {
  color: #F2681F;
}

.scr__rank-name {
  width: 96px;
  font-size: 13px;
  font-weight: 500;
  color: #fff;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.scr__rank-bar {
  flex: 1;
  height: 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  overflow: hidden;
}

.scr__rank-bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.8s ease-out;
}

.scr__rank-value {
  width: 88px;
  text-align: right;
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

/* 列表 */
.scr__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.scr__list-row {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 32px;
  padding: 0 4px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  font-size: 13px;
  color: rgba(255, 255, 255, 0.82);
}

.scr__list-cell {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

/* 时钟 / 占位 */
.scr__clock {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.scr__clock-time {
  font-size: 40px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.scr__clock-date {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.5);
}

.scr__placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.35);
  border: 1px dashed rgba(255, 255, 255, 0.14);
  border-radius: 4px;
}

.scr__empty,
.scr__empty-canvas {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.4);
}

.scr__empty-canvas {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

/* ⑧ 离线角标 */
.scr__offline {
  position: absolute;
  right: 24px;
  bottom: 4px;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid rgba(224, 161, 0, 0.4);
  border-radius: 4px;
  background: rgba(224, 161, 0, 0.12);
  color: #e0a100;
  font-size: 12px;
  cursor: pointer;
}

.scr__offline-action {
  color: rgba(224, 161, 0, 0.7);
}

/* 失效页 */
.scr__invalid {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.scr__invalid-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
  max-width: 520px;
  text-align: center;
}

.scr__invalid-title {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  color: #fff;
}

.scr__invalid-text {
  margin: 0;
  font-size: 15px;
  color: rgba(255, 255, 255, 0.62);
  line-height: 1.6;
}

.scr__primary {
  width: 240px;
  height: 48px;
  border: none;
  border-radius: 4px;
  background: #F2681F;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
}

.scr__link {
  font-size: 15px;
  color: rgba(255, 255, 255, 0.62);
  text-decoration: none;
}

.scr__link:hover {
  color: #fff;
}
</style>
