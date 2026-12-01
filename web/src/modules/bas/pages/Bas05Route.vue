<script setup lang="ts">
/**
 * BAS-05 工艺路线 —— 双栏工作台（左选路线 / 右看工序链）。
 *
 * 后端把「工序图」这件事做得比界面想象得复杂：`route_graph.build_graph` 会
 * 由明细行的 `preKeys` / `relType` / `reworkTo` 重新建图，校验 DAG、自环、
 * 返工目标、末道唯一主末道。前端因此**不自己算图**，只做三件事：
 * 1. 把 `detail.graph.order`（后端拓扑序）画成一条工序链；
 * 2. 编辑时让用户填「前置序号」，留空则整条路线按行序串行（零迁移兼容）；
 * 3. 并行/返工这类高级形态若未开通功能开关，直接显示后端那条 message，
 *    而不是在前端猜哪个开关叫 `PARALLEL_ROUTE`。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { emptyPage } from '@/services/masterApi'
import { masterOptions, routeApi } from '@/services/masterDataApi'
import type {
  MasterOption,
  PageData,
  RoutePayload,
  RouteRow,
  RouteStepRow,
} from '@/services/masterDataTypes'
import { PROCESS_REL_TYPE_LABELS, STATUS_LABELS, STATUS_OPTIONS } from '@/services/masterDataTypes'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

import BasEmptyHint from '../components/BasEmptyHint.vue'
import BasFlag from '../components/BasFlag.vue'
import BasLineGrid from '../components/BasLineGrid.vue'
import BasStats from '../components/BasStats.vue'
import BasStatusTag from '../components/BasStatusTag.vue'
import { cellText, num, optionalText, q4, qtyText } from '../format'
import type { BasLineColumn, BasStatItem } from '../types'

const toast = useToast()

/** 后端 `route_graph.REL_TYPES` 的合法取值（注意没有 `BRANCH`）。 */
const REL_OPTIONS = [
  { value: 'NORMAL', label: '串行' },
  { value: 'PARALLEL', label: '并行' },
  { value: 'MERGE', label: '汇合' },
  { value: 'REWORK', label: '返工' },
  { value: 'OUTSOURCE', label: '外协' },
  { value: 'OPTIONAL', label: '可选' },
]

function relLabel(value: string | null | undefined): string {
  if (!value) return '串行'
  return PROCESS_REL_TYPE_LABELS[value] ?? value
}

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '' })
const page = ref(1)
const PAGE_SIZE = 50

const {
  data: pageData,
  loading,
  error,
  reload,
} = useAsyncData<PageData<RouteRow>>(
  () =>
    routeApi.list({
      page: page.value,
      pageSize: PAGE_SIZE,
      keyword: filters.keyword.trim(),
      status: filters.status,
    }),
  emptyPage<RouteRow>(PAGE_SIZE),
)

const rows = computed(() => pageData.value.list)
const total = computed(() => pageData.value.total)
const truncated = computed(() => total.value > rows.value.length)

const stats = computed<BasStatItem[]>(() => {
  const list = rows.value
  return [
    { key: 'total', label: '路线总数', value: total.value, unit: '条', icon: 'hash', tone: 'brand' },
    {
      key: 'linear',
      label: '串行路线',
      value: list.filter((row) => row.isLinear !== false).length,
      unit: '条',
      icon: 'arrow-up',
    },
    {
      key: 'complex',
      label: '并行/返工',
      value: list.filter((row) => row.isLinear === false).length,
      unit: '条',
      icon: 'layers',
      tone: 'warn',
    },
    {
      key: 'steps',
      label: '工序步数',
      value: list.reduce((acc, row) => acc + Number(row.stepCount ?? 0), 0),
      unit: '步',
      icon: 'grid',
    },
  ]
})

function applyFilters(): void {
  page.value = 1
  void reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  page.value = 1
  void reload()
}

/* ------------------------------------------------------------------ 详情 */
const selectedId = ref<number | null>(null)
const detail = ref<RouteRow | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const detailSteps = computed<RouteStepRow[]>(() => detail.value?.steps ?? [])

