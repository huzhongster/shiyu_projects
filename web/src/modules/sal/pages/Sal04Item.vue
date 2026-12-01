<script setup lang="ts">
/**
 * SAL-04 销售明细
 *
 * 数据源：`GET /sales/items`（订单头 + 明细行联合分页，支持 keyword/status/orderStatus/
 * customerId/productId/deliveryDateStart/deliveryDateEnd）。
 * 写操作：`POST /sales/items/{soLineId}/close`（关闭明细行后不再发货/排产）。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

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
import {
  LINE_STATUS,
  LINE_STATUS_TONE,
  SO_STATUS,
  toOptions,
} from '@/services/salesTypes'
import type { SalesItem } from '@/services/salesTypes'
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
const router = useRouter()

const LINE_OPTIONS = toOptions(LINE_STATUS)
const ORDER_OPTIONS = toOptions(SO_STATUS)

const filters = reactive({
  keyword: '',
  status: '',
  orderStatus: '',
  customerId: '' as string | number,
  deliveryDateStart: '',
  deliveryDateEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    orderStatus: filters.orderStatus || undefined,
    customerId: filters.customerId || undefined,
    deliveryDateStart: filters.deliveryDateStart || undefined,
    deliveryDateEnd: filters.deliveryDateEnd || undefined,
  }
}

const items = useAsyncData(() => salesApi.items(query()), emptyPage<SalesItem>())

const stats = useAsyncData(
  async () => {
    const [total, open, partial, closed] = await Promise.all([
      salesApi.items({ page: 1, pageSize: 1 }),
      salesApi.items({ page: 1, pageSize: 1, status: 'OPEN' }),
      salesApi.items({ page: 1, pageSize: 1, status: 'PARTIAL' }),
      salesApi.items({ page: 1, pageSize: 1, status: 'CLOSED' }),
    ])
    return { total: total.total, open: open.total, partial: partial.total, closed: closed.total }
  },
  { total: 0, open: 0, partial: 0, closed: 0 },
)

const customers = ref<ApiOption[]>([])
const rows = computed(() => items.data.value.list)
const remainQty = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.remainQty), 0))
const remainAmount = computed(() =>
  rows.value.reduce((sum, row) => sum + toNumber(row.remainQty) * toNumber(row.price), 0),
)

const columns: TableColumn[] = [
  { key: 'soNo', title: '订单号', minWidth: 150 },
  { key: 'customerName', title: '客户', minWidth: 160 },
  { key: 'productName', title: '产品', minWidth: 170 },
  { key: 'qty', title: '订单数量', width: 96, align: 'right', type: 'number' },
  { key: 'shippedQty', title: '已发货', width: 90, align: 'right', type: 'number' },
  { key: 'remainQty', title: '未发货', width: 96, align: 'right', type: 'number' },
  { key: 'price', title: '单价', width: 100, align: 'right', type: 'number' },
  { key: 'amount', title: '金额', width: 116, align: 'right', type: 'number' },
  { key: 'deliveryDate', title: '交货日期', width: 112 },
  { key: 'lineStatus', title: '行状态', width: 96 },
  { key: 'ops', title: '操作', width: 170, fixed: 'right' },
]

function reloadAll(): void {
  items.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  items.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.orderStatus = ''
  filters.customerId = ''
  filters.deliveryDateStart = ''
  filters.deliveryDateEnd = ''
  applyFilters()
}

function ratio(row: SalesItem): number {
  const total = toNumber(row.qty)
  if (!total) return 0
  return Math.min(100, (toNumber(row.shippedQty) / total) * 100)
}

function isOverdue(row: SalesItem): boolean {
  if (!row.deliveryDate) return false
  if (['CLOSED', 'CANCELLED', 'DONE'].includes(row.orderStatus)) return false
  if (toNumber(row.remainQty) <= 0) return false
  return new Date(`${row.deliveryDate.slice(0, 10)}T23:59:59`).getTime() < Date.now()
}

function exportCsv(): void {
  downloadCsv(
    `销售明细-${new Date().toISOString().slice(0, 10)}`,
    ['订单号', '客户', '产品编码', '产品', '订单数量', '已发货', '未发货', '单价', '金额', '交货日期', '行状态'],
    ['soNo', 'customerName', 'productCode', 'productName', 'qty', 'shippedQty', 'remainQty', 'price', 'amount', 'deliveryDate', 'lineStatusLabel'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

const busyId = ref<number | null>(null)

async function closeLine(row: SalesItem): Promise<void> {
  if (!window.confirm(`确认关闭明细行「${row.productName ?? ''}」（未发 ${formatQty(row.remainQty)}）？关闭后不可再发货。`)) {
    return
  }
  busyId.value = row.soLineId
  try {
    await salesApi.closeItem(row.soLineId)
    store.notify('明细行已关闭', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function goShipment(row: SalesItem): void {
  router.push({ name: 'sal-02', query: { soId: String(row.soId) } })
}

function goOrder(): void {
  router.push({ name: 'sal-01' })
}

onMounted(async () => {
  reloadAll()
  customers.value = await fetchOptions('customer').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="SAL-04"
    :loading="items.loading.value && !items.data.value.list.length"
    :error="items.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="明细行总数" :value="stats.data.value.total" />
      <SalKpi label="待发货" :value="stats.data.value.open" tone="warn" />
      <SalKpi label="部分发货" :value="stats.data.value.partial" tone="brand" />
      <SalKpi label="已完成" :value="stats.data.value.closed" />
      <SalKpi label="本页待发金额" :value="formatMoney(remainAmount)" />
      <span class="cfg-muted">行级视图：一张订单的多行可分别发货、分别关闭。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="factory" @click="goOrder">销售订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="订单号 / 客户 / 产品">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="行状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in LINE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="订单状态">
              <select v-model="filters.orderStatus" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in ORDER_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="客户">
              <select v-model="filters.customerId" class="cfg-select" @change="applyFilters">
                <option value="">全部客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="交货日期从">
              <input v-model="filters.deliveryDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.deliveryDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">本页汇总</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-mini-list__item">
              <span class="cfg-muted">未发货数量</span>
              <span class="cfg-mono">{{ formatQty(remainQty) }}</span>
            </div>
            <div class="sal-mini-list__item">
              <span class="cfg-muted">未发货金额</span>
              <span class="cfg-mono">{{ formatMoney(remainAmount) }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        销售明细
        <span class="cfg-muted">共 {{ items.data.value.total }} 行</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="soLineId"
          :loading="items.loading.value"
          empty="没有符合条件的明细行"
          testid="sal-items"
        >
          <template #cell-soNo="{ row }">
            <span class="cfg-mono">{{ row.soNo }}</span>
            <div class="cfg-muted">{{ formatDate(row.orderDate) }}</div>
          </template>
          <template #cell-customerName="{ row }">{{ row.customerName ?? '—' }}</template>
          <template #cell-productName="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
          </template>
          <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
          <template #cell-shippedQty="{ row }">
            <div class="sal-progress">
              <div class="sal-progress__bar" :style="{ width: `${ratio(row)}%` }" />
            </div>
            <span class="cfg-muted">{{ formatQty(row.shippedQty) }}</span>
          </template>
          <template #cell-remainQty="{ row }">
            <span :class="toNumber(row.remainQty) > 0 ? '' : 'cfg-muted'">{{ formatQty(row.remainQty) }}</span>
          </template>
          <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
          <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
          <template #cell-deliveryDate="{ row }">
            <span :class="isOverdue(row) ? 'cfg-danger' : ''">{{ formatDate(row.deliveryDate) }}</span>
          </template>
          <template #cell-lineStatus="{ row }">
            <SalStatusTag :code="row.lineStatus" :dict="LINE_STATUS" :tones="LINE_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="toNumber(row.remainQty) > 0 && !['CLOSED', 'CANCELLED', 'DRAFT'].includes(row.orderStatus)"
                tone="brand"
                @click="goShipment(row)"
              >
                去发货
              </CfgAction>
              <CfgAction
                v-if="toNumber(row.remainQty) > 0 && row.lineStatus !== 'CLOSED'"
                tone="warn"
                :disabled="busyId === row.soLineId"
                @click="closeLine(row)"
              >
                关闭行
              </CfgAction>
              <span v-if="toNumber(row.remainQty) <= 0" class="cfg-muted">已完成</span>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="items.data.value.total"
          @change="items.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">行状态口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-mini-list">
              <div v-for="(label, code) in LINE_STATUS" :key="code" class="sal-mini-list__item">
                <span class="cfg-muted">{{ code }}</span>
                <span>{{ label }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">关闭规则</div>
        <div class="cfg-panel__body">
          <div class="sal-note">关闭明细行只影响该行的未发数量，其余明细行不受影响；关闭后不再参与发货与排产。</div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
