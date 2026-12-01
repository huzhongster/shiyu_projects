<script setup lang="ts">
/**
 * 首页工作台（RS-10 → 生产总览）。
 *
 * 首屏顺序按「管理者早上 30 秒扫一遍」重排（**首屏降密**）：
 * 欢迎区 → **AI 今日简报**（结论先行）→ 高风险 KPI 3 张 →
 * 折叠区：风险待办 Top5 / 产量趋势 / 经营速览（默认折叠，展开状态本地记忆）。
 *
 * 数据全部来自 `/reports/home/{overview,todos,trends}` 与 `/ai/briefing`，
 * 组件本身不发请求，刷新由父页面 `@refresh` / `@refresh-briefing` 控制。
 *
 * 视觉：深色驾驶舱。颜色一律取 `.rsb` 上重映射后的设计令牌，
 * 因此本组件没有硬编码色值，只有图表内部用 `chartPalette(容器)` 取当前主题色。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import BaseChart from '@/components/charts/BaseChart.vue'
import { chartPalette, formatCompact } from '@/components/charts/chartTheme'
import { useDisclosure } from '@/composables/useDisclosure'
import AiBriefing from './AiBriefing.vue'
import type { AiBriefing as AiBriefingData } from '@/services/aiApi'
import type {
  HomeOverview,
  HomeTodoItem,
  HomeTodos,
  HomeTrends,
} from '@/services/homeApi'

const props = withDefaults(
  defineProps<{
    overview: HomeOverview | null
    todos: HomeTodos | null
    trends: HomeTrends | null
    /** 今日 AI 简报；为 null 时组件自己显示「未生成」。 */
    briefing?: AiBriefingData | null
    loading?: boolean
    briefingLoading?: boolean
    briefingGenerating?: boolean
    briefingError?: string
    scopeLabel?: string
  }>(),
  {
    briefing: null,
    loading: false,
    briefingLoading: false,
    briefingGenerating: false,
    briefingError: '',
    scopeLabel: '今天',
  },
)

const emit = defineEmits<{
  (event: 'refresh'): void
  (event: 'refresh-briefing'): void
  (event: 'print-briefing'): void
  (event: 'open-todos'): void
  (event: 'open', path: string): void
}>()

/* ------------------------------------------------------------------ 基础 */
const chartRoot = ref<HTMLElement | null>(null)
/** 挂载后强制重算一次取色（挂载前 `chartRoot` 为空，会退回浅色令牌）。 */
const themeTick = ref(0)

onMounted(() => {
  void nextTick(() => {
    themeTick.value += 1
  })
})

const palette = computed(() => {
  void themeTick.value
  return chartPalette(chartRoot.value)
})

function n(value: number | undefined | null): number {
  return Number.isFinite(value) ? Number(value) : 0
}

function qty(value: number | undefined | null): string {
  return formatCompact(n(value))
}

function money(value: number | undefined | null): string {
  return `¥${formatCompact(n(value))}`
}

function pct(value: number | undefined | null): string {
  return `${n(value).toFixed(2)}%`
}

const today = new Date()
const weekday = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][today.getDay()] ?? ''
const dateText = `${today.getFullYear()}年${today.getMonth() + 1}月${today.getDate()}日 ${weekday}`

const greeting = computed(() => {
  const hour = today.getHours()
  if (hour < 6) return '夜间值班中'
  if (hour < 9) return '早上好'
  if (hour < 12) return '上午好'
  if (hour < 14) return '中午好'
  if (hour < 18) return '下午好'
  return '晚上好'
})

/* ------------------------------------------------------------------ 头部 */
const scopeRange = computed(() => {
  const scope = props.overview?.scope
  if (!scope) return `${props.scopeLabel} · 加载中`
  const { dateFrom, dateTo } = scope
  const range = dateFrom === dateTo ? dateFrom : `${dateFrom} ~ ${dateTo}`
  return `${props.scopeLabel} · ${range}`
})

const summaryLine = computed(() => {
  const data = props.overview
  if (!data) return '正在汇总生产、库存与交付数据…'
  const production = data.production
  const kinds = props.todos?.kinds ?? 0
  return [
    `在制 ${production.woOpen} 单`,
    production.woDelayed > 0 ? `逾期 ${production.woDelayed} 单` : '无逾期工单',
    `近 7 日良品 ${qty(production.last7GoodQty)} 件`,
    kinds > 0 ? `${kinds} 类待办` : '暂无待办',
  ].join(' · ')
})

