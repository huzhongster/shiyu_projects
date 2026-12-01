<script setup lang="ts">
/**
 * BAS-02 产品单位配置（F-PLT-002）
 *
 * 接口：
 * - `GET /products`              分页产品列表（左侧选择器）
 * - `GET /products/{id}/units`   已配置的换算表
 * - `PUT /products/{id}/units`   整表替换（body `{rows:[{unitId,rate,isBase,isDefaultInput,seq,status}]}`）
 *
 * 约束：
 * - 主单位由产品档案的 `unitId` 决定，这里**只读**且换算率恒为 1；
 * - 辅助单位必须与主单位同 `dimension`（跨类别后端返回 40001，前端先过滤掉）；
 * - 只能有一个「默认录入单位」；保存时后端还会校验唯一单位 / 唯一主单位（40014）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppPagination from '@/components/ui/AppPagination.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import CustomFieldSection from '@/components/dynamic/CustomFieldSection.vue'
import { useToast } from '@/composables/useToast'
import { DIMENSION_LABELS, emptyPage, masterApi, toNumber } from '@/services/masterApi'
import type { PageData, ProductPayload, ProductRow, UnitRow } from '@/services/masterApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

const toast = useToast()

/* ------------------------------------------------------------------ 产品列表 */
const filters = reactive({ keyword: '' })
const page = ref(1)
const pageSize = ref(10)

const {
  data: productsData,
  loading: productsLoading,
  error: productsError,
  reload: reloadProducts,
} = useAsyncData<PageData<ProductRow>>(
  () => masterApi.products({
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword.trim(),
  }),
  emptyPage<ProductRow>(10),
)

const products = computed(() => productsData.value.list)

/* ------------------------------------------------------------------ 单位目录 */
const catalog = ref<UnitRow[]>([])
const catalogLoading = ref(false)
const unitError = ref('')

async function loadCatalog(): Promise<void> {
  catalogLoading.value = true
  try {
    const data = await masterApi.units({ page: 1, pageSize: 200, status: 'ACTIVE' })
    catalog.value = data.list
  } catch (err) {
    unitError.value = errorMessage(err)
    catalog.value = []
  } finally {
    catalogLoading.value = false
  }
}

/* ------------------------------------------------------------------ 当前产品 */
const current = ref<ProductRow | null>(null)
const draft = ref<DraftRow[]>([])
const unitsLoading = ref(false)
const savingUnits = ref(false)
let draftSeq = 0

interface DraftRow {
  key: string
  unitId: number | null
  rate: string
  isBase: boolean
  isDefaultInput: boolean
  status: string
}

function newKey(): string {
  draftSeq += 1
  return `d${draftSeq}`
}

const baseUnitId = computed(() => current.value?.unitId ?? null)
const baseUnit = computed(() => catalog.value.find((unit) => unit.id === baseUnitId.value) ?? null)
const baseDimension = computed(() => baseUnit.value?.dimension ?? '')
const baseName = computed(() => baseUnit.value?.name ?? current.value?.unitName ?? '主单位')

function unitOf(id: number | null): UnitRow | null {
  if (id === null) return null
  return catalog.value.find((unit) => unit.id === id) ?? null
}

function unitLabel(id: number | null): string {
  const unit = unitOf(id)
  return unit ? `${unit.name}（${unit.code}）` : '未选择'
}

function ratioOf(row: DraftRow): string {
  const unit = unitOf(row.unitId)
  if (!unit) return '—'
  if (row.isBase) return `1 ${unit.name} = 基准单位`
  const rate = Number(row.rate)
  return `1 ${unit.name} = ${Number.isFinite(rate) ? rate : 0} ${baseName.value}`
}

/** 可选项：同类别 + 未被其它行占用 + 不含主单位本身。 */
function rowOptions(row: DraftRow): UnitRow[] {
  const used = new Set(
    draft.value
      .filter((item) => item.key !== row.key && item.unitId !== null)
      .map((item) => item.unitId as number),
  )
  return catalog.value.filter((unit) => {
    if (unit.dimension !== baseDimension.value) return false
    if (used.has(unit.id)) return false
    if (!row.isBase && unit.id === baseUnitId.value) return false
    return true
  })
}

