<script setup lang="ts">
/**
 * INV-01 库存余额
 *
 * 数据源：
 * - `GET /stock/overview` KPI（在库 SKU、结存数量/金额、零库存、低于安全、待处理预警）
 * - `GET /stock/balances` 结存分页（keyword/warehouseId/category/belowSafety/includeZero）
 * - `GET /stock/balances/product/{id}` 单物料跨仓结存
 * - `GET /stock/transactions/identity` 「期初 + 入库 − 出库 = 期末 = 结存」恒等式（AC-INV-060）
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  fetchOptions,
  formatMoney,
  formatPercent,
  formatQty,
  inventoryApi,
  toNumber,
} from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import type { InvBalanceOfProduct, InvBalanceRow, InvTxnIdentity } from '@/services/inventoryTypes'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const filters = reactive({
  keyword: '',
  warehouseId: '' as string | number,
  category: '',
  belowSafety: false,
  includeZero: true,
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    warehouseId: filters.warehouseId || undefined,
    category: filters.category || undefined,
    belowSafety: filters.belowSafety || undefined,
    includeZero: filters.includeZero,
  }
}

const balances = useAsyncData(() => inventoryApi.balances(query()), emptyPage<InvBalanceRow>())
const overview = useAsyncData(() => inventoryApi.overview(), null)

const warehouses = ref<ApiOption[]>([])
const categories = computed(() => {
  const set = new Set<string>()
  balances.data.value.list.forEach((row) => {
    if (row.category) set.add(row.category)
  })
  return [...set].sort()
})

const rows = computed(() => balances.data.value.list)
const pageQty = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.qty), 0))
const pageAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.amount), 0))

const columns: TableColumn[] = [
  { key: 'product', title: '物料', minWidth: 208 },
  { key: 'warehouseName', title: '仓库 / 库位', width: 148 },
  { key: 'batchNo', title: '批次', width: 132 },
  { key: 'qty', title: '结存', width: 100, align: 'right', type: 'number' },
  { key: 'lockedQty', title: '锁定', width: 92, align: 'right', type: 'number' },
  { key: 'availableQty', title: '可用量', width: 104, align: 'right', type: 'number' },
  { key: 'safetyStock', title: '安全库存', width: 100, align: 'right', type: 'number' },
  { key: 'avgCost', title: '平均成本', width: 108, align: 'right', type: 'number' },
  { key: 'amount', title: '结存金额', width: 118, align: 'right', type: 'number' },
  { key: 'ops', title: '操作', width: 132, fixed: 'right' },
]

function reloadAll(): void {
  balances.reload()
  overview.reload()
}

function applyFilters(): void {
  page.value = 1
  balances.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.warehouseId = ''
  filters.category = ''
  filters.belowSafety = false
  filters.includeZero = true
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `库存余额-${new Date().toISOString().slice(0, 10)}`,
    ['物料编码', '物料名称', '规格', '仓库', '库位', '批次', '结存', '锁定', '可用量',
      '安全库存', '平均成本', '结存金额', '低于安全库存'],
    ['productCode', 'productName', 'specification', 'warehouseName', 'locationName', 'batchNo',
      'qty', 'lockedQty', 'availableQty', 'safetyStock', 'avgCost', 'amount', 'belowSafety'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* -------------------------------------------------------------- 恒等式抽屉 */
const drawerOpen = ref(false)
const current = ref<InvBalanceRow | null>(null)
const identity = ref<InvTxnIdentity | null>(null)
const identityLoading = ref(false)
const byProduct = ref<InvBalanceOfProduct | null>(null)
const range = reactive({ dateFrom: '', dateTo: '' })

async function loadIdentity(): Promise<void> {
  const row = current.value
  if (!row) return
  identityLoading.value = true
  try {
    const [identityData, productData] = await Promise.all([
      inventoryApi.txnIdentity({
        productId: row.productId,
        warehouseId: row.warehouseId,
        dateFrom: range.dateFrom || undefined,
        dateTo: range.dateTo || undefined,
      }),
      inventoryApi.balanceOfProduct(row.productId),
    ])
    identity.value = identityData
    byProduct.value = productData
  } catch (error) {
    identity.value = null
    byProduct.value = null
    // 明细错误由抽屉内提示，这里静默保留
    void errorMessage(error)
  } finally {
    identityLoading.value = false
  }
}

