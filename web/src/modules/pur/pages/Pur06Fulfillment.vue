<script setup lang="ts">
/**
 * PUR-06 采购履约跟踪
 *
 * 数据源：
 * - `GET /purchase/fulfillment`（在途 PO 行，支持 keyword/supplierId/risk/expectDateStart/End）
 * - `GET /purchase/fulfillment/summary`（按风险分档的汇总）
 * 只读页面：风险分档 normal / warn / overdue 由「要求到货日期 − 今天」推导。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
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
  PO_STATUS,
  PO_STATUS_TONE,
  RISK,
  RISK_RULES,
  RISK_TONE,
} from '@/services/purchaseTypes'
import type { FulfillmentRow, FulfillmentSummary } from '@/services/purchaseTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import PurStatusTag from '@/modules/pur/components/PurStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const router = useRouter()

const EMPTY_SUMMARY: FulfillmentSummary = {
  lineCount: 0,
  supplierCount: 0,
  remainQty: 0,
  remainAmount: 0,
  normal: 0,
  warn: 0,
  overdue: 0,
}

const filters = reactive({
  keyword: '',
  supplierId: '' as string | number,
  risk: '',
  expectDateStart: '',
  expectDateEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    supplierId: filters.supplierId || undefined,
    risk: filters.risk || undefined,
    expectDateStart: filters.expectDateStart || undefined,
    expectDateEnd: filters.expectDateEnd || undefined,
  }
}

const rowsData = useAsyncData(() => purchaseApi.fulfillment(query()), emptyPage<FulfillmentRow>())
const summary = useAsyncData(() => purchaseApi.fulfillmentSummary(), EMPTY_SUMMARY)

const suppliers = ref<ApiOption[]>([])
const rows = computed(() => rowsData.data.value.list)

const columns: TableColumn[] = [
  { key: 'poNo', title: '采购单号', minWidth: 150 },
  { key: 'supplierName', title: '供应商', minWidth: 156 },
  { key: 'productName', title: '物料', minWidth: 168 },
  { key: 'qty', title: '订购', width: 88, align: 'right', type: 'number' },
  { key: 'receivedQty', title: '到货进度', width: 146 },
  { key: 'remainQty', title: '未到', width: 88, align: 'right', type: 'number' },
  { key: 'remainAmount', title: '未到金额', width: 118, align: 'right', type: 'number' },
  { key: 'expectDate', title: '要求到货', width: 116 },
  { key: 'risk', title: '风险', width: 92 },
  { key: 'ops', title: '操作', width: 132, fixed: 'right' },
]

const riskTotal = computed(() => {
  const data = summary.data.value
  return data.normal + data.warn + data.overdue || 1
})

function riskWidth(value: number): string {
  return `${Math.round((value / riskTotal.value) * 100)}%`
}

function reloadAll(): void {
  rowsData.reload()
  summary.reload()
}

function applyFilters(): void {
  page.value = 1
  rowsData.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.supplierId = ''
  filters.risk = ''
  filters.expectDateStart = ''
  filters.expectDateEnd = ''
  applyFilters()
}

function filterRisk(risk: string): void {
  filters.risk = filters.risk === risk ? '' : risk
  applyFilters()
}

function progressOf(row: FulfillmentRow): number {
  const total = toNumber(row.qty)
  if (!total) return 0
  return Math.min(100, (toNumber(row.receivedQty) / total) * 100)
}

function remainText(row: FulfillmentRow): string {
  if (row.remainDays === null) return '无要求日期'
  if (row.remainDays < 0) return `逾期 ${Math.abs(row.remainDays)} 天`
  if (row.remainDays === 0) return '今天到期'
  return `剩 ${row.remainDays} 天`
}

function exportCsv(): void {
  downloadCsv(
    `采购履约-${new Date().toISOString().slice(0, 10)}`,
    ['采购单号', '供应商', '物料编码', '物料', '订购数量', '已到货', '已关闭', '未到货', '未到金额', '要求到货', '风险'],
    ['poNo', 'supplierName', 'productCode', 'productName', 'qty', 'receivedQty', 'closedQty', 'remainQty', 'remainAmount', 'expectDate', 'riskLabel'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

function goOrder(): void {
  router.push({ name: 'pur-01' })
}

function goReceipt(row: FulfillmentRow): void {
  router.push({ name: 'pur-02', query: { poId: String(row.poId) } })
}

onMounted(async () => {
  reloadAll()
  suppliers.value = await fetchOptions('supplier').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="PUR-06"
    :loading="rowsData.loading.value && !rowsData.data.value.list.length"
    :error="rowsData.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="在途明细行" :value="summary.data.value.lineCount" />
      <PurKpi label="涉及供应商" :value="summary.data.value.supplierCount" />
      <PurKpi label="未到数量" :value="formatQty(summary.data.value.remainQty)" />
      <PurKpi label="未到金额" :value="formatMoney(summary.data.value.remainAmount)" tone="brand" />
      <PurKpi label="逾期行" :value="summary.data.value.overdue" tone="danger" />
      <PurKpi label="预警行" :value="summary.data.value.warn" tone="warn" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="truck" @click="goOrder">采购订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">风险分布</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-risk-bar">
              <div class="pur-risk-bar__seg pur-risk-bar__seg--normal" :style="{ width: riskWidth(summary.data.value.normal) }" />
              <div class="pur-risk-bar__seg pur-risk-bar__seg--warn" :style="{ width: riskWidth(summary.data.value.warn) }" />
              <div class="pur-risk-bar__seg pur-risk-bar__seg--overdue" :style="{ width: riskWidth(summary.data.value.overdue) }" />
            </div>
            <div class="pur-risk-legend">
              <button class="cfg-link" type="button" @click="filterRisk('normal')">
                <i style="background: var(--success, #F2681F)" />正常 {{ summary.data.value.normal }}
              </button>
              <button class="cfg-link" type="button" @click="filterRisk('warn')">
                <i style="background: var(--warn, #f59e0b)" />预警 {{ summary.data.value.warn }}
              </button>
              <button class="cfg-link" type="button" @click="filterRisk('overdue')">
                <i style="background: var(--danger, #dc2626)" />逾期 {{ summary.data.value.overdue }}
              </button>
            </div>
            <div class="cfg-muted">点击图例可按风险筛选；再次点击取消筛选。</div>
          </div>
        </div>
      </div>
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
            <CfgField label="供应商">
              <select v-model="filters.supplierId" class="cfg-select" @change="applyFilters">
                <option value="">全部供应商</option>
                <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="风险档位">
              <select v-model="filters.risk" class="cfg-select" @change="applyFilters">
                <option value="">全部风险</option>
                <option v-for="(label, code) in RISK" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <CfgField label="要求到货从">
              <input v-model="filters.expectDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.expectDateEnd" class="cfg-input" type="date" />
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
        在途履约明细
        <span class="cfg-muted">共 {{ rowsData.data.value.total }} 行</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="poLineId"
          :loading="rowsData.loading.value"
          empty="没有在途的采购明细"
          testid="pur-fulfillment"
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
              <div class="pur-progress__bar" :style="{ width: `${progressOf(row)}%` }" />
            </div>
            <span class="cfg-muted">{{ formatQty(row.receivedQty) }} / {{ formatQty(row.qty) }}</span>
          </template>
          <template #cell-remainQty="{ row }">{{ formatQty(row.remainQty) }}</template>
          <template #cell-remainAmount="{ row }">{{ formatMoney(row.remainAmount) }}</template>
          <template #cell-expectDate="{ row }">
            <span :class="row.risk === 'overdue' ? 'cfg-danger' : ''">{{ formatDate(row.expectDate) }}</span>
            <div class="cfg-muted">{{ remainText(row) }}</div>
          </template>
          <template #cell-risk="{ row }">
            <PurStatusTag :code="row.risk" :dict="RISK" :tones="RISK_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" @click="goReceipt(row)">去收货</CfgAction>
            </div>
          </template>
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
        <div class="cfg-panel__head">风险规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="rule in RISK_RULES" :key="rule" class="pur-note">{{ rule }}</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">订单状态</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="code in Object.keys(PO_STATUS)" :key="code" class="pur-mini-list__item">
              <span class="cfg-muted">{{ code }}</span>
              <PurStatusTag :code="code" :dict="PO_STATUS" :tones="PO_STATUS_TONE" />
            </div>
            <div class="cfg-muted">履约跟踪只看已审核与部分执行的订单行。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
