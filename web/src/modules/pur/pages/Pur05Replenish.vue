<script setup lang="ts">
/**
 * PUR-05 智能补货
 *
 * 数据源：
 * - `GET /purchase/replenishment`（支持 keyword/supplierId/category/onlyShortage）
 * - `GET /purchase/replenishment/summary`
 * 写操作：`POST /purchase/replenishment/generate`（按供应商分组生成 DRAFT 采购订单）
 * 公式（AC-PUR-020）：需求 = 安全库存 + 在产占用 + 锁定数量；供给 = 现有库存 + 在途数量；
 * 建议补货 = max(0, 需求 − 供给)。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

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
  purchaseApi,
  toNumber,
} from '@/services/purchaseApi'
import type { ApiOption } from '@/services/purchaseApi'
import type { GenerateResult, ReplenishRow, ReplenishSummary } from '@/services/purchaseTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const store = useAppStore()
const router = useRouter()

const EMPTY_SUMMARY: ReplenishSummary = {
  productCount: 0,
  shortageCount: 0,
  suggestQty: 0,
  suggestAmount: 0,
  wipQty: 0,
  onWayQty: 0,
}

const filters = reactive({
  keyword: '',
  supplierId: '' as string | number,
  category: '',
  onlyShortage: true,
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    supplierId: filters.supplierId || undefined,
    category: filters.category || undefined,
    onlyShortage: filters.onlyShortage || undefined,
  }
}

const rowsData = useAsyncData(() => purchaseApi.replenishment(query()), emptyPage<ReplenishRow>())
const summary = useAsyncData(() => purchaseApi.replenishmentSummary(), EMPTY_SUMMARY)

const suppliers = ref<ApiOption[]>([])
const rows = computed(() => rowsData.data.value.list)

const columns: TableColumn[] = [
  { key: 'pick', title: '', width: 44 },
  { key: 'productName', title: '物料', minWidth: 180 },
  { key: 'safetyStock', title: '安全库存', width: 96, align: 'right', type: 'number' },
  { key: 'onHandQty', title: '现有库存', width: 96, align: 'right', type: 'number' },
  { key: 'wipQty', title: '在产占用', width: 96, align: 'right', type: 'number' },
  { key: 'demandQty', title: '总需求', width: 96, align: 'right', type: 'number' },
  { key: 'onWayQty', title: '在途数量', width: 96, align: 'right', type: 'number' },
  { key: 'supplyQty', title: '总供给', width: 96, align: 'right', type: 'number' },
  { key: 'suggestQty', title: '建议补货', width: 104, align: 'right', type: 'number' },
  { key: 'suggestAmount', title: '预计金额', width: 118, align: 'right', type: 'number' },
  { key: 'suggestSupplierName', title: '建议供应商', minWidth: 150 },
  { key: 'lastOrderDate', title: '最近下单', width: 112 },
]

const selected = ref<Set<number>>(new Set())

function toggle(row: ReplenishRow): void {
  const next = new Set(selected.value)
  if (next.has(row.productId)) next.delete(row.productId)
  else next.add(row.productId)
  selected.value = next
}

function toggleAll(): void {
  if (selected.value.size === rows.value.length) {
    selected.value = new Set()
    return
  }
  selected.value = new Set(rows.value.filter((row) => toNumber(row.suggestQty) > 0).map((row) => row.productId))
}

const selectedRows = computed(() => rows.value.filter((row) => selected.value.has(row.productId)))
const selectedQty = computed(() => selectedRows.value.reduce((sum, row) => sum + toNumber(row.suggestQty), 0))
const selectedAmount = computed(() =>
  selectedRows.value.reduce((sum, row) => sum + toNumber(row.suggestAmount), 0),
)

function reloadAll(): void {
  rowsData.reload()
  summary.reload()
  selected.value = new Set()
}

function applyFilters(): void {
  page.value = 1
  reloadAll()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.supplierId = ''
  filters.category = ''
  filters.onlyShortage = true
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `智能补货-${new Date().toISOString().slice(0, 10)}`,
    ['物料编码', '物料', '安全库存', '现有库存', '在产占用', '总需求', '在途', '总供给', '建议补货', '预计金额', '建议供应商'],
    ['productCode', 'productName', 'safetyStock', 'onHandQty', 'wipQty', 'demandQty', 'onWayQty', 'supplyQty', 'suggestQty', 'suggestAmount', 'suggestSupplierName'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 生成采购单 */
