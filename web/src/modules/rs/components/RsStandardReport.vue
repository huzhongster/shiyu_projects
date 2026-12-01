<script setup lang="ts">
/**
 * 标准报表页：筛选条 + KPI + 工具条 + 图表 + 表格 + 行详情抽屉。
 * RS-01 ~ RS-08 都是这个骨架，差异只在筛选字段与列插槽。
 */
import { computed, ref, useSlots, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import ReportChartView from '@/components/charts/ReportChartView.vue'
import { KIND_TEXT, annotationTitle, type ChartAnnotationPoint } from '@/components/charts/annotations'
import RsDrillDrawer from './RsDrillDrawer.vue'
import RsFilterBar from './RsFilterBar.vue'
import RsKpiStrip from './RsKpiStrip.vue'
import RsPageShell from './RsPageShell.vue'
import RsReportTable from './RsReportTable.vue'
import RsStateBlock from './RsStateBlock.vue'
import RsToolbar from './RsToolbar.vue'
import { defaultMonthRange, useReportQuery } from '../composables/useReportQuery'
import { useReportExport } from '../composables/useReportExport'
import type { RsFilterField } from './types'
import type { ReportKpi, ReportQueryRequest, ReportRow } from '@/services/reportTypes'
import { aiApi } from '@/services/aiApi'
import { hasPermission } from '@/stores/session'

const props = withDefaults(
  defineProps<{
    code: string
    title: string
    description?: string
    fields: RsFilterField[]
    initial?: ReportQueryRequest
    chartHeight?: number
    kpiColumns?: number
    maxHeight?: number
    sortable?: boolean
    showExport?: boolean
    showChart?: boolean
    /** 关闭「合计行」（如不良项分析占比不可加）。 */
    showTotals?: boolean
    /** KPI 点击 → 筛选补充（key 为 kpi.key）。 */
    kpiFilters?: Record<string, ReportQueryRequest>
  }>(),
  {
    description: '',
    initial: () => ({}),
    kpiFilters: () => ({}),
    chartHeight: 220,
    kpiColumns: 4,
    maxHeight: 560,
    sortable: false,
    showExport: true,
    showChart: false,
    showTotals: true,
  },
)

const emit = defineEmits<{ 'kpi-select': [kpi: ReportKpi] }>()

const form = ref<Record<string, unknown>>({ ...defaultMonthRange(), ...(props.initial ?? {}) })

const report = useReportQuery(props.code, {
  initial: { ...defaultMonthRange(), ...(props.initial ?? {}) },
})

const exporter = useReportExport(props.code, props.title)
const activeKpi = ref('')
const drawerRow = ref<ReportRow | null>(null)
const drawerOpen = ref(false)

const canView = computed(() => hasPermission('report:view'))
const canExport = computed(() => hasPermission('report:export'))

const slots = useSlots()
const cellSlots = computed(() => Object.keys(slots).filter((name) => name.startsWith('cell-')))

void report.query()

function syncFormToFilters(): void {
  report.applyFilters({ ...(form.value as ReportQueryRequest) })
}

function reset(): void {
  form.value = { ...defaultMonthRange(), ...(props.initial ?? {}) }
  report.resetFilters({ ...(form.value as ReportQueryRequest) })
}

function onKpi(kpi: ReportKpi): void {
  activeKpi.value = activeKpi.value === kpi.key ? '' : kpi.key
  const patch = props.kpiFilters?.[kpi.key]
  if (patch && activeKpi.value) {
    form.value = { ...form.value, ...patch }
    report.applyFilters(patch)
  }
  emit('kpi-select', kpi)
}

function openRow(row: ReportRow): void {
  drawerRow.value = row
  drawerOpen.value = true
}

async function exportCsv(): Promise<void> {
  await exporter.exportCsv({ ...report.filters, ...(form.value as ReportQueryRequest) })
}

/* ---------------------------------------------------------------- AI 拐点解读
 * 纪律：检测在后端（z-score + 环比，确定性），前端只负责「打点 + 讲证据」。
 * 切换只影响图表卡片内部，不动表格与 KPI，避免整页刷新。
 */
const aiMode = ref(false)
const annotating = ref(false)
const annotations = ref<ChartAnnotationPoint[]>([])
const annotationNote = ref('')
const annotationError = ref('')
const openEvidence = ref('')

const chart = computed(() => report.data.value?.chart ?? null)
const annotationSeries = computed(() => chart.value?.series?.[0]?.name ?? '')

async function loadAnnotations(): Promise<void> {
  const current = chart.value
  const categories = current?.categories ?? []
  const series = current?.series ?? []
  if (!categories.length || !series.length) {
    annotations.value = []
    annotationNote.value = '当前图表没有可分析的序列'
    return
  }
  annotating.value = true
  annotationError.value = ''
  try {
    const result = await aiApi.annotate({
      metric: series[0]?.name,
      days: categories.length,
      categories,
      series: series.map((item) => ({
        name: item.name,
        data: (item.data ?? []).map((value) => Number(value ?? 0)),
      })),
    })
    annotations.value = result.points ?? []
    annotationNote.value = result.note ?? ''
    openEvidence.value = ''
  } catch (error) {
    annotations.value = []
    annotationNote.value = ''
    annotationError.value = error instanceof Error ? error.message : 'AI 解读失败'
  } finally {
    annotating.value = false
  }
}

function toggleAi(next: boolean): void {
  if (aiMode.value === next) return
  aiMode.value = next
  if (next && !annotations.value.length && !annotationError.value) void loadAnnotations()
}

function toggleEvidence(key: string): void {
  openEvidence.value = openEvidence.value === key ? '' : key
}

/** 筛选条件变了，旧标注立刻作废（否则点和线对不上）。 */
function onChartChanged(): void {
  annotations.value = []
  annotationNote.value = ''
  annotationError.value = ''
  openEvidence.value = ''
  if (aiMode.value) void loadAnnotations()
}
watch(chart, onChartChanged)
</script>

<template>
  <RsPageShell
    :title="title"
    :description="description"
    :forbidden="!canView"
  >
    <template #actions>
      <slot name="actions" />
    </template>

    <template #filters>
      <RsFilterBar
        v-model="form"
        :fields="fields"
        :loading="report.loading.value"
        @submit="syncFormToFilters"
        @reset="reset"
      >
        <template #extra>
          <slot name="filter-extra" />
        </template>
      </RsFilterBar>
    </template>

    <template #kpis>
      <RsKpiStrip
        v-if="report.kpis.value.length"
        :kpis="report.kpis.value"
        :active-key="activeKpi"
        :columns="kpiColumns"
        @select="onKpi"
      />
    </template>

    <RsToolbar :updated-at="report.lastQueryAt.value" :loading="report.loading.value">
      <span v-if="report.isDemo.value" class="rs-badge-demo">演示数据</span>
      <span v-else-if="report.data.value?.cacheHit" class="rs-card__hint">缓存内（60 秒）</span>
      <slot name="toolbar" :report="report" />
      <AppButton size="sm" :loading="report.loading.value" @click="report.refresh()">刷新</AppButton>
      <AppButton v-if="showExport" size="sm" :disabled="!canExport" :loading="exporter.exporting.value" @click="exportCsv">
        导出
      </AppButton>
    </RsToolbar>

    <slot name="between" :report="report" />

    <div v-if="showChart && report.data.value?.chart" class="rs-card">
      <div class="rs-card__head">
        <span class="rs-card__title">趋势</span>
        <span class="rs-card__hint">与当前筛选条件联动</span>
        <div class="rs-seg" role="group" aria-label="图表解读方式">
          <button
            type="button"
            class="rs-seg__btn"
            :class="{ 'is-active': !aiMode }"
            :aria-pressed="!aiMode"
            @click="toggleAi(false)"
          >
            人工看数据
          </button>
          <button
            type="button"
            class="rs-seg__btn"
            :class="{ 'is-active': aiMode }"
            :aria-pressed="aiMode"
            @click="toggleAi(true)"
          >
            AI 解读
          </button>
        </div>
      </div>
      <ReportChartView
        :chart="report.data.value.chart"
        :height="chartHeight"
        :loading="report.loading.value"
        :annotations="aiMode ? annotations : null"
        :annotation-series="annotationSeries"
      />

      <div v-if="aiMode" class="rs-anno" aria-live="polite">
        <p v-if="annotating" class="rs-anno__state">正在定位拐点…</p>
        <p v-else-if="annotationError" class="rs-anno__state is-error">
          {{ annotationError }}
          <button type="button" class="rs-anno__link" @click="loadAnnotations">重试</button>
        </p>
        <p v-else-if="!annotations.length" class="rs-anno__state">
          {{ annotationNote || '这段区间内没有超过阈值的波动' }}
        </p>
        <template v-else>
          <p class="rs-anno__state">{{ annotationNote }}</p>
          <ul class="rs-anno__list">
            <li v-for="point in annotations" :key="point.label" class="rs-anno__item">
              <button type="button" class="rs-anno__head" @click="toggleEvidence(point.label)">
                <span class="rs-anno__kind" :class="`is-${point.kind}`">
                  {{ KIND_TEXT[point.kind] }}
                </span>
                <span class="rs-anno__title">{{ annotationTitle(point) }}</span>
                <span class="rs-anno__value">{{ point.value }}</span>
                <span class="rs-anno__more">
                  {{ openEvidence === point.label ? '收起' : '看证据' }}
                </span>
              </button>
              <p class="rs-anno__reason">{{ point.reason }}</p>
              <div v-if="openEvidence === point.label" class="rs-anno__evidence">
                <template v-if="point.attribution?.topWorkOrders?.length">
                  <div class="rs-anno__evidence-head">
                    {{ point.attribution?.date }} 当日贡献最大的工单
                  </div>
                  <ul>
                    <li v-for="order in point.attribution?.topWorkOrders ?? []" :key="order.woNo">
                      <span class="rs-anno__wo">{{ order.woNo }}</span>
                      <span>{{ order.productName || '未命名产品' }}</span>
                      <span class="rs-anno__muted">{{ order.processName || '—' }}</span>
                      <span class="rs-anno__muted">{{ order.qty }} 件 / {{ order.reports }} 次报工</span>
                    </li>
                  </ul>
                </template>
                <p v-else class="rs-anno__muted">当天没有计入报工的数据，无法归因。</p>
              </div>
            </li>
          </ul>
        </template>
      </div>
    </div>

    <RsStateBlock v-if="report.error.value" kind="error" action-text="重试" @action="report.query()" />

    <RsStateBlock
      v-else-if="report.isEmpty.value"
      kind="empty"
      action-text="重置筛选"
      @action="reset"
    />

    <RsReportTable
      v-else
      :columns="report.columns.value"
      :rows="report.rows.value"
      :totals="report.totals.value"
      :loading="report.loading.value"
      :sortable="sortable"
      :sort="report.sort.value"
      :show-totals="showTotals"
      :clickable="true"
      :page="report.page.value"
      :page-size="report.pageSize.value"
      :total="report.total.value"
      :page-sizes="[20, 50, 100, 200]"
      :max-height="maxHeight"
      @sort="report.toggleSort"
      @row-click="openRow"
      @update:page="report.setPage"
      @update:page-size="report.setPageSize"
    >
      <template v-for="name in cellSlots" :key="name" #[name]="slotProps">
        <slot :name="name" v-bind="slotProps" />
      </template>
    </RsReportTable>

    <RsDrillDrawer
      :open="drawerOpen"
      :title="`${title} · 明细`"
      :row="drawerRow"
      :columns="report.columns.value"
      @close="drawerOpen = false"
    >
      <template #extra>
        <slot name="drawer-extra" :row="drawerRow" />
      </template>
    </RsDrillDrawer>
  </RsPageShell>
</template>

<style scoped>
/* 「人工看数据 / AI 解读」分段开关 —— 轻量、不抢图表主视觉 */
.rs-seg {
  display: inline-flex;
  gap: 2px;
  margin-left: auto;
  padding: 2px;
  background: var(--fill-1);
  border-radius: var(--r-full);
}

.rs-seg__btn {
  padding: 3px 10px;
  font-size: var(--fs-12);
  color: var(--text-2);
  background: transparent;
  border: 0;
  border-radius: var(--r-full);
  cursor: pointer;
  transition: background var(--dur-fast) var(--ease-standard), color var(--dur-fast) var(--ease-standard);
}

.rs-seg__btn:hover {
  color: var(--text-1);
}

.rs-seg__btn.is-active {
  color: var(--brand-ink);
  background: var(--surface);
  box-shadow: 0 1px 2px rgba(26, 16, 8, 0.08);
}

.rs-anno {
  padding: var(--sp-2) var(--sp-1) 0;
  border-top: 1px dashed var(--line);
}

.rs-anno__state {
  margin: 0;
  padding: var(--sp-2) 0;
  font-size: var(--fs-12);
  color: var(--text-3);
}

.rs-anno__state.is-error {
  color: var(--danger);
}

.rs-anno__link {
  margin-left: var(--sp-2);
  color: var(--link-action);
  text-decoration: underline;
  background: none;
  border: 0;
  cursor: pointer;
}

.rs-anno__list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.rs-anno__item {
  padding: var(--sp-2) 0;
  border-top: 1px solid var(--line);
}

.rs-anno__item:first-child {
  border-top: 0;
}

.rs-anno__head {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  width: 100%;
  padding: 0;
  font: inherit;
  text-align: left;
  background: none;
  border: 0;
  cursor: pointer;
}

.rs-anno__kind {
  flex: none;
  padding: 1px 6px;
  font-size: var(--fs-10);
  color: var(--text-on-brand);
  background: var(--brand-500);
  border-radius: var(--r-sm);
}

.rs-anno__kind.is-drop {
  background: var(--danger);
}

.rs-anno__kind.is-peak {
  background: var(--warn);
  color: var(--text-1);
}

.rs-anno__kind.is-bounce {
  background: var(--info);
}

.rs-anno__title {
  font-size: var(--fs-13);
  color: var(--text-1);
}

.rs-anno__value {
  font-family: var(--font-mono);
  font-size: var(--fs-13);
  color: var(--text-2);
}

.rs-anno__more {
  margin-left: auto;
  font-size: var(--fs-12);
  color: var(--link-action);
}

.rs-anno__reason {
  margin: 4px 0 0;
  font-size: var(--fs-12);
  color: var(--text-2);
}

.rs-anno__evidence {
  margin-top: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  background: var(--fill-1);
  border-radius: var(--r-sm);
}

.rs-anno__evidence-head {
  font-size: var(--fs-12);
  color: var(--text-2);
}

.rs-anno__evidence ul {
  margin: var(--sp-1) 0 0;
  padding: 0;
  list-style: none;
}

.rs-anno__evidence li {
  display: flex;
  gap: var(--sp-2);
  padding: 2px 0;
  font-size: var(--fs-12);
  color: var(--text-1);
}

.rs-anno__wo {
  font-family: var(--font-mono);
  color: var(--brand-600);
}

.rs-anno__muted {
  margin: 0;
  font-size: var(--fs-12);
  color: var(--text-3);
}
</style>
