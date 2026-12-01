<script setup lang="ts">
/**
 * RS-09 自定义报表设计器。
 *
 * 左栏配置（数据源 / 维度 / 指标 / 筛选 / 图表 / 权限）+ 右栏实时预览，
 * 字段变更 600ms 防抖自动预览，保存后可在报表页查看全量。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import { useAppStore } from '@/app/store'
import ReportChartView from '@/components/charts/ReportChartView.vue'
import { reportDefsApi } from '@/services/reportApi'
import { offlineMode } from '@/services/resilient'
import type {
  ReportChart,
  ReportDef,
  ReportDefField,
  ReportDefMeta,
  ReportDefPreview,
} from '@/services/reportTypes'

interface FilterRow {
  field: string
  op: string
  value: string
}

interface DimRow {
  field: string
  label: string
}

interface MetricRow {
  field: string
  label: string
  agg: 'SUM' | 'AVG' | 'COUNT' | 'MAX' | 'MIN'
  numeric: boolean
}

const AGG_GLYPH: Record<string, string> = {
  SUM: 'Σ',
  COUNT: '#',
  AVG: 'μ',
  MAX: '↑',
  MIN: '↓',
}

const OPS = [
  { value: 'eq', label: '等于' },
  { value: 'ne', label: '不等于' },
  { value: 'like', label: '包含' },
  { value: 'gt', label: '大于' },
  { value: 'lt', label: '小于' },
  { value: 'between', label: '区间' },
]

const CHART_TYPES = [
  { value: 'table', label: '表格' },
  { value: 'bar', label: '柱状' },
  { value: 'line', label: '折线' },
  { value: 'pie', label: '饼图' },
  { value: 'stack', label: '堆叠柱' },
]

const meta = ref<ReportDefMeta | null>(null)
const preview = ref<ReportDefPreview | null>(null)
const previewing = ref(false)
const saving = ref(false)
const loadingMeta = ref(true)
const fieldSearch = ref('')
const fieldsOpen = ref(true)
const dragKey = ref('')
const hoverZone = ref('')
const app = useAppStore()
const existing = ref<ReportDef[]>([])

const form = reactive<{
  id?: number
  code: string
  name: string
  group: string
  description: string
  dataSource: string
  dims: DimRow[]
  metrics: MetricRow[]
  filters: FilterRow[]
  chartType: string
  permissions: { roleIds: number[]; deptIds: number[] }
  status: string
}>({
  code: '',
  name: '',
  group: '自定义报表',
  description: '',
  dataSource: 'work_report',
  dims: [],
  metrics: [],
  filters: [],
  chartType: 'table',
  permissions: { roleIds: [], deptIds: [] },
  status: 'DRAFT',
})

const limits = computed(
  () => meta.value?.limits ?? { dimensions: 3, metrics: 9, filters: 10, fields: 12 },
)

const sources = computed(() => meta.value?.sources ?? [])
const currentSource = computed(() => sources.value.find((item) => item.key === form.dataSource))
const sourceFields = computed<ReportDefField[]>(() => currentSource.value?.fields ?? [])

const usedFields = computed(() => form.dims.length + form.metrics.length)
const atFieldLimit = computed(() => usedFields.value >= limits.value.fields)
const dimFull = computed(() => form.dims.length >= limits.value.dimensions)
const metricFull = computed(() => form.metrics.length >= limits.value.metrics)

const filteredFields = computed(() => {
  const keyword = fieldSearch.value.trim().toLowerCase()
  const taken = new Set([
    ...form.dims.map((item) => item.field),
    ...form.metrics.map((item) => item.field),
  ])
  return sourceFields.value.filter((field) => {
    if (taken.has(field.key)) return false
    if (!keyword) return true
    return (
      field.label.toLowerCase().includes(keyword) || field.key.toLowerCase().includes(keyword)
    )
  })
})

const groupSummary = computed(() => {
  const dims = form.dims.map((item) => item.label)
  if (!dims.length) return '选择维度与指标后自动生成预览'
  return `按 ${dims.join(' × ')} 汇总`
})

const chartTypeLabel = computed(
  () => CHART_TYPES.find((item) => item.value === form.chartType)?.label ?? '表格',
)

const previewColumns = computed(() => preview.value?.columns ?? [])
const previewRows = computed(() => preview.value?.rows ?? [])

const previewChart = computed<ReportChart | null>(() => {
  const rows = previewRows.value
  const columns = previewColumns.value
  if (form.chartType === 'table' || !rows.length || !columns.length) return null
  const dim = columns[0]
  if (!dim) return null
  const metrics = columns.filter((column) => column.type === 'number').slice(0, 2)
  const categories = rows.map((row) => String(row[dim.key] ?? '—'))
  if (form.chartType === 'pie') {
    const metric = metrics[0]
    if (!metric) return null
    return {
      type: 'donut',
      items: rows
        .map((row) => ({ name: String(row[dim.key] ?? '—'), value: Number(row[metric.key] ?? 0) }))
        .slice(0, 12),
    }
  }
  const type = form.chartType === 'line' ? 'line' : 'bar'
  return {
    type,
    categories,
    series: metrics.map((metric) => ({
      name: metric.label,
      type,
      axis: 0,
      stack: form.chartType === 'stack' ? 'total' : undefined,
      area: type === 'line',
      data: rows.map((row) => Number(row[metric.key] ?? 0)),
    })),
  }
})

function showToast(text: string, tone: 'info' | 'success' | 'error' = 'info'): void {
  app.notify(text, tone)
}

async function loadMeta(): Promise<void> {
  loadingMeta.value = true
  try {
    meta.value = await reportDefsApi.meta()
    if (!sources.value.some((item) => item.key === form.dataSource)) {
      form.dataSource = sources.value[0]?.key ?? form.dataSource
    }
    if (!form.dims.length && !form.metrics.length) {
      applyPreset()
    }
  } finally {
    loadingMeta.value = false
  }
}

/** 首次进入给一个能出数的示例配置，避免空态挡住设计师的视线。 */
function applyPreset(): void {
  const fields = sourceFields.value
  const dim = fields.find((field) => field.key === 'product_name')
  const good = fields.find((field) => field.key === 'good_qty')
  const defect = fields.find((field) => field.key === 'defect_qty')
  if (dim) form.dims = [{ field: dim.key, label: dim.label }]
  form.metrics = [good, defect]
    .filter((field): field is ReportDefField => Boolean(field))
    .map((field) => ({
      field: field.key,
      label: field.label,
      agg: 'SUM' as const,
      numeric: field.numeric ?? false,
    }))
}