const generateOpen = ref(false)
const generating = ref(false)
const generateError = ref('')
const generateForm = reactive({
  warehouseId: '' as string | number,
  expectDate: '',
  note: '智能补货生成',
})
const result = ref<GenerateResult | null>(null)

async function openGenerate(): Promise<void> {
  generateError.value = ''
  result.value = null
  const candidates = selectedRows.value.length
    ? selectedRows.value
    : rows.value.filter((row) => toNumber(row.suggestQty) > 0)
  if (!candidates.length) {
    store.notify('当前没有可生成的补货明细', 'error')
    return
  }
  if (!selectedRows.value.length) {
    selected.value = new Set(candidates.map((row) => row.productId))
  }
  generateOpen.value = true
}

async function generate(): Promise<void> {
  generateError.value = ''
  const payload = {
    items: selectedRows.value.map((row) => ({
      productId: row.productId,
      qty: toNumber(row.suggestQty),
      price: toNumber(row.suggestPrice),
      supplierId: row.suggestSupplierId ?? null,
    })),
    warehouseId: generateForm.warehouseId ? Number(generateForm.warehouseId) : null,
    expectDate: generateForm.expectDate || null,
    note: generateForm.note || null,
  }
  if (!payload.items.length) {
    generateError.value = '请至少选择一行需要补货的物料'
    return
  }
  generating.value = true
  try {
    const data = await purchaseApi.generatePurchase(payload)
    result.value = data
    store.notify(`已生成 ${data.created.length} 张采购订单草稿`, 'success')
    reloadAll()
  } catch (error) {
    generateError.value = errorMessage(error)
  } finally {
    generating.value = false
  }
}

function goOrder(): void {
  router.push({ name: 'pur-01' })
}

