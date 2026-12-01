<script setup lang="ts">
/**
 * SAL-03 履约助手
 *
 * 数据源：
 * - `GET /sales/fulfillment`（分页，keyword/risk/stockState/kittingState/customerId/soNo/
 *   deliveryDateStart/deliveryDateEnd/onlyShortage）
 * - `GET /sales/fulfillment/summary`（风险分布与待发数量）
 * - `GET /sales/fulfillment/{soLineId}/requirement`（需求测算）
 * - `GET /sales/fulfillment/{soLineId}/kitting`（齐套计算）
 * 写操作：`POST /sales/fulfillment/{soLineId}/arrange`、`POST /sales/fulfillment/arrange-batch`。
 * 规则：风险 = 逾期（交期已过且未发完）/ 预警（剩余天数 < 生产周期 × 1.2）/ 正常。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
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
  KITTING_STATE,
  RISK,
  RISK_RULES,
  RISK_TONE,
  STOCK_STATE,
  toOptions,
} from '@/services/salesTypes'
import type {
  FulfillmentRow,
  FulfillmentSummary,
  KittingView,
  RequirementView,
} from '@/services/salesTypes'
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

const RISK_OPTIONS = toOptions(RISK)
const STOCK_OPTIONS = toOptions(STOCK_STATE)
const KITTING_OPTIONS = toOptions(KITTING_STATE)

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  risk: '',
  stockState: '',
  kittingState: '',
  customerId: '' as string | number,
  onlyShortage: false,
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    risk: filters.risk || undefined,
    stockState: filters.stockState || undefined,
    kittingState: filters.kittingState || undefined,
    customerId: filters.customerId || undefined,
    onlyShortage: filters.onlyShortage ? 'true' : undefined,
  }
}

const rowsData = useAsyncData(() => salesApi.fulfillment(query()), emptyPage<FulfillmentRow>())
const summary = useAsyncData<FulfillmentSummary>(
  () => salesApi.fulfillmentSummary(),
  {
    total: 0,
    normal: 0,
    warn: 0,
    overdue: 0,
    shortageRows: 0,
    noWorkOrderRows: 0,
    pendingQty: 0,
  },
)

const customers = ref<ApiOption[]>([])
const rows = computed(() => rowsData.data.value.list)

const riskSegments = computed(() => {
  const data = summary.data.value
  const total = data.total || 1
  return [
    { key: 'normal', label: '正常', value: data.normal, pct: (data.normal / total) * 100, tone: 'normal' },
    { key: 'warn', label: '预警', value: data.warn, pct: (data.warn / total) * 100, tone: 'warn' },
    { key: 'overdue', label: '逾期', value: data.overdue, pct: (data.overdue / total) * 100, tone: 'overdue' },
  ]
})

const columns: TableColumn[] = [
  { key: 'pick', title: '选', width: 48 },
  { key: 'soNo', title: '订单号', minWidth: 140 },
  { key: 'customerName', title: '客户', minWidth: 155 },
  { key: 'productName', title: '产品', minWidth: 165 },
  { key: 'remainQty', title: '待发', width: 84, align: 'right', type: 'number' },
  { key: 'deliveryDate', title: '交期', width: 150 },
  { key: 'stock', title: '库存', width: 132 },
  { key: 'kittingState', title: '齐套', width: 92 },
  { key: 'progress', title: '生产进度', width: 150 },
  { key: 'expectedFinish', title: '预计完工', width: 112 },
  { key: 'risk', title: '风险', width: 92 },
  { key: 'ops', title: '操作', width: 240, fixed: 'right' },
]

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
  filters.risk = ''
  filters.stockState = ''
  filters.kittingState = ''
  filters.customerId = ''
  filters.onlyShortage = false
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `履约助手-${new Date().toISOString().slice(0, 10)}`,
    ['订单号', '客户', '产品', '待发数量', '交期', '剩余天数', '现存量', '可用量', '短缺', '风险', '预计完工'],
    ['soNo', 'customerName', 'productName', 'remainQty', 'deliveryDate', 'remainDays', 'onHandQty', 'availableQty', 'shortageQty', 'riskLabel', 'expectedFinish'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 批量选择 */