/** 后端拓扑序 → 一条可读的工序链；末道与主末道单独标记。 */
const flowSteps = computed(() => {
  const steps = detailSteps.value
  const graph = detail.value?.graph
  const byKey = new Map<string, RouteStepRow>()
  for (const step of steps) byKey.set(String(step.stepKey ?? step.seq), step)
  const keys = graph?.order?.length
    ? graph.order
    : steps.map((step) => String(step.stepKey ?? step.seq))
  const lastKeys = new Set(graph?.lastKeys ?? [])
  return keys.map((key) => ({
    key,
    step: byKey.get(key) ?? null,
    isLast: lastKeys.has(key),
    isMain: graph?.mainLastKey === key,
  }))
})

const detailColumns: BasLineColumn[] = [
  { key: 'processCode', label: '工序编码', width: 104 },
  { key: 'processName', label: '工序名称', width: 132 },
  { key: 'relType', label: '关系', width: 70 },
  { key: 'preKeys', label: '前置', width: 76 },
  { key: 'planFactor', label: '计薪系数', width: 84, align: 'right' },
  { key: 'standardMinutes', label: '标准工时', width: 84, align: 'right' },
  { key: 'isKey', label: '关键', width: 56, align: 'center' },
  { key: 'isLast', label: '末道', width: 56, align: 'center' },
  { key: 'reworkTo', label: '返工至', width: 72 },
]

const sumMinutes = computed(() =>
  detailSteps.value.reduce((acc, step) => acc + Number(step.standardMinutes ?? 0), 0),
)
const keyStepCount = computed(
  () => detailSteps.value.filter((step) => Number(step.isKey) === 1).length,
)

async function loadDetail(id: number): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await routeApi.detail(id)
  } catch (err) {
    detail.value = null
    detailError.value = errorMessage(err)
  } finally {
    detailLoading.value = false
  }
}

function select(row: RouteRow): void {
  if (selectedId.value === row.id && detail.value) return
  selectedId.value = row.id
  void loadDetail(row.id)
}

watch(rows, (list) => {
  if (list.length === 0) {
    selectedId.value = null
    detail.value = null
    return
  }
  if (list.some((row) => row.id === selectedId.value)) return
  const first = list[0]
  if (!first) return
  selectedId.value = first.id
  void loadDetail(first.id)
})

/* ------------------------------------------------------------------ 下拉选项 */
const productOptions = ref<MasterOption[]>([])
const processOptions = ref<MasterOption[]>([])
const optionError = ref('')

async function loadOptions(): Promise<void> {
  optionError.value = ''
  const [products, processes] = await Promise.allSettled([
    masterOptions('product', '', 300),
    masterOptions('process', '', 200),
  ])
  if (products.status === 'fulfilled') productOptions.value = products.value
  if (processes.status === 'fulfilled') processOptions.value = processes.value
  if (products.status === 'rejected' || processes.status === 'rejected') {
    optionError.value = '下拉选项加载失败，请点「刷新」重试'
  }
}

/* ------------------------------------------------------------------ 工序草稿 */
interface StepDraft {
  processId: number | null
  planFactor: string
  standardMinutes: string
  isKey: boolean
  relType: string
  /** 前置工序标识，逗号分隔；留空表示按行序串行 */
  preKeys: string
  reworkTo: string
  branchExpr: string
}

function blankStep(): StepDraft {
  return {
    processId: null,
    planFactor: '1',
    /** 留空 = 取工序档案里的标准工时（后端兜底），不要填 0 把兜底顶掉 */
    standardMinutes: '',
    isKey: false,
    relType: 'NORMAL',
    preKeys: '',
    reworkTo: '',
    branchExpr: '',
  }
}

const draftSteps = ref<StepDraft[]>([])

function setSteps(list: StepDraft[]): void {
  draftSteps.value = list.map((item) => ({ ...item }))
}

function addStep(): void {
  draftSteps.value = [...draftSteps.value, blankStep()]
}

function removeStep(index: number): void {
  draftSteps.value = draftSteps.value.filter((_, i) => i !== index)
  if (form.mainLastKey === String(index + 1)) form.mainLastKey = ''
}

function moveStep(index: number, delta: number): void {
  const target = index + delta
  const list = draftSteps.value
  if (target < 0 || target >= list.length) return
  const next = [...list]
  const current = next[index]
  const other = next[target]
  if (!current || !other) return
  next[index] = other
  next[target] = current
  draftSteps.value = next
}