async function loadExisting(): Promise<void> {
  try {
    const result = await reportDefsApi.list({ pageSize: 50 })
    existing.value = result.list ?? []
  } catch {
    existing.value = []
  }
}

function pickExisting(id: number): void {
  const def = existing.value.find((item) => item.id === id)
  if (!def) return
  form.id = def.id
  form.code = def.code
  form.name = def.name
  form.group = def.group ?? '自定义报表'
  form.description = def.description ?? ''
  form.dataSource = def.dataSource
  form.dims = (def.dims ?? []).map((dim) => ({
    field: dim.field,
    label: labelOf(dim.field),
  }))
  form.metrics = (def.metrics ?? []).map((metric) => ({
    field: metric.field,
    label: metric.label ?? labelOf(metric.field),
    agg: metric.agg,
    numeric: fieldOf(metric.field)?.numeric ?? false,
  }))
  form.filters = (def.filters ?? []).map((item) => {
    const row = item as Partial<FilterRow>
    return { field: String(row.field ?? ''), op: String(row.op ?? 'eq'), value: String(row.value ?? '') }
  })
  const chart = def.chart as { type?: string } | null | undefined
  form.chartType = chart?.type ?? 'table'
  form.status = def.status ?? 'DRAFT'
  void runPreview()
}

function fieldOf(key: string): ReportDefField | undefined {
  return sourceFields.value.find((field) => field.key === key)
}