async function openIdentity(row: InvBalanceRow): Promise<void> {
  current.value = row
  identity.value = null
  byProduct.value = null
  range.dateFrom = ''
  range.dateTo = ''
  drawerOpen.value = true
  await loadIdentity()
}

onMounted(async () => {
  reloadAll()
  warehouses.value = await fetchOptions('warehouse')
})
</script>

<template>
  <CfgLayout
    page-id="INV-01"
    :loading="balances.loading.value && !balances.data.value.list.length"
    :error="balances.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="在库 SKU" :value="overview.data.value?.skuCount ?? 0" />
      <InvKpi label="结存数量" :value="formatQty(overview.data.value?.totalQty)" tone="brand" />
      <InvKpi label="结存金额" :value="formatMoney(overview.data.value?.totalAmount)" />
      <InvKpi
        label="低于安全库存"
        :value="overview.data.value?.belowSafetyCount ?? 0"
        tone="danger"
      />
      <InvKpi label="待处理预警" :value="overview.data.value?.openAlertCount ?? 0" tone="warn" />
      <span class="cfg-muted">
        可用量 = 结存 − 锁定；表内数量与「期初 + 入 − 出 = 期末」恒等式可直接对账。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="物料编码 / 名称 / 规格">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="仓库">
              <select v-model="filters.warehouseId" class="cfg-select" @change="applyFilters">
                <option value="">全部仓库</option>
                <option v-for="item in warehouses" :key="item.id" :value="item.id">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="物料分类">
              <select v-model="filters.category" class="cfg-select" @change="applyFilters">
                <option value="">全部分类</option>
                <option v-for="item in categories" :key="item" :value="item">{{ item }}</option>
              </select>
            </CfgField>
            <label class="cfg-inline">
              <input v-model="filters.includeZero" type="checkbox" @change="applyFilters" />
              <span>显示零库存</span>
            </label>
            <label class="cfg-inline">
              <input v-model="filters.belowSafety" type="checkbox" @change="applyFilters" />
              <span>只显示低于安全库存</span>
            </label>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">本页小计</div>
        <div class="cfg-panel__body">
          <div class="inv-mini-list">
            <div class="inv-mini-list__item">
              <span>结存数量</span><strong>{{ formatQty(pageQty) }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>结存金额</span><strong>{{ formatMoney(pageAmount) }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>零库存行</span><strong>{{ overview.data.value?.zeroSkuCount ?? 0 }}</strong>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        库存余额
        <span class="cfg-muted">共 {{ balances.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="balances.loading.value"
          empty="没有符合条件的库存结存"
          testid="inv-balances"
        >
          <template #cell-product="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">
              {{ row.productCode ?? '—' }}
              <template v-if="row.specification"> · {{ row.specification }}</template>
            </div>
          </template>
          <template #cell-warehouseName="{ row }">
            <div>{{ row.warehouseName ?? '—' }}</div>
            <div class="cfg-muted">{{ row.locationName || row.locationCode || '默认库位' }}</div>
          </template>
          <template #cell-batchNo="{ row }">
            <span v-if="row.batchNo" class="inv-batch-chip">{{ row.batchNo }}</span>
            <span v-else class="cfg-muted">—</span>
          </template>
          <template #cell-qty="{ row }">
            <span :class="row.belowSafety ? 'inv-shortage' : ''">{{ formatQty(row.qty) }}</span>
          </template>
          <template #cell-lockedQty="{ row }">{{ formatQty(row.lockedQty) }}</template>
          <template #cell-availableQty="{ row }">{{ formatQty(row.availableQty) }}</template>
          <template #cell-safetyStock="{ row }">{{ formatQty(row.safetyStock) }}</template>
          <template #cell-avgCost="{ row }">{{ formatMoney(row.avgCost) }}</template>
          <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <button class="cfg-link" type="button" @click="openIdentity(row)">对账</button>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="balances.data.value.total"
          @change="balances.reload()"
        />
      </div>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="drawerOpen"
    :title="current ? `${current.productName ?? '物料'} · 收发对账` : '收发对账'"
    :width="640"
    @close="drawerOpen = false"
  >
    <div v-if="identityLoading" class="cfg-muted">加载中…</div>
    <template v-else>
      <div class="inv-form-grid">
        <CfgField label="开始日期">
          <input v-model="range.dateFrom" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="结束日期">
          <input v-model="range.dateTo" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="&nbsp;">
          <CfgButton variant="soft" icon="refresh" @click="loadIdentity">重新对账</CfgButton>
        </CfgField>
      </div>

      <div v-if="identity" class="inv-identity" data-testid="inv-identity">
        <div class="inv-identity__cell">
          <div class="inv-identity__label">期初</div>
          <div class="inv-identity__value">{{ formatQty(identity.openingQty) }}</div>
        </div>
        <div class="inv-identity__cell">
          <div class="inv-identity__label">入库</div>
          <div class="inv-identity__value inv-diff-up">{{ formatQty(identity.inQty) }}</div>
        </div>
        <div class="inv-identity__cell">
          <div class="inv-identity__label">出库</div>
          <div class="inv-identity__value inv-diff-down">{{ formatQty(identity.outQty) }}</div>
        </div>
        <div class="inv-identity__cell">
          <div class="inv-identity__label">期末</div>
          <div class="inv-identity__value">{{ formatQty(identity.closingQty) }}</div>
        </div>
        <div class="inv-identity__cell">
          <div class="inv-identity__label">当前结存</div>
          <div class="inv-identity__value">{{ formatQty(identity.balanceQty) }}</div>
        </div>
        <div class="inv-identity__cell">
          <div class="inv-identity__label">差异</div>
          <div
            class="inv-identity__value"
            :class="identity.ok ? '' : 'inv-identity__value--diff'"
          >
            {{ formatQty(identity.diffQty) }}
          </div>
        </div>
      </div>
      <div
        v-if="identity"
        class="inv-identity__verdict"
        :class="identity.ok ? 'inv-identity__verdict--ok' : 'inv-identity__verdict--bad'"
      >
        {{ identity.ok ? '账实相符：期初 + 入库 − 出库 = 结存 ✓' : '账实不符，请核查流水与结存' }}
      </div>

      <div class="inv-section-title">跨仓分布</div>
      <table class="cfg-table">
        <thead>
          <tr><th>仓库</th><th>库位</th><th>批次</th><th class="inv-num">结存</th>
            <th class="inv-num">可用</th><th class="inv-num">金额</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in byProduct?.list ?? []" :key="item.id">
            <td>{{ item.warehouseName ?? '—' }}</td>
            <td>{{ item.locationName || item.locationCode || '—' }}</td>
            <td>
              <span v-if="item.batchNo" class="inv-batch-chip">{{ item.batchNo }}</span>
              <span v-else class="cfg-muted">—</span>
            </td>
            <td class="inv-num">{{ formatQty(item.qty) }}</td>
            <td class="inv-num">{{ formatQty(item.availableQty) }}</td>
            <td class="inv-num">{{ formatMoney(item.amount) }}</td>
          </tr>
          <tr v-if="!byProduct?.list?.length">
            <td colspan="6" class="cfg-muted">该物料暂无结存记录</td>
          </tr>
        </tbody>
      </table>
      <p class="cfg-muted">
        合计 {{ formatQty(byProduct?.totalQty) }} / {{ formatMoney(byProduct?.totalAmount) }}
        <template v-if="identity">· 本仓占比
          {{ formatPercent(
            toNumber(identity.balanceQty) / Math.max(1, toNumber(byProduct?.totalQty)),
          ) }}
        </template>
      </p>
    </template>
  </AppDrawer>
</template>
