<script setup lang="ts">
/**
 * INV-10 库存预警
 *
 * - `GET /stock/overview` 风险条（严重 / 警告 / 已处理占比）
 * - `GET /stock/alerts` 预警分页（status/level/alertType/warehouseId）
 * - `POST /stock/alerts/{id}/handle` 单条处理
 * - `POST /stock/alerts/handle-batch` 批量处理（部分失败会逐条回报，AC-INV-040）
 * - 缺口可直接生成采购建议（跳转 PUR-05）
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  fetchOptions,
  formatQty,
  inventoryApi,
} from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import {
  ALERT_LEVEL,
  ALERT_LEVEL_TONE,
  ALERT_STATUS,
  ALERT_STATUS_TONE,
  ALERT_TYPE,
  toOptions,
} from '@/services/inventoryTypes'
import type { InvAlert, InvAlertBatchResult } from '@/services/inventoryTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import InvStatusTag from '@/modules/inv/components/InvStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const store = useAppStore()
const router = useRouter()

const STATUS_OPTIONS = toOptions(ALERT_STATUS)
const LEVEL_OPTIONS = toOptions(ALERT_LEVEL)
const TYPE_OPTIONS = toOptions(ALERT_TYPE)

const filters = reactive({
  keyword: '',
  status: 'OPEN',
  level: '',
  alertType: '',
  warehouseId: '' as string | number,
})
const page = ref(1)
const pageSize = ref(20)
const selected = ref<Array<string | number>>([])

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    level: filters.level || undefined,
    alertType: filters.alertType || undefined,
    warehouseId: filters.warehouseId || undefined,
  }
}

const alerts = useAsyncData(() => inventoryApi.alerts(query()), emptyPage<InvAlert>())
const overview = useAsyncData(() => inventoryApi.overview(), null)
const counts = useAsyncData(
  async () => {
    const [critical, warn, closed, ignored] = await Promise.all([
      inventoryApi.alerts({ page: 1, pageSize: 1, status: 'OPEN', level: 'CRITICAL' }),
      inventoryApi.alerts({ page: 1, pageSize: 1, status: 'OPEN', level: 'WARN' }),
      inventoryApi.alerts({ page: 1, pageSize: 1, status: 'CLOSED' }),
      inventoryApi.alerts({ page: 1, pageSize: 1, status: 'IGNORED' }),
    ])
    return {
      critical: critical.total,
      warn: warn.total,
      closed: closed.total,
      ignored: ignored.total,
    }
  },
  { critical: 0, warn: 0, closed: 0, ignored: 0 },
)

const warehouses = ref<ApiOption[]>([])
const rows = computed(() => alerts.data.value.list)
const openCount = computed(() => counts.data.value.critical + counts.data.value.warn)
const handledCount = computed(() => counts.data.value.closed + counts.data.value.ignored)
const riskTotal = computed(() => Math.max(1, openCount.value + handledCount.value))

function ratio(value: number): number {
  return Math.round((value / riskTotal.value) * 1000) / 10
}

const columns: TableColumn[] = [
  { key: 'product', title: '物料', minWidth: 208 },
  { key: 'warehouseName', title: '仓库', width: 108 },
  { key: 'alertType', title: '预警类型', width: 130 },
  { key: 'threshold', title: '阈值', width: 96, align: 'right', type: 'number' },
  { key: 'currentQty', title: '当前数量', width: 104, align: 'right', type: 'number' },
  { key: 'gapQty', title: '缺口', width: 96, align: 'right', type: 'number' },
  { key: 'level', title: '等级', width: 96 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 156, fixed: 'right' },
]

function reloadAll(): void {
  alerts.reload()
  counts.reload()
  overview.reload()
}

function applyFilters(): void {
  page.value = 1
  selected.value = []
  alerts.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = 'OPEN'
  filters.level = ''
  filters.alertType = ''
  filters.warehouseId = ''
  applyFilters()
}

function quickFilter(status: string, level = ''): void {
  filters.status = status
  filters.level = level
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `库存预警-${new Date().toISOString().slice(0, 10)}`,
    ['物料编码', '物料名称', '仓库', '预警类型', '阈值', '当前数量', '缺口', '等级', '状态', '备注'],
    ['productCode', 'productName', 'warehouseName', 'alertTypeLabel', 'threshold', 'currentQty',
      'gapQty', 'levelLabel', 'statusLabel', 'note'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

async function handleOne(row: InvAlert, status: string): Promise<void> {
  try {
    await inventoryApi.handleAlert(row.id, {
      status,
      note: status === 'IGNORED' ? '人工忽略（演示）' : undefined,
    })
    store.notify(status === 'IGNORED' ? '预警已忽略' : '预警已关闭', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 批量处理 */