onMounted(async () => {
  reloadAll()
  suppliers.value = await fetchOptions('supplier').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="PUR-05"
    :loading="rowsData.loading.value && !rowsData.data.value.list.length"
    :error="rowsData.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="参与计算物料" :value="summary.data.value.productCount" />
      <PurKpi label="缺料物料" :value="summary.data.value.shortageCount" tone="danger" />
      <PurKpi label="建议补货总量" :value="formatQty(summary.data.value.suggestQty)" tone="warn" />
      <PurKpi label="预计采购金额" :value="formatMoney(summary.data.value.suggestAmount)" tone="brand" />
      <PurKpi label="在产占用" :value="formatQty(summary.data.value.wipQty)" />
      <PurKpi label="在途数量" :value="formatQty(summary.data.value.onWayQty)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="truck" @click="goOrder">采购订单</CfgButton>
      <CfgButton variant="primary" icon="layers" @click="openGenerate">生成采购单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="物料编码 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="建议供应商">
              <select v-model="filters.supplierId" class="cfg-select" @change="applyFilters">
                <option value="">全部供应商</option>
                <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="物料分类">
              <input v-model="filters.category" class="cfg-input" type="text" placeholder="如 RM" />
            </CfgField>
            <label class="cfg-inline" style="gap: 6px">
              <input v-model="filters.onlyShortage" type="checkbox" @change="applyFilters" />
              <span class="cfg-muted">只看需要补货</span>
            </label>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">已选</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-mini-list__item">
              <span class="cfg-muted">物料行数</span>
              <span class="cfg-mono">{{ selectedRows.length }}</span>
            </div>
            <div class="pur-mini-list__item">
              <span class="cfg-muted">补货数量</span>
              <span class="cfg-mono">{{ formatQty(selectedQty) }}</span>
            </div>
            <div class="pur-mini-list__item">
              <span class="cfg-muted">预计金额</span>
              <span class="cfg-mono">{{ formatMoney(selectedAmount) }}</span>
            </div>
            <CfgButton variant="soft" icon="layers" @click="openGenerate">按选择生成</CfgButton>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        补货建议
        <span class="cfg-muted">共 {{ rowsData.data.value.total }} 行</span>
        <span class="cfg-muted" style="margin-left: auto">
          <button class="cfg-link" type="button" @click="toggleAll">全选 / 反选</button>
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="productId"
          :loading="rowsData.loading.value"
          empty="没有需要补货的物料"
          testid="pur-replenishment"
        >
          <template #cell-pick="{ row }">
            <input
              type="checkbox"
              :checked="selected.has(row.productId)"
              :disabled="toNumber(row.suggestQty) <= 0"
              @change="toggle(row)"
            />
          </template>
          <template #cell-productName="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }} · {{ row.category ?? '未分类' }}</span>
          </template>
          <template #cell-safetyStock="{ row }">{{ formatQty(row.safetyStock) }}</template>
          <template #cell-onHandQty="{ row }">{{ formatQty(row.onHandQty) }}</template>
          <template #cell-wipQty="{ row }">{{ formatQty(row.wipQty) }}</template>
          <template #cell-demandQty="{ row }">{{ formatQty(row.demandQty) }}</template>
          <template #cell-onWayQty="{ row }">{{ formatQty(row.onWayQty) }}</template>
          <template #cell-supplyQty="{ row }">{{ formatQty(row.supplyQty) }}</template>
          <template #cell-suggestQty="{ row }">
            <span :class="toNumber(row.suggestQty) > 0 ? 'pur-shortage' : 'cfg-muted'">
              {{ formatQty(row.suggestQty) }}
            </span>
          </template>
          <template #cell-suggestAmount="{ row }">{{ formatMoney(row.suggestAmount) }}</template>
          <template #cell-suggestSupplierName="{ row }">
            <span v-if="row.suggestSupplierName">{{ row.suggestSupplierName }}</span>
            <span v-else class="cfg-danger">未指定</span>
          </template>
          <template #cell-lastOrderDate="{ row }">{{ formatDate(row.lastOrderDate) }}</template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="rowsData.data.value.total"
          @change="rowsData.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">计算公式</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-note">总需求 = 安全库存 + 在产占用 + 锁定数量</div>
            <div class="pur-note">总供给 = 现有库存 + 在途数量</div>
            <div class="pur-note">建议补货 = max(0, 总需求 − 总供给)</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">生成规则</div>
        <div class="cfg-panel__body">
          <div class="pur-note">
            生成时按「建议供应商」分组，每个供应商生成一张采购订单草稿；缺供应商或数量为 0 的行会被跳过并列在结果里。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 生成采购单 -->
  <AppDrawer
    :open="generateOpen"
    title="按补货建议生成采购订单"
    :width="640"
    :loading="generating"
    confirm-text="生成采购草稿"
    show-footer
    @close="generateOpen = false"
    @confirm="generate"
  >
    <div class="cfg-stack">
      <div v-if="generateError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ generateError }}</span>
      </div>
      <div class="pur-form-grid">
        <CfgField label="收货仓库">
          <input v-model="generateForm.warehouseId" class="cfg-input" type="number" placeholder="默认仓库" />
        </CfgField>
        <CfgField label="要求到货日期">
          <input v-model="generateForm.expectDate" class="cfg-input" type="date" />
        </CfgField>
      </div>
      <CfgField label="备注">
        <input v-model="generateForm.note" class="cfg-input" type="text" />
      </CfgField>

      <div class="pur-section-title">待生成明细（{{ selectedRows.length }} 行）</div>
      <div class="pur-mini-list">
        <div v-for="row in selectedRows" :key="row.productId" class="pur-mini-list__item">
          <span>{{ row.productName ?? row.productCode }}</span>
          <span class="cfg-mono">
            {{ formatQty(row.suggestQty) }} · {{ row.suggestSupplierName ?? '未指定供应商' }}
          </span>
        </div>
      </div>

      <div v-if="result" class="cfg-panel">
        <div class="cfg-panel__head">生成结果</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="item in result.created" :key="item.poId" class="pur-mini-list__item">
              <span class="cfg-mono">{{ item.poNo }}</span>
              <span>{{ item.supplierName }} · {{ item.lineCount }} 行 · {{ formatMoney(item.totalAmount) }}</span>
            </div>
            <div v-if="result.skipped.length" class="pur-note">
              跳过 {{ result.skipped.length }} 行：{{ result.skipped.map((item) => item.reason).join('；') }}
            </div>
            <CfgAction v-if="result.created.length" tone="brand" @click="goOrder">去采购订单查看</CfgAction>
          </div>
        </div>
      </div>
    </div>
  </AppDrawer>
</template>
