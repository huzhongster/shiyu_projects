<script setup lang="ts">
/**
 * BAS-09 绩效工资配置（F-PLT-001 计价方案）
 *
 * 一个计价方案 = 「计量维度 + 计价模板 + 单价/阶梯 + 可选公式」：
 * - 计量维度为 WEIGHT/LENGTH/AREA/VOLUME 时必须绑定计量单位（BR-PLT-007）；
 * - 阶梯按 `tierScope`（日/月/单/批次）累计，`tierMode` 决定平摊或累进；
 * - 计价公式走 AST 白名单，能力开关 `PAY_DSL` 关闭时保存会被拒绝（40307）；
 * - 右侧试算调用 `/pay-schemes/{id}/simulate`，与报工时的计薪引擎同函数同精度。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import { useAppStore } from '@/app/store'
import AppTag from '@/components/ui/AppTag.vue'
import { masterApi } from '@/services/masterApi'
import { masterOptions } from '@/services/masterDataApi'
import { paySchemesApi } from '@/services/paySchemeApi'
import type { PayScheme, PaySchemePayload, PaySplit, PayTier, SimulateResult } from '@/services/paySchemeApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import BasStats from '../components/BasStats.vue'
import BasStatusTag from '../components/BasStatusTag.vue'
import { qtyText } from '../format'
import type { BasStatItem } from '../types'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

interface Option<T extends string = string> {
  value: T
  label: string
  hint?: string
}

const TEMPLATES: Option[] = [
  { value: 'PIECE', label: '计件工资', hint: '合格数 × 单价' },
  { value: 'TIME', label: '计时工资', hint: '工时(分钟) / 60 × 时薪' },
  { value: 'METRIC', label: '按计量值', hint: '重量/长度/面积 × 单价' },
  { value: 'TIERED', label: '阶梯计件', hint: '按累计产量落在同一阶梯' },
  { value: 'MIXED', label: '组合公式', hint: '需填写计价公式' },
  { value: 'POINT', label: '计点工资', hint: '点数 × 单价' },
]

const METRICS: Option[] = [
  { value: 'QTY', label: '数量（件/个）' },
  { value: 'WEIGHT', label: '重量' },
  { value: 'LENGTH', label: '长度' },
  { value: 'AREA', label: '面积' },
  { value: 'VOLUME', label: '体积' },
  { value: 'TIME', label: '工时' },
  { value: 'CYCLE', label: '循环次数' },
  { value: 'POINT', label: '点数' },
  { value: 'BATCH', label: '批次数' },
]

const TIER_SCOPES: Option[] = [
  { value: 'NONE', label: '不累计' },
  { value: 'DAY', label: '按日累计' },
  { value: 'MONTH', label: '按月累计' },
  { value: 'ORDER', label: '按工单累计' },
  { value: 'BATCH', label: '按批次累计' },
]

const TIER_MODES: Option[] = [
  { value: 'FLAT', label: '全额适用（命中阶梯整单一个价）' },
  { value: 'PROGRESSIVE', label: '超量累进（分段计价相加）' },
]

const METRIC_LABELS: Record<string, string> = Object.fromEntries(
  METRICS.map((item) => [item.value, item.label]),
)
const TEMPLATE_LABELS: Record<string, string> = Object.fromEntries(
  TEMPLATES.map((item) => [item.value, item.label]),
)

/** 必须绑定计量单位的维度（与后端 UNIT_METRICS 对齐）。 */
const UNIT_METRICS = new Set(['WEIGHT', 'LENGTH', 'AREA', 'VOLUME'])

const page = useAsyncData(
  () => paySchemesApi.list({ page: 1, pageSize: 200, keyword: keyword.value || undefined }),
  { list: [] as PayScheme[], total: 0, page: 1, pageSize: 200, totalPages: 0 },
)
const units = useAsyncData(() => masterApi.unitOptions(), [])
const employees = useAsyncData(() => masterOptions('employee', '', 300), [])