const stamp = computed(() => props.overview?.asOf || props.trends?.asOf || '—')

/* ------------------------------------------------------------------ KPI */
interface KpiCard {
  key: string
  label: string
  hint: string
  value: string
  unit: string
  delta: string
  tone: 'brand' | 'warn' | 'danger' | 'info' | 'neutral'
  link: string
  spark?: number[]
}

const cards = computed<KpiCard[]>(() => {
  const data = props.overview
  const prod = data?.production
  const inv = data?.inventory
  const pur = data?.purchase
  const sal = data?.sales
  const wage = data?.wage

  const sparkValues = (prod?.spark ?? []).map((row) => row.goodQty)
  const sparkMax = Math.max(1, ...sparkValues)
  const spark = sparkValues.map((value) => Math.round((value / sparkMax) * 100))

  return [
    {
      key: 'good',
      label: '近 7 日良品',
      hint: `${n(prod?.last7ReportCount)} 笔报工`,
      value: qty(prod?.last7GoodQty),
      unit: '件',
      delta: `今日 ${qty(prod?.todayGoodQty)} · 昨日 ${qty(prod?.yesterdayGoodQty)}`,
      tone: 'brand',
      link: '/rs/RS-02',
      spark,
    },
    {
      key: 'defect',
      label: '近 7 日不良率',
      hint: `不良 ${qty(prod?.last7DefectQty)} 件`,
      value: pct(prod?.last7DefectRate),
      unit: '',
      delta: `本期不良 ${qty(prod?.defectQty)} 件`,
      tone: n(prod?.last7DefectRate) > 3 ? 'danger' : 'warn',
      link: '/rs/RS-04',
    },
    {
      key: 'wip',
      label: '在制工单',
      hint: `平均进度 ${n(prod?.avgProgress).toFixed(1)}%`,
      value: qty(prod?.woOpen),
      unit: '单',
      delta: `执行中 ${n(prod?.woRunning)} 单`,
      tone: 'info',
      link: '/rs/RS-01',
    },
    {
      key: 'delay',
      label: '逾期工单',
      hint: `3 天内到期 ${n(prod?.woDueSoon)} 单`,
      value: qty(prod?.woDelayed),
      unit: '单',
      delta: n(prod?.woDelayed) > 0 ? '需要生产例会跟进' : '交期健康',
      tone: n(prod?.woDelayed) > 0 ? 'danger' : 'brand',
      link: '/rs/RS-01',
    },
    {
      key: 'stock',
      label: '库存金额',
      hint: `${n(inv?.skuCount)} 个 SKU · ${n(inv?.warehouseCount)} 仓`,
      value: money(inv?.totalAmount),
      unit: '',
      delta: n(inv?.openAlertCount) > 0
        ? `库存预警 ${n(inv?.openAlertCount)} 条`
        : `低于安全库存 ${n(inv?.belowSafetyCount)}`,
      tone: n(inv?.openAlertCount) > 0 ? 'warn' : 'neutral',
      link: '/inv/INV-01',
    },
    {
      key: 'ship',
      label: '销售待发货',
      hint: `未结 ${n(sal?.openOrders)} 单`,
      value: qty(sal?.pendingQty),
      unit: '件',
      delta: n(sal?.overdue) > 0 ? `交付逾期 ${n(sal?.overdue)} 单` : '交付正常',
      tone: n(sal?.overdue) > 0 ? 'danger' : 'brand',
      link: '/sal/SAL-03',
    },
    {
      key: 'receive',
      label: '采购待收货',
      hint: `未结 ${n(pur?.openOrders)} 单`,
      value: qty(pur?.pendingQty),
      unit: '件',
      delta: n(pur?.overdueLines) > 0 ? `逾期行 ${n(pur?.overdueLines)} 条` : '交期正常',
      tone: n(pur?.overdueLines) > 0 ? 'warn' : 'neutral',
      link: '/pur/PUR-06',
    },
    {
      key: 'wage',
      label: '工资应付',
      hint: wage?.isCurrentPeriod
        ? `${wage?.periodMonth ?? '—'} · ${n(wage?.employeeCount)} 人`
        : `${wage?.periodMonth ?? '—'} · 上期口径`,
      value: money(wage?.payableAmount),
      unit: '',
      delta: wage?.locked ? '期间已锁定' : '期间未锁定',
      tone: 'info',
      link: '/wage/WG-01',
    },
  ]
})

