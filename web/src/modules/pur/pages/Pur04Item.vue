<script setup lang="ts">
/**
 * PUR-04 采购明细（订单行视图）
 *
 * 数据源：
 * - `GET /purchase/items`（订单头 + 明细行联合分页，支持 keyword/supplierId/productId/status/
 *   lineStatus/expectDateStart/expectDateEnd/onlyOpen/onlyOverdue）
 * - `GET /purchase/items/summary`（同条件汇总）
 * 写操作：`POST /purchase/items/{poLineId}/close`（关闭行后剩余数量不再到货，BR-PUR-030）。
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
  purchaseApi,
  toNumber,
} from '@/services/purchaseApi'
import type { ApiOption } from '@/services/purchaseApi'
import {
  LINE_STATUS,
  LINE_STATUS_TONE,
  PO_STATUS,
  toOptions,
} from '@/services/purchaseTypes'
import type { PurchaseItem, PurchaseItemSummary } from '@/services/purchaseTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import PurStatusTag from '@/modules/pur/components/PurStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const store = useAppStore()
const router = useRouter()

const LINE_OPTIONS = toOptions(LINE_STATUS).map((item) => ({
  value: item.value,
  // `NOT_EXECUTED` 与 `OPEN` 的业务文案相同，下拉里加后缀区分，避免出现两个「未到货」
  label: item.value === 'OPEN' ? `${item.label}（执行中）` : item.label,
}))
const ORDER_OPTIONS = toOptions(PO_STATUS)

const EMPTY_SUMMARY: PurchaseItemSummary = {
  lineCount: 0,
  openLineCount: 0,
  overdueLineCount: 0,
  totalQty: 0,
  receivedQty: 0,
  remainQty: 0,
  remainAmount: 0,
}

const filters = reactive({
  keyword: '',
  status: '',
  lineStatus: '',
  supplierId: '' as string | number,
  expectDateStart: '',
  expectDateEnd: '',
  onlyOpen: true,
  onlyOverdue: false,
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    lineStatus: filters.lineStatus || undefined,
    supplierId: filters.supplierId || undefined,
    expectDateStart: filters.expectDateStart || undefined,
    expectDateEnd: filters.expectDateEnd || undefined,
    onlyOpen: filters.onlyOpen || undefined,
    onlyOverdue: filters.onlyOverdue || undefined,
  }
}

const items = useAsyncData(() => purchaseApi.items(query()), emptyPage<PurchaseItem>())
const summary = useAsyncData(() => purchaseApi.itemsSummary(query()), EMPTY_SUMMARY)

const suppliers = ref<ApiOption[]>([])
const rows = computed(() => items.data.value.list)

const columns: TableColumn[] = [
  { key: 'poNo', title: '采购单号', minWidth: 150 },
  { key: 'supplierName', title: '供应商', minWidth: 156 },
  { key: 'productName', title: '物料', minWidth: 170 },
  { key: 'qty', title: '订购数量', width: 96, align: 'right', type: 'number' },
  { key: 'receivedQty', title: '已到货', width: 146 },
  { key: 'remainQty', title: '未到货', width: 96, align: 'right', type: 'number' },
  { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
  { key: 'amount', title: '金额', width: 112, align: 'right', type: 'number' },
  { key: 'expectDate', title: '要求到货', width: 116 },
  { key: 'lineStatus', title: '行状态', width: 100 },
  { key: 'ops', title: '操作', width: 160, fixed: 'right' },
]

function reloadAll(): void {
  items.reload()
  summary.reload()
}

function applyFilters(): void {
  page.value = 1
  reloadAll()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.lineStatus = ''
  filters.supplierId = ''
  filters.expectDateStart = ''
  filters.expectDateEnd = ''
  filters.onlyOpen = true
  filters.onlyOverdue = false
  applyFilters()
}

function ratio(row: PurchaseItem): number {
  const total = toNumber(row.qty)
  if (!total) return 0
  return Math.min(100, (toNumber(row.receivedQty) / total) * 100)
}

function overdueText(row: PurchaseItem): string {
  if (!row.overdue) return '—'
  const days = row.remainDays === null ? 0 : Math.abs(row.remainDays)
  return `逾期 ${days} 天`
}

function exportCsv(): void {
  downloadCsv(
    `采购明细-${new Date().toISOString().slice(0, 10)}`,
    ['采购单号', '供应商', '物料编码', '物料', '订购数量', '已到货', '已关闭', '未到货', '单价', '金额', '要求到货', '行状态'],
    ['poNo', 'supplierName', 'productCode', 'productName', 'qty', 'receivedQty', 'closedQty', 'remainQty', 'price', 'amount', 'expectDate', 'lineStatusLabel'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

const busyId = ref<number | null>(null)

async function closeLine(row: PurchaseItem): Promise<void> {
  const reason = window.prompt(
    `关闭明细行「${row.productName ?? ''}」，未到货 ${formatQty(row.remainQty)} 将不再执行。\n请填写关闭原因：`,
    '需求取消',
  )
  if (reason === null) return
  busyId.value = row.poLineId
  try {
    await purchaseApi.closeItem(row.poLineId, { reason: reason || '需求取消' })
    store.notify('明细行已关闭', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function goReceipt(row: PurchaseItem): void {
  router.push({ name: 'pur-02', query: { poId: String(row.poId) } })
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
    page-id="PUR-04"
    :loading="items.loading.value && !items.data.value.list.length"
    :error="items.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="明细行总数" :value="summary.data.value.lineCount" />
      <PurKpi label="未到货行" :value="summary.data.value.openLineCount" tone="warn" />
      <PurKpi label="逾期行" :value="summary.data.value.overdueLineCount" tone="danger" />
      <PurKpi label="未到数量" :value="formatQty(summary.data.value.remainQty)" />
      <PurKpi label="未到金额" :value="formatMoney(summary.data.value.remainAmount)" tone="brand" />
      <span class="cfg-muted">行级视图：一张采购单的多行可分别到货、分别关闭。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="truck" @click="goOrder">采购订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="采购单号 / 供应商 / 物料">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="行状态">
              <select v-model="filters.lineStatus" class="cfg-select" @change="applyFilters">
                <option value="">全部行状态</option>
                <option v-for="item in LINE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="订单状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部订单状态</option>
                <option v-for="item in ORDER_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="供应商">
              <select v-model="filters.supplierId" class="cfg-select" @change="applyFilters">
                <option value="">全部供应商</option>
                <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="要求到货从">
              <input v-model="filters.expectDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.expectDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <label class="cfg-inline" style="gap: 6px">
              <input v-model="filters.onlyOpen" type="checkbox" @change="applyFilters" />
              <span class="cfg-muted">只看未到货</span>
            </label>
            <label class="cfg-inline" style="gap: 6px">
              <input v-model="filters.onlyOverdue" type="checkbox" @change="applyFilters" />
              <span class="cfg-muted">只看逾期</span>
            </label>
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
            <div class="pur-mini-list__item">
              <span class="cfg-muted">未到货数量</span>
              <span class="cfg-mono">{{ formatQty(summary.data.value.remainQty) }}</span>
            </div>
            <div class="pur-mini-list__item">
              <span class="cfg-muted">未到货金额</span>
              <span class="cfg-mono">{{ formatMoney(summary.data.value.remainAmount) }}</span>
            </div>
            <div class="pur-mini-list__item">
              <span class="cfg-muted">逾期行数</span>
              <span class="cfg-mono">{{ summary.data.value.overdueLineCount }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        采购明细
        <span class="cfg-muted">共 {{ items.data.value.total }} 行</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="poLineId"
          :loading="items.loading.value"
          empty="没有符合条件的明细行"
          testid="pur-items"
        >
          <template #cell-poNo="{ row }">
            <span class="cfg-mono">{{ row.poNo }}</span>
            <div class="cfg-muted">{{ formatDate(row.orderDate) }}</div>
          </template>
          <template #cell-supplierName="{ row }">{{ row.supplierName ?? '—' }}</template>
          <template #cell-productName="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
          </template>
          <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
          <template #cell-receivedQty="{ row }">
            <div class="pur-progress">
              <div class="pur-progress__bar" :style="{ width: `${ratio(row)}%` }" />
            </div>
            <span class="cfg-muted">{{ formatQty(row.receivedQty) }} / {{ formatQty(row.qty) }}</span>
          </template>
          <template #cell-remainQty="{ row }">
            <span :class="toNumber(row.remainQty) > 0 ? '' : 'cfg-muted'">{{ formatQty(row.remainQty) }}</span>
          </template>
          <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
          <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
          <template #cell-expectDate="{ row }">
            <span :class="row.overdue ? 'cfg-danger' : ''">{{ formatDate(row.expectDate) }}</span>
            <div v-if="row.overdue" class="cfg-danger">{{ overdueText(row) }}</div>
          </template>
          <template #cell-lineStatus="{ row }">
            <PurStatusTag :code="row.lineStatus" :dict="LINE_STATUS" :tones="LINE_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="toNumber(row.remainQty) > 0 && row.lineStatus !== 'CLOSED'"
                tone="brand"
                @click="goReceipt(row)"
              >
                去收货
              </CfgAction>
              <CfgAction
                v-if="toNumber(row.remainQty) > 0 && row.lineStatus !== 'CLOSED'"
                tone="warn"
                :disabled="busyId === row.poLineId"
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
            <div class="pur-mini-list">
              <div v-for="(label, code) in LINE_STATUS" :key="code" class="pur-mini-list__item">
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
          <div class="pur-note">
            关闭明细行只影响该行的未到数量，其余明细行不受影响；关闭后不再参与收货与逾期统计。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