const selected = ref<number[]>([])

function isSelected(row: FulfillmentRow): boolean {
  return selected.value.includes(row.soLineId)
}

function toggle(row: FulfillmentRow): void {
  if (isSelected(row)) selected.value = selected.value.filter((id) => id !== row.soLineId)
  else selected.value = [...selected.value, row.soLineId]
}

function selectAllShortage(): void {
  selected.value = rows.value.filter((row) => row.stockState === 'SHORT').map((row) => row.soLineId)
}

function clearSelection(): void {
  selected.value = []
}

/* ------------------------------------------------------------------ 需求测算 */
const reqOpen = ref(false)
const reqLoading = ref(false)
const requirement = ref<RequirementView | null>(null)

async function openRequirement(row: FulfillmentRow): Promise<void> {
  reqOpen.value = true
  reqLoading.value = true
  requirement.value = null
  try {
    requirement.value = await salesApi.requirement(row.soLineId)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    reqOpen.value = false
  } finally {
    reqLoading.value = false
  }
}

/* ------------------------------------------------------------------ 齐套计算 */
const kitOpen = ref(false)
const kitLoading = ref(false)
const kitting = ref<KittingView | null>(null)

async function openKitting(row: FulfillmentRow): Promise<void> {
  kitOpen.value = true
  kitLoading.value = true
  kitting.value = null
  try {
    kitting.value = await salesApi.kittingCalc(row.soLineId)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    kitOpen.value = false
  } finally {
    kitLoading.value = false
  }
}

/* ------------------------------------------------------------------ 安排生产 */
const arrangeOpen = ref(false)
const arrangeSaving = ref(false)
const arrangeError = ref('')
const arrangeTarget = ref<FulfillmentRow | null>(null)
const arrangeQty = ref<string | number>(0)

function openArrange(row: FulfillmentRow): void {
  arrangeTarget.value = row
  arrangeQty.value = row.arrangeQty || row.remainQty
  arrangeError.value = ''
  arrangeOpen.value = true
}

async function submitArrange(): Promise<void> {
  const target = arrangeTarget.value
  if (!target) return
  const qty = toNumber(arrangeQty.value)
  if (qty <= 0) {
    arrangeError.value = '安排数量必须大于 0'
    return
  }
  if (qty > toNumber(target.remainQty)) {
    arrangeError.value = `安排数量不能超过待发数量 ${formatQty(target.remainQty)}`
    return
  }
  arrangeSaving.value = true
  try {
    await salesApi.arrange(target.soLineId, { qty })
    store.notify('已生成生产工单', 'success')
    arrangeOpen.value = false
    reloadAll()
  } catch (error) {
    arrangeError.value = errorMessage(error)
  } finally {
    arrangeSaving.value = false
  }
}

/* ------------------------------------------------------------------ 批量安排 */
const batchOpen = ref(false)
const batchSaving = ref(false)
const batchError = ref('')

function openBatch(): void {
  if (!selected.value.length) {
    store.notify('请先勾选需要安排生产的明细', 'error')
    return
  }
  batchError.value = ''
  batchOpen.value = true
}

async function submitBatch(): Promise<void> {
  batchSaving.value = true
  try {
    const result = await salesApi.arrangeBatch({ soLineIds: selected.value })
    store.notify(`批量安排完成：新建 ${result.created} 张工单，跳过 ${result.skipped} 行`, 'success')
    batchOpen.value = false
    selected.value = []
    reloadAll()
  } catch (error) {
    batchError.value = errorMessage(error)
  } finally {
    batchSaving.value = false
  }
}

