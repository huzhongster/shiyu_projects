<script setup lang="ts">
/**
 * PUR-08 采购建议（PU-014~015）。
 *
 * MRP 正式运算落库的建议清单：按状态筛选、批量转采购订单、忽略无效建议。
 * 转单时按供应商自动合并为一张 PO，可覆盖数量与单价。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  formatDate,
  formatMoney,
  formatQty,
  toNumber,
  today,
} from '@/services/financeApi'
import { mrpApi } from '@/services/mrpApi'
import type { MrpSuggestion } from '@/services/mrpApi'
import { fetchOptions } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import type { SelectOption, TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const store = useAppStore()
const router = useRouter()

const filters = reactive({ keyword: '', status: 'OPEN' })
const page = ref(1)
const pageSize = ref(20)
const selected = ref<Array<string | number>>([])

const STATUS_OPTIONS: SelectOption[] = [
  { label: '待处理', value: 'OPEN' },
  { label: '已转采购', value: 'CONVERTED' },
  { label: '已忽略', value: 'IGNORED' },
  { label: '全部', value: '' },
]

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
  }
}

const EMPTY_SUMMARY = { amount: 0, overdueCount: 0 }
const list = useAsyncData(
  async () => {
    const data = await mrpApi.suggestions(query())
    return { ...data, summary: data.summary ?? EMPTY_SUMMARY }
  },
  {
    list: [] as MrpSuggestion[],
    total: 0,
    page: 1,
    pageSize: 20,
    totalPages: 1,
    summary: EMPTY_SUMMARY,
  },
)

const rows = computed(() => list.data.value.list)
const summary = computed(() => list.data.value.summary ?? EMPTY_SUMMARY)
const selectedRows = computed(() =>
  rows.value.filter((row) => selected.value.some((key) => String(key) === String(row.id))),
)
const selectedAmount = computed(() =>
  selectedRows.value.reduce((sum, row) => sum + toNumber(row.amount), 0),
)

const columns: TableColumn[] = [
  { key: 'level', title: '层级', width: 64, align: 'right', type: 'number' },
  { key: 'productCode', title: '物料编码', minWidth: 130, primary: true },
  { key: 'productName', title: '物料名称', minWidth: 160 },
  { key: 'grossQty', title: '毛需求', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'onHandQty', title: '现存量', width: 96, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'netQty', title: '净需求', width: 96, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'suggestQty', title: '建议采购', width: 108, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'suggestDate', title: '建议下单', width: 108, format: (v) => formatDate(v) },
  { key: 'supplierName', title: '供应商', minWidth: 140 },
  { key: 'refPrice', title: '参考单价', width: 108, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'amount', title: '金额', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'statusLabel', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 120, fixed: 'right' },
]

function reload(): void {
  list.reload()
}

function applyFilters(): void {
  page.value = 1
  selected.value = []
  list.reload()
}

function changePage(next: number): void {
  page.value = next
  list.reload()
}

function changePageSize(size: number): void {
  pageSize.value = size
  page.value = 1
  list.reload()
}

/* --------------------------------------------------------------- 转单 */
const suppliers = ref<ApiOption[]>([])
const convertOpen = ref(false)
const convertTargets = ref<MrpSuggestion[]>([])
const convertError = ref('')
const saving = ref(false)
const convertForm = reactive({ supplierId: '' as number | '', expectDate: '', note: '' })

function openConvert(targets: MrpSuggestion[]): void {
  const pending = targets.filter((row) => row.status === 'OPEN' && row.id)
  if (!pending.length) {
    store.notify('所选建议均已处理', 'error')
    return
  }
  convertTargets.value = pending
  convertForm.supplierId = ''
  convertForm.expectDate = today()
  convertForm.note = ''
  convertError.value = ''
  convertOpen.value = true
}

const missingSupplier = computed(() =>
  convertTargets.value.filter((row) => !row.supplierId),
)
const convertAmount = computed(() =>
  convertTargets.value.reduce((sum, row) => sum + toNumber(row.amount), 0),
)