/* ------------------------------------------------------- KPI 风险优先分级 */
/** 展示顺序：`danger` 永远在前，其次 `warn`，平稳指标沉到最后。 */
const TONE_RANK: Record<string, number> = { danger: 0, warn: 1, brand: 2, info: 3, neutral: 4 }

const RISK_KPI_LIMIT = 3

/** 首屏只放 3 张「今天必须看一眼」的卡。 */
const riskCards = computed<KpiCard[]>(() =>
  [...cards.value]
    .sort((a, b) => (TONE_RANK[a.tone] ?? 9) - (TONE_RANK[b.tone] ?? 9))
    .slice(0, RISK_KPI_LIMIT),
)

/** 其余指标默认折叠，避免首屏被 8 张卡灌满。 */
const restCards = computed<KpiCard[]>(() => {
  const picked = new Set(riskCards.value.map((card) => card.key))
  return cards.value.filter((card) => !picked.has(card.key))
})

const showAllKpi = ref(false)

/* ------------------------------------------------- 首屏降密：折叠面板记忆 */
/** 首屏只留「AI 简报 + 3 张高风险卡」，其余三段默认折叠，需要复盘再点开。 */
const { open: todoOpen, toggle: toggleTodo } = useDisclosure('rs10.home.todo')
const { open: chartOpen, toggle: toggleChart } = useDisclosure('rs10.home.chart')
const { open: briefOpen, toggle: toggleBrief } = useDisclosure('rs10.home.brief')

/** 趋势区间的可读文案：优先后端返回的区间，没有就退回「近 N 日」。 */
const trendRangeText = computed(() => {
  const data = props.trends
  if (data?.dateFrom && data?.dateTo) return `${data.dateFrom} ~ ${data.dateTo}`
  return `近 ${data?.days ?? 30} 日`
})

/* ------------------------------------------------------------------ 趋势 */
function shortBucket(label: string): string {
  const text = String(label ?? '')
  return text.length >= 10 ? text.slice(5) : text
}