function toDraft(row: {
  unitId: number
  rate: number
  isBase: boolean
  isDefaultInput: boolean
  status: string
}): DraftRow {
  return {
    key: newKey(),
    unitId: toNumber(row.unitId),
    rate: String(toNumber(row.rate)),
    isBase: Boolean(row.isBase),
    isDefaultInput: Boolean(row.isDefaultInput),
    status: row.status || 'ACTIVE',
  }
}

async function selectProduct(product: ProductRow): Promise<void> {
  // 用对象身份而非 id 短路：列表刷新后同一 id 也会是新对象，需要重新装载单位表与
  // 扩展信息；真正重复点击同一行时传进来的仍是同一个对象，短路依然生效。
  if (current.value === product) return
  current.value = product
  draft.value = []
  unitError.value = ''
  unitsLoading.value = true
  try {
    const rows = await masterApi.productUnits(product.id)
    const drafts = rows.map(toDraft)
    // 兜底：后端迁移已为每个产品补了主单位行，这里仍保证表里恒有一个主单位
    if (product.unitId !== null && !drafts.some((row) => row.isBase)) {
      drafts.unshift({
        key: newKey(),
        unitId: product.unitId,
        rate: '1',
        isBase: true,
        isDefaultInput: drafts.every((row) => !row.isDefaultInput),
        status: 'ACTIVE',
      })
    }
    if (drafts.length > 0 && !drafts.some((row) => row.isDefaultInput)) {
      drafts[0]!.isDefaultInput = true
    }
    draft.value = drafts
  } catch (err) {
    unitError.value = errorMessage(err)
  } finally {
    unitsLoading.value = false
  }
}

async function reloadCurrent(): Promise<void> {
  const prev = current.value
  if (!prev) return
  // 必须改用刷新后的列表行：直接复用旧对象会让「产品扩展信息」继续显示保存前的
  // 自定义字段值（selectProduct 里的同 id 短路也会让点击同一行不生效）。
  const fresh = productsData.value.list.find((row) => row.id === prev.id) ?? prev
  current.value = null
  await selectProduct(fresh)
}

/* ------------------------------------------------------------------ 编辑 */
function addRow(): void {
  if (!current.value) return
  draft.value = [
    ...draft.value,
    {
      key: newKey(),
      unitId: null,
      rate: '1',
      isBase: false,
      isDefaultInput: draft.value.every((row) => !row.isDefaultInput),
      status: 'ACTIVE',
    },
  ]
}

function removeRow(index: number): void {
  const row = draft.value[index]
  if (!row || row.isBase) return
  const next = draft.value.filter((_, i) => i !== index)
  if (next.length > 0 && !next.some((item) => item.isDefaultInput)) next[0]!.isDefaultInput = true
  draft.value = next
}

function setDefault(index: number): void {
  draft.value = draft.value.map((row, i) => ({ ...row, isDefaultInput: i === index }))
}

function validateDraft(): string {
  if (draft.value.length === 0) return '至少保留一行主单位'
  if (!draft.value.some((row) => row.isBase)) return '缺少主单位行，请重新选择产品'
  const filled = draft.value.filter((row) => row.unitId !== null)
  const ids = filled.map((row) => row.unitId as number)
  if (new Set(ids).size !== ids.length) return '同一个单位不能配置两行'
  for (const row of filled) {
    const rate = Number(row.rate)
    if (!Number.isFinite(rate) || rate <= 0) {
      return `单位「${unitLabel(row.unitId)}」的换算率必须大于 0`
    }
    if (row.isBase && rate !== 1) return '主单位的换算率恒为 1'
    const unit = unitOf(row.unitId)
    if (unit && unit.dimension !== baseDimension.value) {
      return `「${unit.name}」属于${DIMENSION_LABELS[unit.dimension] ?? unit.dimension}，不能与主单位换算`
    }
  }
  if (!draft.value.some((row) => row.isDefaultInput)) return '请指定一个默认录入单位'
  return ''
}