/** 顶部指标条：方案数 / 启用 / 带阶梯 / 已绑定员工。 */
const schemeStats = computed<BasStatItem[]>(() => {
  const rows = page.data.value.list
  return [
    {
      key: 'total',
      label: '计价方案',
      value: String(page.data.value.total),
      unit: '个',
      icon: 'layers',
    },
    {
      key: 'active',
      label: '启用中',
      value: String(rows.filter((row) => (row.status ?? 'ACTIVE') === 'ACTIVE').length),
      unit: '个',
      icon: 'check',
    },
    {
      key: 'tier',
      label: '带阶梯',
      value: String(rows.filter((row) => (row.tierCount ?? 0) > 0).length),
      unit: '个',
      icon: 'arrow-up',
    },
    {
      key: 'employee',
      label: '已绑定员工',
      value: String(rows.reduce((sum, row) => sum + (row.employeeCount ?? 0), 0)),
      unit: '人',
      icon: 'user',
    },
  ]
})

const keyword = ref('')
const selectedId = ref<number | null>(null)
const saving = ref(false)
const removing = ref(false)
const dirty = ref(false)

interface SchemeForm {
  code: string
  name: string
  template: string
  metric: string
  metricUnitId: number | null
  unitPrice: number | null
  minAmount: number | null
  maxAmount: number | null
  tierScope: string
  tierMode: string
  defectPricing: string
  reworkPricing: string
  roundMode: string
  expression: string
  status: string
  remark: string
}

function emptyForm(): SchemeForm {
  return {
    code: '',
    name: '',
    template: 'PIECE',
    metric: 'QTY',
    metricUnitId: null,
    unitPrice: 1,
    minAmount: null,
    maxAmount: null,
    tierScope: 'NONE',
    tierMode: 'FLAT',
    defectPricing: 'ZERO',
    reworkPricing: 'ZERO',
    roundMode: 'ROUND_HALF_UP',
    expression: '',
    status: 'ACTIVE',
    remark: '',
  }
}

const form = reactive<SchemeForm>(emptyForm())
const tiers = ref<PayTier[]>([])
const splits = ref<PaySplit[]>([])
const formError = ref('')

const isNew = computed(() => selectedId.value === null)
const needsUnit = computed(() => UNIT_METRICS.has(form.metric))
const hasTier = computed(() => form.tierScope !== 'NONE')

const loading = computed(() => page.loading.value || units.loading.value)
const error = computed(() => page.error.value || units.error.value)

/** 阶梯单调性：起始量递增，累进模式还要求单价不下降（后端同样会校验）。 */
const tierIssue = computed(() => {
  if (!hasTier.value) return ''
  const rows = tiers.value
  if (!rows.length) return '请至少配置一级阶梯'
  let prev: PayTier | null = null
  for (const [index, row] of rows.entries()) {
    const min = Number(row.minQty)
    const price = Number(row.price)
    if (!Number.isFinite(min) || !Number.isFinite(price)) return `第 ${index + 1} 级存在空值`
    if (min < 0 || price < 0) return `第 ${index + 1} 级不能为负数`
    if (row.maxQty !== null && row.maxQty !== undefined && Number(row.maxQty) <= min) {
      return `第 ${index + 1} 级上限必须大于起始量`
    }
    if (prev) {
      if (min <= Number(prev.minQty)) return `第 ${index + 1} 级起始量必须大于上一级`
      if (form.tierMode === 'PROGRESSIVE' && price < Number(prev.price)) {
        return `超量累进模式下第 ${index + 1} 级单价不能低于上一级`
      }
    }
    prev = row
  }
  return ''
})

