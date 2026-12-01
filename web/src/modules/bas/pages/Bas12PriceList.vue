<script setup lang="ts">
/**
 * BAS-12 客户价目表 —— 双栏常驻工作台。
 *
 * 左栏是价目表（销售 / 采购两种类型），右栏是选中表的阶梯价明细。一张价目表
 * 由「表头（编码、名称、适用对象、有效期）+ 若干条阶梯行（成品、起订量、单价、
 * 折扣率）」组成，所以编辑走 640px 抽屉，表头和明细一起改。
 *
 * 两个容易踩的点：
 * 1. `type` 决定 `partnerId` 指向客户还是供应商，切换类型时要把已选对象清掉，
 *    否则会存进一个跨类型的脏外键；后端不校验这层关系，只能前端拦住。
 * 2. `discount` 是**折扣率**（0.1 = 让价 10%），不是折扣价；折后价由
 *    `price × (1 - discount)` 现算，前端只做展示，后端会再算一遍落库。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { emptyPage } from '@/services/masterApi'
import { masterOptions, priceListApi } from '@/services/masterDataApi'
import type {
  MasterOption,
  PageData,
  PriceListLineRow,
  PriceListPayload,
  PriceListRow,
} from '@/services/masterDataTypes'
import { STATUS_LABELS, STATUS_OPTIONS } from '@/services/masterDataTypes'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

import BasEmptyHint from '../components/BasEmptyHint.vue'
import BasLineGrid from '../components/BasLineGrid.vue'
import BasStats from '../components/BasStats.vue'
import BasStatusTag from '../components/BasStatusTag.vue'
import { useLineEditor } from '../composables/useLineEditor'
import { cellText, dateOnly, num, optionalText, pctText, q4, qtyText } from '../format'
import type { BasLineColumn, BasStatItem } from '../types'

const toast = useToast()

const TYPE_LABELS: Record<string, string> = {
  SALES: '销售价目表',
  PURCHASE: '采购价目表',
}

function typeText(type: string): string {
  return TYPE_LABELS[type] ?? type
}

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', type: '' })
const page = ref(1)
const PAGE_SIZE = 50

const {
  data: pageData,
  loading,
  error,
  reload,
} = useAsyncData<PageData<PriceListRow>>(
  () =>
    priceListApi.list({
      page: page.value,
      pageSize: PAGE_SIZE,
      keyword: filters.keyword.trim(),
      status: filters.status,
      type: filters.type,
    }),
  emptyPage<PriceListRow>(PAGE_SIZE),
)

const rows = computed(() => pageData.value.list)
const total = computed(() => pageData.value.total)
const truncated = computed(() => total.value > rows.value.length)

const stats = computed<BasStatItem[]>(() => {
  const list = rows.value
  return [
    { key: 'total', label: '价目表数', value: total.value, unit: '张', icon: 'tag', tone: 'brand' },
    {
      key: 'sales',
      label: '销售价目表',
      value: list.filter((row) => row.type === 'SALES').length,
      unit: '张',
      icon: 'truck',
    },
    {
      key: 'purchase',
      label: '采购价目表',
      value: list.filter((row) => row.type === 'PURCHASE').length,
      unit: '张',
      icon: 'inbox',
    },
    {
      key: 'lines',
      label: '价格行',
      value: list.reduce((acc, row) => acc + Number(row.lineCount ?? 0), 0),
      unit: '行',
      icon: 'hash',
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
  filters.type = ''
  page.value = 1
  void reload()
}

/* ------------------------------------------------------------------ 详情 */
const selectedId = ref<number | null>(null)
const detail = ref<PriceListRow | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const detailLines = computed<PriceListLineRow[]>(() => detail.value?.lines ?? [])

const detailColumns: BasLineColumn[] = [
  { key: 'productCode', label: '成品编码', width: 110 },
  { key: 'productName', label: '成品名称', width: 156 },
  { key: 'productSpec', label: '规格', width: 120 },
  { key: 'minQty', label: '起订量', width: 92, align: 'right' },
  { key: 'price', label: '单价', width: 92, align: 'right' },
  { key: 'discount', label: '折扣率', width: 84, align: 'right' },
  { key: 'discountPrice', label: '折后价', width: 92, align: 'right' },
  { key: 'unitName', label: '单位', width: 64 },
]

const sumLines = computed(() => detailLines.value.length)

async function loadDetail(id: number): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await priceListApi.detail(id)
  } catch (err) {
    detail.value = null
    detailError.value = errorMessage(err)
  } finally {
    detailLoading.value = false
  }
}