onMounted(async () => {
  reloadAll()
  customers.value = await fetchOptions('customer').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="SAL-03"
    :loading="rowsData.loading.value && !rowsData.data.value.list.length"
    :error="rowsData.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="待履约明细" :value="summary.data.value.total" />
      <SalKpi label="正常" :value="summary.data.value.normal" />
      <SalKpi label="预警" :value="summary.data.value.warn" tone="warn" />
      <SalKpi label="逾期" :value="summary.data.value.overdue" tone="danger" />
      <SalKpi label="缺料行" :value="summary.data.value.shortageRows" tone="warn" />
      <SalKpi label="待发数量" :value="formatQty(summary.data.value.pendingQty)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="check" @click="selectAllShortage">全选缺料行</CfgButton>
      <CfgButton variant="primary" icon="factory" @click="openBatch">
        批量安排生产{{ selected.length ? `（${selected.length}）` : '' }}
      </CfgButton>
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
            <CfgField label="风险">
              <select v-model="filters.risk" class="cfg-select" @change="applyFilters">
                <option value="">全部风险</option>
                <option v-for="item in RISK_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="库存状态">
              <select v-model="filters.stockState" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STOCK_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="齐套状态">
              <select v-model="filters.kittingState" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in KITTING_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="客户">
              <select v-model="filters.customerId" class="cfg-select" @change="applyFilters">
                <option value="">全部客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="仅看缺料">
              <label class="cfg-inline" style="gap: 6px">
                <input v-model="filters.onlyShortage" type="checkbox" @change="applyFilters" />
                <span>只看库存不足的行</span>
              </label>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">风险分布</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-risk-bar">
              <div
                v-for="seg in riskSegments"
                :key="seg.key"
                class="sal-risk-bar__seg"
                :class="`sal-risk-bar__seg--${seg.tone}`"
                :style="{ width: `${seg.pct}%` }"
                :title="`${seg.label} ${seg.value}`"
              />
            </div>
            <div class="sal-risk-legend">
              <span v-for="seg in riskSegments" :key="seg.key">
                <i :style="{ background: seg.tone === 'normal' ? 'var(--success)' : seg.tone === 'warn' ? 'var(--warn)' : 'var(--danger)' }" />
                {{ seg.label }} {{ seg.value }}
              </span>
            </div>
            <div class="sal-mini-list__item">
              <span class="cfg-muted">尚无生产工单</span>
              <span class="cfg-mono">{{ summary.data.value.noWorkOrderRows }} 行</span>
            </div>
            <div class="cfg-inline">
              <CfgButton variant="ghost" @click="clearSelection">清空选择</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        履约明细
        <span class="cfg-muted">共 {{ rowsData.data.value.total }} 行（已选 {{ selected.length }}）</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="soLineId"
          :loading="rowsData.loading.value"
          empty="没有符合条件的履约明细"
          testid="sal-fulfillment"
        >
          <template #cell-pick="{ row }">
            <input type="checkbox" :checked="isSelected(row)" @change="toggle(row)" />
          </template>
          <template #cell-soNo="{ row }">
            <div class="cfg-mono">{{ row.soNo }}</div>
            <span class="cfg-muted">第 {{ row.seq }} 行</span>
          </template>
          <template #cell-customerName="{ row }">{{ row.customerName ?? '—' }}</template>
          <template #cell-productName="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
          </template>
          <template #cell-remainQty="{ row }">
            <div class="cfg-mono">{{ formatQty(row.remainQty) }}</div>
            <span class="cfg-muted">{{ formatMoney(row.amount) }}</span>
          </template>
          <template #cell-deliveryDate="{ row }">
            <div>{{ formatDate(row.deliveryDate) }}</div>
            <span :class="row.remainDays < 0 ? 'cfg-danger' : row.remainDays < 3 ? 'cfg-muted' : 'cfg-muted'">
              {{ row.remainDays >= 0 ? `剩 ${row.remainDays} 天` : `逾期 ${Math.abs(row.remainDays)} 天` }}
            </span>
          </template>
          <template #cell-stock="{ row }">
            <div class="cfg-inline" style="gap: 6px">
              <SalStatusTag :code="row.stockState" :dict="STOCK_STATE" :tones="{ ENOUGH: 'done', SHORT: 'delay' }" />
              <span class="cfg-muted cfg-mono">{{ formatQty(row.availableQty) }}</span>
            </div>
            <span v-if="toNumber(row.shortageQty) > 0" class="cfg-danger">
              缺 {{ formatQty(row.shortageQty) }}
            </span>
            <span v-else class="cfg-muted">现存 {{ formatQty(row.onHandQty) }}</span>
          </template>
          <template #cell-kittingState="{ row }">
            <SalStatusTag
              :code="row.kittingState"
              :dict="KITTING_STATE"
              :tones="{ READY: 'done', SHORT: 'warning', NONE: 'neutral' }"
            />
          </template>
          <template #cell-progress="{ row }">
            <div class="sal-progress">
              <div class="sal-progress__bar" :style="{ width: `${Math.min(100, toNumber(row.progress))}%` }" />
            </div>
            <span class="cfg-muted">
              已产 {{ formatQty(row.goodQty) }} / 计划 {{ formatQty(row.plannedQty) }}
              <template v-if="row.workOrderNos?.length"> · {{ row.workOrderNos.length }} 张工单</template>
            </span>
          </template>
          <template #cell-expectedFinish="{ row }">
            <span :class="row.expectedFinish && row.deliveryDate && row.expectedFinish > row.deliveryDate ? 'cfg-danger' : ''">
              {{ formatDate(row.expectedFinish) }}
            </span>
          </template>
          <template #cell-risk="{ row }">
            <SalStatusTag :code="row.risk" :dict="RISK" :tones="RISK_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openRequirement(row)">需求测算</CfgAction>
              <CfgAction tone="neutral" @click="openKitting(row)">齐套</CfgAction>
              <CfgAction tone="brand" @click="openArrange(row)">安排生产</CfgAction>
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
        <div class="cfg-panel__head">风险判定规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="rule in RISK_RULES" :key="rule" class="sal-note">{{ rule }}</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">安排口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-note">默认安排数量 = 待发数量 − 在产未完工数量，库存充足时可为 0（无需排产）。</div>
            <div class="sal-mini-list__item">
              <span class="cfg-muted">本次勾选</span>
              <span class="cfg-mono">{{ selected.length }} 行</span>
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 需求测算 -->
  <AppModal :open="reqOpen" title="需求测算" :width="560" :show-footer="false" @close="reqOpen = false">
    <div class="cfg-stack">
      <div v-if="reqLoading" class="cfg-muted">计算中…</div>
      <template v-else-if="requirement">
        <div class="cfg-inline" style="justify-content: space-between">
          <span class="cfg-mono">{{ requirement.soNo }}</span>
          <span>{{ requirement.customerName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">产品</span>
          <span class="cfg-kv__value">{{ requirement.productName }}（{{ requirement.productCode }}）</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">未发明细</span>
          <span class="cfg-kv__value cfg-mono">
            {{ formatQty(requirement.remainQty) }} · 交期 {{ formatDate(requirement.deliveryDate) }}（剩 {{ requirement.remainDays }} 天）
          </span>
        </div>
        <div class="sal-form-grid">
          <div class="cfg-kv">
            <span class="cfg-kv__label">现存量</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(requirement.onHandQty) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">安全库存</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(requirement.safetyStock) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">在产需求</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(requirement.wipDemand) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">占用数量</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(requirement.lockedQty) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">在途数量</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(requirement.onWayQty) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">生产周期</span>
            <span class="cfg-kv__value">{{ requirement.leadDays ? `${requirement.leadDays} 天` : '未维护' }}</span>
          </div>
        </div>
        <div class="cfg-panel">
          <div class="cfg-panel__body">
            <div class="cfg-inline" style="justify-content: space-between">
              <span>建议生产数量</span>
              <span class="sal-cash">{{ formatQty(requirement.netDemand) }}</span>
            </div>
            <div v-if="requirement.formula" class="cfg-muted" style="margin-top: 6px">
              计算口径：{{ requirement.formula }}
            </div>
          </div>
        </div>
        <div class="cfg-inline" style="justify-content: flex-end">
          <CfgButton variant="ghost" @click="reqOpen = false">关闭</CfgButton>
        </div>
      </template>
    </div>
  </AppModal>

  <!-- 齐套计算 -->
  <AppModal :open="kitOpen" title="齐套计算" :width="720" :show-footer="false" @close="kitOpen = false">
    <div class="cfg-stack">
      <div v-if="kitLoading" class="cfg-muted">计算中…</div>
      <template v-else-if="kitting">
        <div class="cfg-inline" style="justify-content: space-between">
          <span>
            BOM：<span class="cfg-mono">{{ kitting.bomCode ?? '未维护' }}</span>
          </span>
          <SalStatusTag
            :code="kitting.state"
            :dict="KITTING_STATE"
            :tones="{ READY: 'done', SHORT: 'warning', NONE: 'neutral' }"
            dot
            size="md"
          />
        </div>
        <div class="cfg-muted">
          需求 {{ formatQty(kitting.demandQty) }} · 齐套 {{ kitting.itemReady }} / {{ kitting.itemTotal }} 项
        </div>
        <AppTable
          :rows="kitting.items"
          :columns="[
            { key: 'materialName', title: '物料', minWidth: 160 },
            { key: 'qtyPerUnit', title: '单耗', width: 84, align: 'right', type: 'number' },
            { key: 'lossRate', title: '损耗率', width: 84, align: 'right', type: 'number' },
            { key: 'requireQty', title: '需求量', width: 96, align: 'right', type: 'number' },
            { key: 'onHandQty', title: '现存量', width: 96, align: 'right', type: 'number' },
            { key: 'shortageQty', title: '短缺', width: 96, align: 'right', type: 'number' },
            { key: 'enough', title: '齐套', width: 84 },
          ]"
          row-key="materialId"
          empty="没有 BOM 明细"
        >
          <template #cell-materialName="{ row }">
            <div>{{ row.materialName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ row.materialCode ?? '' }}</span>
          </template>
          <template #cell-qtyPerUnit="{ row }">{{ formatQty(row.qtyPerUnit) }}</template>
          <template #cell-lossRate="{ row }">
            {{ (toNumber(row.lossRate) * 100).toFixed(1) }}%
          </template>
          <template #cell-requireQty="{ row }">{{ formatQty(row.requireQty) }}</template>
          <template #cell-onHandQty="{ row }">{{ formatQty(row.onHandQty) }}</template>
          <template #cell-shortageQty="{ row }">
            <span :class="toNumber(row.shortageQty) > 0 ? 'cfg-danger' : 'cfg-muted'">
              {{ formatQty(row.shortageQty) }}
            </span>
          </template>
          <template #cell-enough="{ row }">
            <SalStatusTag :code="row.enough ? 'YES' : 'NO'" :dict="{ YES: '齐套', NO: '缺料' }" :tones="{ YES: 'done', NO: 'delay' }" />
          </template>
        </AppTable>
        <div class="cfg-inline" style="justify-content: flex-end">
          <CfgButton variant="ghost" @click="kitOpen = false">关闭</CfgButton>
        </div>
      </template>
    </div>
  </AppModal>

  <!-- 安排生产 -->
  <AppModal
    :open="arrangeOpen"
    title="安排生产"
    :width="480"
    :loading="arrangeSaving"
    confirm-text="生成生产工单"
    @close="arrangeOpen = false"
    @confirm="submitArrange"
  >
    <div class="cfg-stack">
      <div v-if="arrangeError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ arrangeError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">订单 / 产品</span>
        <span class="cfg-kv__value">{{ arrangeTarget?.soNo }} · {{ arrangeTarget?.productName }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">待发数量</span>
        <span class="cfg-kv__value cfg-mono">{{ formatQty(arrangeTarget?.remainQty) }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">建议安排</span>
        <span class="cfg-kv__value cfg-mono">{{ formatQty(arrangeTarget?.arrangeQty) }}</span>
      </div>
      <CfgField label="本次安排数量" required hint="默认取建议安排数量，可手工调整">
        <input v-model="arrangeQty" class="cfg-input" type="number" min="0" step="1" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 批量安排 -->
  <AppModal
    :open="batchOpen"
    title="批量安排生产"
    :width="480"
    :loading="batchSaving"
    confirm-text="批量生成工单"
    @close="batchOpen = false"
    @confirm="submitBatch"
  >
    <div class="cfg-stack">
      <div v-if="batchError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ batchError }}</span>
      </div>
      <div class="sal-note">将按每行的建议安排数量生成生产工单；已排满或无需生产的行会被自动跳过。</div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">已选明细行</span>
        <span class="cfg-kv__value">{{ selected.length }} 行</span>
      </div>
    </div>
  </AppModal>
</template>