/* ------------------------------------------------------------------ 表单 */
interface RouteForm {
  id: number | null
  code: string
  name: string
  productId: number | null
  versionNo: string
  isDefault: boolean
  status: string
  mainLastKey: string
  remark: string
}

function blankForm(): RouteForm {
  return {
    id: null,
    code: '',
    name: '',
    productId: null,
    versionNo: 'V1',
    isDefault: false,
    status: 'ACTIVE',
    mainLastKey: '',
    remark: '',
  }
}

const form = reactive<RouteForm>(blankForm())
const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const showAdvanced = ref(false)

const isEdit = computed(() => form.id !== null)
const formTitle = computed(() =>
  isEdit.value ? `编辑工艺路线 · ${form.code}` : '新建工艺路线',
)

/** 主末道下拉：候选就是当前草稿里的工序序号。 */
const stepKeyOptions = computed(() =>
  draftSteps.value.map((step, index) => {
    const process = processOptions.value.find((item) => item.id === step.processId)
    const name = process ? `${process.code ?? ''} ${process.label}`.trim() : '未选工序'
    return { value: String(index + 1), label: `第 ${index + 1} 道 · ${name}` }
  }),
)

function splitKeys(text: string): string[] {
  return text
    .split(/[,，\s]+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0)
}

function fillForm(row: RouteRow): void {
  Object.assign(form, {
    id: row.id,
    code: row.code,
    name: row.name,
    productId: row.productId ?? null,
    versionNo: row.versionNo ?? 'V1',
    isDefault: Boolean(Number(row.isDefault)),
    status: row.status,
    mainLastKey: row.graph?.mainLastKey ?? '',
    remark: row.remark ?? '',
  })
  setSteps(
    (row.steps ?? []).map((step) => ({
      processId: step.processId,
      planFactor: qtyText(step.planFactor ?? 1),
      standardMinutes: qtyText(step.standardMinutes ?? 0),
      isKey: Number(step.isKey) === 1,
      relType: step.relType || 'NORMAL',
      preKeys: (step.preKeys ?? []).join(','),
      reworkTo: step.reworkTo ?? '',
      branchExpr: step.branchExpr ?? '',
    })),
  )
  showAdvanced.value = (row.steps ?? []).some(
    (step) => (step.relType || 'NORMAL') !== 'NORMAL' || (step.preKeys ?? []).length > 0,
  )
}

function openCreate(): void {
  Object.assign(form, blankForm())
  setSteps([])
  formError.value = ''
  showAdvanced.value = false
  formOpen.value = true
}

function openEdit(): void {
  const row = detail.value
  if (!row) return
  fillForm(row)
  formError.value = ''
  formOpen.value = true
}

function copyAsVersion(): void {
  const row = detail.value
  if (!row) return
  fillForm(row)
  form.id = null
  form.code = `${row.code}-COPY`
  form.isDefault = false
  formError.value = ''
  formOpen.value = true
}

/** 选中成品后自动补编码/名称，省手敲；已填过就不覆盖。 */
function onProductChange(): void {
  const product = productOptions.value.find((item) => item.id === form.productId)
  if (!product) return
  const base = product.code ?? product.label
  // 带上版本号：种子数据里已经有 `RT-P101` 这种编码，直接 `RT-成品` 会撞唯一键
  if (!form.code.trim()) form.code = `RT-${base}-${form.versionNo.trim() || 'V1'}`
  if (!form.name.trim()) form.name = `${product.label} 工艺路线`
}

function validate(): string {
  if (!form.code.trim()) return '请填写路线编码'
  if (!form.name.trim()) return '请填写路线名称'
  if (form.productId === null) return '请选择成品'
  const steps = draftSteps.value
  if (steps.length === 0) return '请至少添加一道工序'
  const keys = new Set(steps.map((_, index) => String(index + 1)))
  for (const [index, step] of steps.entries()) {
    if (step.processId === null) return `第 ${index + 1} 道未选择工序`
    if (num(step.planFactor) <= 0) return `第 ${index + 1} 道计薪系数必须大于 0`
    if (step.standardMinutes.trim() !== '' && num(step.standardMinutes) < 0) {
      return `第 ${index + 1} 道标准工时不能为负`
    }
    for (const key of splitKeys(step.preKeys)) {
      if (!keys.has(key)) return `第 ${index + 1} 道的前置工序「${key}」不存在`
      if (key === String(index + 1)) return `第 ${index + 1} 道不能以自身为前置`
    }
    if (step.relType === 'REWORK') {
      if (!step.reworkTo.trim()) return `第 ${index + 1} 道是返工工序，必须指定返工目标`
      if (!keys.has(step.reworkTo.trim())) {
        return `第 ${index + 1} 道的返工目标「${step.reworkTo}」不存在`
      }
      if (step.reworkTo.trim() === String(index + 1)) {
        return `第 ${index + 1} 道的返工目标不能是自身`
      }
    }
  }
  if (form.mainLastKey && !keys.has(form.mainLastKey)) return '主末道已失效，请重新选择'
  return ''
}