function select(row: PriceListRow): void {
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
const customerOptions = ref<MasterOption[]>([])
const supplierOptions = ref<MasterOption[]>([])
const optionError = ref('')

const partnerOptions = computed(() =>
  form.type === 'PURCHASE' ? supplierOptions.value : customerOptions.value,
)
const partnerLabel = computed(() => (form.type === 'PURCHASE' ? '供应商' : '客户'))

async function loadOptions(): Promise<void> {
  optionError.value = ''
  const [products, customers, suppliers] = await Promise.allSettled([
    masterOptions('product', '', 300),
    masterOptions('customer', '', 300),
    masterOptions('supplier', '', 300),
  ])
  if (products.status === 'fulfilled') productOptions.value = products.value
  if (customers.status === 'fulfilled') customerOptions.value = customers.value
  if (suppliers.status === 'fulfilled') supplierOptions.value = suppliers.value
  if (products.status === 'rejected') {
    optionError.value = '成品下拉加载失败，请点「刷新」重试'
  }
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
interface PriceLineDraft {
  productId: number | null
  /** 输入框保持字符串，保存时再转数字，避免空串 → NaN */
  minQty: string
  price: string
  discount: string
}

interface PriceListForm {
  id: number | null
  code: string
  name: string
  type: string
  partnerId: number | null
  currency: string
  effectiveFrom: string
  effectiveTo: string
  status: string
  remark: string
}

function blankForm(): PriceListForm {
  return {
    id: null,
    code: '',
    name: '',
    type: 'SALES',
    partnerId: null,
    currency: 'CNY',
    effectiveFrom: '',
    effectiveTo: '',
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
} = useLineEditor<PriceLineDraft>(() => ({
  productId: null,
  minQty: '1',
  price: '0',
  discount: '0',
}))

const editColumns: BasLineColumn[] = [
  { key: 'productId', label: '成品', width: 220 },
  { key: 'minQty', label: '起订量', width: 96, align: 'right' },
  { key: 'price', label: '单价', width: 100, align: 'right' },
  { key: 'discount', label: '折扣率', width: 100, align: 'right' },
  { key: 'discountPrice', label: '折后价', width: 100, align: 'right' },
]

const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const form = reactive<PriceListForm>(blankForm())

const isEdit = computed(() => form.id !== null)
const formTitle = computed(() =>
  isEdit.value ? `编辑价目表 · ${form.code}` : '新建价目表',
)

function draftPrice(row: unknown): string {
  const line = row as PriceLineDraft
  const price = num(line.price)
  const discount = num(line.discount)
  if (!Number.isFinite(price)) return '—'
  return qtyText(q4(price * (1 - (Number.isFinite(discount) ? discount : 0))))
}

/** 日期字段后端返回的是 ISO 时间串，`<input type="date">` 只吃前 10 位。 */
function dateInput(value?: string | null): string {
  if (!value) return ''
  return value.slice(0, 10)
}

function fillForm(row: PriceListRow): void {
  Object.assign(form, {
    id: row.id,
    code: row.code,
    name: row.name,
    type: row.type || 'SALES',
    partnerId: row.partnerId ?? null,
    currency: row.currency || 'CNY',
    effectiveFrom: dateInput(row.effectiveFrom),
    effectiveTo: dateInput(row.effectiveTo),
    status: row.status,
    remark: row.remark ?? '',
  })
  setLines(
    (row.lines ?? []).map((line) => ({
      productId: line.productId,
      minQty: qtyText(line.minQty),
      price: qtyText(line.price),
      discount: qtyText(line.discount),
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

/** 切换销售 / 采购时清掉适用对象，避免存进跨类型的脏外键。 */
function onTypeChange(): void {
  form.partnerId = null
}

function validate(): string {
  if (!form.code.trim()) return '请填写价目表编码'
  if (!form.name.trim()) return '请填写价目表名称'
  if (form.effectiveFrom && form.effectiveTo && form.effectiveFrom > form.effectiveTo) {
    return '生效结束日期不能早于开始日期'
  }
  const lines = draftLines.value
  if (lines.length === 0) return '至少要有一行价格'
  const seen = new Set<string>()
  for (const [index, line] of lines.entries()) {
    if (line.productId === null) return `第 ${index + 1} 行未选择成品`
    if (!Number.isFinite(num(line.price)) || num(line.price) < 0) {
      return `第 ${index + 1} 行单价不能为负`
    }
    if (num(line.minQty) < 0) return `第 ${index + 1} 行起订量不能为负`
    const discount = num(line.discount)
    if (discount < 0 || discount > 1) return `第 ${index + 1} 行折扣率应在 0 ~ 1 之间`
    const key = `${line.productId}@${q4(line.minQty)}`
    if (seen.has(key)) return `第 ${index + 1} 行同一成品的起订量重复`
    seen.add(key)
  }
  return ''
}

function toPayload(): PriceListPayload {
  return {
    code: form.code.trim(),
    name: form.name.trim(),
    type: form.type,
    partnerId: form.partnerId,
    currency: form.currency.trim() || 'CNY',
    effectiveFrom: form.effectiveFrom || null,
    effectiveTo: form.effectiveTo || null,
    status: form.status,
    remark: optionalText(form.remark),
    lines: draftLines.value.map((line) => ({
      productId: Number(line.productId),
      minQty: q4(line.minQty),
      price: q4(line.price),
      discount: q4(line.discount),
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
      const created = await priceListApi.create(payload)
      formOpen.value = false
      selectedId.value = created.id
      detail.value = created
      toast.success(`价目表「${created.code}」已创建`)
      await reload()
    } else {
      const updated = await priceListApi.update(form.id, payload)
      formOpen.value = false
      detail.value = updated
      toast.success(`价目表「${updated.code}」已更新`)
      await reload()
    }
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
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
    await priceListApi.remove(row.id)
    delOpen.value = false
    detail.value = null
    selectedId.value = null
    toast.success(`价目表「${row.code}」已删除`)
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
    page-id="BAS-12"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">客户价目表</span>
      <span class="cfg-muted">
        共 {{ total }} 张 · 阶梯价按起订量从低到高取第一条命中 · 销售价目表选客户，采购价目表选供应商
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建价目表</CfgButton>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
    </template>

    <!-- 左栏：筛选 + 列表 -->
    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          价目表
          <span class="cfg-muted">共 {{ total }} 条</span>
        </div>
        <div class="cfg-panel__body" style="padding-bottom: 0">
          <div class="cfg-stack">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              placeholder="编码 / 名称 / 客户，回车查询"
              @keyup.enter="applyFilters"
            />
            <div class="cfg-row">
              <select v-model="filters.type" class="cfg-select" @change="applyFilters">
                <option value="">全部类型</option>
                <option value="SALES">销售价目表</option>
                <option value="PURCHASE">采购价目表</option>
              </select>
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </div>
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
              <span class="bas-chip">{{ typeText(row.type) }}</span>
            </span>
            <span class="bas-rail__meta">
              <span class="bas-code">{{ row.code }}</span>
              <span>{{ row.partnerName ?? '不限对象' }}</span>
              <span>{{ row.lineCount ?? 0 }} 行</span>
              <span>{{ STATUS_LABELS[row.status] ?? row.status }}</span>
            </span>
          </button>
          <p v-if="rows.length === 0" class="bas-rail__empty">没有符合条件的价目表</p>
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
        <p class="bas-empty__title">正在加载价目表详情…</p>
      </div>

      <div v-else-if="!detail" class="cfg-panel">
        <div class="cfg-panel__body">
          <BasEmptyHint
            icon="tag"
            title="还没有选中价目表"
            hint="在左栏点一张价目表查看阶梯价；没有数据时点右上角「新建价目表」。"
          />
        </div>
      </div>

      <template v-else>
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            价目表详情
            <span class="cfg-muted">{{ detail.code }}</span>
          </div>
          <div class="cfg-panel__body">
            <div class="bas-detail">
              <div class="bas-detail__bar">
                <div class="bas-detail__title">
                  <h3>{{ detail.name }}</h3>
                  <span class="bas-chip">{{ typeText(detail.type) }}</span>
                  <BasStatusTag :status="detail.status" />
                </div>
                <div class="bas-detail__actions">
                  <CfgButton icon="edit" @click="openEdit">编辑</CfgButton>
                  <CfgButton icon="trash" @click="openDelete">删除</CfgButton>
                </div>
              </div>

              <div class="bas-detail__grid">
                <div class="cfg-kv">
                  <span class="cfg-kv__label">适用对象</span>
                  <span class="cfg-kv__value">
                    {{ detail.partnerCode ?? '—' }} {{ detail.partnerName ?? '' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">币种</span>
                  <span class="cfg-kv__value">{{ detail.currency || 'CNY' }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">生效区间</span>
                  <span class="cfg-kv__value">
                    {{ detail.effectiveFrom ? dateOnly(detail.effectiveFrom) : '不限' }} ~
                    {{ detail.effectiveTo ? dateOnly(detail.effectiveTo) : '不限' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">价格行</span>
                  <span class="cfg-kv__value">{{ detail.lineCount ?? sumLines }}</span>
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
              title="阶梯价明细"
              :columns="detailColumns"
              :rows="detailLines"
              empty-text="这张价目表还没有价格行，点「编辑」补充"
              testid="bas-pricelist-lines"
            >
              <template #cell="{ row, column }">
                <template v-if="column.key === 'minQty'">{{ qtyText(row.minQty) }}</template>
                <template v-else-if="column.key === 'price'">{{ qtyText(row.price) }}</template>
                <template v-else-if="column.key === 'discount'">{{ pctText(row.discount) }}</template>
                <template v-else-if="column.key === 'discountPrice'">{{ qtyText(row.discountPrice) }}</template>
                <template v-else>{{ cellText(row, column.key) }}</template>
              </template>
            </BasLineGrid>
            <p class="cfg-muted" style="margin-top: 8px">
              折扣率填比例：0.1 表示让价 10%；折后价 = 单价 ×（1 − 折扣率），由后端回写。
            </p>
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
      <CfgField label="价目表编码" required hint="同一租户内唯一，如 PL-C001">
        <input v-model="form.code" class="cfg-input" placeholder="PL-C001" maxlength="64" />
      </CfgField>
      <CfgField label="价目表名称" required>
        <input v-model="form.name" class="cfg-input" placeholder="华东机械 2026 年供货价" maxlength="100" />
      </CfgField>
      <CfgField label="类型" required hint="决定适用对象是客户还是供应商">
        <select v-model="form.type" class="cfg-select" @change="onTypeChange">
          <option value="SALES">销售价目表</option>
          <option value="PURCHASE">采购价目表</option>
        </select>
      </CfgField>
      <CfgField :label="partnerLabel" hint="留空表示通用价目表">
        <select v-model="form.partnerId" class="cfg-select">
          <option :value="null">不指定（通用）</option>
          <option v-for="item in partnerOptions" :key="item.id" :value="item.id">
            {{ item.code }} {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="币种" hint="默认 CNY">
        <input v-model="form.currency" class="cfg-input" placeholder="CNY" maxlength="8" />
      </CfgField>
      <CfgField label="状态">
        <select v-model="form.status" class="cfg-select">
          <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="生效开始" hint="留空表示立即生效">
        <input v-model="form.effectiveFrom" class="cfg-input" type="date" />
      </CfgField>
      <CfgField label="生效结束" hint="留空表示长期有效">
        <input v-model="form.effectiveTo" class="cfg-input" type="date" />
      </CfgField>
      <CfgField label="备注" class="bas-field--full">
        <input v-model="form.remark" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
    </div>

    <p v-if="optionError" class="cfg-muted" style="margin-top: 12px">{{ optionError }}</p>

    <div style="margin-top: 16px">
      <BasLineGrid
        title="阶梯价明细"
        :columns="editColumns"
        :rows="draftLines"
        editable
        movable
        add-label="添加价格行"
        :max-height="300"
        empty-text="还没有价格行，点右上角「添加价格行」"
        testid="bas-pricelist-edit-lines"
        @add="addLine()"
        @remove="removeLine($event)"
        @move="(index, delta) => moveLine(index, delta)"
      >
        <template #cell="{ row, column }">
          <template v-if="column.key === 'productId'">
            <select v-model="row.productId" class="cfg-select">
              <option :value="null">请选择成品</option>
              <option v-for="item in productOptions" :key="item.id" :value="item.id">
                {{ item.code }} {{ item.label }}
              </option>
            </select>
          </template>
          <template v-else-if="column.key === 'minQty'">
            <input v-model="row.minQty" class="cfg-input" type="number" min="0" step="0.0001" />
          </template>
          <template v-else-if="column.key === 'price'">
            <input v-model="row.price" class="cfg-input" type="number" min="0" step="0.01" />
          </template>
          <template v-else-if="column.key === 'discount'">
            <input v-model="row.discount" class="cfg-input" type="number" min="0" max="1" step="0.01" />
          </template>
          <template v-else-if="column.key === 'discountPrice'">
            <span class="cfg-muted">{{ draftPrice(row) }}</span>
          </template>
        </template>
      </BasLineGrid>
      <p class="cfg-muted" style="margin-top: 8px">
        同一成品的起订量不要重复；折扣率填 0 ~ 1 之间的小数。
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
    :title="detail ? `删除价目表 · ${detail.code}` : '删除价目表'"
    :width="480"
    show-footer
    :loading="delSaving"
    @close="delOpen = false"
  >
    <p class="cfg-muted">
      删除后价目表及其价格行会一起失效。若已被销售 / 采购订单引用，后端会拒绝删除并返回引用数。
    </p>
    <table v-if="detail" class="cfg-table" style="margin-top: 12px">
      <tbody>
        <tr>
          <th style="width: 120px">价目表编码</th>
          <td>{{ detail.code }}</td>
        </tr>
        <tr>
          <th>名称</th>
          <td>{{ detail.name }}</td>
        </tr>
        <tr>
          <th>价格行</th>
          <td>{{ detail.lineCount ?? sumLines }} 行</td>
        </tr>
      </tbody>
    </table>
    <p v-if="delError" class="cfg-danger" style="margin-top: 12px">{{ delError }}</p>

    <template #footer>
      <CfgButton :disabled="delSaving" @click="delOpen = false">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="delSaving" @click="confirmDelete">
        确认删除
      </CfgButton>
    </template>
  </AppDrawer>
</template>
