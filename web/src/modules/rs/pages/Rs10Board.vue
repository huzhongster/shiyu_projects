<script setup lang="ts">
/**
 * RS-10 车间看板（首页 ``/rs/RS-10``）：生产总览 / 工单进度墙 / 产量趋势 / 不良 TOP / 加急看板。
 *
 * 第一个标签「生产总览」是**首页工作台**（``HomeWorkbench``）：欢迎区 + 8 个核心 KPI
 * + 产量趋势 + 待办中心 + 经营速览 + 工单进度报表，数据来自
 * ``/reports/home/{overview,todos,trends}`` 三个聚合接口；其余 4 个标签沿用报表引擎。
 *
 * 只读看板，按标签**惰性拉取**（切回已加载过的标签不再重复请求），
 * 30 秒倒计时自动刷新，全屏预览给 SCR-01 用。视觉为深色驾驶舱：
 * 在 ``.rsb`` 上重映射设计令牌，子组件/全局 ``rs.css`` 自动跟随，无需重复写深色样式。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import ReportChartView from '@/components/charts/ReportChartView.vue'
import HomeWorkbench from '../components/HomeWorkbench.vue'
import BriefingPrint from '../components/BriefingPrint.vue'
import TodoListDrawer from '../components/TodoListDrawer.vue'
import { useAppStore } from '@/app/store'
import { useDisclosure } from '@/composables/useDisclosure'
import { aiApi } from '@/services/aiApi'
import type { AiBriefing } from '@/services/aiApi'
import { homeApi } from '@/services/homeApi'
import type { HomeOverview, HomeTodos, HomeTrends, TimeScope } from '@/services/homeApi'
import { reportApi } from '@/services/reportApi'
import { offlineMode } from '@/services/resilient'
import type { ReportChart, ReportQueryResponse, ReportRow } from '@/services/reportTypes'

const BOARDS = [
  { key: 'overview', label: '生产总览' },
  { key: 'wall', label: '工单进度墙' },
  { key: 'trend', label: '产量趋势' },
  { key: 'defect', label: '不良 TOP' },
  { key: 'urgent', label: '加急看板' },
] as const

/** 快捷时间兜底：接口不可达时仍能演示（含 AI 推荐的 delivery3 / batch）。 */
const FALLBACK_SCOPES: TimeScope[] = [
  { key: 'today', label: '今天', dateFrom: '', dateTo: '', hint: '只看今天', badge: null, badgeLabel: null, recommended: false },
  { key: 'yesterday', label: '昨天', dateFrom: '', dateTo: '', hint: '和昨天对比', badge: null, badgeLabel: null, recommended: false },
  { key: 'delivery3', label: '近 3 天交付', dateFrom: '', dateTo: '', hint: '临期与逾期一起看', badge: 'due_soon', badgeLabel: null, recommended: false },
  { key: 'batch', label: '本批次周期', dateFrom: '', dateTo: '', hint: '在产工单开工日至今', badge: 'running', badgeLabel: null, recommended: false },
  { key: 'month', label: '本月', dateFrom: '', dateTo: '', hint: '本月至今', badge: null, badgeLabel: null, recommended: false },
]

const WO_TABS = [
  { key: 'pending', label: '未开始' },
  { key: 'running', label: '执行中' },
  { key: 'dueSoon', label: '3 天内到期' },
  { key: 'overdue', label: '超期未完工' },
  { key: 'monthOverdueDone', label: '本月超期完成' },
  { key: 'todayDone', label: '今日完成' },
  { key: 'monthDone', label: '本月完成' },
] as const

const router = useRouter()
const app = useAppStore()

const board = ref<(typeof BOARDS)[number]['key']>('overview')
const scope = ref<TimeScope['key']>('today')
const woTab = ref<(typeof WO_TABS)[number]['key']>('pending')
const includePending = ref(true)
const expanded = ref(false)
const loading = ref(false)
const errorText = ref('')
const updatedAt = ref('')
const countdown = ref(30)
const refreshInterval = ref(30)
const settingsOpen = ref(false)
const intervalDraft = ref(30)

const prod = ref<ReportQueryResponse | null>(null)
const defect = ref<ReportQueryResponse | null>(null)
const summary = ref<ReportQueryResponse | null>(null)

/** 首页工作台三个聚合接口（仅 ``overview`` 标签使用）。 */
const home = ref<HomeOverview | null>(null)
const homeTodos = ref<HomeTodos | null>(null)
const homeTrends = ref<HomeTrends | null>(null)

/** 首屏降密：工序任务 / 工单报表+绩效默认折叠（展开状态本地记忆）。 */
const { open: tasksOpen, toggle: toggleTasks } = useDisclosure('rs10.tasks')
const { open: reportsOpen, toggle: toggleReports } = useDisclosure('rs10.reports')

/** 快捷时间区间（后端按临期/在产情况给 AI 推荐，失败回落本地五项）。 */
const scopes = ref<TimeScope[]>([...FALLBACK_SCOPES])
const scopeReason = ref('')
const scopesLoading = ref(false)
/** 用户是否手动选过口径：没选过就让 AI 推荐说了算。 */
let scopeTouched = false

/** 今日 AI 简报。**失败不阻断首页**：出错只把文案塞进 `briefingError`。 */
const briefing = ref<AiBriefing | null>(null)
const briefingLoading = ref(false)
const briefingGenerating = ref(false)
const briefingError = ref('')

/** 页面根节点：传给图表组件，让图表取到本页重映射后的深色令牌。 */
const boardRoot = ref<HTMLElement | null>(null)