async function submitConvert(): Promise<void> {
  if (missingSupplier.value.length && !convertForm.supplierId) {
    convertError.value = '存在未默认供应商的物料，请选择统一供应商'
    return
  }
  saving.value = true
  try {
    const result = await mrpApi.convert({
      suggestionIds: convertTargets.value.map((row) => Number(row.id)),
      supplierId:
        convertForm.supplierId === '' ? undefined : Number(convertForm.supplierId),
      expectDate: convertForm.expectDate || undefined,
      note: convertForm.note || undefined,
    })
    store.notify(
      `已生成 ${result.orders.length} 张采购订单，共 ${result.converted} 条明细`,
      'success',
    )
    convertOpen.value = false
    selected.value = []
    list.reload()
  } catch (err) {
    convertError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function ignore(targets: MrpSuggestion[]): Promise<void> {
  const ids = targets
    .filter((row) => row.status === 'OPEN' && row.id)
    .map((row) => Number(row.id))
  if (!ids.length) {
    store.notify('所选建议均已处理', 'error')
    return
  }
  if (!window.confirm(`确认忽略 ${ids.length} 条采购建议？`)) return
  try {
    const result = await mrpApi.ignore(ids)
    store.notify(`已忽略 ${result.updated} 条`, 'success')
    selected.value = []
    list.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* --------------------------------------------------------------- 详情 */
const detailOpen = ref(false)
const detail = ref<MrpSuggestion | null>(null)

function openDetail(raw: Record<string, unknown>): void {
  detail.value = raw as unknown as MrpSuggestion
  detailOpen.value = true
}

function goMrp(): void {
  router.push('/pur/PUR-07')
}

/** 详情抽屉里的转单：先关抽屉再打开转单确认。 */
function convertDetail(): void {
  const row = detail.value
  if (!row) return
  detailOpen.value = false
  openConvert([row])
}

onMounted(async () => {
  list.reload()
  suppliers.value = await fetchOptions('supplier').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="PUR-08"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reload"
  >
    <template #head>
      <PurKpi label="建议条数" :value="list.data.value.total" />
      <PurKpi label="本页金额" :value="formatMoney(summary.amount)" tone="brand" />
      <PurKpi label="超期项" :value="summary.overdueCount" tone="danger" />
      <PurKpi label="已选" :value="selectedRows.length" tone="warn" />
      <PurKpi label="已选金额" :value="formatMoney(selectedAmount)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="ghost" icon="factory" @click="goMrp">去运算</CfgButton>
      <CfgButton
        variant="ghost"
        icon="close"
        :disabled="!selectedRows.length"
        @click="ignore(selectedRows)"
      >忽略所选</CfgButton>
      <CfgButton
        variant="soft"
        icon="truck"
        :disabled="!selectedRows.length"
        @click="openConvert(selectedRows)"
      >转采购订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <button
              v-for="option in STATUS_OPTIONS"
              :key="option.value || 'all'"
              type="button"
              class="cfg-list"
              :class="{ 'is-active': filters.status === option.value }"
              style="text-align: left; cursor: pointer"
              @click="filters.status = String(option.value); applyFilters()"
            >
              {{ option.label }}
            </button>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">使用说明</div>
        <div class="cfg-panel__body">
          <p class="fin-note">
            勾选建议后「转采购订单」：系统按供应商合并生成采购订单草稿，
            数量取建议量、单价取参考价，可在此处覆盖。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">筛选</div>
      <div class="cfg-panel__body">
        <div class="fin-form-grid fin-form-grid--wide">
          <CfgField label="关键字">
            <AppInput
              v-model="filters.keyword"
              type="search"
              placeholder="物料编码 / 名称"
              @keyup.enter="applyFilters"
            />
          </CfgField>
          <CfgField label="状态">
            <AppSelect v-model="filters.status" :options="STATUS_OPTIONS" @change="applyFilters" />
          </CfgField>
        </div>
        <div class="fin-inline" style="margin-top: var(--sp-3)">
          <CfgButton variant="soft" icon="filter" @click="applyFilters">查询</CfgButton>
          <CfgButton variant="ghost" @click="filters.keyword = ''; applyFilters()">重置</CfgButton>
          <span class="fin-note">共 {{ list.data.value.total }} 条建议</span>
        </div>
      </div>
    </div>

    <AppTable
      v-model:selected-keys="selected"
      :rows="rows"
      :columns="columns"
      row-key="id"
      selectable
      :loading="list.loading.value"
      :page-start="(page - 1) * pageSize"
      empty="没有待处理建议，先执行一次 MRP 运算"
      testid="pur-mrp-suggest-list"
      @row-click="openDetail"
    >
      <template #cell-productCode="{ row }">
        <span class="fin-inline">
          <span>{{ row.productCode }}</span>
          <span v-if="row.isOverdue" class="fin-loss">超期</span>
        </span>
      </template>
      <template #cell-suggestQty="{ row }">
        <span class="fin-strong">{{ formatQty(row.suggestQty) }} {{ row.unitName }}</span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgButton variant="ghost" size="sm" @click="openDetail(row)">详情</CfgButton>
          <CfgButton
            v-if="row.status === 'OPEN'"
            variant="soft"
            size="sm"
            @click="openConvert([row])"
          >转单</CfgButton>
        </div>
      </template>
    </AppTable>

    <AppPagination
      :page="page"
      :page-size="pageSize"
      :total="list.data.value.total"
      @update:page="changePage"
      @update:page-size="changePageSize"
    />
  </CfgLayout>

  <AppDrawer
    :open="convertOpen"
    title="采购建议转采购订单"
    :width="480"
    show-footer
    :loading="saving"
    confirm-text="生成采购订单"
    @close="convertOpen = false"
    @confirm="submitConvert"
  >
    <div class="fin-detail">
      <div class="fin-detail__row"><span>建议条数</span><strong>{{ convertTargets.length }}</strong></div>
      <div class="fin-detail__row"><span>预估金额</span><strong>{{ formatMoney(convertAmount) }}</strong></div>
      <div class="fin-detail__row">
        <span>未定供应商</span>
        <strong :class="missingSupplier.length ? 'fin-loss' : ''">{{ missingSupplier.length }}</strong>
      </div>
    </div>
    <div class="fin-form-grid" style="margin-top: var(--sp-3)">
      <CfgField label="统一供应商" hint="留空则按物料计划参数中的默认供应商">
        <AppSelect
          v-model="convertForm.supplierId"
          :options="suppliers.map((item) => ({ label: item.label, value: item.id }))"
          placeholder="按默认供应商"
        />
      </CfgField>
      <CfgField label="期望到货日">
        <AppInput v-model="convertForm.expectDate" type="date" />
      </CfgField>
      <CfgField label="备注">
        <AppInput v-model="convertForm.note" placeholder="MRP 建议自动生成" />
      </CfgField>
    </div>
    <p class="fin-note">同一供应商的建议会合并进一张采购订单草稿。</p>
    <p v-if="convertError" class="cfg-field__error">{{ convertError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="detailOpen"
    title="采购建议详情"
    :width="480"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="fin-detail">
      <div class="fin-detail__row"><span>物料</span><strong>{{ detail.productCode }} · {{ detail.productName }}</strong></div>
      <div class="fin-detail__row"><span>层级</span><strong>{{ detail.level }}</strong></div>
      <div class="fin-detail__row"><span>毛需求</span><strong>{{ formatQty(detail.grossQty) }}</strong></div>
      <div class="fin-detail__row"><span>现存 / 在途 / 在制</span><strong>{{ formatQty(detail.onHandQty) }} / {{ formatQty(detail.inTransitQty) }} / {{ formatQty(detail.wipQty) }}</strong></div>
      <div class="fin-detail__row"><span>安全库存</span><strong>{{ formatQty(detail.safetyStock) }}</strong></div>
      <div class="fin-detail__row"><span>净需求</span><strong>{{ formatQty(detail.netQty) }}</strong></div>
      <div class="fin-detail__row"><span>建议采购</span><strong class="fin-strong">{{ formatQty(detail.suggestQty) }} {{ detail.unitName }}</strong></div>
      <div class="fin-detail__row"><span>批量规则</span><strong>{{ detail.lotRuleLabel }}</strong></div>
      <div class="fin-detail__row"><span>需求 / 下单日</span><strong>{{ formatDate(detail.needDate) }} → {{ formatDate(detail.suggestDate) }}</strong></div>
      <div class="fin-detail__row"><span>提前期</span><strong>{{ detail.leadTimeDays }} 天</strong></div>
      <div class="fin-detail__row"><span>供应商</span><strong>{{ detail.supplierName || '未指定' }}</strong></div>
      <div class="fin-detail__row"><span>参考价 / 金额</span><strong>{{ formatMoney(detail.refPrice) }} / {{ formatMoney(detail.amount) }}</strong></div>
      <div class="fin-detail__row"><span>状态</span><strong>{{ detail.statusLabel }}</strong></div>
      <div v-if="detail.poNo" class="fin-detail__row"><span>已转采购单</span><strong>{{ detail.poNo }}</strong></div>
    </div>
    <div class="fin-section-title">需求来源</div>
    <div v-if="!detail?.sources?.length" class="fin-note">运算未记录来源</div>
    <div v-else class="fin-detail">
      <div v-for="(source, index) in detail.sources" :key="index" class="fin-detail__row">
        <span>{{ source.type }} {{ source.parentCode || source.productId || '' }}</span>
        <strong>{{ formatQty(source.qty) }}</strong>
      </div>
    </div>
    <div class="fin-inline" style="margin-top: var(--sp-3)">
      <CfgButton
        v-if="detail?.status === 'OPEN'"
        variant="soft"
        size="sm"
        @click="convertDetail"
      >转采购订单</CfgButton>
    </div>
  </AppDrawer>
</template>