function fillForm(row: PayScheme | null): void {
  Object.assign(form, emptyForm())
  tiers.value = []
  splits.value = []
  formError.value = ''
  if (!row) return
  Object.assign(form, {
    code: row.code ?? '',
    name: row.name ?? '',
    template: row.template || 'PIECE',
    metric: row.metric || 'QTY',
    metricUnitId: row.metricUnitId ?? null,
    unitPrice: row.unitPrice === null || row.unitPrice === undefined ? null : Number(row.unitPrice),
    minAmount: row.minAmount === null || row.minAmount === undefined ? null : Number(row.minAmount),
    maxAmount: row.maxAmount === null || row.maxAmount === undefined ? null : Number(row.maxAmount),
    tierScope: row.tierScope || 'NONE',
    tierMode: row.tierMode || 'FLAT',
    defectPricing: row.defectPricing || 'ZERO',
    reworkPricing: row.reworkPricing || 'ZERO',
    roundMode: row.roundMode || 'ROUND_HALF_UP',
    expression: row.expression ?? '',
    status: row.status || 'ACTIVE',
    remark: row.remark ?? '',
  })
  tiers.value = (row.tiers ?? []).map((tier) => ({
    seq: tier.seq,
    minQty: Number(tier.minQty),
    maxQty: tier.maxQty === null || tier.maxQty === undefined ? null : Number(tier.maxQty),
    price: Number(tier.price),
  }))
  splits.value = (row.splits ?? []).map((split) => ({
    employeeId: Number(split.employeeId),
    ratio: Number(split.ratio),
  }))
}

async function select(row: PayScheme): Promise<void> {
  selectedId.value = row.id
  dirty.value = false
  try {
    const detail = await paySchemesApi.detail(row.id)
    fillForm(detail)
  } catch (err) {
    fillForm(row)
    store.notify(errorMessage(err), 'error')
  }
}

function startCreate(): void {
  selectedId.value = null
  fillForm(null)
  dirty.value = true
}

function addTier(): void {
  const last = tiers.value[tiers.value.length - 1]
  tiers.value.push({
    seq: tiers.value.length + 1,
    minQty: last ? Number(last.maxQty ?? Number(last.minQty) + 100) : 0,
    maxQty: null,
    price: last ? Number(last.price) : Number(form.unitPrice ?? 1),
  })
  dirty.value = true
}

function removeTier(index: number): void {
  tiers.value.splice(index, 1)
  tiers.value.forEach((row, i) => {
    row.seq = i + 1
  })
  dirty.value = true
}

/* ------------------------------------------------------------------ 多人分成 */
const splitTotal = computed(() =>
  splits.value.reduce((sum, row) => sum + (Number(row.ratio) || 0), 0),
)

const splitIssue = computed(() => {
  if (!splits.value.length) return ''
  if (splits.value.some((row) => !Number(row.employeeId))) return '每一行都要选择员工'
  const ids = splits.value.map((row) => Number(row.employeeId))
  if (new Set(ids).size !== ids.length) return '同一员工不能重复分配'
  if (splitTotal.value <= 0) return '分成比例合计必须大于 0'
  return ''
})

function addSplit(): void {
  splits.value.push({ employeeId: 0, ratio: splits.value.length ? 0 : 1 })
  dirty.value = true
}

function removeSplit(index: number): void {
  splits.value.splice(index, 1)
  dirty.value = true
}

function buildPayload(): PaySchemePayload {
  const payload: PaySchemePayload = {
    code: form.code.trim(),
    name: form.name.trim(),
    template: form.template,
    metric: form.metric,
    metricUnitId: needsUnit.value ? form.metricUnitId : null,
    unitPrice: form.unitPrice === null ? 0 : Number(form.unitPrice),
    minAmount: form.minAmount === null ? null : Number(form.minAmount),
    maxAmount: form.maxAmount === null ? null : Number(form.maxAmount),
    tierScope: form.tierScope,
    tierMode: form.tierMode,
    defectPricing: form.defectPricing,
    reworkPricing: form.reworkPricing,
    roundMode: form.roundMode,
    expression: form.expression.trim() ? form.expression.trim() : null,
    status: form.status,
    remark: form.remark.trim() ? form.remark.trim() : null,
  }
  payload.tiers = hasTier.value
    ? tiers.value.map((row, index) => ({
        seq: index + 1,
        minQty: Number(row.minQty),
        maxQty: row.maxQty === null || row.maxQty === undefined ? null : Number(row.maxQty),
        price: Number(row.price),
      }))
    : []
  payload.splits = splits.value
    .filter((row) => Number(row.employeeId) > 0)
    .map((row) => ({ employeeId: Number(row.employeeId), ratio: Number(row.ratio) || 0 }))
  return payload
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.code.trim() || !form.name.trim()) {
    formError.value = '方案编码与名称不能为空'
    return
  }
  if (needsUnit.value && !form.metricUnitId) {
    formError.value = `计量维度「${METRIC_LABELS[form.metric]}」必须绑定计量单位`
    return
  }
  if (tierIssue.value) {
    formError.value = tierIssue.value
    return
  }
  if (splitIssue.value) {
    formError.value = splitIssue.value
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    const saved = isNew.value
      ? await paySchemesApi.create(payload)
      : await paySchemesApi.update(selectedId.value as number, payload)
    selectedId.value = saved.id
    dirty.value = false
    store.notify(isNew.value ? '计价方案已创建' : '计价方案已保存', 'success')
    await page.reload()
    fillForm(saved)
  } catch (err) {
    const message = errorMessage(err)
    formError.value = message.includes('PAY_DSL')
      ? `${message}（如需自定义公式，请在「系统 → 能力开关」中开启「计价公式」）`
      : message
    store.notify(message, 'error')
  } finally {
    saving.value = false
  }
}