const batchOpen = ref(false)
const batchStatus = ref('CLOSED')
const batchNote = ref('')
const batchSaving = ref(false)
const batchResult = ref<InvAlertBatchResult | null>(null)

function openBatch(): void {
  if (!selected.value.length) {
    store.notify('请先勾选要处理的预警', 'warning')
    return
  }
  batchStatus.value = 'CLOSED'
  batchNote.value = ''
  batchResult.value = null
  batchOpen.value = true
}

async function submitBatch(): Promise<void> {
  batchSaving.value = true
  try {
    batchResult.value = await inventoryApi.handleAlertsBatch({
      ids: selected.value.map((value) => Number(value)),
      status: batchStatus.value,
      note: batchNote.value.trim() || undefined,
    })
    const result = batchResult.value
    if (result.failed.length) {
      store.notify(
        `已处理 ${result.success.length} 条，${result.failed.length} 条失败`,
        'warning',
      )
    } else {
      store.notify(`已处理 ${result.success.length} 条预警`, 'success')
      batchOpen.value = false
    }
    selected.value = []
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    batchSaving.value = false
  }
}

function goReplenish(): void {
  router.push('/pur/PUR-05')
}

onMounted(async () => {
  reloadAll()
  warehouses.value = await fetchOptions('warehouse')
})
</script>