function labelOf(key: string): string {
  return fieldOf(key)?.label ?? key
}

function typeLabel(field: ReportDefField): string {
  if (field.numeric) return '数值'
  if (field.time || field.type === 'date' || field.type === 'datetime') return '日期'
  return '文本'
}

function addDim(key: string): void {
  if (dimFull.value) return showToast(`维度最多 ${limits.value.dimensions} 个`, 'error')
  if (atFieldLimit.value) return showToast(`单个报表最多 ${limits.value.fields} 个字段`, 'error')
  const field = fieldOf(key)
  if (!field || form.dims.some((item) => item.field === key)) return
  form.dims.push({ field: key, label: field.label })
}

function addMetric(key: string): void {
  if (metricFull.value) return showToast(`指标最多 ${limits.value.metrics} 个`, 'error')
  if (atFieldLimit.value) return showToast(`单个报表最多 ${limits.value.fields} 个字段`, 'error')
  const field = fieldOf(key)
  if (!field || form.metrics.some((item) => item.field === key)) return
  form.metrics.push({
    field: key,
    label: field.label,
    agg: field.numeric ? 'SUM' : 'COUNT',
    numeric: field.numeric ?? false,
  })
}

function removeDim(index: number): void {
  form.dims.splice(index, 1)
}

function removeMetric(index: number): void {
  form.metrics.splice(index, 1)
}

function onDragStart(key: string): void {
  dragKey.value = key
}

function onDrop(zone: 'dims' | 'metrics'): void {
  hoverZone.value = ''
  const key = dragKey.value
  dragKey.value = ''
  if (!key) return
  if (zone === 'dims') addDim(key)
  else addMetric(key)
}

function addFilter(): void {
  if (form.filters.length >= limits.value.filters) {
    return showToast(`筛选条件最多 ${limits.value.filters} 条`, 'error')
  }
  form.filters.push({ field: sourceFields.value[0]?.key ?? '', op: 'eq', value: '' })
}

function changeSource(): void {
  if (form.dims.length || form.metrics.length) {
    const confirmed = window.confirm('切换数据源将清空已选字段，确认继续？')
    if (!confirmed) return
  }
  form.dims = []
  form.metrics = []
  form.filters = []
  void runPreview()
}

async function runPreview(): Promise<void> {
  if (!form.dataSource || (!form.dims.length && !form.metrics.length)) {
    preview.value = null
    return
  }
  previewing.value = true
  try {
    preview.value = await reportDefsApi.preview({
      dataSource: form.dataSource,
      dims: form.dims.map((item) => ({ field: item.field })),
      metrics: form.metrics.map((item) => ({ field: item.field, agg: item.agg })),
      filters: form.filters
        .filter((item) => item.field)
        .map((item) => ({ field: item.field, op: item.op, value: item.value })),
    })
  } catch (error) {
    showToast(error instanceof Error ? error.message : '预览失败', 'error')
  } finally {
    previewing.value = false
  }
}

let timer: number | undefined
function schedulePreview(): void {
  if (timer) window.clearTimeout(timer)
  timer = window.setTimeout(() => {
    void runPreview()
  }, 600)
}

watch(
  () => [form.dataSource, form.dims.length, form.metrics.length],
  () => schedulePreview(),
)

function payload(): Partial<ReportDef> {
  const name = form.name.trim() || '未命名报表'
  return {
    code: form.code || `CUSTOM_${Date.now().toString(36).toUpperCase()}`,
    name,
    group: form.group,
    description: form.description,
    dataSource: form.dataSource,
    dims: form.dims.map((item) => ({ field: item.field, label: item.label })),
    metrics: form.metrics.map((item) => ({
      field: item.field,
      agg: item.agg,
      label: item.label,
    })),
    filters: form.filters.filter((item) => item.field),
    chart: { type: form.chartType },
    permissions: form.permissions,
    status: form.status,
  }
}