async function remove(): Promise<void> {
  if (isNew.value || selectedId.value === null) return
  removing.value = true
  try {
    await paySchemesApi.remove(selectedId.value)
    store.notify('计价方案已删除', 'success')
    selectedId.value = null
    fillForm(null)
    await page.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    removing.value = false
  }
}

/* ------------------------------------------------------------------ 试算 */
const sim = reactive({ qty: 100, defectQty: 0, durationMin: 0, hourlyRate: 0, tierOffset: 0 })
const simResult = ref<SimulateResult | null>(null)
const simLoading = ref(false)
const simError = ref('')

async function runSimulate(): Promise<void> {
  if (isNew.value || selectedId.value === null) {
    simError.value = '请先保存方案后再试算'
    return
  }
  simLoading.value = true
  simError.value = ''
  try {
    const params: Record<string, unknown> = {
      qty: sim.qty,
      defectQty: sim.defectQty,
      durationMin: sim.durationMin,
      hourlyRate: sim.hourlyRate,
      tierOffset: sim.tierOffset,
    }
    const memberIds = splits.value
      .map((row) => Number(row.employeeId))
      .filter((id) => id > 0)
    if (memberIds.length) params.employees = memberIds.join(',')
    simResult.value = await paySchemesApi.simulate(selectedId.value, params)
  } catch (err) {
    simResult.value = null
    simError.value = errorMessage(err)
  } finally {
    simLoading.value = false
  }
}

/** 试算命中的阶梯下标（后端回传 tierMinQty）。 */
const hitTierIndex = computed(() => {
  const min = simResult.value?.tierMinQty
  if (min === null || min === undefined) return -1
  return tiers.value.findIndex((row) => Number(row.minQty) === Number(min))
})

/** 区间可视化：开区间（最后一级）按已知区间的均值占位，保证条不会空。 */
const tierSpans = computed<number[]>(() => {
  const spans = tiers.value.map((row) => {
    const min = Number(row.minQty)
    const max =
      row.maxQty === null || row.maxQty === undefined ? Number.NaN : Number(row.maxQty)
    return Number.isFinite(max) ? Math.max(max - min, 0) : Number.NaN
  })
  const known = spans.filter((value) => Number.isFinite(value) && value > 0)
  const fallback = known.length
    ? known.reduce((sum, value) => sum + value, 0) / known.length
    : 1
  return spans.map((value) => (Number.isFinite(value) && value > 0 ? value : fallback))
})

function tierSpan(index: number): number {
  return tierSpans.value[index] ?? 1
}

/** 高亮：优先用试算结果命中的阶梯，没试算就按当前填写量落在哪个区间。 */
const activeTierIndex = computed(() => {
  if (hitTierIndex.value >= 0) return hitTierIndex.value
  const qty = Number(sim.qty) + Number(sim.tierOffset)
  return tiers.value.findIndex((row) => {
    const min = Number(row.minQty)
    const max =
      row.maxQty === null || row.maxQty === undefined
        ? Number.POSITIVE_INFINITY
        : Number(row.maxQty)
    return qty >= min && qty < max
  })
})