/** 给十六进制色加透明度；非 hex（如 rgb()）时原样返回，避免拼出非法颜色。 */
function fade(color: string, alpha: number): string {
  const hex = color.trim()
  if (!/^#[0-9a-fA-F]{6}$/.test(hex)) return hex
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

const chartOption = computed<Record<string, unknown>>(() => {
  const data = props.trends
  const categories = data?.categories ?? []
  if (!categories.length) return {}
  const theme = palette.value
  const pick = (name: string): number[] =>
    data?.series.find((item) => item.name === name)?.data ?? []

  const bar = (name: string, color: string): Record<string, unknown> => ({
    name,
    type: 'bar',
    barMaxWidth: 16,
    data: pick(name),
    itemStyle: {
      borderRadius: [4, 4, 0, 0],
      color: {
        type: 'linear',
        x: 0,
        y: 0,
        x2: 0,
        y2: 1,
        colorStops: [
          { offset: 0, color },
          { offset: 1, color: fade(color, 0.08) },
        ],
      },
    },
  })

  return {
    grid: { left: 6, right: 6, top: 34, bottom: 2, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: {
      top: 0,
      right: 0,
      itemWidth: 10,
      itemHeight: 10,
      icon: 'roundRect',
      textStyle: { color: theme.text2, fontSize: 11 },
    },
    xAxis: {
      type: 'category',
      data: categories.map(shortBucket),
      axisLine: { lineStyle: { color: theme.axis } },
      axisTick: { show: false },
      axisLabel: { color: theme.text3, fontSize: 11 },
    },
    yAxis: [
      {
        type: 'value',
        splitLine: { lineStyle: { color: theme.axis, type: 'dashed' } },
        axisLabel: {
          color: theme.text3,
          fontSize: 11,
          formatter: (value: number) => formatCompact(value),
        },
      },
      {
        type: 'value',
        splitLine: { show: false },
        axisLabel: { color: theme.text3, fontSize: 11, formatter: '{value}%' },
      },
    ],
    series: [
      bar('良品数', theme.series[0] ?? '#F2681F'),
      bar('不良数', theme.series[3] ?? '#FF433A'),
      {
        name: '不良率',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'none',
        data: pick('不良率'),
        lineStyle: { width: 2, color: theme.warn },
      },
    ],
  }
})

const trendKpis = computed(() => (props.trends?.kpis ?? []).slice(0, 4))

/* ------------------------------------------------------------------ 待办 */
const todoItems = computed<HomeTodoItem[]>(() => props.todos?.items ?? [])

/**
 * 首屏只放 Top5：后端已按 `priority` 降序排过（确定性公式，可解释），
 * 这里只做截断与「还有 N 条」的余量提示，不重新排序。
 */
const TODO_TOP = 5
const topTodos = computed(() => todoItems.value.slice(0, TODO_TOP))
const todoRest = computed(() => Math.max(0, todoItems.value.length - TODO_TOP))

/** 逾期待办给一句更狠的话术，普通待办用后端 hint。 */
function todoHint(item: HomeTodoItem): string {
  if (item.overdueDays && item.overdueDays > 0) {
    return `已逾期 ${item.overdueDays} 天 · ${item.hint}`
  }
  return item.hint
}

/** `slaDueAt`（"2026-10-31 14:20:00"）→ 只显示日期与时分。 */
function slaText(value?: string): string {
  if (!value) return ''
  const [date = '', time = ''] = value.split(' ')
  return `${date.slice(5)} ${time.slice(0, 5)}`.trim()
}

/* --------------------------------------------------------------- 经营速览 */
interface BriefRow {
  key: string
  label: string
  value: string
  extra: string
  link: string
}

const briefRows = computed<BriefRow[]>(() => {
  const data = props.overview
  if (!data) return []
  const { production: prod, inventory: inv, purchase: pur, sales: sal, quality: qc, wage } = data
  return [
    {
      key: 'plan',
      label: '生产计划量',
      value: `${qty(prod.planQty)} 件`,
      extra: `平均进度 ${n(prod.avgProgress).toFixed(1)}%`,
      link: '/rs/RS-01',
    },
    {
      key: 'purchase',
      label: '采购未结金额',
      value: money(pur.amount),
      extra: `${n(pur.openOrders)} 单 · 逾期行 ${n(pur.overdueLines)}`,
      link: '/pur/PUR-01',
    },
    {
      key: 'sales',
      label: '销售未结金额',
      value: money(sal.amount),
      extra: `${n(sal.openOrders)} 单 · 逾期 ${n(sal.overdue)}`,
      link: '/sal/SAL-01',
    },
    {
      key: 'stock',
      label: '库存结存',
      value: `${qty(inv.totalQty)} 件`,
      extra: `今日入 ${qty(inv.todayInQty)} / 出 ${qty(inv.todayOutQty)}`,
      link: '/inv/INV-01',
    },
    {
      key: 'quality',
      label: '质量不良',
      value: `${qty(qc.defectQty)} 件`,
      extra: qc.topItem ? `TOP：${qc.topItem} ${qty(qc.topItemQty)}` : '暂无不良项',
      link: '/qc/QC-01',
    },
    {
      key: 'wage',
      label: '工资应付',
      value: money(wage.payableAmount),
      extra: `${wage.periodMonth || '—'} · ${n(wage.employeeCount)} 人${wage.locked ? ' · 已锁定' : ''}`,
      link: '/wage/WG-01',
    },
  ]
})

function go(path: string): void {
  if (path) emit('open', path)
}
</script>

<template>
  <div ref="chartRoot" class="hw">
    <section class="hw-hero">
      <div class="hw-hero__main">
        <p class="hw-hero__eyebrow">
          <span class="hw-hero__pulse" aria-hidden="true" />
          {{ scopeRange }}
        </p>
        <h1 class="hw-hero__title">{{ greeting }}，今天是 {{ dateText }}</h1>
        <p class="hw-hero__sub">{{ summaryLine }}</p>
      </div>
      <div class="hw-hero__ops">
        <span class="hw-hero__stamp">数据截至 {{ stamp }}</span>
        <AppButton size="sm" :loading="loading" @click="emit('refresh')">刷新数据</AppButton>
      </div>
    </section>

    <AiBriefing
      :briefing="briefing"
      :loading="briefingLoading"
      :generating="briefingGenerating"
      :error="briefingError"
      @refresh="emit('refresh-briefing')"
      @open="go"
      @open-todos="emit('open-todos')"
      @print="emit('print-briefing')"
    />

    <section class="hw-kpis-wrap" aria-label="核心指标">
      <header class="hw-kpis-head">
        <span class="hw-panel__title">今天要盯的指标</span>
        <button
          v-if="restCards.length"
          type="button"
          class="hw-chip"
          @click="showAllKpi = !showAllKpi"
        >
          {{ showAllKpi ? '收起平稳指标' : `展开其余 ${restCards.length} 项指标` }}
        </button>
      </header>
      <div class="hw-kpis hw-kpis--risk">
        <article
          v-for="card in riskCards"
          :key="card.key"
          class="hw-kpi is-lg"
          :class="`is-${card.tone}`"
          role="button"
          tabindex="0"
          @click="go(card.link)"
          @keyup.enter="go(card.link)"
        >
          <header class="hw-kpi__head">
            <span class="hw-kpi__label">{{ card.label }}</span>
            <span class="hw-kpi__hint">{{ card.hint }}</span>
          </header>
          <p class="hw-kpi__value">
            {{ card.value }}<i v-if="card.unit">{{ card.unit }}</i>
          </p>
          <footer class="hw-kpi__foot">
            <span class="hw-kpi__delta">{{ card.delta }}</span>
            <span v-if="card.spark?.length" class="hw-kpi__spark" aria-hidden="true">
              <i
                v-for="(point, index) in card.spark"
                :key="index"
                :style="{ height: `${Math.max(4, point)}%` }"
              />
            </span>
          </footer>
        </article>
      </div>
      <div v-if="showAllKpi" class="hw-kpis hw-kpis--rest">
        <article
          v-for="card in restCards"
          :key="card.key"
          class="hw-kpi"
          :class="`is-${card.tone}`"
          role="button"
          tabindex="0"
          @click="go(card.link)"
          @keyup.enter="go(card.link)"
        >
          <header class="hw-kpi__head">
            <span class="hw-kpi__label">{{ card.label }}</span>
            <span class="hw-kpi__hint">{{ card.hint }}</span>
          </header>
          <p class="hw-kpi__value">
            {{ card.value }}<i v-if="card.unit">{{ card.unit }}</i>
          </p>
          <footer class="hw-kpi__foot">
            <span class="hw-kpi__delta">{{ card.delta }}</span>
          </footer>
        </article>
      </div>
    </section>

    <section class="hw-panel hw-panel--todo">
        <header
          class="hw-panel__head hw-panel__head--fold"
          role="button"
          tabindex="0"
          :aria-expanded="todoOpen"
          @click="toggleTodo()"
          @keyup.enter="toggleTodo()"
        >
          <div>
            <span class="hw-panel__title">
              <span class="hw-fold" :class="{ 'is-open': todoOpen }" aria-hidden="true">▸</span>
              风险待办 Top {{ TODO_TOP }}
            </span>
            <span class="hw-panel__desc">
              {{ todos?.kinds ?? 0 }} 类 · 共 {{ todos?.total ?? 0 }} 条 · 按优先级排序
            </span>
          </div>
          <span class="hw-panel__ops">
            <button type="button" class="hw-chip" @click.stop="emit('open-todos')">
              全部待办
            </button>
            <span class="hw-fold__btn" aria-hidden="true">
              {{ todoOpen ? '收起' : '展开' }}
              <i class="hw-fold__caret" :class="{ 'is-open': todoOpen }">▾</i>
            </span>
          </span>
        </header>
        <div v-show="todoOpen" class="hw-fold__body">
        <ul v-if="topTodos.length" class="hw-todos">
          <li
            v-for="item in topTodos"
            :key="item.key"
            class="hw-todo"
            :class="`is-${item.level}`"
            role="button"
            tabindex="0"
            @click="go(item.link)"
            @keyup.enter="go(item.link)"
          >
            <span class="hw-todo__dot" aria-hidden="true" />
            <span class="hw-todo__body">
              <span class="hw-todo__label">
                {{ item.label }}
                <i v-if="item.priority !== undefined" class="hw-todo__priority">
                  P{{ item.priority }}
                </i>
              </span>
              <span class="hw-todo__hint">{{ todoHint(item) }}</span>
              <span v-if="item.slaDueAt" class="hw-todo__sla">
                建议 {{ slaText(item.slaDueAt) }} 前处理
              </span>
            </span>
            <span class="hw-todo__count">{{ item.count }}</span>
          </li>
        </ul>
        <p v-else class="hw-empty">暂无待办，各项业务流转正常</p>
        <p v-if="todoRest > 0" class="hw-todo__more">
          还有 {{ todoRest }} 类待办未展示，点「全部待办」查看完整清单
        </p>
        </div>
    </section>

    <section class="hw-panel hw-panel--chart">
      <header
        class="hw-panel__head hw-panel__head--fold"
        role="button"
        tabindex="0"
        :aria-expanded="chartOpen"
        @click="toggleChart()"
        @keyup.enter="toggleChart()"
      >
        <div>
          <span class="hw-panel__title">
            <span class="hw-fold" :class="{ 'is-open': chartOpen }" aria-hidden="true">▸</span>
            产量趋势
          </span>
          <span class="hw-panel__desc">{{ trendRangeText }} 良品 / 不良双轴</span>
        </div>
        <span class="hw-panel__ops">
          <button type="button" class="hw-chip" @click.stop="go('/rs/RS-02')">查看报表</button>
          <span class="hw-fold__btn" aria-hidden="true">
            {{ chartOpen ? '收起' : '展开' }}
            <i class="hw-fold__caret" :class="{ 'is-open': chartOpen }">▾</i>
          </span>
        </span>
      </header>
      <div v-show="chartOpen" class="hw-fold__body">
        <BaseChart
          :option="chartOption"
          :height="248"
          :loading="loading"
          empty-text="所选区间暂无产量数据"
        />
        <div class="hw-trend-kpis">
          <div v-for="item in trendKpis" :key="item.key" class="hw-trend-kpi">
            <span class="hw-trend-kpi__label">{{ item.label }}</span>
            <span class="hw-trend-kpi__value" :class="item.tone ? `is-${item.tone}` : ''">
              {{ formatCompact(n(item.value)) }}<i v-if="item.unit">{{ item.unit }}</i>
            </span>
          </div>
        </div>
      </div>
    </section>

    <section class="hw-panel hw-panel--brief">
      <header
        class="hw-panel__head hw-panel__head--fold"
        role="button"
        tabindex="0"
        :aria-expanded="briefOpen"
        @click="toggleBrief()"
        @keyup.enter="toggleBrief()"
      >
        <div>
          <span class="hw-panel__title">
            <span class="hw-fold" :class="{ 'is-open': briefOpen }" aria-hidden="true">▸</span>
            经营速览
          </span>
          <span class="hw-panel__desc">采购 / 销售 / 库存 / 质量 / 工资</span>
        </div>
        <span class="hw-fold__btn" aria-hidden="true">
          {{ briefOpen ? '收起' : '展开' }}
          <i class="hw-fold__caret" :class="{ 'is-open': briefOpen }">▾</i>
        </span>
      </header>
      <div v-show="briefOpen" class="hw-brief">
        <div
          v-for="row in briefRows"
          :key="row.key"
          class="hw-brief__row"
          role="button"
          tabindex="0"
          @click="go(row.link)"
          @keyup.enter="go(row.link)"
        >
          <span class="hw-brief__label">{{ row.label }}</span>
          <span class="hw-brief__value">{{ row.value }}</span>
          <span class="hw-brief__extra">{{ row.extra }}</span>
        </div>
        <p v-if="!briefRows.length" class="hw-empty">数据加载中…</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.hw {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-4) var(--sp-5);
}

/* --------------------------------------------------------------- 欢迎区 */
.hw-hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: var(--sp-5) var(--sp-5);
  border: 1px solid var(--line);
  border-radius: 8px;
  background:
    radial-gradient(900px 200px at 12% -40%, rgba(242, 104, 31, 0.22), transparent 70%),
    var(--surface);
}

.hw-hero__eyebrow {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  margin: 0 0 var(--sp-2);
  color: var(--text-3);
  font-size: var(--fs-12);
  letter-spacing: 0.04em;
}

.hw-hero__pulse {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--brand-500);
  box-shadow: 0 0 0 4px rgba(242, 104, 31, 0.18);
  animation: hw-pulse 2s ease-in-out infinite;
}