async function save(publish = false): Promise<void> {
  if (!form.dims.length && !form.metrics.length) {
    return showToast('请至少选择一个维度或指标', 'error')
  }
  saving.value = true
  try {
    const body = { ...payload(), ...(publish ? { status: 'PUBLISHED' } : {}) }
    const saved = form.id
      ? await reportDefsApi.update(form.id, body)
      : await reportDefsApi.create(body)
    form.id = saved.id
    form.code = saved.code
    form.name = saved.name
    form.status = saved.status ?? form.status
    showToast(publish ? '已保存并发布' : '已保存为报表', 'success')
    void loadExisting()
  } catch (error) {
    showToast(error instanceof Error ? error.message : '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

function resetForm(): void {
  form.id = undefined
  form.code = ''
  form.name = ''
  form.description = ''
  form.dims = []
  form.metrics = []
  form.filters = []
  form.chartType = 'table'
  form.status = 'DRAFT'
  applyPreset()
}

onMounted(async () => {
  await loadMeta()
  void loadExisting()
  void runPreview()
})
</script>

<template>
  <div class="rsd">
    <header class="rsd__head">
      <div class="rsd__head-left">
        <input v-model="form.name" class="rsd__name" maxlength="40" placeholder="未命名报表" />
        <span class="rsd__hint">
          {{ form.id ? `编号 ${form.code}` : '新建报表' }} · {{ chartTypeLabel }}
        </span>
        <span v-if="offlineMode" class="rs-badge-demo">演示数据</span>
      </div>
      <div class="rsd__head-ops">
        <select
          class="rsd__select rsd__select--sm"
          :value="form.id ?? ''"
          aria-label="打开已有报表"
          @change="pickExisting(Number(($event.target as HTMLSelectElement).value))"
        >
          <option value="">打开已有报表</option>
          <option v-for="item in existing" :key="item.id" :value="item.id">
            {{ item.name }}
          </option>
        </select>
        <AppButton size="sm" @click="resetForm">新建</AppButton>
        <AppButton size="sm" :loading="previewing" @click="runPreview">预览</AppButton>
        <AppButton size="sm" variant="primary" :loading="saving" @click="save(false)">
          保存为报表
        </AppButton>
        <AppButton size="sm" :loading="saving" @click="save(true)">保存并发布</AppButton>
      </div>
    </header>

    <div class="rsd__body">
      <aside class="rsd__panel">
        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>数据源</span>
            <span class="rsd__count">{{ currentSource?.label ?? '—' }}</span>
          </div>
          <select v-model="form.dataSource" class="rsd__select" @change="changeSource">
            <option v-for="source in sources" :key="source.key" :value="source.key">
              {{ source.label }}
            </option>
          </select>
        </section>

        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>维度</span>
            <span class="rsd__count">{{ form.dims.length }}/{{ limits.dimensions }}</span>
          </div>
          <div
            class="rsd__drop"
            :class="{ 'is-hover': hoverZone === 'dims', 'is-full': dimFull }"
            @dragover.prevent="hoverZone = 'dims'"
            @dragleave="hoverZone = ''"
            @drop.prevent="onDrop('dims')"
          >
            <div v-if="!form.dims.length" class="rsd__drop-empty">
              {{ dimFull ? '已达上限' : '+ 拖入维度字段' }}
            </div>
            <div v-for="(dim, index) in form.dims" :key="dim.field" class="rsd__row">
              <span class="rsd__handle" aria-hidden="true">≡</span>
              <span class="rsd__row-label">{{ dim.label }}</span>
              <button type="button" class="rsd__x" @click="removeDim(index)">×</button>
            </div>
          </div>
        </section>

        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>指标</span>
            <span class="rsd__count">{{ form.metrics.length }}/{{ limits.metrics }}</span>
          </div>
          <div
            class="rsd__drop"
            :class="{ 'is-hover': hoverZone === 'metrics', 'is-full': metricFull }"
            @dragover.prevent="hoverZone = 'metrics'"
            @dragleave="hoverZone = ''"
            @drop.prevent="onDrop('metrics')"
          >
            <div v-if="!form.metrics.length" class="rsd__drop-empty">
              {{ metricFull ? '已达上限' : '+ 拖入指标字段' }}
            </div>
            <div v-for="(metric, index) in form.metrics" :key="metric.field" class="rsd__row">
              <select v-model="metric.agg" class="rsd__agg" :aria-label="`${metric.label}聚合方式`">
                <option
                  v-for="agg in meta?.aggregates ?? ['SUM']"
                  :key="agg"
                  :value="agg"
                  :disabled="agg === 'SUM' && !metric.numeric"
                >
                  {{ AGG_GLYPH[agg] ?? agg }} {{ agg }}{{ agg === 'SUM' && !metric.numeric ? '（仅数值）' : '' }}
                </option>
              </select>
              <span class="rsd__row-label">{{ metric.label }}</span>
              <button type="button" class="rsd__x" @click="removeMetric(index)">×</button>
            </div>
          </div>
        </section>

        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>筛选条件</span>
            <span class="rsd__count">
              {{ form.filters.length }} 条
              <button type="button" class="rsd__link" @click="addFilter">+ 添加</button>
            </span>
          </div>
          <div v-for="(filter, index) in form.filters" :key="index" class="rsd__filter">
            <select v-model="filter.field" class="rsd__select rsd__select--field" aria-label="筛选字段">
              <option v-for="field in sourceFields" :key="field.key" :value="field.key">
                {{ field.label }}
              </option>
            </select>
            <select v-model="filter.op" class="rsd__select rsd__select--op" aria-label="运算符">
              <option v-for="op in OPS" :key="op.value" :value="op.value">{{ op.label }}</option>
            </select>
            <input v-model="filter.value" class="rsd__input" placeholder="值" aria-label="筛选值" />
            <button type="button" class="rsd__x" @click="form.filters.splice(index, 1)">×</button>
          </div>
        </section>

        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>图表</span>
            <span class="rsd__count">{{ chartTypeLabel }}</span>
          </div>
          <div class="rsd__pills">
            <button
              v-for="item in CHART_TYPES"
              :key="item.value"
              type="button"
              class="rsd__pill"
              :class="{ 'is-active': form.chartType === item.value }"
              @click="form.chartType = item.value"
            >
              {{ item.label }}
            </button>
          </div>
        </section>

        <section class="rsd__group">
          <div class="rsd__group-head">
            <span>权限</span>
            <span class="rsd__count">可见范围</span>
          </div>
          <input
            v-model="form.description"
            class="rsd__input rsd__input--block"
            placeholder="用途说明（选填）"
            aria-label="用途说明"
          />
          <p v-if="!form.permissions.roleIds.length && !form.permissions.deptIds.length" class="rsd__warn">
            未设置可见范围，保存后仅创建人可见
          </p>
        </section>

        <section class="rsd__fields">
          <button type="button" class="rsd__fields-head" @click="fieldsOpen = !fieldsOpen">
            可用字段 ({{ filteredFields.length }}) {{ fieldsOpen ? '∨' : '∧' }}
          </button>
          <div v-if="fieldsOpen" class="rsd__fields-body">
            <input
              v-model="fieldSearch"
              class="rsd__input rsd__input--block"
              type="search"
              placeholder="搜索字段"
              aria-label="搜索字段"
            />
            <div class="rsd__fields-list">
              <div
                v-for="field in filteredFields"
                :key="field.key"
                class="rsd__field"
                :class="{ 'is-disabled': atFieldLimit }"
                :draggable="!atFieldLimit"
                @dragstart="onDragStart(field.key)"
                @dragend="dragKey = ''"
              >
                <span class="rsd__handle" aria-hidden="true">≡</span>
                <span class="rsd__row-label">{{ field.label }}</span>
                <span class="rsd__type">{{ typeLabel(field) }}</span>
                <button type="button" class="rsd__add" @click="addMetric(field.key)">+</button>
              </div>
              <p v-if="!filteredFields.length" class="rsd__muted">
                {{ loadingMeta ? '加载字段…' : '没有可用字段' }}
              </p>
            </div>
          </div>
        </section>
      </aside>

      <section class="rsd__preview">
        <div class="rsd__preview-bar">
          <div class="rsd__preview-title">
            <span>预览</span>
            <span class="rsd__muted">{{ groupSummary }}</span>
          </div>
          <div class="rsd__preview-ops">
            <span class="rsd__used" :class="{ 'is-warn': atFieldLimit }">
              已用 {{ usedFields }}/{{ limits.fields }} 字段
              <template v-if="atFieldLimit">已达上限，请先移除字段</template>
            </span>
            <AppButton size="sm" variant="text" :loading="previewing" @click="runPreview">
              刷新预览
            </AppButton>
          </div>
        </div>

        <div class="rsd__canvas">
          <div v-if="!preview || (!previewColumns.length && !previewRows.length)" class="rsd__empty">
            <div class="rsd__empty-icon">▤</div>
            <p>左侧选择数据源并拖入字段后自动生成预览</p>
          </div>

          <template v-else>
            <ReportChartView
              v-if="form.chartType !== 'table' && previewChart"
              :chart="previewChart"
              :height="320"
              :loading="previewing"
            />
            <div v-else class="rsd__table-wrap">
              <table class="rsd__table">
                <thead>
                  <tr>
                    <th v-for="column in previewColumns" :key="column.key" :class="{ 'is-num': column.type === 'number' }">
                      {{ column.label }}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, index) in previewRows" :key="index">
                    <td
                      v-for="column in previewColumns"
                      :key="column.key"
                      :class="{ 'is-num': column.type === 'number' }"
                    >
                      {{
                        column.type === 'number'
                          ? Number(row[column.key] ?? 0).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
                          : String(row[column.key] ?? '—')
                      }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="rsd__preview-foot">
              预览仅显示前 {{ preview?.limit ?? 100 }} 行（共 {{ preview?.total ?? 0 }} 行），保存后可在报表页查看全量
            </div>
            <details v-if="preview?.sqlPreview" class="rsd__sql">
              <summary>SQL 预览</summary>
              <pre>{{ preview.sqlPreview }}</pre>
            </details>
            <p v-if="preview?.warning" class="rsd__warn">{{ preview.warning }}</p>
          </template>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.rsd {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: calc(100vh - 96px);
  background: var(--canvas);
}

.rsd__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  height: 48px;
  padding: 0 var(--sp-5);
  background: var(--surface);
  border-bottom: 1px solid var(--line-strong);
}

.rsd__head-left,
.rsd__head-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}

.rsd__name {
  width: 280px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  font-size: 14px;
  font-weight: 600;
  color: var(--text-1);
}

.rsd__name:focus {
  outline: none;
  border-color: var(--brand-500);
}

.rsd__hint,
.rsd__muted {
  font-size: 12px;
  color: var(--text-3);
}

.rsd__body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.rsd__panel {
  width: 320px;
  flex: 0 0 320px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-4) var(--sp-5);
  overflow-y: auto;
  background: var(--surface);
  border-right: 1px solid var(--line-strong);
}