/** 试算明细的中文标签（键名来自 `pay_engine` 的 breakdown）。 */
const BREAKDOWN_LABELS: Record<string, string> = {
  template: '计价模板',
  expression: '计价公式',
  metric: '计量值',
  metricMode: '计量维度',
  metricUnitId: '计量单位 ID',
  unitPrice: '适用单价',
  defectAmount: '不良品增减',
  defectPricing: '不良计价',
  reworkPricing: '返工计价',
  tierScope: '累计口径',
  tierMode: '阶梯模式',
  tierOffset: '已累计量',
  tierMinQty: '命中阶梯起始',
  tierPrice: '阶梯单价',
}

const ENUM_TEXT: Record<string, Record<string, string>> = {
  template: TEMPLATE_LABELS,
  metricMode: METRIC_LABELS,
  tierScope: Object.fromEntries(TIER_SCOPES.map((item) => [item.value, item.label])),
  tierMode: { FLAT: '全额适用', PROGRESSIVE: '超量累进', STEP: '阶梯步进' },
  defectPricing: { ZERO: '不良不计价', HALF: '不良半价', FULL: '不良全价', DEDUCT: '不良扣减' },
  reworkPricing: { ZERO: '返工不计价', HALF: '返工半价', FULL: '返工全价', DEDUCT: '返工扣减' },
}

function breakdownText(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return qtyText(value)
  return ENUM_TEXT[key]?.[String(value)] ?? String(value)
}

const breakdownRows = computed(() => {
  const data = simResult.value?.breakdown as Record<string, unknown> | undefined
  if (!data) return []
  return Object.entries(data).map(([key, value]) => ({
    key,
    label: BREAKDOWN_LABELS[key] ?? key,
    value: breakdownText(key, value),
  }))
})

/** 分成成员名（`employees` 选项里的 label 形如“E001 张三”）。 */
const employeeName = computed(() => {
  const map = new Map<number, string>()
  for (const option of employees.data.value) map.set(option.id, option.label)
  return map
})

function splitPersonName(employeeId: number): string {
  return employeeName.value.get(employeeId) ?? `#${employeeId}`
}

function markDirty(): void {
  dirty.value = true
}

function reloadAll(): void {
  void page.reload()
  void units.reload()
}

onMounted(() => {
  reloadAll()
  void employees.reload()
})
</script>