async function saveUnits(): Promise<void> {
  const product = current.value
  if (!product) return
  const invalid = validateDraft()
  if (invalid) {
    unitError.value = invalid
    return
  }
  savingUnits.value = true
  unitError.value = ''
  const payload = draft.value
    .filter((row) => row.unitId !== null)
    .map((row, index) => ({
      unitId: row.unitId as number,
      rate: Number(row.rate),
      isBase: row.isBase,
      isDefaultInput: row.isDefaultInput,
      seq: index + 1,
      status: row.status,
    }))
  try {
    await masterApi.saveProductUnits(product.id, payload)
    toast.success(`「${product.name}」的单位换算表已保存（${payload.length} 行）`)
    await reloadProducts()
    await reloadCurrent()
  } catch (err) {
    unitError.value = errorMessage(err)
  } finally {
    savingUnits.value = false
  }
}

/* ------------------------------------------------------------------ 产品档案 */
const formOpen = ref(false)
const formSaving = ref(false)
const formError = ref('')
const form = reactive({
  id: null as number | null,
  code: '',
  name: '',
  spec: '',
  category: '',
  unitId: null as number | null,
  shelfLifeDays: '' as string | number,
  expiryWarningDays: '' as string | number,
  status: 'ACTIVE',
  version: undefined as number | undefined,
  customFields: {} as Record<string, unknown>,
})

function openForm(product: ProductRow | null): void {
  formError.value = ''
  form.id = product?.id ?? null
  form.code = product?.code ?? ''
  form.name = product?.name ?? ''
  form.spec = product?.spec ?? ''
  form.category = product?.category ?? ''
  form.unitId = product?.unitId ?? catalog.value[0]?.id ?? null
  form.shelfLifeDays = product?.shelfLifeDays ? String(product.shelfLifeDays) : ''
  form.expiryWarningDays =
    product?.expiryWarningDays === null || product?.expiryWarningDays === undefined
      ? ''
      : String(product.expiryWarningDays)
  form.status = product?.status ?? 'ACTIVE'
  form.version = product?.version
  form.customFields = { ...(product?.customFields ?? {}) }
  formOpen.value = true
}

async function saveForm(): Promise<void> {
  formError.value = ''
  if (!form.name.trim()) {
    formError.value = '请填写产品名称'
    return
  }
  if (!form.id && !form.code.trim()) {
    formError.value = '请填写产品编码'
    return
  }
  const shelf = form.shelfLifeDays === '' ? null : Number(form.shelfLifeDays)
  const warn = form.expiryWarningDays === '' ? null : Number(form.expiryWarningDays)
  if (shelf !== null && (!Number.isFinite(shelf) || shelf < 0)) {
    formError.value = '保质期需为不小于 0 的整数天数'
    return
  }
  if (warn !== null && (!Number.isFinite(warn) || warn < 0)) {
    formError.value = '临期预警天数需为不小于 0 的整数天数'
    return
  }
  if (shelf !== null && warn !== null && warn > shelf) {
    formError.value = '临期预警天数不能大于保质期'
    return
  }
  const payload: ProductPayload = {
    name: form.name.trim(),
    spec: form.spec.trim() || null,
    category: form.category.trim() || null,
    unitId: form.unitId,
    status: form.status,
    shelfLifeDays: shelf,
    expiryWarningDays: warn,
    customFields: form.customFields,
  }
  formSaving.value = true
  try {
    if (form.id) {
      payload.version = form.version
      await masterApi.updateProduct(form.id, payload)
      toast.success(`「${payload.name}」档案已保存`)
    } else {
      payload.code = form.code.trim()
      await masterApi.createProduct(payload)
      toast.success(`产品「${payload.name}」已创建`)
    }
    formOpen.value = false
    await reloadProducts()
    if (form.id && current.value?.id === form.id) await reloadCurrent()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    formSaving.value = false
  }
}

/* ------------------------------------------------------------------ 杂项 */
function searchProducts(): void {
  page.value = 1
  void reloadProducts()
}

function reloadAll(): void {
  void reloadProducts()
  void loadCatalog()
}

const headHint = computed(() =>
  current.value
    ? `主单位 ${baseName.value}${baseDimension.value ? ` · 类别 ${DIMENSION_LABELS[baseDimension.value] ?? baseDimension.value}` : ''}`
    : '从左栏选择产品后配置换算关系',
)