@keyframes hw-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 3px rgba(242, 104, 31, 0.22);
  }
  50% {
    box-shadow: 0 0 0 7px rgba(242, 104, 31, 0.04);
  }
}

.hw-hero__title {
  margin: 0 0 var(--sp-2);
  color: var(--text-1);
  font-size: var(--fs-20);
  font-weight: 600;
  letter-spacing: 0.01em;
}

.hw-hero__sub {
  margin: 0;
  color: var(--text-2);
  font-size: var(--fs-13);
}

.hw-hero__ops {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-shrink: 0;
}

.hw-hero__stamp {
  color: var(--text-3);
  font-size: var(--fs-12);
  font-family: var(--font-mono);
  white-space: nowrap;
}

/* ------------------------------------------------------------------ KPI */
.hw-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-3);
}

/* 风险 KPI 区：3 张「今天必须看」的卡，比其余指标更大更醒目 */
.hw-kpis-wrap {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.hw-kpis-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
}

.hw-kpis--risk {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.hw-kpis--rest {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  opacity: 0.92;
}

.hw-kpi.is-lg {
  padding: var(--sp-5);
}

.hw-kpi.is-lg .hw-kpi__value {
  font-size: var(--fs-40);
  line-height: 1.1;
}

.hw-kpi {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-4);
  border: 1px solid var(--line);
  border-radius: 8px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.04), transparent 65%), var(--surface);
  cursor: pointer;
  overflow: hidden;
  transition: border-color 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease;
}