<template>
  <CfgLayout
    page-id="INV-10"
    :loading="alerts.loading.value && !alerts.data.value.list.length"
    :error="alerts.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="未处理" :value="openCount" tone="danger" />
      <InvKpi label="严重" :value="counts.data.value.critical" tone="danger" />
      <InvKpi label="警告" :value="counts.data.value.warn" tone="warn" />
      <InvKpi label="已关闭" :value="counts.data.value.closed" tone="brand" />
      <InvKpi label="已忽略" :value="counts.data.value.ignored" />
      <span class="cfg-muted">
        低于安全库存的出库会自动开预警，补货入库后自动关闭（AC-INV-030）。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="inbox" @click="goReplenish">生成采购建议</CfgButton>
      <CfgButton variant="primary" icon="check" @click="openBatch">批量处理</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="物料编码 / 名称"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="等级">
              <select v-model="filters.level" class="cfg-select" @change="applyFilters">
                <option value="">全部等级</option>
                <option v-for="item in LEVEL_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="预警类型">
              <select v-model="filters.alertType" class="cfg-select" @change="applyFilters">
                <option value="">全部类型</option>
                <option v-for="item in TYPE_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="仓库">
              <select v-model="filters.warehouseId" class="cfg-select" @change="applyFilters">
                <option value="">全部仓库</option>
                <option v-for="item in warehouses" :key="item.id" :value="item.id">
                  {{ item.label }}
                </option>
              </select>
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
          <div class="inv-risk-bar" data-testid="inv-risk-bar">
            <div
              class="inv-risk-bar__seg inv-risk-bar__seg--overdue"
              :style="{ width: `${ratio(counts.data.value.critical)}%` }"
              :title="`严重 ${counts.data.value.critical}`"
            />
            <div
              class="inv-risk-bar__seg inv-risk-bar__seg--warn"
              :style="{ width: `${ratio(counts.data.value.warn)}%` }"
              :title="`警告 ${counts.data.value.warn}`"
            />
            <div
              class="inv-risk-bar__seg inv-risk-bar__seg--normal"
              :style="{ width: `${ratio(handledCount)}%` }"
              :title="`已处理 ${handledCount}`"
            />
          </div>
          <div class="inv-risk-legend">
            <button type="button" class="inv-risk-legend__item" @click="quickFilter('OPEN', 'CRITICAL')">
              <span class="inv-risk-legend__dot" style="background: var(--danger, #d93f3f)" />
              严重 {{ counts.data.value.critical }}
            </button>
            <button type="button" class="inv-risk-legend__item" @click="quickFilter('OPEN', 'WARN')">
              <span class="inv-risk-legend__dot" style="background: var(--warn, #e8a33d)" />
              警告 {{ counts.data.value.warn }}
            </button>
            <button type="button" class="inv-risk-legend__item" @click="quickFilter('CLOSED')">
              <span class="inv-risk-legend__dot" style="background: var(--brand, #F2681F)" />
              已处理 {{ handledCount }}
            </button>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        库存预警
        <span class="cfg-muted">
          共 {{ alerts.data.value.total }} 条 · 已勾选 {{ selected.length }} 条
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          v-model:selected-keys="selected"
          :rows="rows"
          :columns="columns"
          row-key="id"
          selectable
          :loading="alerts.loading.value"
          empty="没有符合条件的库存预警"
          testid="inv-alerts"
        >
          <template #cell-product="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">
              {{ row.productCode ?? '—' }}
              <template v-if="row.specification"> · {{ row.specification }}</template>
            </div>
          </template>
          <template #cell-warehouseName="{ row }">{{ row.warehouseName ?? '—' }}</template>
          <template #cell-alertType="{ row }">{{ row.alertTypeLabel ?? row.alertType }}</template>
          <template #cell-threshold="{ row }">{{ formatQty(row.threshold) }}</template>
          <template #cell-currentQty="{ row }">{{ formatQty(row.currentQty) }}</template>
          <template #cell-gapQty="{ row }">
            <span class="inv-alert-gap">{{ formatQty(row.gapQty) }}</span>
          </template>
          <template #cell-level="{ row }">
            <span class="inv-alert-level" :class="`inv-alert-level--${String(row.level).toLowerCase()}`">
              <InvStatusTag :code="row.level" :dict="ALERT_LEVEL" :tones="ALERT_LEVEL_TONE" />
            </span>
          </template>
          <template #cell-status="{ row }">
            <InvStatusTag
              :code="row.status"
              :dict="ALERT_STATUS"
              :tones="ALERT_STATUS_TONE"
              dot
            />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="row.status === 'OPEN'"
                tone="brand"
                @click="handleOne(row, 'CLOSED')"
              >
                关闭
              </CfgAction>
              <CfgAction
                v-if="row.status === 'OPEN'"
                tone="neutral"
                @click="handleOne(row, 'IGNORED')"
              >
                忽略
              </CfgAction>
              <CfgAction tone="neutral" @click="goReplenish">补货</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="alerts.data.value.total"
          @change="alerts.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">补货提示</div>
        <div class="cfg-panel__body">
          <div class="inv-mini-list">
            <div class="inv-mini-list__item">
              <span>低于安全库存 SKU</span>
              <strong class="inv-shortage">{{ overview.data.value?.belowSafetyCount ?? 0 }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>待处理预警</span>
              <strong>{{ overview.data.value?.openAlertCount ?? 0 }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>今日入库</span>
              <strong>{{ formatQty(overview.data.value?.todayInQty) }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>今日出库</span>
              <strong>{{ formatQty(overview.data.value?.todayOutQty) }}</strong>
            </div>
          </div>
          <div class="inv-note" style="margin-top: 8px">
            缺口数量 = 安全库存 − 当前结存；补货入库后系统自动关闭对应预警。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="batchOpen"
    title="批量处理预警"
    :loading="batchSaving"
    confirm-text="确认处理"
    @close="batchOpen = false"
    @confirm="submitBatch"
  >
    <p class="cfg-muted">已勾选 {{ selected.length }} 条预警，处理结果会逐条回报。</p>
    <CfgField label="处理结果" required>
      <select v-model="batchStatus" class="cfg-select">
        <option value="CLOSED">关闭（已补货 / 已确认）</option>
        <option value="IGNORED">忽略（无需处理）</option>
      </select>
    </CfgField>
    <CfgField label="处理说明">
      <textarea v-model="batchNote" class="cfg-input" rows="2" placeholder="可选" />
    </CfgField>
    <div v-if="batchResult" class="cfg-stack">
      <div class="inv-note">
        成功 {{ batchResult.success.length }} 条
        <template v-if="batchResult.failed.length">
          ，失败 {{ batchResult.failed.length }} 条
        </template>
      </div>
      <div v-for="item in batchResult.failed" :key="item.id" class="cfg-danger">
        #{{ item.id }}：{{ item.message }}（{{ item.code }}）
      </div>
    </div>
  </AppModal>
</template>
