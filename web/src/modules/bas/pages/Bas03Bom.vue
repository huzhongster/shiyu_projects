<script setup lang="ts">
/**
 * BAS-03 物料清单（BOM）—— 双栏常驻工作台。
 *
 * 左栏是配方列表（关键字 / 状态筛选），右栏是选中配方的详情与用料明细。
 * 新建、编辑走 640px 抽屉，因为要同时改表头字段和明细行。
 *
 * 删除不做前端拦截：后端 `BomService.guard_delete` 在被生产工单引用时返回
 * 40015 并附带引用数，页面把那条 message 原样展示出来即可，比前端猜「能不能删」
 * 准得多（前端猜错只有两种结果：误拦，或者放过去之后 500）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { emptyPage } from '@/services/masterApi'
import { bomApi, masterOptions } from '@/services/masterDataApi'
import type { BomPayload, BomRow, MasterOption, PageData } from '@/services/masterDataTypes'
import { STATUS_LABELS, STATUS_OPTIONS } from '@/services/masterDataTypes'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

import BasEmptyHint from '../components/BasEmptyHint.vue'
import BasFlag from '../components/BasFlag.vue'
import BasLineGrid from '../components/BasLineGrid.vue'
import BasStats from '../components/BasStats.vue'
import BasStatusTag from '../components/BasStatusTag.vue'
import { useLineEditor } from '../composables/useLineEditor'
import { cellText, num, optionalText, pctText, q4, qtyText } from '../format'
import type { BasLineColumn, BasStatItem } from '../types'

const toast = useToast()

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '' })
const page = ref(1)
/** 列表本身就短（几十个配方），一次取 50 条不做分页，超过时提示缩小范围。 */
const PAGE_SIZE = 50

const {
  data: pageData,
  loading,
  error,
  reload,
} = useAsyncData<PageData<BomRow>>(
  () =>
    bomApi.list({
      page: page.value,
      pageSize: PAGE_SIZE,
      keyword: filters.keyword.trim(),
      status: filters.status,
    }),
  emptyPage<BomRow>(PAGE_SIZE),
)

const rows = computed(() => pageData.value.list)
const total = computed(() => pageData.value.total)
const truncated = computed(() => total.value > rows.value.length)