.rsd__group {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.rsd__group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 32px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-1);
}

.rsd__count {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-3);
}

.rsd__link {
  border: none;
  background: none;
  padding: 0;
  font-size: 12px;
  color: var(--brand-500);
  cursor: pointer;
}

.rsd__select,
.rsd__input {
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  background: var(--surface);
  font-size: 13px;
  color: var(--text-1);
}

.rsd__select--sm {
  height: 28px;
  max-width: 180px;
}

.rsd__select--field {
  flex: 1 1 96px;
  min-width: 0;
}

.rsd__select--op {
  flex: 0 0 72px;
}

.rsd__input--block {
  width: 100%;
}

.rsd__drop {
  min-height: 96px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  border: 1.5px dashed var(--border-control);
  border-radius: var(--r-xs);
  background: var(--surface);
}

.rsd__drop.is-hover {
  border-color: var(--brand-500);
  border-style: solid;
  background: var(--brand-50);
}

.rsd__drop.is-full {
  background: var(--fill-2);
}

.rsd__drop-empty {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--text-3);
}

.rsd__row,
.rsd__field {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 8px;
  border-radius: var(--r-xs);
  background: var(--fill-2);
  font-size: 13px;
  color: var(--text-1);
}

.rsd__handle {
  color: var(--text-3);
  cursor: grab;
  font-size: 12px;
}