let timer: number | undefined

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function dateOf(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function rangeOf(key: string): { dateFrom: string; dateTo: string } {
  const now = new Date()
  if (key === 'yesterday') {
    const yesterday = new Date(now.getTime() - 86_400_000)
    return { dateFrom: dateOf(yesterday), dateTo: dateOf(yesterday) }
  }
  if (key === 'month') {
    return { dateFrom: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-01`, dateTo: dateOf(now) }
  }
  // 近 3 天交付窗口：今天前后各 2 天（日期维度展示，后端口径一致）
  if (key === 'delivery3') {
    return {
      dateFrom: dateOf(new Date(now.getTime() - 2 * 86_400_000)),
      dateTo: dateOf(new Date(now.getTime() + 2 * 86_400_000)),
    }
  }
  // 本批次周期：本地保守取近 7 天（真实起点由后端按在产工单最早开工日算）
  if (key === 'batch') {
    return { dateFrom: dateOf(new Date(now.getTime() - 6 * 86_400_000)), dateTo: dateOf(now) }
  }
  return { dateFrom: dateOf(now), dateTo: dateOf(now) }
}

const prodRows = computed<ReportRow[]>(() => prod.value?.rows ?? [])
const summaryRows = computed<ReportRow[]>(() => summary.value?.rows ?? [])
const defectRows = computed<ReportRow[]>(() => defect.value?.rows ?? [])

/**
 * 当前口径对应的区间。优先用后端返回的 `dateFrom/dateTo`（它才知道
 * 「本批次周期」的在产开工日、「近 3 天交付」的窗口），拿不到再按 key 本地算。
 */
const activeRange = computed<{ dateFrom: string; dateTo: string }>(() => {
  const hit = scopes.value.find((item) => item.key === scope.value)
  if (hit && hit.dateFrom && hit.dateTo) {
    return { dateFrom: hit.dateFrom, dateTo: hit.dateTo }
  }
  return rangeOf(scope.value)
})

const scopeLabel = computed(() => {
  const hit = scopes.value.find((item) => item.key === scope.value)
  return hit?.label ?? '今天'
})

/** 拉快捷时间区间；失败保留兜底五项（不阻断看板）。 */
async function loadScopes(force = false): Promise<void> {
  scopesLoading.value = true
  try {
    const data = await homeApi.timeScopes({ refresh: force })
    const items = data.items ?? []
    if (items.length) {
      scopes.value = items
      scopeReason.value = data.reason || ''
      if (scopeTouched) {
        // 用户手动选过：只在原选项消失时才让步
        if (!items.some((item) => item.key === scope.value)) {
          scope.value = items[0]?.key ?? 'today'
        }
      } else if (data.recommended) {
        // 没手动选过就落到 AI 推荐口径，管理者不用先做选择
        scope.value = data.recommended
      }
      return
    }
    scopeReason.value = ''
  } catch {
    // 兜底区间已经就位，这里静默降级
  } finally {
    scopesLoading.value = false
  }
}

/** 点 pill：切口径并重拉（对齐到端口的推荐区间，避免「今天」口径看 3 天数据）。 */
function pickScope(key: TimeScope['key']): void {
  scopeTouched = true
  scope.value = key
  void loadAll()
}

function num(row: ReportRow, key: string): number {
  const value = Number(row[key] ?? 0)
  return Number.isFinite(value) ? value : 0
}

function str(row: ReportRow, key: string): string {
  const value = row[key]
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

/** 工序卡：按当前工序聚合任务数 / 计划数 / 良品数 / 不良数 / 平均进度。 */
const processCards = computed(() => {
  const map = new Map<
    string,
    { name: string; tasks: number; planQty: number; goodQty: number; defectQty: number; progress: number }
  >()
  for (const row of prodRows.value) {
    if (!includePending.value && num(row, 'progress') === 0) continue
    const name = str(row, 'currentProcess')
    const item = map.get(name) ?? {
      name,
      tasks: 0,
      planQty: 0,
      goodQty: 0,
      defectQty: 0,
      progress: 0,
    }
    item.tasks += 1
    item.planQty += num(row, 'planQty')
    item.goodQty += num(row, 'goodQty')
    item.defectQty += num(row, 'defectQty')
    item.progress += num(row, 'progress')
    map.set(name, item)
  }
  return [...map.values()]
    .map((item) => ({
      ...item,
      progress: item.tasks ? Math.round(item.progress / item.tasks) : 0,
    }))
    .sort((a, b) => b.tasks - a.tasks)
})

const visibleCards = computed(() =>
  expanded.value ? processCards.value.slice(0, 12) : processCards.value.slice(0, 8),
)

function cardColor(index: number): string {
  return `var(--tag-${(index % 7) + 1})`
}

/** 工单 Tab 过滤：未完成类取 PROD_PROGRESS，完成类取 WO_SUMMARY。 */
const woRows = computed<ReportRow[]>(() => {
  const today = dateOf(new Date())
  const month = today.slice(0, 7)
  switch (woTab.value) {
    case 'pending':
      return prodRows.value.filter((row) => num(row, 'progress') === 0)
    case 'running':
      return prodRows.value.filter((row) => num(row, 'progress') > 0 && num(row, 'progress') < 100)
    case 'dueSoon':
      return prodRows.value.filter((row) => {
        const planEnd = str(row, 'planEndAt').slice(0, 10)
        if (!/^\d{4}-\d{2}-\d{2}$/.test(planEnd)) return false
        const diff = (new Date(`${planEnd}T00:00:00`).getTime() - new Date(`${today}T00:00:00`).getTime()) / 86_400_000
        return diff >= 0 && diff <= 3 && num(row, 'progress') < 100
      })
    case 'overdue':
      return prodRows.value.filter((row) => num(row, 'delayDays') > 0 && num(row, 'progress') < 100)
    case 'todayDone':
      return summaryRows.value.filter((row) => str(row, 'actualEndAt').slice(0, 10) === today)
    case 'monthDone':
      return summaryRows.value.filter((row) => str(row, 'actualEndAt').slice(0, 10).startsWith(month))
    default:
      return summaryRows.value.filter(
        (row) =>
          str(row, 'actualEndAt').slice(0, 10).startsWith(month) && num(row, 'cycleDays') > 0,
      )
  }
})

/** 绩效 6 指标：全部取自看板可见数据，避免额外请求。 */
const kpis = computed(() => {
  const planQty = prodRows.value.reduce((sum, row) => sum + num(row, 'planQty'), 0)
  const goodQty = prodRows.value.reduce((sum, row) => sum + num(row, 'goodQty'), 0)
  const defectQty = prodRows.value.reduce((sum, row) => sum + num(row, 'defectQty'), 0)
  const totalQty = goodQty + defectQty
  const cycles = summaryRows.value.map((row) => num(row, 'cycleDays')).filter((value) => value > 0)
  const cycleAvg = cycles.length ? cycles.reduce((a, b) => a + b, 0) / cycles.length : 0
  const overdue = prodRows.value.filter(
    (row) => num(row, 'delayDays') > 0 && num(row, 'progress') < 100,
  ).length
  return [
    { key: 'planQty', label: '计划数', unit: '个', value: planQty.toLocaleString('zh-CN'), tone: '' },
    { key: 'goodQty', label: '完成数量', unit: '个', value: goodQty.toLocaleString('zh-CN'), tone: '' },
    { key: 'orderCount', label: '工单数量', unit: '单', value: String(prodRows.value.length), tone: '' },
    {
      key: 'defectRate',
      label: '不良品率',
      unit: '',
      value: `${totalQty > 0 ? ((defectQty / totalQty) * 100).toFixed(2) : '0.00'}%`,
      tone: defectQty > 0 ? 'is-danger' : '',
    },
    { key: 'cycle', label: '平均工单生产周期', unit: '天', value: cycleAvg.toFixed(1), tone: '' },
    {
      key: 'overdue',
      label: '超期未完成工单',
      unit: '单',
      value: String(overdue),
      tone: overdue > 0 ? 'is-danger' : '',
    },
  ]
})

const trendChart = computed<ReportChart | null>(() => {
  const data = homeTrends.value
  if (!data?.categories.length) return null
  return {
    type: 'dual',
    categories: data.categories,
    series: data.series.map((item) => ({
      name: item.name,
      type: item.type === 'line' ? ('line' as const) : ('bar' as const),
      axis: item.axis === 1 ? (1 as const) : (0 as const),
      data: item.data,
    })),
  }
})

/** 不良 TOP：左不良项、右工序，各取前 5。 */
const defectTopItems = computed(() => defectRows.value.slice(0, 5))
const defectTopProcess = computed(() => {
  const map = new Map<string, number>()
  for (const row of defectRows.value) {
    const name = str(row, 'topProcess')
    map.set(name, (map.get(name) ?? 0) + num(row, 'defectQty'))
  }
  return [...map.entries()]
    .map(([name, value]) => ({ name, value }))
    .sort((a, b) => b.value - a.value)
    .slice(0, 5)
})

const maxDefect = computed(() =>
  Math.max(1, ...defectTopItems.value.map((row) => num(row, 'defectQty'))),
)
const maxProcess = computed(() => Math.max(1, ...defectTopProcess.value.map((item) => item.value)))

const urgentRows = computed(() =>
  prodRows.value
    .filter((row) => num(row, 'delayDays') > 0 || num(row, 'priority') >= 2)
    .sort((a, b) => num(b, 'delayDays') - num(a, 'delayDays'))
    .slice(0, 12),
)

async function loadAll(): Promise<void> {
  loading.value = true
  errorText.value = ''
  const range = activeRange.value
  try {
    if (board.value === 'overview') {
      const [overviewData, todoData, trendData, prodData, summaryData] = await Promise.all([
        homeApi.overview({ scope: scope.value, ...range }),
        homeApi.todos(),
        homeApi.trends({ ...range, granularity: 'DAY' }),
        reportApi.query('PROD_PROGRESS', { ...range, pageSize: 200 }),
        reportApi.query('WO_SUMMARY', { ...range, pageSize: 200 }),
      ])
      home.value = overviewData
      homeTodos.value = todoData
      homeTrends.value = trendData
      prod.value = prodData
      summary.value = summaryData
      // 简报单独加载：它可能真的要调一次大模型（首屏 1~5 秒），
      // 放进上面那个 Promise.all 会把整个首页拖慢。
      void loadBriefing()
    } else if (board.value === 'trend') {
      homeTrends.value = await homeApi.trends({ ...range, granularity: 'DAY' })
    } else if (board.value === 'defect') {
      defect.value = await reportApi.query('DEFECT_ANALYSIS', { ...range, pageSize: 20 })
    } else {
      prod.value = await reportApi.query('PROD_PROGRESS', { ...range, pageSize: 200 })
    }
    const now = new Date()
    updatedAt.value = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
  } catch (error) {
    errorText.value = error instanceof Error ? error.message : '看板数据加载失败'
  } finally {
    loading.value = false
    countdown.value = refreshInterval.value
  }
}

function tick(): void {
  countdown.value -= 1
  if (countdown.value <= 0) void loadAll()
}

/** 该标签需要的数据是否已经拉过（惰性加载：切回已加载标签不再重复请求）。 */
function boardLoaded(key: (typeof BOARDS)[number]['key']): boolean {
  if (key === 'overview') return Boolean(home.value)
  if (key === 'trend') return Boolean(homeTrends.value)
  if (key === 'defect') return Boolean(defect.value)
  return Boolean(prod.value)
}

function switchBoard(key: (typeof BOARDS)[number]['key']): void {
  board.value = key
  refreshInterval.value = key === 'trend' || key === 'defect' ? 300 : 30
  intervalDraft.value = refreshInterval.value
  countdown.value = refreshInterval.value
  if (!boardLoaded(key)) void loadAll()
}

async function toggleFullscreen(): Promise<void> {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch {
    app.notify('当前浏览器不支持全屏，请按 F11', 'warning')
  }
}

function openSettings(): void {
  intervalDraft.value = refreshInterval.value
  settingsOpen.value = true
}

function saveSettings(): void {
  refreshInterval.value = intervalDraft.value
  countdown.value = intervalDraft.value
  settingsOpen.value = false
  app.notify('看板设置已保存', 'success')
}

function openReport(path: string): void {
  void router.push(path)
}

/**
 * 拉今日简报。`force=true` 走 POST /ai/briefing/refresh（真的重新调大模型）。
 *
 * 这里**不吞异常**，但也不让它冒到 `errorText`（那是整块看板的错误态）：
 * 简报挂了首页其余部分照常可用，符合「降级不白屏」的纪律。
 */
async function loadBriefing(force = false): Promise<void> {
  if (force) briefingGenerating.value = true
  else briefingLoading.value = true
  briefingError.value = ''
  try {
    briefing.value = force ? await aiApi.refreshBriefing() : await aiApi.briefing()
  } catch (error) {
    briefingError.value = error instanceof Error ? error.message : 'AI 简报生成失败'
  } finally {
    briefingLoading.value = false
    briefingGenerating.value = false
  }
}

/** 「全部待办」：打开待办中心抽屉（全量、按优先级排序、可留痕处置）。 */
const todoDrawerOpen = ref(false)

function openTodoCenter(): void {
  todoDrawerOpen.value = true
}

/** 抽屉里处置完一条待办后，首页待办需要重算（后端会清缓存）。 */
async function reloadTodos(): Promise<void> {
  try {
    homeTodos.value = await homeApi.todos({ refresh: true })
  } catch {
    // 待办刷新失败不该影响看板其它区域，保留旧列表即可
  }
}

/**
 * 打印简报：打开 A4 专用版式再唤起浏览器打印。
 * 直接 `window.print()` 会把深色驾驶舱整面打出来，纸上既看不清也耗墨。
 */
const printOpen = ref(false)

function printBriefing(): void {
  printOpen.value = true
}

onMounted(async () => {
  // 先拿时间口径（含 AI 推荐），再按推荐区间拉数据，避免先用「今天」拉一遍再拉一遍
  await loadScopes()
  await loadAll()
  timer = window.setInterval(tick, 1000)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div ref="boardRoot" class="rsb">
    <header class="rsb__head">
      <nav class="rsb__tabs" aria-label="看板切换">
        <button
          v-for="item in BOARDS"
          :key="item.key"
          type="button"
          class="rsb__tab"
          :class="{ 'is-active': board === item.key }"
          @click="switchBoard(item.key)"
        >
          {{ item.label }}
        </button>
      </nav>
      <div class="rsb__ops">
        <span v-if="offlineMode" class="rs-badge-demo">演示数据</span>
        <div class="rsb__pills">
          <button
            v-for="item in scopes"
            :key="item.key"
            type="button"
            class="rsb__pill"
            :class="{ 'is-active': scope === item.key, 'is-recommended': item.recommended }"
            :title="item.hint"
            @click="pickScope(item.key)"
          >
            <span v-if="item.recommended" class="rsb__pill-star" aria-hidden="true">✨</span>{{ item.label }}
            <span v-if="item.badgeLabel" class="rsb__pill-badge">{{ item.badgeLabel }}</span>
          </button>
        </div>
        <span class="rsb__countdown">{{ countdown }}s</span>
        <AppButton size="sm" @click="toggleFullscreen">全屏</AppButton>
        <AppButton size="sm" @click="openSettings">看板设置</AppButton>
      </div>
    </header>

    <p v-if="scopeReason" class="rsb__scope-hint">
      <span class="rsb__scope-hint-tag">AI 推荐</span>
      {{ scopeReason }}
      <span class="rsb__scope-hint-range">{{ activeRange.dateFrom }} ~ {{ activeRange.dateTo }}</span>
    </p>

    <div v-if="errorText" class="rs-state">
      <div class="rs-state__title">看板加载失败</div>
      <p class="rs-state__desc">{{ errorText }}</p>
      <AppButton size="sm" @click="loadAll">重试</AppButton>
    </div>

    <template v-else-if="board === 'overview'">
      <HomeWorkbench
        :overview="home"
        :todos="homeTodos"
        :trends="homeTrends"
        :briefing="briefing"
        :loading="loading"
        :briefing-loading="briefingLoading"
        :briefing-generating="briefingGenerating"
        :briefing-error="briefingError"
        :scope-label="scopeLabel"
        @refresh="loadAll"
        @refresh-briefing="loadBriefing(true)"
        @print-briefing="printBriefing"
        @open-todos="openTodoCenter"
        @open="openReport"
      />

      <TodoListDrawer
        :open="todoDrawerOpen"
        :todos="homeTodos?.items ?? []"
        :total="homeTodos?.total ?? 0"
        :loading="loading"
        @close="todoDrawerOpen = false"
        @navigate="openReport"
        @handled="reloadTodos"
      />

      <BriefingPrint
        :open="printOpen"
        :briefing="briefing"
        :scope-label="scopeLabel"
        :factory-name="app.factoryName"
        @close="printOpen = false"
      />

      <section class="rsb__section">
        <div
          class="rsb__section-head rsb__section-head--fold"
          role="button"
          tabindex="0"
          :aria-expanded="tasksOpen"
          @click="toggleTasks()"
          @keyup.enter="toggleTasks()"
        >
          <div>
            <span class="rsb__section-title">
              <span class="rsb__fold" :class="{ 'is-open': tasksOpen }" aria-hidden="true">▸</span>
              工序任务
            </span>
            <label class="rsb__check" @click.stop>
              <input v-model="includePending" type="checkbox" />
              包含未开始生产任务
            </label>
          </div>
          <span class="rsb__head-ops">
            <span class="rsb__fold-btn" aria-hidden="true">
              {{ tasksOpen ? '收起' : '展开' }}
              <i class="rsb__fold-caret" :class="{ 'is-open': tasksOpen }">▾</i>
            </span>
            <AppButton size="sm" variant="text" :loading="loading" @click.stop="loadAll">刷新</AppButton>
          </span>
        </div>
        <div v-show="tasksOpen">
        <div class="rsb__cards">
          <article
            v-for="(card, index) in visibleCards"
            :key="card.name"
            class="rsb__card"
            :style="{ '--card-color': cardColor(index) }"
            @click="openReport('/rs/RS-01')"
          >
            <span class="rsb__card-bar" />
            <span class="rsb__card-tag">{{ card.name }}</span>
            <div class="rsb__card-body">
              <span class="rsb__card-big">{{ card.tasks }}</span>
              <div class="rsb__card-metrics">
                <span><i>计划数</i><b>{{ Math.round(card.planQty).toLocaleString('zh-CN') }}</b></span>
                <span><i>良品数</i><b>{{ Math.round(card.goodQty).toLocaleString('zh-CN') }}</b></span>
                <span><i>不良品数</i><b>{{ Math.round(card.defectQty).toLocaleString('zh-CN') }}</b></span>
              </div>
            </div>
            <div class="rsb__card-progress">
              <span class="rs-progress__track">
                <span class="rs-progress__fill" :style="{ width: `${card.progress}%` }" />
              </span>
              <span class="rsb__percent">{{ card.progress }}%</span>
            </div>
          </article>
          <p v-if="!visibleCards.length" class="rsb__empty">当前区间没有工序任务</p>
        </div>
        <button
          v-if="processCards.length > 8"
          type="button"
          class="rsb__expand"
          @click="expanded = !expanded"
        >
          {{ expanded ? '收起 ∧' : '展开 ∨' }}
        </button>
        </div>
      </section>

      <div
        class="rsb__section-head rsb__section-head--fold rsb__section-head--bar"
        role="button"
        tabindex="0"
        :aria-expanded="reportsOpen"
        @click="toggleReports()"
        @keyup.enter="toggleReports()"
      >
        <div>
          <span class="rsb__section-title">
            <span class="rsb__fold" :class="{ 'is-open': reportsOpen }" aria-hidden="true">▸</span>
            工单进度报表与绩效
          </span>
          <span class="rsb__fold-desc">按「{{ scopeLabel }}」口径，展开可看工单明细与绩效指标</span>
        </div>
        <span class="rsb__fold-btn" aria-hidden="true">
          {{ reportsOpen ? '收起' : '展开' }}
          <i class="rsb__fold-caret" :class="{ 'is-open': reportsOpen }">▾</i>
        </span>
      </div>

      <div v-show="reportsOpen" class="rsb__split">
        <section class="rsb__panel rsb__panel--main">
          <div class="rsb__panel-head">
            <span class="rsb__section-title">工单进度报表</span>
            <button type="button" class="rsb__link" @click="openReport('/rs/RS-01')">查看全部</button>
          </div>
          <div class="rsb__pills rsb__pills--wrap">
            <button
              v-for="item in WO_TABS"
              :key="item.key"
              type="button"
              class="rsb__pill"
              :class="{ 'is-active': woTab === item.key }"
              @click="woTab = item.key"
            >
              {{ item.label }}
            </button>
          </div>
          <div class="rsb__table-wrap">
            <table class="rsb__table">
              <thead>
                <tr>
                  <th class="is-num">序号</th>
                  <th>工单编号</th>
                  <th>产品</th>
                  <th>生产进度</th>
                  <th>交期</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, index) in woRows.slice(0, 12)" :key="String(row.woNo ?? index)">
                  <td class="is-num">{{ index + 1 }}</td>
                  <td>
                    <span class="rs-link" @click="openReport('/wo/WO-03')">{{ str(row, 'woNo') }}</span>
                  </td>
                  <td>{{ str(row, 'productName') }}</td>
                  <td>
                    <span class="rs-progress">
                      <span class="rs-progress__track">
                        <span
                          class="rs-progress__fill"
                          :class="{ 'is-danger': num(row, 'delayDays') > 0 }"
                          :style="{ width: `${Math.min(100, num(row, 'progress'))}%` }"
                        />
                      </span>
                      <span class="rs-progress__text">{{ num(row, 'progress').toFixed(0) }}%</span>
                    </span>
                  </td>
                  <td>
                    <span :class="num(row, 'delayDays') > 0 ? 'rs-danger-text' : 'rs-muted'">
                      {{ str(row, 'planEndAt').slice(0, 10) }}
                    </span>
                  </td>
                  <td>{{ str(row, 'status') }}</td>
                  <td><span class="rs-link" @click="openReport('/rs/RS-01')">查看</span></td>
                </tr>
                <tr v-if="!woRows.length">
                  <td colspan="7" class="rsb__empty">暂无工单</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="rsb__panel">
          <div class="rsb__panel-head">
            <span class="rsb__section-title">绩效指标</span>
          </div>
          <div class="rsb__kpis">
            <article v-for="item in kpis" :key="item.key" class="rsb__kpi" @click="openReport('/rs/RS-02')">
              <span class="rsb__kpi-value" :class="item.tone">
                {{ item.value }}<i v-if="item.unit">{{ item.unit }}</i>
              </span>
              <span class="rsb__kpi-label">{{ item.label }}</span>
            </article>
          </div>
        </section>
      </div>
    </template>

    <template v-else-if="board === 'wall'">
      <section class="rsb__section">
        <div class="rsb__wall">
          <article
            v-for="row in prodRows"
            :key="String(row.woNo)"
            class="rsb__wall-card"
            :class="{ 'is-delay': num(row, 'delayDays') > 0 }"
            @click="openReport('/rs/RS-01')"
          >
            <div class="rsb__wall-head">
              <span class="rsb__wall-name">{{ str(row, 'productName') }}</span>
              <span class="rsb__card-tag">{{ str(row, 'currentProcess') }}</span>
            </div>
            <span class="rs-progress__track">
              <span
                class="rs-progress__fill"
                :class="{ 'is-danger': num(row, 'delayDays') > 0 }"
                :style="{ width: `${Math.min(100, num(row, 'progress'))}%` }"
              />
            </span>
            <div class="rsb__wall-foot">
              <span>{{ str(row, 'currentOwner') }}</span>
              <span :class="num(row, 'delayDays') > 0 ? 'rs-danger-text' : 'rs-muted'">
                {{ num(row, 'delayDays') > 0 ? `延期 ${row.delayDays} 天` : `还剩 ${Math.max(0, 3 - num(row, 'delayDays'))} 天` }}
              </span>
            </div>
          </article>
          <p v-if="!prodRows.length" class="rsb__empty">当前区间没有在制工单</p>
        </div>
      </section>
    </template>

    <template v-else-if="board === 'trend'">
      <section class="rsb__section">
        <div class="rsb__panel-head">
          <span class="rsb__section-title">产量趋势</span>
          <span class="rsb__muted">良品 / 不良柱 + 不良率折线（双轴）</span>
        </div>
        <ReportChartView
          v-if="trendChart"
          :chart="trendChart"
          :height="360"
          :loading="loading"
          :theme-root="boardRoot"
        />
        <p v-else class="rsb__empty">近 30 日无产量数据</p>
      </section>
    </template>

    <template v-else-if="board === 'defect'">
      <section class="rsb__section rsb__defect">
        <div class="rsb__defect-col">
          <div class="rsb__panel-head">
            <span class="rsb__section-title">不良品项 TOP5</span>
          </div>
          <div v-for="(row, index) in defectTopItems" :key="String(row.name)" class="rsb__rank">
            <span class="rsb__rank-no">{{ index + 1 }}</span>
            <span class="rsb__rank-name">{{ str(row, 'name') }}</span>
            <span class="rsb__rank-bar">
              <span :style="{ width: `${(num(row, 'defectQty') / maxDefect) * 100}%` }" />
            </span>
            <span class="rsb__rank-value">{{ num(row, 'defectQty').toFixed(1) }}</span>
          </div>
          <p v-if="!defectTopItems.length" class="rsb__empty">今日无不良记录</p>
        </div>
        <div class="rsb__defect-col">
          <div class="rsb__panel-head">
            <span class="rsb__section-title">工序 TOP5</span>
          </div>
          <div v-for="(item, index) in defectTopProcess" :key="item.name" class="rsb__rank">
            <span class="rsb__rank-no">{{ index + 1 }}</span>
            <span class="rsb__rank-name">{{ item.name }}</span>
            <span class="rsb__rank-bar">
              <span :style="{ width: `${(item.value / maxProcess) * 100}%` }" />
            </span>
            <span class="rsb__rank-value">{{ item.value.toFixed(1) }}</span>
          </div>
          <p v-if="!defectTopProcess.length" class="rsb__empty">今日无不良记录</p>
        </div>
      </section>
    </template>

    <template v-else>
      <section class="rsb__section">
        <div class="rsb__urgent">
          <article
            v-for="row in urgentRows"
            :key="String(row.woNo)"
            class="rsb__urgent-row"
            @click="openReport('/rs/RS-01')"
          >
            <span class="rsb__urgent-name">{{ str(row, 'productName') }}</span>
            <span class="rsb__urgent-due">
              交期 {{ str(row, 'planEndAt').slice(0, 10) }} · 延期 {{ num(row, 'delayDays') }} 天
            </span>
            <span class="rsb__card-tag">{{ str(row, 'currentProcess') }}</span>
          </article>
          <p v-if="!urgentRows.length" class="rsb__empty">暂无加急或延期工单</p>
        </div>
      </section>
    </template>

    <footer class="rsb__status">
      <span>
        数据更新于 {{ updatedAt || '—' }} · {{ countdown }}s 后自动刷新
      </span>
      <span class="rsb__muted">看板只读，点击卡片可查看详情</span>
    </footer>

    <AppDrawer
      :open="settingsOpen"
      title="看板设置"
      :width="480"
      show-footer
      confirm-text="保存"
      @close="settingsOpen = false"
      @confirm="saveSettings"
    >
      <div class="rsb__settings">
        <label class="rsb__setting">
          <span>自动刷新间隔</span>
          <select v-model.number="intervalDraft" class="rsb__select">
            <option :value="30">30 秒</option>
            <option :value="60">60 秒</option>
            <option :value="300">5 分钟</option>
          </select>
        </label>
        <label class="rsb__setting">
          <span>包含未开始生产任务</span>
          <input v-model="includePending" type="checkbox" />
        </label>
        <p class="rsb__muted">看板为只读视图，配置仅影响本机预览，播放端以 SCR-01 令牌为准。</p>
      </div>
    </AppDrawer>
  </div>
</template>

<style scoped>
/* ================================================================ 深色驾驶舱
 * 只在本页作用域内重映射设计令牌：页面自身样式、HomeWorkbench、BaseChart
 * 以及全局 rs.css 的 .rs-progress__* / .rs-state 都会自动跟随，
 * 不需要在多个文件里重复写一份深色样式。
 *
 * 例外：「看板设置」抽屉通过 teleport 挂到 body，因此仍是浅色（可接受）。
 */
.rsb {
  --canvas: #0f0a06;
  --surface: #1a1209;
  --line: rgba(255, 255, 255, 0.08);
  --line-strong: rgba(255, 255, 255, 0.14);
  --fill-1: rgba(255, 255, 255, 0.04);
  --fill-2: rgba(255, 255, 255, 0.06);
  --text-1: #ffffff;
  --text-2: #CBBFB5;
  --text-3: #8f837a;
  --border-control: rgba(255, 255, 255, 0.22);
  --shadow-1: 0 2px 10px rgba(0, 0, 0, 0.45);

  display: flex;
  flex-direction: column;
  /* 满幅：抵消 .app-content 的上下左右内边距，让深色背景铺满内容区 */
  margin: calc(-1 * var(--sp-4)) calc(-1 * var(--content-pad)) calc(-1 * var(--sp-6));
  min-height: calc(100vh - 96px);
  color: var(--text-1);
  background:
    radial-gradient(1100px 380px at 50% -8%, rgba(242, 104, 31, 0.12), transparent 68%),
    var(--canvas);
}

.rsb__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  row-gap: 4px;
  gap: var(--sp-3);
  min-height: 48px;
  padding: 4px var(--sp-5);
  background: var(--surface);
  border-bottom: 1px solid var(--line-strong);
}

.rsb__tabs {
  display: flex;
  gap: var(--sp-2);
  height: 100%;
}

.rsb__tab {
  position: relative;
  border: none;
  background: none;
  padding: 0 16px;
  font-size: 13px;
  color: var(--text-2);
  cursor: pointer;
}

.rsb__tab.is-active {
  color: var(--brand-500);
  font-weight: 500;
}

.rsb__tab.is-active::after {
  content: '';
  position: absolute;
  left: 16px;
  right: 16px;
  bottom: 0;
  height: 2px;
  background: var(--brand-500);
}

.rsb__ops {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}

.rsb__pills {
  display: flex;
  gap: 4px;
  padding: 2px;
  background: var(--fill-2);
  border: 1px solid var(--line);
  border-radius: 999px;
}

.rsb__pills--wrap {
  flex-wrap: wrap;
  margin: 0 var(--sp-4) var(--sp-3);
  border-radius: var(--r-xs);
  padding: 4px;
}

.rsb__pill {
  height: 24px;
  padding: 0 12px;
  border: none;
  border-radius: 999px;
  background: transparent;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
}

.rsb__pill.is-active {
  background: var(--brand-500);
  color: #2B1405;
  font-weight: 600;
  box-shadow: 0 0 12px rgba(242, 104, 31, 0.35);
}

/* AI 推荐口径：未选中时描边提示，选中后不需要额外强调 */
.rsb__pill.is-recommended {
  box-shadow: inset 0 0 0 1px rgba(242, 104, 31, 0.55);
  color: var(--brand-400);
}

.rsb__pill.is-recommended.is-active {
  color: #2B1405;
  box-shadow: 0 0 12px rgba(242, 104, 31, 0.35);
}

.rsb__pill-star {
  margin-right: 2px;
  font-size: 10px;
}

.rsb__pill-badge {
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(242, 104, 31, 0.18);
  color: var(--brand-400);
  font-size: 10px;
  line-height: 15px;
}

.rsb__pill.is-active .rsb__pill-badge {
  background: rgba(43, 20, 5, 0.18);
  color: #2B1405;
}

/* AI 推荐理由条：一行小字，随口径变化 */
.rsb__scope-hint {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin: 0;
  padding: 6px var(--sp-5);
  font-size: 12px;
  color: var(--text-2);
  background: linear-gradient(90deg, rgba(242, 104, 31, 0.12), transparent 60%);
  border-bottom: 1px solid var(--line);
}

.rsb__scope-hint-tag {
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(242, 104, 31, 0.2);
  color: var(--brand-400);
  font-size: 11px;
  font-weight: 600;
}

.rsb__scope-hint-range {
  margin-left: auto;
  color: var(--text-3);
  font-variant-numeric: tabular-nums;
}

.rsb__countdown {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--text-3);
}

.rsb__section {
  padding: var(--sp-4) var(--sp-5);
}

.rsb__section-head,
.rsb__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  min-height: 40px;
}

.rsb__section-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
}

/* ------------------------------------------------------- 折叠区（首屏降密） */
.rsb__section-head--fold {
  padding: var(--sp-2) var(--sp-3);
  border-radius: 8px;
  background: rgba(242, 104, 31, 0.05);
  cursor: pointer;
  user-select: none;
  transition: background 0.15s ease;
}

.rsb__section-head--fold:hover {
  background: rgba(242, 104, 31, 0.11);
}

.rsb__section-head--fold:focus-visible {
  outline: 2px solid var(--brand-500);
  outline-offset: 2px;
}

/* 单独一行的折叠条（工单进度报表与绩效） */
.rsb__section-head--bar {
  margin: var(--sp-3) var(--sp-5) 0;
  padding: var(--sp-2) var(--sp-3);
}

.rsb__head-ops {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
}

.rsb__fold {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  margin-right: var(--sp-2);
  border-radius: 50%;
  background: rgba(242, 104, 31, 0.14);
  color: var(--brand-500);
  font-size: 12px;
  line-height: 1;
  vertical-align: -4px;
  transition: transform 0.18s ease, background 0.15s ease, color 0.15s ease;
}

.rsb__section-head--fold:hover .rsb__fold {
  background: var(--brand-500);
  color: #fff;
}

.rsb__fold.is-open {
  transform: rotate(90deg);
}

/* 右侧「展开 / 收起」明文按钮 */
.rsb__fold-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 var(--sp-3);
  border: 1px solid rgba(242, 104, 31, 0.45);
  border-radius: var(--r-full);
  background: rgba(242, 104, 31, 0.08);
  color: var(--brand-600);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.rsb__section-head--fold:hover .rsb__fold-btn {
  border-color: var(--brand-500);
  background: var(--brand-500);
  color: #fff;
}

.rsb__fold-caret {
  display: inline-block;
  font-size: 12px;
  font-style: normal;
  line-height: 1;
  transition: transform 0.18s ease;
}

.rsb__fold-caret.is-open {
  transform: rotate(180deg);
}

.rsb__fold-desc {
  margin-left: var(--sp-2);
  color: var(--text-3);
  font-size: 12px;
  font-weight: 400;
}

@media (prefers-reduced-motion: reduce) {
  .rsb__fold,
  .rsb__fold-btn,
  .rsb__fold-caret {
    transition: none;
  }
}

.rsb__check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: var(--sp-4);
  font-size: 13px;
  color: var(--text-1);
}

.rsb__cards {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}

.rsb__card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 148px;
  padding: 16px;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  cursor: pointer;
  overflow: hidden;
}

.rsb__card:hover {
  border-color: var(--brand-500);
  box-shadow: var(--shadow-1);
}

.rsb__card-bar {
  position: absolute;
  inset: 0 0 auto;
  height: 4px;
  background: var(--card-color, var(--brand-500));
}

.rsb__card-tag {
  align-self: flex-start;
  margin-top: 8px;
  padding: 0 8px;
  height: 20px;
  line-height: 20px;
  border-radius: var(--r-xs);
  background: var(--card-color, var(--tag-1));
  color: #fff;
  font-size: 12px;
}

.rsb__card-body {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-3);
}

.rsb__card-big {
  font-size: 40px;
  font-weight: 600;
  line-height: 48px;
  color: var(--text-1);
}

.rsb__card-metrics {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
}

.rsb__card-metrics span {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-3);
}

.rsb__card-metrics i {
  font-style: normal;
  color: var(--text-3);
}

.rsb__card-progress {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: auto;
}

.rsb__card-progress .rs-progress__track {
  flex: 1;
}

.rsb__percent {
  font-size: 12px;
  color: var(--text-2);
}

.rsb__expand {
  display: block;
  margin: 12px auto 0;
  border: none;
  background: none;
  font-size: 12px;
  color: var(--text-3);
  cursor: pointer;
}

.rsb__split {
  display: grid;
  grid-template-columns: 2fr 1fr;
  gap: 16px;
  padding: 0 var(--sp-5) var(--sp-4);
}

.rsb__panel {
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  padding: var(--sp-3) var(--sp-4);
}

.rsb__table-wrap {
  max-height: 420px;
  overflow: auto;
}

.rsb__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.rsb__table th,
.rsb__table td {
  height: 44px;
  padding: 0 10px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}

.rsb__table th {
  font-weight: 500;
  color: var(--text-2);
  background: var(--fill-2);
  position: sticky;
  top: 0;
  backdrop-filter: blur(6px);
}

/* 深色下用斑马纹 + 悬浮高亮代替浅色的行分割阴影 */
.rsb__table tbody tr:nth-child(even) td {
  background: rgba(255, 255, 255, 0.018);
}

.rsb__table tbody tr {
  transition: background-color 0.14s ease;
}

.rsb__table tbody tr:hover td {
  background: rgba(242, 104, 31, 0.08);
}

.rsb__table tbody tr:last-child td {
  border-bottom: none;
}

.rsb__table .is-num {
  text-align: right;
}

.rsb__kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin-top: var(--sp-3);
}

.rsb__kpi {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px;
  height: 132px;
  overflow: hidden;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.045), transparent 70%), var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease;
}

.rsb__kpi::before {
  content: '';
  position: absolute;
  inset: 0 0 auto 0;
  height: 2px;
  background: linear-gradient(90deg, var(--brand-500), transparent 72%);
  opacity: 0.75;
}

.rsb__kpi:hover {
  border-color: var(--brand-500);
  transform: translateY(-2px);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
}

.rsb__kpi-value {
  font-size: 32px;
  font-weight: 600;
  color: var(--text-1);
}

.rsb__kpi-value i {
  margin-left: 4px;
  font-size: 12px;
  font-style: normal;
  color: var(--text-3);
}

.rsb__kpi-value.is-danger {
  color: var(--danger);
}

.rsb__kpi-label {
  font-size: 12px;
  color: var(--text-3);
}

.rsb__wall {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.rsb__wall-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 132px;
  padding: 16px;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-left: 3px solid transparent;
  border-radius: var(--r-sm);
  cursor: pointer;
}

.rsb__wall-card.is-delay {
  border-left-color: var(--danger);
}

.rsb__wall-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
}

.rsb__wall-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-1);
}

.rsb__wall-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-2);
}

.rsb__defect {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.rsb__defect-col {
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
}

.rsb__rank {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  height: 40px;
}

.rsb__rank-no {
  width: 20px;
  font-size: 12px;
  color: var(--text-3);
}

.rsb__rank-name {
  width: 120px;
  font-size: 13px;
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rsb__rank-bar {
  flex: 1;
  height: 8px;
  border-radius: var(--r-full);
  background: var(--fill-2);
  overflow: hidden;
}

.rsb__rank-bar span {
  display: block;
  height: 100%;
  background: var(--tag-5);
  border-radius: var(--r-full);
}

.rsb__rank-value {
  width: 64px;
  text-align: right;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--text-2);
}

.rsb__urgent {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rsb__urgent-row {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  height: 96px;
  padding: 0 var(--sp-5);
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-left: 3px solid var(--danger);
  border-radius: var(--r-sm);
  cursor: pointer;
}

.rsb__urgent-name {
  font-size: 40px;
  font-weight: 600;
  color: var(--text-1);
}

.rsb__urgent-due {
  font-size: 20px;
  font-weight: 600;
  color: var(--danger);
}

.rsb__status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 40px;
  margin-top: auto;
  padding: 0 var(--sp-5);
  font-size: 12px;
  color: var(--text-3);
  background: var(--canvas);
  border-top: 1px solid var(--line-strong);
  font-variant-numeric: tabular-nums;
}

.rsb__muted,
.rsb__empty {
  font-size: 12px;
  color: var(--text-3);
}

.rsb__empty {
  grid-column: 1 / -1;
  padding: var(--sp-4);
  text-align: center;
}

.rsb__link {
  border: none;
  background: none;
  padding: 0;
  font-size: 12px;
  color: var(--brand-500);
  cursor: pointer;
}

.rsb__settings {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.rsb__setting {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  font-size: 13px;
  color: var(--text-1);
}

.rsb__select {
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  background: var(--surface);
  font-size: 13px;
  color: var(--text-1);
}
</style>