function toPayload(): RoutePayload {
  return {
    code: form.code.trim(),
    name: form.name.trim(),
    productId: Number(form.productId),
    isDefault: form.isDefault,
    status: form.status,
    remark: optionalText(form.remark),
    mainLastKey: form.mainLastKey || null,
    steps: draftSteps.value.map((step) => ({
      processId: Number(step.processId),
      planFactor: q4(step.planFactor) || 1,
      standardMinutes:
        step.standardMinutes.trim() === '' ? undefined : q4(step.standardMinutes),
      isKey: step.isKey,
      relType: step.relType,
      preKeys: splitKeys(step.preKeys),
      branchExpr: step.relType === 'NORMAL' ? null : optionalText(step.branchExpr),
      reworkTo: step.relType === 'REWORK' ? optionalText(step.reworkTo) : null,
    })),
  }
}

async function save(): Promise<void> {
  const invalid = validate()
  if (invalid) {
    formError.value = invalid
    return
  }
  saving.value = true
  formError.value = ''
  const payload = toPayload()
  try {
    if (form.id === null) {
      const created = await routeApi.create(payload)
      formOpen.value = false
      selectedId.value = created.id
      detail.value = created
      toast.success(`工艺路线「${created.code}」已创建`)
      await reload()
    } else {
      const updated = await routeApi.update(form.id, payload)
      formOpen.value = false
      detail.value = updated
      toast.success(`工艺路线「${updated.code}」已更新`)
      await reload()
    }
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 设为默认 */
const defaulting = ref(false)

async function setDefault(): Promise<void> {
  const row = detail.value
  if (!row || Number(row.isDefault) === 1) return
  defaulting.value = true
  try {
    detail.value = await routeApi.update(row.id, { isDefault: true })
    toast.success(`「${row.code}」已设为成品 ${row.productName ?? ''} 的默认路线`)
    await reload()
  } catch (err) {
    toast.error(errorMessage(err))
  } finally {
    defaulting.value = false
  }
}

/* ------------------------------------------------------------------ 删除 */
const delOpen = ref(false)
const delSaving = ref(false)
const delError = ref('')

function openDelete(): void {
  delError.value = ''
  delOpen.value = true
}

async function confirmDelete(): Promise<void> {
  const row = detail.value
  if (!row) return
  delSaving.value = true
  delError.value = ''
  try {
    await routeApi.remove(row.id)
    delOpen.value = false
    detail.value = null
    selectedId.value = null
    toast.success(`工艺路线「${row.code}」已删除`)
    await reload()
  } catch (err) {
    delError.value = errorMessage(err)
  } finally {
    delSaving.value = false
  }
}

/* ------------------------------------------------------------------ 初始化 */
function reloadAll(): void {
  void reload()
}

onMounted(() => {
  void loadOptions()
  void reload()
})
</script>

<template>
  <CfgLayout
    page-id="BAS-05"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">工艺路线</span>
      <span class="cfg-muted">
        共 {{ total }} 条 · 工序顺序由后端建图后回显 · 已被工单或默认路线引用时不可删
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建路线</CfgButton>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
    </template>

    <!-- 左栏：筛选 + 列表 -->
    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          路线列表
          <span class="cfg-muted">共 {{ total }} 条</span>
        </div>
        <div class="cfg-panel__body" style="padding-bottom: 0">
          <div class="cfg-stack">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              placeholder="路线编码 / 名称，回车查询"
              @keyup.enter="applyFilters"
            />
            <select v-model="filters.status" class="cfg-select" @change="applyFilters">
              <option value="">全部状态</option>
              <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>

        <div class="bas-rail">
          <button
            v-for="row in rows"
            :key="row.id"
            type="button"
            class="bas-rail__item"
            :class="row.id === selectedId ? 'is-active' : ''"
            @click="select(row)"
          >
            <span class="bas-rail__main">
              <span class="bas-rail__name">{{ row.name }}</span>
              <BasFlag :on="Number(row.isDefault) === 1" on-label="默认" />
            </span>
            <span class="bas-rail__meta">
              <span class="bas-code">{{ row.code }}</span>
              <span>{{ row.productCode ?? '—' }}</span>
              <span>{{ row.stepCount ?? 0 }} 道</span>
              <span>{{ row.isLinear === false ? '并行/返工' : '串行' }}</span>
              <span>{{ STATUS_LABELS[row.status] ?? row.status }}</span>
            </span>
          </button>
          <p v-if="rows.length === 0" class="bas-rail__empty">没有符合条件的工艺路线</p>
          <p v-if="truncated" class="bas-rail__empty">
            仅显示前 {{ rows.length }} 条，请用关键字缩小范围
          </p>
        </div>
      </div>
    </template>

    <!-- 右栏：指标 + 详情 -->
    <div class="cfg-stack" style="gap: 12px">
      <BasStats variant="strip" :items="stats" :loading="loading" />

      <div v-if="detailError" class="cfg-alert">
        <span class="cfg-alert__text">{{ detailError }}</span>
      </div>

      <div v-else-if="detailLoading" class="bas-empty">
        <p class="bas-empty__title">正在加载工艺路线…</p>
      </div>

      <div v-else-if="!detail" class="cfg-panel">
        <div class="cfg-panel__body">
          <BasEmptyHint
            icon="hash"
            title="还没有选中工艺路线"
            hint="在左栏点一条路线查看工序链；没有数据时点右上角「新建路线」。"
          />
        </div>
      </div>

      <template v-else>
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            路线详情
            <span class="cfg-muted">{{ detail.code }} · {{ detail.versionNo ?? 'V1' }}</span>
          </div>
          <div class="cfg-panel__body">
            <div class="bas-detail">
              <div class="bas-detail__bar">
                <div class="bas-detail__title">
                  <h3>{{ detail.name }}</h3>
                  <span class="bas-code">{{ detail.productCode ?? '—' }}</span>
                  <span class="cfg-muted">{{ detail.productName ?? '未绑定成品' }}</span>
                  <BasFlag :on="Number(detail.isDefault) === 1" on-label="默认路线" />
                  <BasStatusTag :status="detail.status" />
                </div>
                <div class="bas-detail__actions">
                  <CfgButton icon="edit" @click="openEdit">编辑</CfgButton>
                  <CfgButton icon="copy" @click="copyAsVersion">复制为新版本</CfgButton>
                  <CfgButton
                    icon="star"
                    :loading="defaulting"
                    :disabled="Number(detail.isDefault) === 1"
                    @click="setDefault"
                  >
                    设为默认
                  </CfgButton>
                  <CfgButton icon="trash" @click="openDelete">删除</CfgButton>
                </div>
              </div>

              <div class="bas-detail__grid">
                <div class="cfg-kv">
                  <span class="cfg-kv__label">成品规格</span>
                  <span class="cfg-kv__value">{{ detail.productSpec ?? '—' }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">工序数</span>
                  <span class="cfg-kv__value">{{ detail.stepCount ?? detailSteps.length }} 道</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">关键工序</span>
                  <span class="cfg-kv__value">{{ keyStepCount }} 道</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">标准工时合计</span>
                  <span class="cfg-kv__value">{{ qtyText(sumMinutes) }} 分钟</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">形态</span>
                  <span class="cfg-kv__value">
                    {{ detail.graph?.linear === false ? '并行/分支' : '全程串行' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">备注</span>
                  <span class="cfg-kv__value">{{ detail.remark || '—' }}</span>
                </div>
              </div>
            </div>
          </div>

          <div class="cfg-panel__body" style="padding-top: 0">
            <div class="bas-flow" style="margin-bottom: 12px">
              <template v-for="(node, index) in flowSteps" :key="node.key">
                <span
                  class="bas-flow__step"
                  :class="node.isMain ? 'is-main' : node.isLast ? 'is-last' : ''"
                >
                  <span class="bas-flow__idx">{{ node.step?.seq ?? index + 1 }}</span>
                  <span>{{ node.step?.processName ?? node.key }}</span>
                  <span v-if="node.isMain" class="cfg-muted">主末道</span>
                </span>
                <span v-if="index < flowSteps.length - 1" class="bas-flow__arrow">→</span>
              </template>
              <span v-if="flowSteps.length === 0" class="cfg-muted">还没有工序</span>
            </div>

            <BasLineGrid
              title="工序明细"
              :columns="detailColumns"
              :rows="detailSteps"
              empty-text="这条路线还没有工序，点「编辑」补充"
              testid="bas-route-steps"
            >
              <template #cell="{ row, column }">
                <template v-if="column.key === 'relType'">{{ relLabel(row.relType) }}</template>
                <template v-else-if="column.key === 'preKeys'">
                  {{ (row.preKeys ?? []).join(',') || '—' }}
                </template>
                <template v-else-if="column.key === 'planFactor'">
                  {{ qtyText(row.planFactor) }}
                </template>
                <template v-else-if="column.key === 'standardMinutes'">
                  {{ qtyText(row.standardMinutes) }}
                </template>
                <template v-else-if="column.key === 'isKey'">
                  <span :class="Number(row.isKey) === 1 ? 'cfg-strong' : 'cfg-muted'">
                    {{ Number(row.isKey) === 1 ? '是' : '—' }}
                  </span>
                </template>
                <template v-else-if="column.key === 'isLast'">
                  <span :class="Number(row.isLast) === 1 ? 'cfg-strong' : 'cfg-muted'">
                    {{ Number(row.isLast) === 1 ? '末道' : '—' }}
                  </span>
                </template>
                <template v-else-if="column.key === 'reworkTo'">
                  {{ row.reworkTo || '—' }}
                </template>
                <template v-else>{{ cellText(row, column.key) }}</template>
              </template>
            </BasLineGrid>
          </div>
        </div>
      </template>
    </div>
  </CfgLayout>

  <!-- 新建 / 编辑抽屉 -->
  <AppDrawer
    :open="formOpen"
    :title="formTitle"
    :width="640"
    show-footer
    :loading="saving"
    @close="formOpen = false"
  >
    <div class="bas-form-grid">
      <CfgField label="成品" required hint="路线服务的对象">
        <select v-model="form.productId" class="cfg-select" @change="onProductChange">
          <option :value="null">请选择成品</option>
          <option v-for="item in productOptions" :key="item.id" :value="item.id">
            {{ item.code }} {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="路线编码" required hint="同一租户内唯一">
        <input v-model="form.code" class="cfg-input" placeholder="RT-P101" maxlength="64" />
      </CfgField>
      <CfgField label="路线名称" required>
        <input v-model="form.name" class="cfg-input" placeholder="铝合金端盖 主工艺" maxlength="120" />
      </CfgField>
      <CfgField label="版本号" hint="复制新版本时改这里">
        <input v-model="form.versionNo" class="cfg-input" placeholder="V1" maxlength="32" />
      </CfgField>
      <CfgField label="状态">
        <select v-model="form.status" class="cfg-select">
          <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="默认路线" hint="同一成品只应有一个默认路线">
        <label class="cfg-check">
          <input v-model="form.isDefault" type="checkbox" />
          <span>设为该成品的默认路线</span>
        </label>
      </CfgField>
      <CfgField label="主末道" hint="存在多道末道工序时必须指定">
        <select v-model="form.mainLastKey" class="cfg-select">
          <option value="">自动（唯一末道时无需指定）</option>
          <option v-for="item in stepKeyOptions" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="备注">
        <input v-model="form.remark" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
    </div>

    <p v-if="optionError" class="cfg-muted" style="margin-top: 12px">{{ optionError }}</p>

    <div style="margin-top: 16px">
      <div class="bas-lines__head" style="padding: 0 0 8px">
        <span class="bas-lines__title">
          工序明细<small>共 {{ draftSteps.length }} 道</small>
        </span>
        <div class="bas-lines__ops">
          <label class="cfg-check">
            <input v-model="showAdvanced" type="checkbox" />
            <span>高级（并行/返工）</span>
          </label>
          <CfgButton icon="plus" @click="addStep">添加工序</CfgButton>
        </div>
      </div>

      <div v-if="draftSteps.length === 0" class="bas-empty bas-empty--compact">
        <p class="bas-empty__title">还没有工序</p>
        <p class="bas-empty__hint">点右上角「添加工序」，按加工顺序从上往下排。</p>
      </div>

      <div v-for="(step, index) in draftSteps" :key="index" class="bas-step">
        <div class="bas-step__head">
          <span class="bas-step__idx">{{ index + 1 }}</span>
          <div class="bas-step__main">
            <select v-model="step.processId" class="cfg-select">
              <option :value="null">请选择工序</option>
              <option v-for="item in processOptions" :key="item.id" :value="item.id">
                {{ item.code }} {{ item.label }}
              </option>
            </select>
          </div>
          <label class="cfg-check">
            <input v-model="step.isKey" type="checkbox" />
            <span>关键</span>
          </label>
          <div class="bas-step__ops">
            <button type="button" class="cfg-link" :disabled="index === 0" @click="moveStep(index, -1)">
              ↑
            </button>
            <button
              type="button"
              class="cfg-link"
              :disabled="index === draftSteps.length - 1"
              @click="moveStep(index, 1)"
            >
              ↓
            </button>
            <button type="button" class="cfg-link cfg-link--danger" @click="removeStep(index)">
              删除
            </button>
          </div>
        </div>

        <div class="bas-step__grid">
          <CfgField label="计薪系数">
            <input v-model="step.planFactor" class="cfg-input" type="number" min="0" step="0.01" />
          </CfgField>
          <CfgField label="标准工时(分)" hint="留空取工序档案值">
            <input
              v-model="step.standardMinutes"
              class="cfg-input"
              type="number"
              min="0"
              step="0.01"
              placeholder="跟随工序"
            />
          </CfgField>
          <CfgField label="关系类型">
            <select v-model="step.relType" class="cfg-select">
              <option v-for="item in REL_OPTIONS" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </CfgField>
        </div>

        <div v-if="showAdvanced" class="bas-step__adv">
          <CfgField label="前置工序" hint="填序号，逗号分隔；留空则按行序串行">
            <input v-model="step.preKeys" class="cfg-input" placeholder="如 1 或 1,2" />
          </CfgField>
          <CfgField v-if="step.relType === 'REWORK'" label="返工至" hint="目标工序序号">
            <input v-model="step.reworkTo" class="cfg-input" placeholder="如 1" />
          </CfgField>
          <CfgField v-else label="分支条件" hint="如 good_qty > 0，可留空">
            <input v-model="step.branchExpr" class="cfg-input" placeholder="good_qty > 0" />
          </CfgField>
        </div>
      </div>

      <p class="cfg-muted" style="margin-top: 8px">
        上方按顺序即为工序序号（1、2、3…）。前置工序全部留空 = 整条路线串行；
        一旦填了前置，就按填写的箭头建图，此时每道（除首道外）都要填前置。
      </p>
    </div>

    <p v-if="formError" class="cfg-danger" style="margin-top: 12px">{{ formError }}</p>

    <template #footer>
      <CfgButton :disabled="saving" @click="formOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="save">保存</CfgButton>
    </template>
  </AppDrawer>

  <!-- 删除确认 -->
  <AppDrawer
    :open="delOpen"
    :title="detail ? `删除工艺路线 · ${detail.code}` : '删除工艺路线'"
    :width="480"
    show-footer
    :loading="delSaving"
    @close="delOpen = false"
  >
    <p class="cfg-muted">
      删除后工序明细与关系边会一起失效。若已被生产工单或产品默认路线引用，后端会拒绝删除。
    </p>
    <table v-if="detail" class="cfg-table" style="margin-top: 12px">
      <tbody>
        <tr>
          <th style="width: 120px">路线编码</th>
          <td>{{ detail.code }}</td>
        </tr>
        <tr>
          <th>成品</th>
          <td>{{ detail.productCode }} {{ detail.productName }}</td>
        </tr>
        <tr>
          <th>工序数</th>
          <td>{{ detail.stepCount ?? detailSteps.length }} 道</td>
        </tr>
      </tbody>
    </table>
    <p v-if="delError" class="cfg-danger" style="margin-top: 12px">{{ delError }}</p>

    <template #footer>
      <CfgButton :disabled="delSaving" @click="delOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="trash" :loading="delSaving" @click="confirmDelete">
        确认删除
      </CfgButton>
    </template>
  </AppDrawer>
</template>