.rsd__row-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rsd__agg {
  width: 92px;
  height: 24px;
  border: none;
  background: transparent;
  font-size: 12px;
  color: var(--brand-500);
}

.rsd__x {
  border: none;
  background: none;
  padding: 0 2px;
  font-size: 14px;
  line-height: 1;
  color: var(--text-3);
  cursor: pointer;
}

.rsd__x:hover {
  color: var(--danger);
}

.rsd__filter {
  display: flex;
  align-items: center;
  gap: 6px;
}

.rsd__pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.rsd__pill {
  height: 28px;
  padding: 0 12px;
  border: 1px solid var(--border-control);
  border-radius: 999px;
  background: var(--surface);
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
}

.rsd__pill.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-500);
}

.rsd__warn {
  margin: 0;
  font-size: 12px;
  color: var(--warn);
}

.rsd__fields {
  margin-top: auto;
  border-top: 1px solid var(--line);
}

.rsd__fields-head {
  width: 100%;
  height: 40px;
  border: none;
  background: none;
  text-align: left;
  font-size: 13px;
  color: var(--text-1);
  cursor: pointer;
}

.rsd__fields-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 240px;
  padding-bottom: 8px;
  overflow-y: auto;
}

.rsd__fields-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.rsd__field {
  background: var(--surface);
  cursor: grab;
}

