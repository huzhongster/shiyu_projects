<script setup lang="ts">
/**
 * FIN-06 订单成本与毛利（FN-016~023）。
 *
 * 一个页面覆盖：订单收入/成本/毛利汇总、成本穿透（材料 + 加工 + 外协 + 分摊）、
 * 实时重算与成本快照冻结。报表口径的 ORDER_MARGIN 由 FN-06 与 RPT-15 共用同一份数据源。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { costApi } from '@/services/costApi'
import type { CostDrill, CostSnapshot, CostSummary, OrderCost } from '@/services/costApi'
import {
  emptyPage,
  formatDate,
  formatMoney,
  formatQty,
  toNumber as costNumber,
} from '@/services/financeApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import FinKpi from '@/modules/fin/components/FinKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/fin/fin.css'

const store = useAppStore()

const filters = reactive({
  keyword: '',
  dateFrom: '',
  dateTo: '',
  onlyLoss: false,
  marginThreshold: '',
})
const page = ref(1)
const pageSize = ref(20)

const EMPTY_SUMMARY: CostSummary = {
  count: 0,
  revenue: 0,
  totalCost: 0,
  grossProfit: 0,
  grossMargin: 0,
  lossCount: 0,
  marginThreshold: 0,
}

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    dateFrom: filters.dateFrom || undefined,
    dateTo: filters.dateTo || undefined,
    onlyLoss: filters.onlyLoss ? 1 : undefined,
    marginThreshold: filters.marginThreshold || undefined,
  }
}

const list = useAsyncData(
  async () => {
    const data = await costApi.orders(query())
    return { ...data, summary: data.summary ?? EMPTY_SUMMARY }
  },
  {
    list: [] as OrderCost[],
    total: 0,
    page: 1,
    pageSize: 20,
    totalPages: 1,
    summary: EMPTY_SUMMARY,
  },
)

const rows = computed(() => list.data.value.list)
const summary = computed<CostSummary>(() => list.data.value.summary ?? EMPTY_SUMMARY)

/** 当前页五类成本占比，用于左侧构成条。 */
const costMix = computed(() => {
  const total = summary.value.totalCost || 0
  return [
    { key: 'materialCost', label: '材料', amount: 0 },
    { key: 'laborCost', label: '人工', amount: 0 },
    { key: 'outsourceCost', label: '外协', amount: 0 },
    { key: 'overheadCost', label: '费用分摊', amount: 0 },
    { key: 'scrapCost', label: '报废', amount: 0 },
  ].map((item) => {
    const amount = rows.value.reduce(
      (sum, row) => sum + costNumber(row[item.key as keyof OrderCost]),
      0,
    )
    return { ...item, amount, percent: total > 0 ? Math.round((amount / total) * 100) : 0 }
  })
})

const columns: TableColumn[] = [
  { key: 'soNo', title: '订单号', minWidth: 150, primary: true },
  { key: 'customerName', title: '客户', minWidth: 150 },
  { key: 'orderDate', title: '下单日期', width: 110, format: (v) => formatDate(v) },
  { key: 'stageLabel', title: '进度', width: 100 },
  { key: 'revenue', title: '收入', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'materialCost', title: '材料', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'laborCost', title: '人工', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'outsourceCost', title: '外协', width: 108, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'overheadCost', title: '费用', width: 108, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'totalCost', title: '总成本', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'grossProfit', title: '毛利', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'grossMargin', title: '毛利率', width: 96, align: 'right', type: 'number',
    format: (v) => `${costNumber(v).toFixed(1)}%` },
  { key: 'ops', title: '操作', width: 120, fixed: 'right' },
]

function reload(): void {
  list.reload()
}

/** 预警线等百分比参数：整数不带小数，非整数保留一位。 */
function percentLabel(value: unknown): string {
  const num = costNumber(value)
  return `${Number.isInteger(num) ? num.toFixed(0) : num.toFixed(1)}%`
}