.hw-kpi::after {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--hw-accent, var(--brand-500));
  opacity: 0.9;
}

.hw-kpi:hover {
  border-color: var(--hw-accent, var(--brand-500));
  transform: translateY(-2px);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.28);
}

.hw-kpi.is-brand {
  --hw-accent: var(--brand-500);
}

.hw-kpi.is-info {
  --hw-accent: var(--info, #0086ff);
}

.hw-kpi.is-warn {
  --hw-accent: var(--warn, #fa8c16);
}

.hw-kpi.is-danger {
  --hw-accent: var(--danger, #ff2d2d);
}

.hw-kpi.is-neutral {
  --hw-accent: var(--text-3);
}

.hw-kpi__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-2);
}

.hw-kpi__label {
  color: var(--text-2);
  font-size: var(--fs-13);
}

.hw-kpi__hint {
  color: var(--text-3);
  font-size: var(--fs-10);
  white-space: nowrap;
}

.hw-kpi__value {
  margin: 0;
  color: var(--text-1);
  font-family: var(--font-mono);
  font-size: var(--fs-40);
  font-weight: 600;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
  text-shadow: 0 0 18px color-mix(in srgb, var(--hw-accent, var(--brand-500)) 45%, transparent);
  word-break: break-all;
}

.hw-kpi__value i {
  margin-left: 2px;
  color: var(--text-3);
  font-family: var(--font-cn);
  font-size: var(--fs-12);
  font-style: normal;
  font-weight: 400;
  text-shadow: none;
}

.hw-kpi__foot {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-2);
  min-height: 22px;
}