.rsd__field.is-disabled {
  cursor: not-allowed;
  color: var(--text-3);
}

.rsd__type {
  font-size: 12px;
  color: var(--text-3);
}

.rsd__add {
  border: none;
  background: none;
  font-size: 14px;
  color: var(--brand-500);
  cursor: pointer;
}

.rsd__preview {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--canvas);
}

.rsd__preview-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 48px;
  padding: 0 var(--sp-5);
  border-bottom: 1px solid var(--line);
}

.rsd__preview-title {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
}

.rsd__preview-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}

.rsd__used {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--text-3);
}

.rsd__used.is-warn {
  color: var(--warn);
}

.rsd__canvas {
  flex: 1;
  min-height: 0;
  margin: var(--sp-5);
  padding: var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  overflow: auto;
}

.rsd__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  height: 100%;
  min-height: 320px;
  font-size: 13px;
  color: var(--text-3);
}

.rsd__empty-icon {
  font-size: 40px;
  color: var(--line-strong);
}

.rsd__table-wrap {
  overflow-x: auto;
}

.rsd__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.rsd__table th,
.rsd__table td {
  height: 40px;
  padding: 0 12px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}

.rsd__table th {
  font-weight: 500;
  color: var(--text-2);
  background: var(--fill-2);
}

.rsd__table .is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.rsd__preview-foot {
  padding-top: var(--sp-3);
  font-size: 12px;
  color: var(--text-3);
}

.rsd__sql {
  margin-top: var(--sp-3);
  font-size: 12px;
  color: var(--text-2);
}

.rsd__sql pre {
  margin: 8px 0 0;
  padding: 12px;
  background: var(--fill-2);
  border-radius: var(--r-xs);
  overflow-x: auto;
  white-space: pre-wrap;
}
</style>
