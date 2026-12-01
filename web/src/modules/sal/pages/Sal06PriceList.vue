<script setup lang="ts">
/**
 * SAL-06 客户价目表
 *
 * 数据源：`GET /sales/price-lists/effective`（type 固定 SALES，支持 keyword/status/partnerId）、
 * `GET /sales/price-lists/{id}/lines`（价目表明细）。
 * 写操作：`POST /master/price-lists`、`PUT /master/price-lists/{id}`、`DELETE /master/price-lists/{id}`。
 * 规则：同一价目表的阶梯价按最小起订量 minQty 升序匹配，命中「minQty ≤ 数量」的最大档。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  fetchOptions,
  formatDate,
  formatMoney,
  formatQty,
  salesApi,
  toNumber,
} from '@/services/salesApi'
import type { ApiOption } from '@/services/salesApi'
import type { PriceList, PriceListLine, PriceListPayload } from '@/services/salesTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import SalKpi from '@/modules/sal/components/SalKpi.vue'
import SalStatusTag from '@/modules/sal/components/SalStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/sal/sal.css'

const store = useAppStore()

const STATUS_DICT: Record<string, string> = { ACTIVE: '生效中', DRAFT: '草稿', EXPIRED: '已失效' }
const STATUS_TONES = { ACTIVE: 'done', DRAFT: 'idle', EXPIRED: 'neutral' } as const
const STATUS_OPTIONS = Object.entries(STATUS_DICT).map(([value, label]) => ({ value, label }))
const CURRENCY_OPTIONS = ['CNY', 'USD', 'EUR', 'HKD']

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', partnerId: '' as string | number })
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    partnerId: filters.partnerId || undefined,
  }
}

const lists = useAsyncData(() => salesApi.priceLists(query()), emptyPage<PriceList>())
const customers = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])

const rows = computed(() => lists.data.value.list)
const customerMap = computed(() => new Map(customers.value.map((item) => [item.id, item.label])))
const productMap = computed(() => new Map(products.value.map((item) => [item.id, item.label])))

const activeCount = computed(() => rows.value.filter((row) => row.status === 'ACTIVE').length)
const lineTotal = computed(() => rows.value.reduce((sum, row) => sum + (row.lineCount ?? row.lines?.length ?? 0), 0))

const columns: TableColumn[] = [
  { key: 'code', title: '价目表编号', minWidth: 160 },
  { key: 'name', title: '名称', minWidth: 180 },
  { key: 'partnerName', title: '客户', minWidth: 165 },
  { key: 'currency', title: '币种', width: 80 },
  { key: 'effectiveFrom', title: '有效期', width: 210 },
  { key: 'lineCount', title: '阶梯行数', width: 100, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 190, fixed: 'right' },
]

function reloadAll(): void {
  lists.reload()
}

function applyFilters(): void {
  page.value = 1
  lists.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.partnerId = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `客户价目表-${new Date().toISOString().slice(0, 10)}`,
    ['编号', '名称', '客户', '币种', '生效日', '失效日', '阶梯行数', '状态'],
    ['code', 'name', 'partnerName', 'currency', 'effectiveFrom', 'effectiveTo', 'lineCount', 'status'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

function partnerLabel(row: PriceList): string {
  if (row.partnerName) return row.partnerName
  if (row.partnerId) return customerMap.value.get(row.partnerId) ?? `#${row.partnerId}`
  return '通用价目表'
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
interface DraftLine {
  productId: string | number
  minQty: string | number
  price: string | number
  discount: string | number
}

const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const editingId = ref<number | null>(null)
const detailLoading = ref(false)
const form = reactive({
  code: '',
  name: '',
  partnerId: '' as string | number,
  currency: 'CNY',
  effectiveFrom: '',
  effectiveTo: '',
  status: 'ACTIVE',
})
const draftLines = ref<DraftLine[]>([])

const formLineCount = computed(() => draftLines.value.length)

function resetForm(): void {
  editingId.value = null
  formError.value = ''
  form.code = ''
  form.name = ''
  form.partnerId = ''
  form.currency = 'CNY'
  form.effectiveFrom = new Date().toISOString().slice(0, 10)
  form.effectiveTo = ''
  form.status = 'ACTIVE'
  draftLines.value = [{ productId: '', minQty: 1, price: '', discount: 0 }]
}

function openCreate(): void {
  resetForm()
  drawerOpen.value = true
}

async function openEdit(row: PriceList): Promise<void> {
  resetForm()
  drawerOpen.value = true
  editingId.value = row.id
  form.code = row.code
  form.name = row.name
  form.partnerId = row.partnerId ?? ''
  form.currency = row.currency ?? 'CNY'
  form.effectiveFrom = row.effectiveFrom ? row.effectiveFrom.slice(0, 10) : ''
  form.effectiveTo = row.effectiveTo ? row.effectiveTo.slice(0, 10) : ''
  form.status = row.status ?? 'ACTIVE'
  detailLoading.value = true
  try {
    const detail = await salesApi.priceListDetail(row.id)
    draftLines.value = (detail?.lines ?? []).map((line) => ({
      productId: line.productId,
      minQty: line.minQty,
      price: line.price,
      discount: line.discount ?? 0,
    }))
    if (!draftLines.value.length) draftLines.value = [{ productId: '', minQty: 1, price: '', discount: 0 }]
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailLoading.value = false
  }
}

function addLine(): void {
  draftLines.value.push({ productId: '', minQty: 1, price: '', discount: 0 })
}

function removeLine(index: number): void {
  draftLines.value.splice(index, 1)
  if (!draftLines.value.length) addLine()
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.code.trim()) {
    formError.value = '请填写价目表编号'
    return
  }
  if (!form.name.trim()) {
    formError.value = '请填写价目表名称'
    return
  }
  const lines = draftLines.value
    .filter((line) => line.productId !== '' && line.productId !== null)
    .map((line) => ({
      productId: Number(line.productId),
      minQty: toNumber(line.minQty) || 1,
      price: toNumber(line.price),
      discount: toNumber(line.discount),
    }))
  if (!lines.length) {
    formError.value = '请至少添加一行阶梯价'
    return
  }
  const payload: PriceListPayload = {
    code: form.code.trim(),
    name: form.name.trim(),
    type: 'SALES',
    partnerId: form.partnerId ? Number(form.partnerId) : null,
    currency: form.currency,
    effectiveFrom: form.effectiveFrom || null,
    effectiveTo: form.effectiveTo || null,
    status: form.status,
    lines,
  }
  saving.value = true
  try {
    if (editingId.value) {
      await salesApi.updatePriceList(editingId.value, payload)
      store.notify('价目表已更新', 'success')
    } else {
      await salesApi.createPriceList(payload)
      store.notify('价目表已创建', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

async function remove(row: PriceList): Promise<void> {
  if (!window.confirm(`确认删除价目表 ${row.code}？删除后不可恢复。`)) return
  try {
    await salesApi.deletePriceList(row.id)
    store.notify('价目表已删除', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 明细查看 */