.hw-kpi__delta {
  color: var(--text-3);
  font-size: var(--fs-12);
  line-height: 1.3;
}

.hw-kpi__spark {
  display: inline-flex;
  align-items: flex-end;
  gap: 2px;
  height: 22px;
  flex-shrink: 0;
}

.hw-kpi__spark i {
  width: 4px;
  border-radius: 1px;
  background: var(--hw-accent, var(--brand-500));
  opacity: 0.55;
}

.hw-kpi__spark i:last-child {
  opacity: 1;
}

/* ------------------------------------------------------------- 两栏布局 */
.hw-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: var(--sp-3);
  align-items: stretch;
}

.hw-panel {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-4);
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface);
}

.hw-panel__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-3);
}

.hw-panel__title {
  display: block;
  color: var(--text-1);
  font-size: var(--fs-16);
  font-weight: 600;
}

.hw-panel__desc {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.hw-panel__ops {
  display: flex;
  gap: var(--sp-2);
}

.hw-chip {
  padding: 2px var(--sp-3);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-full);
  background: transparent;
  color: var(--text-2);
  font-size: var(--fs-12);
  cursor: pointer;
}

.hw-chip:hover {
  border-color: var(--brand-500);
  color: var(--brand-500);
}

/* ------------------------------------------------------------- 折叠面板 */
.hw-panel__head--fold {
  align-items: center;
  margin: calc(-1 * var(--sp-1)) calc(-1 * var(--sp-2)) 0;
  padding: var(--sp-2);
  border-radius: 8px;
  background: rgba(242, 104, 31, 0.04);
  cursor: pointer;
  user-select: none;
  transition: background 0.15s ease;
}

.hw-panel__head--fold:hover {
  background: rgba(242, 104, 31, 0.1);
}

.hw-panel__head--fold:focus-visible {
  outline: 2px solid var(--brand-500);
  outline-offset: 2px;
}

/* 折叠箭头：圆形底片 + 放大，展开时旋转 90° */
.hw-fold {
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
  transform: rotate(0deg);
  transition: transform 0.18s ease, background 0.15s ease, color 0.15s ease;
}

.hw-panel__head--fold:hover .hw-fold {
  background: var(--brand-500);
  color: #fff;
}

.hw-fold.is-open {
  transform: rotate(90deg);
}

/* 右侧「展开 / 收起」明文按钮，最直观的可点击提示 */
.hw-fold__btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 var(--sp-3);
  border: 1px solid rgba(242, 104, 31, 0.45);
  border-radius: var(--r-full);
  background: rgba(242, 104, 31, 0.08);
  color: var(--brand-600);
  font-size: var(--fs-12);
  font-weight: 600;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.hw-panel__head--fold:hover .hw-fold__btn {
  border-color: var(--brand-500);
  background: var(--brand-500);
  color: #fff;
}