onMounted(() => {
  void reloadProducts()
  void loadCatalog()
})
</script>

<template>
  <CfgLayout
    page-id="BAS-02"
    :loading="(productsLoading && products.length === 0) || catalogLoading"
    :error="productsError"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">产品单位配置</span>
      <span class="cfg-muted">{{ headHint }}</span>
    </template>
    <template #head-actions>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton icon="plus" @click="openForm(null)">新建产品</CfgButton>
      <CfgButton icon="edit" :disabled="!current" @click="openForm(current)">编辑档案</CfgButton>
      <CfgButton
        variant="primary"
        icon="plus"
        :disabled="!current"
        @click="addRow"
      >
        新增单位行
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="save"
        :loading="savingUnits"
        :disabled="!current"
        @click="saveUnits"
      >
        保存换算表
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          产品
          <span class="cfg-muted">共 {{ productsData.total }}</span>
        </div>
        <div class="cfg-panel__body">
          <CfgField label="关键字" hint="编码 / 名称 / 规格">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              placeholder="输入后回车"
              @keyup.enter="searchProducts"
            />
          </CfgField>
        </div>
        <div class="bas-product-list">
          <button
            v-for="item in products"
            :key="item.id"
            type="button"
            class="bas-product-item"
            :class="{ 'is-active': current?.id === item.id }"
            @click="selectProduct(item)"
          >
            <span class="bas-product-item__name">{{ item.name }}</span>
            <span class="bas-product-item__meta">
              <span>{{ item.code }}</span>
              <span>主单位 {{ item.unitName || unitLabel(item.unitId) }}</span>
              <span v-if="item.shelfLifeDays">保质期 {{ item.shelfLifeDays }} 天</span>
            </span>
          </button>
          <div v-if="products.length === 0" class="bas-empty-state">没有匹配的产品</div>
        </div>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="productsData.total"
          @change="reloadProducts()"
        />
      </div>
    </template>

    <CustomFieldSection
      v-if="current"
      :model-value="current.customFields ?? {}"
      entity="product"
      title="产品扩展信息"
      :columns="3"
      readonly
    />

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        单位换算表
        <span v-if="current" class="cfg-muted">
          {{ current.name }} · {{ current.code }}
        </span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="!current" class="bas-empty-state">请先在左侧选择一个产品</div>
        <p v-else-if="unitsLoading" class="cfg-muted">正在加载单位换算表…</p>
        <template v-else>
          <p class="bas-hint">
            换算率以<b>主单位</b>为分母：<b>1 卷 = 500 米</b> 时，若主单位是「米」，
            则「卷」的换算率为 <b>500</b>。这里只能选与主单位<b>同类别</b>的单位；
            主单位行由产品档案决定，换算率恒为 1、不可删除。
          </p>

          <div class="cfg-inline" style="margin: 12px 0">
            <span v-if="current.unitMode" class="bas-flag">单位模式 {{ current.unitMode }}</span>
            <span class="cfg-muted">共 {{ draft.length }} 行</span>
            <span v-if="draft.some((row) => row.isDefaultInput)" class="bas-flag bas-flag--muted">
              默认录入：{{ unitLabel(draft.find((row) => row.isDefaultInput)?.unitId ?? null) }}
            </span>
          </div>

          <table class="cfg-table" data-testid="bas-product-units">
            <thead>
              <tr>
                <th style="width: 200px">单位</th>
                <th>换算关系</th>
                <th style="width: 150px">换算率</th>
                <th style="width: 90px">主单位</th>
                <th style="width: 100px">默认录入</th>
                <th style="width: 110px">状态</th>
                <th style="width: 80px">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in draft" :key="row.key" class="bas-unit-row">
                <td>
                  <select v-model="row.unitId" class="cfg-select" :disabled="row.isBase">
                    <option :value="null">请选择单位</option>
                    <option v-for="unit in rowOptions(row)" :key="unit.id" :value="unit.id">
                      {{ unit.name }}（{{ unit.code }}）
                    </option>
                  </select>
                </td>
                <td>{{ ratioOf(row) }}</td>
                <td>
                  <input
                    v-model="row.rate"
                    class="cfg-input"
                    type="number"
                    min="0"
                    step="0.000001"
                    :readonly="row.isBase"
                  />
                </td>
                <td>
                  <span v-if="row.isBase" class="bas-flag">主单位</span>
                  <span v-else class="cfg-muted">—</span>
                </td>
                <td>
                  <input
                    type="radio"
                    name="bas-default-input"
                    :checked="row.isDefaultInput"
                    :aria-label="`把第 ${index + 1} 行设为默认录入单位`"
                    @change="setDefault(index)"
                  />
                </td>
                <td>
                  <select v-model="row.status" class="cfg-select">
                    <option value="ACTIVE">启用</option>
                    <option value="INACTIVE">停用</option>
                  </select>
                </td>
                <td>
                  <button
                    class="cfg-link cfg-link--danger"
                    type="button"
                    :disabled="row.isBase"
                    @click="removeRow(index)"
                  >
                    移除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>

          <p v-if="unitError" class="cfg-danger" style="margin-top: 12px">{{ unitError }}</p>
          <p v-else class="cfg-muted" style="margin-top: 12px">
            保存后立即生效；换率变更会写入 <b>unit_change_log</b>，历史单据仍按
            <b>unit_rate_snapshot</b> 折算，不会被追溯改数。
          </p>
        </template>
      </div>
    </div>

    <AppDrawer
      :open="formOpen"
      :title="form.id ? `产品档案 ${form.code}` : '新建产品'"
      :width="480"
      :loading="formSaving"
      show-footer
      @close="formOpen = false"
    >
      <div class="bas-form">
        <label class="bas-form__row">
          <span>产品编码</span>
          <input
            v-model="form.code"
            class="cfg-input"
            :disabled="!!form.id"
            placeholder="如 SL-MILK-01"
            data-testid="product-form-code"
          />
        </label>
        <label class="bas-form__row">
          <span>产品名称</span>
          <input v-model="form.name" class="cfg-input" data-testid="product-form-name" />
        </label>
        <label class="bas-form__row">
          <span>规格</span>
          <input v-model="form.spec" class="cfg-input" placeholder="选填" />
        </label>
        <label class="bas-form__row">
          <span>类别</span>
          <input
            v-model="form.category"
            class="cfg-input"
            placeholder="如 FINISHED / SFG / RM（选填）"
          />
        </label>
        <label class="bas-form__row">
          <span>主单位</span>
          <select v-model="form.unitId" class="cfg-select" data-testid="product-form-unit">
            <option :value="null">—</option>
            <option v-for="u in catalog" :key="u.id" :value="u.id">
              {{ u.name }}
            </option>
          </select>
        </label>
        <label class="bas-form__row">
          <span>保质期（天）</span>
          <input
            v-model="form.shelfLifeDays"
            class="cfg-input"
            inputmode="numeric"
            placeholder="0 / 留空 = 不做效期管理"
            data-testid="product-form-shelf-life"
          />
        </label>
        <label class="bas-form__row">
          <span>临期预警（天）</span>
          <input
            v-model="form.expiryWarningDays"
            class="cfg-input"
            inputmode="numeric"
            placeholder="留空 = 默认 30 天"
            data-testid="product-form-warning-days"
          />
        </label>
        <label class="bas-form__row">
          <span>状态</span>
          <select v-model="form.status" class="cfg-select">
            <option value="ACTIVE">启用</option>
            <option value="INACTIVE">停用</option>
          </select>
        </label>

        <p class="cfg-muted" style="margin: 4px 0 0">
          保质期用于入库时按生产/到货日推算批次到期日；临期预警天数决定
          <b>库存效期</b> 看板上 NEAR（临期）状态的判定阈值。
        </p>

        <CustomFieldSection
          v-model="form.customFields"
          entity="product"
          title="产品扩展信息"
          :columns="1"
        />

        <p v-if="formError" class="cfg-danger">{{ formError }}</p>
      </div>

      <template #footer>
        <CfgButton @click="formOpen = false">取消</CfgButton>
        <CfgButton icon="save" variant="primary" :loading="formSaving" @click="saveForm">
          保存
        </CfgButton>
      </template>
    </AppDrawer>
  </CfgLayout>
</template>