const detailOpen = ref(false)
const detail = ref<PriceList | null>(null)

async function openDetail(row: PriceList): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  detail.value = row
  try {
    detail.value = (await salesApi.priceListDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailLoading.value = false
  }
}

function productLabel(productId: number): string {
  return productMap.value.get(productId) ?? `#${productId}`
}

function lineAmount(line: PriceListLine): number {
  return toNumber(line.price) * (1 - toNumber(line.discount) / 100)
}

onMounted(async () => {
  reloadAll()
  const [customerList, productList] = await Promise.all([
    fetchOptions('customer').catch(() => []),
    fetchOptions('product').catch(() => []),
  ])
  customers.value = customerList
  products.value = productList
})
</script>

<template>
  <CfgLayout
    page-id="SAL-06"
    :loading="lists.loading.value && !lists.data.value.list.length"
    :error="lists.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="价目表总数" :value="lists.data.value.total" />
      <SalKpi label="本页生效中" :value="activeCount" tone="brand" />
      <SalKpi label="本页阶梯行" :value="lineTotal" />
      <SalKpi label="覆盖客户" :value="new Set(rows.map((row) => row.partnerId ?? 0)).size" />
      <span class="cfg-muted">阶梯价按最小起订量匹配，取「起订量 ≤ 数量」的最大档。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建价目表</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="编号 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="客户">
              <select v-model="filters.partnerId" class="cfg-select" @change="applyFilters">
                <option value="">全部客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        客户价目表
        <span class="cfg-muted">共 {{ lists.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="lists.loading.value"
          empty="没有符合条件的价目表"
          testid="sal-price-lists"
        >
          <template #cell-code="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openDetail(row)">{{ row.code }}</button>
          </template>
          <template #cell-name="{ row }">{{ row.name }}</template>
          <template #cell-partnerName="{ row }">{{ partnerLabel(row) }}</template>
          <template #cell-currency="{ row }">{{ row.currency ?? 'CNY' }}</template>
          <template #cell-effectiveFrom="{ row }">
            {{ formatDate(row.effectiveFrom) }} ~ {{ row.effectiveTo ? formatDate(row.effectiveTo) : '长期' }}
          </template>
          <template #cell-lineCount="{ row }">{{ row.lineCount ?? row.lines?.length ?? 0 }}</template>
          <template #cell-status="{ row }">
            <SalStatusTag
              :code="row.status ?? 'ACTIVE'"
              :dict="STATUS_DICT"
              :tones="STATUS_TONES"
              dot
            />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">明细</CfgAction>
              <CfgAction tone="brand" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="danger" @click="remove(row)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="lists.data.value.total"
          @change="lists.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">生效规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-note">仅「生效中」且当前日期落在有效期内的价目表参与报价取值。</div>
            <div class="sal-note">客户专属价目表优先于通用价目表；同一档位取最小起订量最大的记录。</div>
            <div class="sal-note">价目表只影响销售订单的默认单价，业务员可在订单行手工改价。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editingId ? '编辑客户价目表' : '新建客户价目表'"
    :width="640"
    :loading="saving"
    :confirm-text="editingId ? '保存修改' : '创建价目表'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>
      <div v-if="detailLoading" class="cfg-muted">加载明细…</div>

      <div class="sal-section-title">基本信息</div>
      <div class="sal-form-grid">
        <CfgField label="价目表编号" required hint="唯一，例如 PL-C001">
          <input v-model="form.code" class="cfg-input" type="text" placeholder="PL-XXXX" :disabled="Boolean(editingId)" />
        </CfgField>
        <CfgField label="名称" required>
          <input v-model="form.name" class="cfg-input" type="text" placeholder="例如 C001 客户专属价" />
        </CfgField>
        <CfgField label="客户" hint="留空表示通用价目表">
          <select v-model="form.partnerId" class="cfg-select">
            <option value="">通用（全部客户）</option>
            <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="币种">
          <select v-model="form.currency" class="cfg-select">
            <option v-for="item in CURRENCY_OPTIONS" :key="item" :value="item">{{ item }}</option>
          </select>
        </CfgField>
        <CfgField label="生效日">
          <input v-model="form.effectiveFrom" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="失效日" hint="留空表示长期有效">
          <input v-model="form.effectiveTo" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="状态">
          <select v-model="form.status" class="cfg-select">
            <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>

      <div class="sal-section-title">阶梯价（{{ formLineCount }} 行）</div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="draftLines"
            :columns="[
              { key: 'productId', title: '产品', minWidth: 200 },
              { key: 'minQty', title: '最小起订量', width: 130 },
              { key: 'price', title: '单价', width: 130 },
              { key: 'discount', title: '折扣(%)', width: 110 },
              { key: 'ops', title: '', width: 70 },
            ]"
            row-key="productId"
            empty="请添加阶梯价"
          >
            <template #cell-productId="{ row }">
              <select v-model="row.productId" class="cfg-select">
                <option value="">选择产品</option>
                <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </template>
            <template #cell-minQty="{ row }">
              <input v-model="row.minQty" class="cfg-input" type="number" min="1" step="1" />
            </template>
            <template #cell-price="{ row }">
              <input v-model="row.price" class="cfg-input" type="number" min="0" step="0.01" />
            </template>
            <template #cell-discount="{ row }">
              <input v-model="row.discount" class="cfg-input" type="number" min="0" max="100" step="0.1" />
            </template>
            <template #cell-ops="{ rowIndex }">
              <CfgAction tone="danger" @click="removeLine(rowIndex)">删除</CfgAction>
            </template>
          </AppTable>
        </div>
      </div>
      <div class="cfg-inline">
        <CfgButton variant="soft" icon="plus" @click="addLine">添加阶梯行</CfgButton>
      </div>
      <div class="sal-note">折扣按百分比填写（例如 5 表示 95 折），与单价叠加生效。</div>
    </div>
  </AppDrawer>

  <!-- 明细 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `价目表 ${detail.name}` : '价目表明细'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <span class="cfg-mono">{{ detail.code }}</span>
        <SalStatusTag
          :code="detail.status ?? 'ACTIVE'"
          :dict="STATUS_DICT"
          :tones="STATUS_TONES"
          dot
          size="md"
        />
      </div>
      <div class="sal-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">客户</span>
          <span class="cfg-kv__value">{{ partnerLabel(detail) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">币种</span>
          <span class="cfg-kv__value">{{ detail.currency ?? 'CNY' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">生效日</span>
          <span class="cfg-kv__value">{{ formatDate(detail.effectiveFrom) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">失效日</span>
          <span class="cfg-kv__value">{{ detail.effectiveTo ? formatDate(detail.effectiveTo) : '长期有效' }}</span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">阶梯价明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detail.lines ?? []"
            :columns="[
              { key: 'productId', title: '产品', minWidth: 200 },
              { key: 'minQty', title: '起订量', width: 100, align: 'right', type: 'number' },
              { key: 'price', title: '单价', width: 110, align: 'right', type: 'number' },
              { key: 'discount', title: '折扣', width: 90, align: 'right', type: 'number' },
              { key: 'net', title: '折后价', width: 110, align: 'right', type: 'number' },
            ]"
            row-key="productId"
            empty="没有阶梯价明细"
          >
            <template #cell-productId="{ row }">{{ productLabel(row.productId) }}</template>
            <template #cell-minQty="{ row }">{{ formatQty(row.minQty) }}</template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-discount="{ row }">{{ toNumber(row.discount).toFixed(1) }}%</template>
            <template #cell-net="{ row }">
              <span class="cfg-mono">{{ formatMoney(lineAmount(row)) }}</span>
            </template>
          </AppTable>
        </div>
      </div>
      <div class="cfg-inline" style="justify-content: flex-end">
        <CfgButton variant="ghost" @click="detailOpen = false">关闭</CfgButton>
      </div>
    </div>
  </AppDrawer>
</template>