.hw-fold__caret {
  display: inline-block;
  font-size: 12px;
  font-style: normal;
  line-height: 1;
  transition: transform 0.18s ease;
}

.hw-fold__caret.is-open {
  transform: rotate(180deg);
}

.hw-fold__body {
  animation: hw-fold-in 0.18s ease;
}

@keyframes hw-fold-in {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@media (prefers-reduced-motion: reduce) {
  .hw-fold,
  .hw-fold__btn,
  .hw-fold__caret,
  .hw-fold__body {
    animation: none;
    transition: none;
  }
}

.hw-trend-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-2);
  padding-top: var(--sp-2);
  border-top: 1px solid var(--line);
}

.hw-trend-kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.hw-trend-kpi__label {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.hw-trend-kpi__value {
  color: var(--text-1);
  font-family: var(--font-mono);
  font-size: var(--fs-16);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.hw-trend-kpi__value.is-brand {
  color: var(--brand-500);
}

.hw-trend-kpi__value.is-danger {
  color: var(--danger);
}

.hw-trend-kpi__value.is-warn {
  color: var(--warn);
}

.hw-trend-kpi__value i {
  margin-left: 2px;
  color: var(--text-3);
  font-family: var(--font-cn);
  font-size: var(--fs-10);
  font-style: normal;
  font-weight: 400;
}

/* ---------------------------------------------------------------- 待办 */
.hw-todos {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 316px;
  overflow-y: auto;
}

.hw-todo {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--r-sm);
  cursor: pointer;
  transition: background-color 0.16s ease;
}

.hw-todo:hover {
  background: var(--fill-2);
}

.hw-todo__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--text-3);
}

.hw-todo.is-info .hw-todo__dot {
  background: var(--info, #0086ff);
}

.hw-todo.is-warn .hw-todo__dot {
  background: var(--warn, #fa8c16);
}

.hw-todo.is-danger .hw-todo__dot {
  background: var(--danger, #ff2d2d);
  box-shadow: 0 0 0 3px rgba(255, 45, 45, 0.16);
}

.hw-todo__body {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  flex: 1;
}

.hw-todo__label {
  color: var(--text-1);
  font-size: var(--fs-13);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hw-todo__hint {
  color: var(--text-3);
  font-size: var(--fs-10);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 优先级徽标：P 值来自后端的确定性公式，前端只展示不计算 */
.hw-todo__priority {
  margin-left: var(--sp-1);
  padding: 0 4px;
  border-radius: 3px;
  background: var(--fill-2);
  color: var(--text-3);
  font-family: var(--font-mono);
  font-size: var(--fs-10);
  font-style: normal;
}

.hw-todo__sla {
  color: var(--text-3);
  font-size: var(--fs-10);
  opacity: 0.8;
}

.hw-todo__more {
  margin: var(--sp-2) 0 0;
  color: var(--text-3);
  font-size: var(--fs-10);
  text-align: center;
}

.hw-todo__count {
  min-width: 34px;
  padding: 1px 6px;
  border-radius: var(--r-full);
  background: var(--fill-2);
  color: var(--text-1);
  font-family: var(--font-mono);
  font-size: var(--fs-13);
  font-weight: 600;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.hw-todo.is-danger .hw-todo__count {
  background: rgba(255, 45, 45, 0.16);
  color: var(--danger);
}

.hw-todo.is-warn .hw-todo__count {
  background: rgba(250, 140, 22, 0.16);
  color: var(--warn);
}

/* ------------------------------------------------------------- 经营速览 */
.hw-brief {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-2) var(--sp-4);
}

.hw-brief__row {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.hw-brief__row:hover {
  border-color: var(--line-strong);
  background: var(--fill-2);
}

.hw-brief__label {
  color: var(--text-2);
  font-size: var(--fs-12);
  white-space: nowrap;
}

.hw-brief__value {
  color: var(--text-1);
  font-family: var(--font-mono);
  font-size: var(--fs-14);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.hw-brief__extra {
  margin-left: auto;
  color: var(--text-3);
  font-size: var(--fs-12);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hw-empty {
  margin: 0;
  padding: var(--sp-6) 0;
  color: var(--text-3);
  font-size: var(--fs-13);
  text-align: center;
}

@media (max-width: 1279px) {
  .hw-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .hw-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .hw-brief {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .hw-trend-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