const stats = computed<BasStatItem[]>(() => {
  const list = rows.value
  return [
    { key: 'total', label: '配方总数', value: total.value, unit: '个', icon: 'layers', tone: 'brand' },
    { key: 'active', label: '启用中', value: list.filter((row) => row.status === 'ACTIVE').length, unit: '个', icon: 'check' },
    { key: 'default', label: '默认配方', value: list.filter((row) => Number(row.isDefault) === 1).length, unit: '个', icon: 'star' },
    { key: 'lines', label: '用料行', value: list.reduce((acc, row) => acc + Number(row.lineCount ?? 0), 0), unit: '行', icon: 'box' },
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
const detail = ref<BomRow | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const detailLines = computed(() => detail.value?.lines ?? [])
const detailColumns: BasLineColumn[] = [
  { key: 'materialCode', label: '子件编码', width: 118 },
  { key: 'materialName', label: '子件名称', width: 150 },
  { key: 'materialSpec', label: '规格', width: 110 },
  { key: 'qty', label: '用量', width: 88, align: 'right' },
  { key: 'lossRate', label: '损耗率', width: 82, align: 'right' },
  { key: 'actualQty', label: '实际用量', width: 96, align: 'right' },
  { key: 'unitName', label: '单位', width: 64 },
  { key: 'warehouseName', label: '领料仓', width: 110 },
]

const sumQty = computed(() =>
  detailLines.value.reduce((acc, line) => acc + Number(line.qty ?? 0), 0),
)
const sumActual = computed(() =>
  detailLines.value.reduce((acc, line) => acc + Number(line.actualQty ?? 0), 0),
)

async function loadDetail(id: number): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await bomApi.detail(id)
  } catch (err) {
    detail.value = null
    detailError.value = errorMessage(err)
  } finally {
    detailLoading.value = false
  }
}

function select(row: BomRow): void {
  if (selectedId.value === row.id && detail.value) return
  selectedId.value = row.id
  void loadDetail(row.id)
}

// 列表刷新后自动保持/切换选中项：被删掉的那条不会留下一个空详情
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
const unitOptions = ref<MasterOption[]>([])
const warehouseOptions = ref<MasterOption[]>([])
const optionError = ref('')

async function loadOptions(): Promise<void> {
  optionError.value = ''
  const [products, units, warehouses] = await Promise.allSettled([
    masterOptions('product', '', 300),
    masterOptions('unit', '', 300),
    masterOptions('warehouse', '', 200),
  ])
  if (products.status === 'fulfilled') productOptions.value = products.value
  if (units.status === 'fulfilled') unitOptions.value = units.value
  if (warehouses.status === 'fulfilled') warehouseOptions.value = warehouses.value
  if (products.status === 'rejected' || units.status === 'rejected') {
    optionError.value = '下拉选项加载失败，请点「刷新」重试'
  }
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
interface BomLineDraft {
  materialId: number | null
  /** 输入框里保持字符串，保存时再转数字，避免空串 → NaN */
  qty: string
  lossRate: string
  unitId: number | null
  warehouseId: number | null
}

interface BomForm {
  id: number | null
  code: string
  productId: number | null
  versionNo: string
  baseQty: string
  unitId: number | null
  isDefault: boolean
  status: string
  remark: string
}

function blankForm(): BomForm {
  return {
    id: null,
    code: '',
    productId: null,
    versionNo: 'V1',
    baseQty: '1',
    unitId: null,
    isDefault: false,
    status: 'ACTIVE',
    remark: '',
  }
}

const {
  lines: draftLines,
  set: setLines,
  add: addLine,
  remove: removeLine,
  move: moveLine,
  clear: clearLines,
} = useLineEditor<BomLineDraft>(() => ({
  materialId: null,
  qty: '1',
  lossRate: '0',
  unitId: null,
  warehouseId: null,
}))

const editColumns: BasLineColumn[] = [
  { key: 'materialId', label: '子件', width: 220 },
  { key: 'qty', label: '用量', width: 96, align: 'right' },
  { key: 'lossRate', label: '损耗率', width: 96, align: 'right' },
  { key: 'unitId', label: '单位', width: 120 },
  { key: 'warehouseId', label: '领料仓', width: 140 },
]

const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const form = reactive<BomForm>(blankForm())

const isEdit = computed(() => form.id !== null)
const formTitle = computed(() =>
  isEdit.value ? `编辑配方 · ${form.code}` : '新建物料清单',
)

function fillForm(row: BomRow): void {
  Object.assign(form, {
    id: row.id,
    code: row.code,
    productId: row.productId,
    versionNo: row.versionNo ?? 'V1',
    baseQty: qtyText(row.baseQty),
    unitId: row.unitId ?? null,
    isDefault: Number(row.isDefault) === 1,
    status: row.status,
    remark: row.remark ?? '',
  })
  setLines(
    (row.lines ?? []).map((line) => ({
      materialId: line.materialId,
      qty: qtyText(line.qty),
      lossRate: qtyText(line.lossRate),
      unitId: line.unitId ?? null,
      warehouseId: line.warehouseId ?? null,
    })),
  )
}

function openCreate(): void {
  Object.assign(form, blankForm())
  clearLines()
  formError.value = ''
  formOpen.value = true
}

function openEdit(): void {
  const row = detail.value
  if (!row) return
  fillForm(row)
  formError.value = ''
  formOpen.value = true
}

/** `V1` → `V2`；`A` → `A-2`。 */
function bumpVersion(current: string): string {
  const text = current.trim() || 'V1'
  const standard = /^V(\d+)$/i.exec(text)
  if (standard && standard[1]) return `V${Number(standard[1]) + 1}`
  const tail = /(\d+)$/.exec(text)
  if (tail && tail[1]) return `${text.slice(0, tail.index)}${Number(tail[1]) + 1}`
  return `${text}-2`
}

/** 复制当前配方为新版本：编码加版本后缀、取消默认标记、明细原样带过去。 */
function copyAsVersion(): void {
  const row = detail.value
  if (!row) return
  fillForm(row)
  const version = bumpVersion(row.versionNo ?? 'V1')
  form.id = null
  form.versionNo = version
  form.code = `${row.code}-${version}`
  form.isDefault = false
  formError.value = ''
  formOpen.value = true
}

/** 选中成品后，编码留空时按「成品编码-版本」自动补一个，省一次手敲。 */
function onProductChange(): void {
  if (form.code.trim()) return
  const product = productOptions.value.find((item) => item.id === form.productId)
  if (!product) return
  form.code = `${product.code ?? product.label}-${form.versionNo}`
}

function validate(): string {
  if (form.productId === null) return '请选择成品'
  if (!form.code.trim()) return '请填写配方编码'
  if (!Number.isFinite(num(form.baseQty)) || num(form.baseQty) <= 0) return '基准数量必须大于 0'
  const lines = draftLines.value
  if (lines.length === 0) return '至少要有一行用料'
  const seen = new Set<number>()
  for (const [index, line] of lines.entries()) {
    if (line.materialId === null) return `第 ${index + 1} 行未选择子件`
    if (num(line.qty) <= 0) return `第 ${index + 1} 行用量必须大于 0`
    if (num(line.lossRate) < 0) return `第 ${index + 1} 行损耗率不能为负`
    if (seen.has(line.materialId)) return `第 ${index + 1} 行子件重复`
    seen.add(line.materialId)
  }
  return ''
}

function toPayload(): BomPayload {
  return {
    code: form.code.trim(),
    productId: Number(form.productId),
    versionNo: form.versionNo.trim() || 'V1',
    baseQty: q4(form.baseQty),
    unitId: form.unitId,
    isDefault: form.isDefault,
    status: form.status,
    remark: optionalText(form.remark),
    lines: draftLines.value.map((line) => ({
      materialId: Number(line.materialId),
      qty: q4(line.qty),
      lossRate: q4(line.lossRate),
      unitId: line.unitId,
      warehouseId: line.warehouseId,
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
      const created = await bomApi.create(payload)
      formOpen.value = false
      // 先落选中项再刷新列表，避免 watch 把选中项切回列表第一条
      selectedId.value = created.id
      detail.value = created
      toast.success(`配方「${created.code}」已创建`)
      await reload()
    } else {
      const updated = await bomApi.update(form.id, payload)
      formOpen.value = false
      detail.value = updated
      toast.success(`配方「${updated.code}」已更新`)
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
    detail.value = await bomApi.update(row.id, { isDefault: true })
    toast.success(`「${row.code}」已设为成品 ${row.productName ?? ''} 的默认配方`)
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
    await bomApi.remove(row.id)
    delOpen.value = false
    detail.value = null
    selectedId.value = null
    toast.success(`配方「${row.code}」已删除`)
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
    page-id="BAS-03"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">物料清单</span>
      <span class="cfg-muted">
        共 {{ total }} 个配方 · 左栏选配方，右栏看用料 · 删除前后端会检查是否被生产工单引用
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建配方</CfgButton>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
    </template>

    <!-- 左栏：筛选 + 列表 -->
    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          配方列表
          <span class="cfg-muted">共 {{ total }} 条</span>
        </div>
        <div class="cfg-panel__body" style="padding-bottom: 0">
          <div class="cfg-stack">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              placeholder="配方编码 / 成品名称，回车查询"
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
              <span class="bas-rail__name">{{ row.productName ?? '未命名成品' }}</span>
              <BasFlag :on="Number(row.isDefault) === 1" on-label="默认" />
            </span>
            <span class="bas-rail__meta">
              <span class="bas-code">{{ row.code }}</span>
              <span>{{ row.versionNo ?? 'V1' }}</span>
              <span>{{ row.lineCount ?? 0 }} 行</span>
              <span>{{ STATUS_LABELS[row.status] ?? row.status }}</span>
            </span>
          </button>
          <p v-if="rows.length === 0" class="bas-rail__empty">
            没有符合条件的配方
          </p>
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
        <p class="bas-empty__title">正在加载配方详情…</p>
      </div>

      <div v-else-if="!detail" class="cfg-panel">
        <div class="cfg-panel__body">
          <BasEmptyHint
            icon="layers"
            title="还没有选中配方"
            hint="在左栏点一条配方查看用料明细；没有数据时点右上角「新建配方」。"
          />
        </div>
      </div>

      <template v-else>
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            配方详情
            <span class="cfg-muted">{{ detail.code }} · {{ detail.versionNo ?? 'V1' }}</span>
          </div>
          <div class="cfg-panel__body">
            <div class="bas-detail">
              <div class="bas-detail__bar">
                <div class="bas-detail__title">
                  <h3>{{ detail.productName ?? '未命名成品' }}</h3>
                  <span class="bas-code">{{ detail.productCode ?? '—' }}</span>
                  <BasFlag :on="Number(detail.isDefault) === 1" on-label="默认配方" />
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
                  <span class="cfg-kv__label">规格</span>
                  <span class="cfg-kv__value">{{ detail.productSpec ?? '—' }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">基准数量</span>
                  <span class="cfg-kv__value">
                    {{ qtyText(detail.baseQty) }} {{ detail.unitName ?? '' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">用料行</span>
                  <span class="cfg-kv__value">{{ detail.lineCount ?? detailLines.length }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">实际用量合计</span>
                  <span class="cfg-kv__value">{{ qtyText(sumActual) }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">备注</span>
                  <span class="cfg-kv__value">{{ detail.remark || '—' }}</span>
                </div>
              </div>
            </div>
          </div>

          <div class="cfg-panel__body" style="padding-top: 0">
            <BasLineGrid
              title="用料明细"
              :columns="detailColumns"
              :rows="detailLines"
              empty-text="这个配方还没有用料行，点「编辑」补充"
              testid="bas-bom-lines"
            >
              <template #cell="{ row, column }">
                <template v-if="column.key === 'lossRate'">{{ pctText(row.lossRate) }}</template>
                <template v-else-if="column.key === 'qty'">{{ qtyText(row.qty) }}</template>
                <template v-else-if="column.key === 'actualQty'">{{ qtyText(row.actualQty) }}</template>
                <template v-else>{{ cellText(row, column.key) }}</template>
              </template>
              <template #foot>
                <tr>
                  <td colspan="4" class="is-right">合计</td>
                  <td class="is-right">{{ qtyText(sumQty) }}</td>
                  <td />
                  <td class="is-right">{{ qtyText(sumActual) }}</td>
                  <td colspan="2" />
                </tr>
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
      <CfgField label="成品" required hint="BOM 服务的对象">
        <select v-model="form.productId" class="cfg-select" @change="onProductChange">
          <option :value="null">请选择成品</option>
          <option v-for="item in productOptions" :key="item.id" :value="item.id">
            {{ item.code }} {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="配方编码" required hint="同一租户内唯一">
        <input v-model="form.code" class="cfg-input" placeholder="BOM-P101-V1" maxlength="64" />
      </CfgField>
      <CfgField label="版本号" hint="复制新版本时按 V1 → V2 递增">
        <input v-model="form.versionNo" class="cfg-input" placeholder="V1" maxlength="32" />
      </CfgField>
      <CfgField label="基准数量" required hint="配方对应多少成品单位">
        <input v-model="form.baseQty" class="cfg-input" type="number" min="0" step="0.0001" />
      </CfgField>
      <CfgField label="单位" hint="留空则跟随成品主单位">
        <select v-model="form.unitId" class="cfg-select">
          <option :value="null">跟随成品</option>
          <option v-for="item in unitOptions" :key="item.id" :value="item.id">
            {{ item.label }}（{{ item.code }}）
          </option>
        </select>
      </CfgField>
      <CfgField label="状态">
        <select v-model="form.status" class="cfg-select">
          <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="默认配方" hint="同一成品只应有一个默认配方">
        <label class="cfg-check">
          <input v-model="form.isDefault" type="checkbox" />
          <span>设为该成品的默认配方</span>
        </label>
      </CfgField>
      <CfgField label="备注">
        <input v-model="form.remark" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
    </div>

    <p v-if="optionError" class="cfg-muted" style="margin-top: 12px">{{ optionError }}</p>

    <div style="margin-top: 16px">
      <BasLineGrid
        title="用料明细"
        :columns="editColumns"
        :rows="draftLines"
        editable
        movable
        add-label="添加子件"
        :max-height="300"
        empty-text="还没有子件，点右上角「添加子件」"
        testid="bas-bom-edit-lines"
        @add="addLine()"
        @remove="removeLine($event)"
        @move="(index, delta) => moveLine(index, delta)"
      >
        <template #cell="{ row, column }">
          <template v-if="column.key === 'materialId'">
            <select v-model="row.materialId" class="cfg-select">
              <option :value="null">请选择子件</option>
              <option v-for="item in productOptions" :key="item.id" :value="item.id">
                {{ item.code }} {{ item.label }}
              </option>
            </select>
          </template>
          <template v-else-if="column.key === 'qty'">
            <input v-model="row.qty" class="cfg-input" type="number" min="0" step="0.0001" />
          </template>
          <template v-else-if="column.key === 'lossRate'">
            <input v-model="row.lossRate" class="cfg-input" type="number" min="0" step="0.0001" />
          </template>
          <template v-else-if="column.key === 'unitId'">
            <select v-model="row.unitId" class="cfg-select">
              <option :value="null">跟随子件</option>
              <option v-for="item in unitOptions" :key="item.id" :value="item.id">
                {{ item.label }}
              </option>
            </select>
          </template>
          <template v-else-if="column.key === 'warehouseId'">
            <select v-model="row.warehouseId" class="cfg-select">
              <option :value="null">不限</option>
              <option v-for="item in warehouseOptions" :key="item.id" :value="item.id">
                {{ item.label }}
              </option>
            </select>
          </template>
        </template>
      </BasLineGrid>
      <p class="cfg-muted" style="margin-top: 8px">
        实际用量 = 用量 ×（1 + 损耗率），由后端算好后回显；损耗率填比例，0.02 表示 2%。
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
    :title="detail ? `删除配方 · ${detail.code}` : '删除配方'"
    :width="480"
    show-footer
    :loading="delSaving"
    @close="delOpen = false"
  >
    <p class="cfg-muted">
      删除后配方及其用料行会一起失效。若该配方已被生产工单引用，后端会拒绝删除并返回引用数。
    </p>
    <table v-if="detail" class="cfg-table" style="margin-top: 12px">
      <tbody>
        <tr>
          <th style="width: 120px">配方编码</th>
          <td>{{ detail.code }}</td>
        </tr>
        <tr>
          <th>成品</th>
          <td>{{ detail.productCode }} {{ detail.productName }}</td>
        </tr>
        <tr>
          <th>用料行</th>
          <td>{{ detail.lineCount ?? detailLines.length }} 行</td>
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