<template>
  <CfgLayout page-id="BAS-09" :loading="loading" :error="error" @retry="reloadAll">
    <template #head>
      <span class="cfg-muted">
        计价方案决定报工时的工资计算口径；公式类方案需开启「计价公式」能力，试算与正式报工使用同一引擎。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="plus" @click="startCreate">新建方案</CfgButton>
      <CfgButton
        variant="primary"
        icon="save"
        :disabled="!dirty || saving"
        :loading="saving"
        @click="save"
      >
        保存
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          计价方案<span class="cfg-muted">{{ page.data.value.total }} 个</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-toolbar">
            <input
              v-model="keyword"
              class="cfg-input"
              placeholder="搜索编码 / 名称"
              @keyup.enter="page.reload()"
            />
          </div>
          <div class="bas-rail">
            <button
              v-for="row in page.data.value.list"
              :key="row.id"
              type="button"
              class="bas-rail__item"
              :class="{ 'is-active': row.id === selectedId }"
              @click="select(row)"
            >
              <span class="bas-rail__main">
                <span class="bas-rail__name">{{ row.name }}</span>
                <BasStatusTag :status="row.status" />
              </span>
              <span class="bas-rail__meta">
                <span class="bas-code">{{ row.code }}</span>
                <span class="bas-chip">
                  {{ TEMPLATE_LABELS[row.template || 'PIECE'] || row.template }}
                </span>
                <span v-if="row.tierCount" class="bas-chip">{{ row.tierCount }} 级阶梯</span>
                <span v-if="row.splitCount" class="bas-chip">{{ row.splitCount }} 人分成</span>
                <span v-if="row.employeeCount" class="bas-chip bas-chip--brand">
                  {{ row.employeeCount }} 人适用
                </span>
              </span>
            </button>
            <div v-if="!page.data.value.list.length" class="bas-rail__empty">暂无计价方案</div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <BasStats :items="schemeStats" variant="strip" />

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>{{ isNew ? '新建计价方案' : `${form.name || form.code}` }}</span>
          <span v-if="dirty" class="cfg-muted">有未保存的修改</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="formError" class="cfg-alert">
            <span class="cfg-alert__icon">!</span>
            <span class="cfg-alert__text">{{ formError }}</span>
          </div>

          <div class="cfg-inline" style="gap: var(--sp-4)">
            <CfgField label="方案编码" required>
              <input
                v-model="form.code"
                class="cfg-input cfg-mono"
                placeholder="PAY-001"
                style="width: 180px"
                @input="markDirty"
              />
            </CfgField>
            <CfgField label="方案名称" required>
              <input
                v-model="form.name"
                class="cfg-input"
                placeholder="冲压计件"
                style="width: 220px"
                @input="markDirty"
              />
            </CfgField>
            <CfgField label="计价模板" :hint="TEMPLATES.find((t) => t.value === form.template)?.hint">
              <select v-model="form.template" class="cfg-select" style="width: 200px" @change="markDirty">
                <option v-for="option in TEMPLATES" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="启用状态">
              <select v-model="form.status" class="cfg-select" style="width: 120px" @change="markDirty">
                <option value="ACTIVE">启用</option>
                <option value="INACTIVE">停用</option>
              </select>
            </CfgField>
          </div>

          <div class="cfg-inline" style="gap: var(--sp-4)">
            <CfgField label="计量维度" required>
              <select v-model="form.metric" class="cfg-select" style="width: 200px" @change="markDirty">
                <option v-for="option in METRICS" :key="option.value" :value="option.value">
                  {{ option.label }}
                </option>
              </select>
            </CfgField>
            <CfgField
              label="计量单位"
              :required="needsUnit"
              :hint="needsUnit ? '该维度必须绑定单位（BR-PLT-007）' : '数量/工时类维度可留空'"
            >
              <select
                v-model.number="form.metricUnitId"
                class="cfg-select"
                style="width: 160px"
                :disabled="!needsUnit"
                @change="markDirty"
              >
                <option :value="null">不绑定</option>
                <option v-for="unit in units.data.value" :key="unit.id" :value="unit.id">
                  {{ unit.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="单价（元）" :hint="form.template === 'TIME' ? '计时模板使用下方时薪' : '每计量单位的价格'">
              <input
                v-model.number="form.unitPrice"
                class="cfg-input"
                type="number"
                min="0"
                step="0.01"
                style="width: 140px"
                @input="markDirty"
              />
            </CfgField>
            <CfgField label="单笔下限 / 上限" hint="留空表示不限制（金额封顶兜底）">
              <div class="cfg-inline">
                <input
                  v-model.number="form.minAmount"
                  class="cfg-input"
                  type="number"
                  min="0"
                  placeholder="下限"
                  style="width: 110px"
                  @input="markDirty"
                />
                <input
                  v-model.number="form.maxAmount"
                  class="cfg-input"
                  type="number"
                  min="0"
                  placeholder="上限"
                  style="width: 110px"
                  @input="markDirty"
                />
              </div>
            </CfgField>
          </div>
        </div>
      </div>

      <!-- 阶梯 -->
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>阶梯配置</span>
          <div class="cfg-inline">
            <select v-model="form.tierScope" class="cfg-select" style="width: 160px" @change="markDirty">
              <option v-for="option in TIER_SCOPES" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
            <select
              v-model="form.tierMode"
              class="cfg-select"
              style="width: 260px"
              :disabled="!hasTier"
              @change="markDirty"
            >
              <option v-for="option in TIER_MODES" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
            <CfgButton v-if="hasTier" variant="soft" size="sm" icon="plus" @click="addTier">
              增加阶梯
            </CfgButton>
          </div>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!hasTier" class="cfg-empty">
            当前方案不累计阶梯，所有产量按统一单价计算。需要「超过一定产量后调价」时把累计口径改为按日/按月。
          </div>
          <template v-else>
            <!-- 区间可视化：宽度按区间跨度分配，开区间取已知区间均值 -->
            <div v-if="tierSpans.length" class="bas-tierbar">
              <div
                v-for="(row, index) in tiers"
                :key="index"
                class="bas-tierbar__seg"
                :class="{ 'is-hit': index === activeTierIndex }"
                :style="{ flex: `${tierSpan(index)} 1 0` }"
                :title="`第 ${index + 1} 级：${qtyText(row.minQty)} ~ ${row.maxQty === null || row.maxQty === undefined ? '不限' : qtyText(row.maxQty)}，单价 ${qtyText(row.price)} 元`"
              >
                <span class="bas-tierbar__lv">第 {{ index + 1 }} 级</span>
                <span class="bas-tierbar__price">{{ qtyText(row.price) }} 元</span>
              </div>
            </div>
            <div v-if="activeTierIndex >= 0" class="bas-tierbar__axis">
              <span>当前产量落在第 {{ activeTierIndex + 1 }} 级</span>
              <span class="cfg-muted">
                {{ sim.tierOffset ? `已累计 ${qtyText(sim.tierOffset)}` : '未填已累计量' }}
              </span>
            </div>
            <table class="cfg-table">
              <thead>
                <tr>
                  <th style="width: 70px">级次</th>
                  <th>累计起始量</th>
                  <th>累计结束量</th>
                  <th>该级单价（元）</th>
                  <th style="width: 80px">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, index) in tiers" :key="index">
                  <td class="cfg-mono">{{ index + 1 }}</td>
                  <td>
                    <input
                      v-model.number="row.minQty"
                      class="cfg-input"
                      type="number"
                      min="0"
                      style="width: 130px"
                      @input="markDirty"
                    />
                  </td>
                  <td>
                    <input
                      v-model.number="row.maxQty"
                      class="cfg-input"
                      type="number"
                      min="0"
                      placeholder="不限"
                      style="width: 130px"
                      @input="markDirty"
                    />
                  </td>
                  <td>
                    <input
                      v-model.number="row.price"
                      class="cfg-input"
                      type="number"
                      min="0"
                      step="0.01"
                      style="width: 130px"
                      @input="markDirty"
                    />
                  </td>
                  <td>
                    <CfgButton variant="ghost" size="sm" icon="trash" @click="removeTier(index)">
                      删除
                    </CfgButton>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-if="tierIssue" class="cfg-field__error">{{ tierIssue }}</div>
            <div v-else class="cfg-field__hint">
              起始量必须递增；「超量累进」还要求单价不下降，否则保存会被后端拒绝。
            </div>
          </template>
        </div>
      </div>

      <!-- 公式 -->
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>计价公式（可选）</span>
          <span class="cfg-muted">AST 白名单，支持 goodQty / defectQty / unitPrice / hourlyRate / durationMin</span>
        </div>
        <div class="cfg-panel__body">
          <textarea
            v-model="form.expression"
            class="cfg-textarea cfg-textarea--mono"
            rows="3"
            placeholder="例：goodQty * unitPrice + max(defectQty - 5, 0) * 0.5"
            @input="markDirty"
          ></textarea>
          <div class="cfg-field__hint">
            填写后将以公式结果为准（覆盖模板计算）。保存失败提示 40307 表示未开启「计价公式」能力。
          </div>
        </div>
      </div>

      <!-- 多人分成 -->
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>多人分成</span>
          <CfgButton variant="soft" size="sm" icon="plus" @click="addSplit">添加成员</CfgButton>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!splits.length" class="cfg-field__hint">
            不分成时工资全额给报工人。需要班组/师徒分成时添加成员并填比例，比例不必凑成 1（后端按权重归一，分币差额补到比例最大的人）。
          </div>
          <template v-else>
            <table class="cfg-table">
              <thead>
                <tr>
                  <th>员工</th>
                  <th style="width: 110px">比例</th>
                  <th style="width: 90px">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, index) in splits" :key="index">
                  <td>
                    <select
                      v-model.number="row.employeeId"
                      class="cfg-select"
                      @change="markDirty"
                    >
                      <option :value="0">请选择员工</option>
                      <option v-for="option in employees.data.value" :key="option.id" :value="option.id">
                        {{ option.label }}
                      </option>
                    </select>
                  </td>
                  <td>
                    <input
                      v-model.number="row.ratio"
                      class="cfg-input"
                      type="number"
                      min="0"
                      step="0.1"
                      @input="markDirty"
                    />
                  </td>
                  <td>
                    <CfgButton variant="ghost" size="sm" icon="trash" @click="removeSplit(index)">
                      移除
                    </CfgButton>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-if="splitIssue" class="cfg-field__error">{{ splitIssue }}</div>
            <div v-else class="cfg-field__hint">
              比例合计 {{ qtyText(splitTotal) }}；保存后「试算」会按成员列出各自金额。
            </div>
          </template>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-stack">
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            <span>试算</span>
            <CfgButton variant="soft" size="sm" icon="refresh" :loading="simLoading" @click="runSimulate">
              试算
            </CfgButton>
          </div>
          <div class="cfg-panel__body">
            <CfgField label="合格数">
              <input v-model.number="sim.qty" class="cfg-input" type="number" min="0" style="width: 130px" />
            </CfgField>
            <CfgField label="不良数">
              <input v-model.number="sim.defectQty" class="cfg-input" type="number" min="0" style="width: 130px" />
            </CfgField>
            <CfgField label="工时（分钟）" hint="计时/组合模板使用">
              <input v-model.number="sim.durationMin" class="cfg-input" type="number" min="0" style="width: 130px" />
            </CfgField>
            <CfgField label="时薪（元）" hint="计时模板使用">
              <input v-model.number="sim.hourlyRate" class="cfg-input" type="number" min="0" style="width: 130px" />
            </CfgField>
            <CfgField label="已累计量" hint="按日/按月累计阶梯时，填入本笔之前的累计产量">
              <input v-model.number="sim.tierOffset" class="cfg-input" type="number" min="0" style="width: 130px" />
            </CfgField>

            <div v-if="simError" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">{{ simError }}</span>
            </div>

            <div v-if="simResult" class="cfg-stack">
              <div class="cfg-kv">
                <span class="cfg-kv__label">适用单价</span>
                <span class="cfg-kv__value cfg-mono">{{ simResult.unitPrice }}</span>
              </div>
              <div class="cfg-kv">
                <span class="cfg-kv__label">应得工资</span>
                <span class="cfg-kv__value cfg-strong">{{ simResult.amount }} 元</span>
              </div>
              <div class="cfg-kv">
                <span class="cfg-kv__label">命中阶梯</span>
                <span class="cfg-kv__value">
                  <AppTag v-if="hitTierIndex >= 0" tone="done">第 {{ hitTierIndex + 1 }} 级</AppTag>
                  <span v-else class="cfg-muted">未命中阶梯</span>
                </span>
              </div>
              <div v-if="simResult.clamped" class="cfg-alert">
                <span class="cfg-alert__icon">!</span>
                <span class="cfg-alert__text">
                  已触发上下限封顶：原始金额 {{ simResult.breakdown?.rawAmount ?? '—' }} 元
                </span>
              </div>
              <div class="cfg-inline" style="gap: var(--sp-4); flex-wrap: wrap">
                <span
                  v-for="member in simResult.employees"
                  :key="member.employeeId"
                  class="bas-chip bas-chip--brand"
                >
                  {{ splitPersonName(member.employeeId) }}
                  <span v-if="member.ratio !== undefined" class="bas-chip__sub">
                    比例 {{ qtyText(member.ratio) }}
                  </span>
                  {{ qtyText(member.amount) }} 元
                </span>
              </div>
              <table v-if="breakdownRows.length" class="cfg-table bas-breakdown">
                <thead>
                  <tr>
                    <th>计算项</th>
                    <th style="width: 120px">取值</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in breakdownRows" :key="row.key">
                    <td>{{ row.label }}</td>
                    <td class="cfg-mono">{{ row.value }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div v-if="!isNew" class="cfg-panel">
          <div class="cfg-panel__head">危险操作</div>
          <div class="cfg-panel__body">
            <CfgButton variant="danger" icon="trash" :loading="removing" @click="remove">
              删除该方案
            </CfgButton>
            <div class="cfg-field__hint">已被报工引用的方案不建议删除，可改为「停用」。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