function applyFilters(): void {
  page.value = 1
  list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.dateFrom = ''
  filters.dateTo = ''
  filters.onlyLoss = false
  filters.marginThreshold = ''
  applyFilters()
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

function exportCsv(): void {
  downloadCsv(
    `订单毛利-${filters.dateFrom || '全部'}-${filters.dateTo || '至今'}`,
    ['订单号', '客户', '下单日期', '进度', '收入', '材料', '人工', '外协', '费用',
      '总成本', '毛利', '毛利率'],
    ['soNo', 'customerName', 'orderDate', 'stageLabel', 'revenue', 'materialCost',
      'laborCost', 'outsourceCost', 'overheadCost', 'totalCost', 'grossProfit',
      'grossMargin'],
    rows.value as unknown as Array<Record<string, unknown>>,
  )
}

onMounted(reload)

/* ------------------------------------------------------------ 成本穿透 */
const drillOpen = ref(false)
const drillLoading = ref(false)
const drill = ref<CostDrill | null>(null)
const drillTarget = ref<OrderCost | null>(null)
const busy = ref(false)

async function openDrill(raw: Record<string, unknown>): Promise<void> {
  const row = raw as unknown as OrderCost
  drillOpen.value = true
  drillLoading.value = true
  drillTarget.value = row
  try {
    drill.value = await costApi.drill(row.soId)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    drillLoading.value = false
  }
}

const materialColumns: TableColumn[] = [
  { key: 'orderNo', title: '领料/入库单', minWidth: 150, primary: true },
  { key: 'bizTypeLabel', title: '业务类型', width: 108 },
  { key: 'productId', title: '物料', width: 88 },
  { key: 'qty', title: '数量', width: 92, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'unitCost', title: '单价', width: 104, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'amount', title: '金额', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'occurAt', title: '发生时间', width: 110, format: (v) => formatDate(v) },
]

const reportColumns: TableColumn[] = [
  { key: 'reportNo', title: '报工单', minWidth: 150, primary: true },
  { key: 'reporterName', title: '报工人', width: 100 },
  { key: 'goodQty', title: '合格数', width: 92, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'durationMin', title: '工时(分)', width: 96, align: 'right', type: 'number' },
  { key: 'wageAmount', title: '计件工资', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'reportDate', title: '日期', width: 110, format: (v) => formatDate(v) },
]

async function collect(row: OrderCost): Promise<void> {
  busy.value = true
  try {
    const next = await costApi.collect(row.soId)
    store.notify(`已重算 ${next.soNo}，总成本 ${formatMoney(next.totalCost)}`, 'success')
    list.reload()
    if (drillTarget.value?.soId === row.soId) {
      drill.value = await costApi.drill(row.soId)
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const freezeOpen = ref(false)
const freezeTarget = ref<OrderCost | null>(null)
const freezeNote = ref('')
const freezeForce = ref(false)

function freeze(row: OrderCost): void {
  freezeTarget.value = row
  freezeNote.value = ''
  freezeForce.value = false
  freezeOpen.value = true
}

async function confirmFreeze(): Promise<void> {
  const row = freezeTarget.value
  if (!row) return
  busy.value = true
  try {
    const snapshot = await costApi.snapshot(row.soId, {
      note: freezeNote.value || undefined,
      force: freezeForce.value ? 1 : undefined,
    })
    store.notify(`已生成快照 ${snapshot.snapshotNo}（${snapshot.statusLabel || '草稿'}）`, 'success')
    freezeOpen.value = false
    snapshots.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* -------------------------------------------------------------- 快照 */
const snapshotsOpen = ref(false)
const snapshots = useAsyncData(
  () => costApi.snapshots({ page: 1, pageSize: 50 }),
  emptyPage<CostSnapshot>(),
)

const snapshotColumns: TableColumn[] = [
  { key: 'snapshotNo', title: '快照号', minWidth: 160, primary: true },
  { key: 'soNo', title: '订单号', minWidth: 140 },
  { key: 'revenue', title: '收入', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'totalCost', title: '总成本', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'grossMargin', title: '毛利率', width: 92, align: 'right', type: 'number',
    format: (v) => `${costNumber(v).toFixed(1)}%` },
  { key: 'statusLabel', title: '状态', width: 84 },
  { key: 'frozenAt', title: '冻结时间', width: 150, format: (v) => formatDate(v) },
  { key: 'note', title: '备注', minWidth: 140 },
]

function openSnapshots(): void {
  snapshotsOpen.value = true
  snapshots.reload()
}
</script>

<template>
  <CfgLayout
    page-id="FIN-06"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reload"
  >
    <template #head>
      <FinKpi label="订单数" :value="summary.count" />
      <FinKpi label="收入合计" :value="formatMoney(summary.revenue)" tone="brand" />
      <FinKpi label="成本合计" :value="formatMoney(summary.totalCost)" />
      <FinKpi label="毛利合计" :value="formatMoney(summary.grossProfit)" />
      <FinKpi
        label="综合毛利率"
        :value="`${costNumber(summary.grossMargin).toFixed(1)}%`"
        :tone="costNumber(summary.grossMargin) < 0 ? 'danger' : 'warn'"
      />
      <FinKpi label="亏损订单" :value="summary.lossCount" tone="danger" />
      <FinKpi
        label="预警线"
        :value="percentLabel(summary.marginThreshold)"
        hint="低于该毛利率视为亏损"
      />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="clipboard" @click="openSnapshots">成本快照</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">成本构成</div>
        <div class="cfg-panel__body">
          <div class="fin-bucket">
            <div v-for="item in costMix" :key="item.key" class="fin-bucket__row">
              <span>{{ item.label }}</span>
              <span class="fin-bucket__track">
                <span class="fin-bucket__bar" :style="{ width: `${item.percent}%` }" />
              </span>
              <span class="fin-bucket__amount">{{ formatMoney(item.amount) }}</span>
            </div>
          </div>
          <p class="fin-note">
            材料按领料数量 × 加权平均成本；人工取报工工时 × 工序单价；
            外协取外协结算；费用按配置的分摊规则计入。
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
              placeholder="订单号 / 客户"
              @keyup.enter="applyFilters"
            />
          </CfgField>
          <CfgField label="下单日期起">
            <AppInput v-model="filters.dateFrom" type="date" />
          </CfgField>
          <CfgField label="下单日期止">
            <AppInput v-model="filters.dateTo" type="date" />
          </CfgField>
          <CfgField label="毛利率预警线" hint="单位 %，例如 20 表示 20%">
            <AppInput v-model="filters.marginThreshold" type="number" placeholder="默认取系统配置" />
          </CfgField>
        </div>
        <div class="fin-inline" style="margin-top: var(--sp-3)">
          <label class="cfg-check">
            <input v-model="filters.onlyLoss" type="checkbox" />
            只看亏损
          </label>
          <CfgButton variant="soft" icon="filter" @click="applyFilters">查询</CfgButton>
          <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
          <span class="fin-note">共 {{ list.data.value.total }} 张订单</span>
        </div>
      </div>
    </div>

    <AppTable
      :rows="rows"
      :columns="columns"
      row-key="soId"
      :loading="list.loading.value"
      :page-start="(page - 1) * pageSize"
      empty="所选条件下没有订单"
      testid="fin-order-margin"
      @row-click="openDrill"
    >
      <template #cell-grossProfit="{ row }">
        <span :class="costNumber(row.grossProfit) < 0 ? 'fin-loss' : 'fin-gain'">
          {{ formatMoney(row.grossProfit) }}
        </span>
      </template>
      <template #cell-grossMargin="{ row }">
        <span :class="costNumber(row.grossMargin) < 0 ? 'fin-loss' : 'fin-strong'">
          {{ costNumber(row.grossMargin).toFixed(1) }}%
        </span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgButton variant="ghost" size="sm" @click="openDrill(row)">穿透</CfgButton>
          <CfgButton variant="ghost" size="sm" :loading="busy" @click="collect(row)">重算</CfgButton>
          <CfgButton variant="soft" size="sm" @click="freeze(row)">快照</CfgButton>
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
    :open="drillOpen"
    :title="drillTarget ? `成本穿透 · ${drillTarget.soNo}` : '成本穿透'"
    :width="640"
    @close="drillOpen = false"
  >
    <div v-if="drillLoading" class="fin-note">加载中…</div>
    <div v-else-if="drill" class="fin-run-result">
      <div class="fin-detail">
        <div class="fin-detail__row"><span>客户</span><strong>{{ drill.order.customerName }}</strong></div>
        <div class="fin-detail__row"><span>进度</span><strong>{{ drill.order.stageLabel }}</strong></div>
        <div class="fin-detail__row"><span>收入</span><strong>{{ formatMoney(drill.order.revenue) }}</strong></div>
        <div class="fin-detail__row"><span>总成本</span><strong>{{ formatMoney(drill.order.totalCost) }}</strong></div>
        <div class="fin-detail__row">
          <span>毛利 / 毛利率</span>
          <strong :class="costNumber(drill.order.grossProfit) < 0 ? 'fin-loss' : 'fin-gain'">
            {{ formatMoney(drill.order.grossProfit) }} ·
            {{ costNumber(drill.order.grossMargin).toFixed(1) }}%
          </strong>
        </div>
        <div class="fin-detail__row">
          <span>工时合计</span>
          <strong>{{ costNumber(drill.hours) > 0 ? `${costNumber(drill.hours).toFixed(1)} h` : '—（纯计件未登记工时）' }}</strong>
        </div>
      </div>

      <div class="fin-section-title">成本构成</div>
      <div class="fin-bucket">
        <div v-for="item in drill.costBreakdown" :key="item.type" class="fin-detail__row">
          <span>{{ item.label }}</span>
          <strong>{{ formatMoney(item.amount) }}</strong>
        </div>
      </div>

      <div class="fin-section-title">工单（{{ drill.workOrders.length }}）</div>
      <div class="fin-detail">
        <div v-for="wo in drill.workOrders" :key="wo.woId" class="fin-detail__row">
          <span>{{ wo.woNo }} · {{ wo.productName }}</span>
          <strong>{{ formatMoney(wo.total) }}</strong>
        </div>
      </div>

      <div class="fin-section-title">材料明细</div>
      <AppTable
        :rows="drill.materials"
        :columns="materialColumns"
        row-key="txnId"
        empty="没有材料消耗"
        testid="fin-drill-materials"
      />

      <div class="fin-section-title">报工与计件</div>
      <AppTable
        :rows="drill.reports"
        :columns="reportColumns"
        row-key="reportId"
        empty="没有报工记录"
        testid="fin-drill-reports"
      />
    </div>
    <p v-else class="fin-note">暂无穿透数据，请先重算成本。</p>
  </AppDrawer>

  <AppDrawer
    :open="snapshotsOpen"
    title="成本快照"
    :width="640"
    @close="snapshotsOpen = false"
  >
    <p class="fin-note">快照冻结当时的收入与五类成本，用于月结归档和事后对账。</p>
    <AppTable
      :rows="snapshots.data.value.list"
      :columns="snapshotColumns"
      row-key="id"
      :loading="snapshots.loading.value"
      empty="还没有冻结过快照"
      testid="fin-snapshots"
    />
  </AppDrawer>

  <AppDrawer
    :open="freezeOpen"
    :title="freezeTarget ? `成本快照 · ${freezeTarget.soNo}` : '成本快照'"
    :width="480"
    show-footer
    :loading="busy"
    confirm-text="冻结快照"
    @close="freezeOpen = false"
    @confirm="confirmFreeze"
  >
    <div class="fin-detail">
      <div class="fin-detail__row">
        <span>客户</span><strong>{{ freezeTarget?.customerName || '—' }}</strong>
      </div>
      <div class="fin-detail__row">
        <span>收入</span><strong>{{ formatMoney(freezeTarget?.revenue) }}</strong>
      </div>
      <div class="fin-detail__row">
        <span>总成本</span><strong>{{ formatMoney(freezeTarget?.totalCost) }}</strong>
      </div>
      <div class="fin-detail__row">
        <span>毛利率</span>
        <strong>{{ costNumber(freezeTarget?.grossMargin).toFixed(1) }}%</strong>
      </div>
    </div>
    <CfgField label="快照备注" hint="可留空，例如「2026-11 月结归档」">
      <AppInput v-model="freezeNote" placeholder="本次冻结的用途或说明" />
    </CfgField>
    <label class="cfg-check">
      <input v-model="freezeForce" type="checkbox" />
      订单未完工仍强制冻结（状态直接为已冻结）
    </label>
    <p class="fin-note">未强制冻结时快照为「草稿」，仅订单整体完工才会自动置为「已冻结」。</p>
  </AppDrawer>
</template>
