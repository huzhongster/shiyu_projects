<script setup lang="ts">
/**
 * INV-05 盘点单
 *
 * 创建：`POST /stock/stocktakes`（全盘 / 抽盘 / 按产品；抽盘必须选物料）
 * 执行：`PUT /stock/stocktakes/{id}/counts` 录入实盘数（草稿自动转「盘点中」）
 * 完成：`POST /stock/stocktakes/{id}/finish`（差异率 > 5% 必须填原因，BR-INV-041）
 * 作废：`POST /stock/stocktakes/{id}/cancel`（仅草稿/盘点中）
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { emptyPage, fetchOptions, formatMoney, formatPercent, formatQty, inventoryApi } from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import { COUNT_MODE, STOCKTAKE_STATUS, STOCKTAKE_STATUS_TONE, toOptions } from '@/services/inventoryTypes'
import type { InvStocktake } from '@/services/inventoryTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import InvStatusTag from '@/modules/inv/components/InvStatusTag.vue'
import InvStocktakePanel from '@/modules/inv/components/InvStocktakePanel.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const store = useAppStore()

const STATUS_OPTIONS = toOptions(STOCKTAKE_STATUS)
const MODE_OPTIONS = toOptions(COUNT_MODE)

const filters = reactive({
  keyword: '',
  status: '',
  warehouseId: '' as string | number,
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    warehouseId: filters.warehouseId || undefined,
  }
}

const stocktakes = useAsyncData(() => inventoryApi.stocktakes(query()), emptyPage<InvStocktake>())
const counts = useAsyncData(
  async () => {
    const [draft, counting, done, voided] = await Promise.all([
      inventoryApi.stocktakes({ page: 1, pageSize: 1, status: 'DRAFT' }),
      inventoryApi.stocktakes({ page: 1, pageSize: 1, status: 'COUNTING' }),
      inventoryApi.stocktakes({ page: 1, pageSize: 1, status: 'DONE' }),
      inventoryApi.stocktakes({ page: 1, pageSize: 1, status: 'VOID' }),
    ])
    return { draft: draft.total, counting: counting.total, done: done.total, voided: voided.total }
  },
  { draft: 0, counting: 0, done: 0, voided: 0 },
)

const rows = computed(() => stocktakes.data.value.list)
const totalDiffQty = computed(() =>
  rows.value.reduce((sum, row) => sum + Number(row.diffQty ?? 0), 0),
)

const warehouses = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])

const columns: TableColumn[] = [
  { key: 'stNo', title: '盘点单号', minWidth: 168 },
  { key: 'warehouseName', title: '仓库', width: 120 },
  { key: 'countMode', title: '盘点方式', width: 100 },
  { key: 'lineCount', title: '明细行', width: 84, align: 'right', type: 'number' },
  { key: 'countedLines', title: '已录数', width: 92, align: 'right', type: 'number' },
  { key: 'diffCount', title: '差异行', width: 88, align: 'right', type: 'number' },
  { key: 'diffQty', title: '差异数量', width: 104, align: 'right', type: 'number' },
  { key: 'diffRate', title: '差异率', width: 96, align: 'right', type: 'number' },
  { key: 'diffAmount', title: '差异金额', width: 118, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 168, fixed: 'right' },
]

function reloadAll(): void {
  stocktakes.reload()
  counts.reload()
}

function applyFilters(): void {
  page.value = 1
  stocktakes.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.warehouseId = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `盘点单-${new Date().toISOString().slice(0, 10)}`,
    ['盘点单号', '仓库', '盘点方式', '明细行', '已录数', '差异行', '差异数量', '差异率',
      '差异金额', '状态'],
    ['stNo', 'warehouseName', 'countModeLabel', 'lineCount', 'countedLines', 'diffCount',
      'diffQty', 'diffRate', 'diffAmount', 'statusLabel'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const creating = ref(false)
const createError = ref('')
const form = reactive({
  warehouseId: '' as string | number,
  countMode: 'FULL',
  remark: '',
})
const selectedProducts = ref<Array<string | number>>([])

function openCreate(): void {
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.countMode = 'FULL'
  form.remark = ''
  selectedProducts.value = []
  createError.value = ''
  createOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!form.warehouseId) {
    createError.value = '请选择盘点仓库'
    return
  }
  if (form.countMode === 'PARTIAL' && !selectedProducts.value.length) {
    createError.value = '抽盘必须选择至少一个物料'
    return
  }
  creating.value = true
  createError.value = ''
  try {
    await inventoryApi.createStocktake({
      warehouseId: Number(form.warehouseId),
      countMode: form.countMode,
      productIds: form.countMode === 'PARTIAL'
        ? selectedProducts.value.map((value) => Number(value))
        : undefined,
      remark: form.remark || undefined,
    })
    store.notify('盘点单已创建，可录入实盘数量', 'success')
    createOpen.value = false
    reloadAll()
  } catch (error) {
    createError.value = errorMessage(error)
  } finally {
    creating.value = false
  }
}

/* ------------------------------------------------------------------ 执行面板 */
const panelOpen = ref(false)
const panelId = ref<number | null>(null)

function openPanel(row: InvStocktake): void {
  panelId.value = row.id
  panelOpen.value = true
}

function onPanelChanged(): void {
  reloadAll()
}

onMounted(async () => {
  reloadAll()
  const [warehouseList, productList] = await Promise.all([
    fetchOptions('warehouse'),
    fetchOptions('product'),
  ])
  warehouses.value = warehouseList
  products.value = productList
})
</script>

<template>
  <CfgLayout
    page-id="INV-05"
    :loading="stocktakes.loading.value && !stocktakes.data.value.list.length"
    :error="stocktakes.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="草稿" :value="counts.data.value.draft" />
      <InvKpi label="盘点中" :value="counts.data.value.counting" tone="warn" />
      <InvKpi label="已完成" :value="counts.data.value.done" tone="brand" />
      <InvKpi label="已作废" :value="counts.data.value.voided" />
      <InvKpi
        label="本页差异数量"
        :value="formatQty(totalDiffQty)"
        :tone="totalDiffQty < 0 ? 'danger' : 'default'"
      />
      <span class="cfg-muted">
        盘点差异率超过 5% 时必须填写差异原因才会放行；完成盘点的差异会生成调整流水。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建盘点单</CfgButton>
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
                placeholder="盘点单号"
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
        <div class="cfg-panel__head">三种盘点方式</div>
        <div class="cfg-panel__body">
          <div class="inv-mini-list">
            <div class="inv-mini-list__item"><span>全盘</span><strong>整仓快照</strong></div>
            <div class="inv-mini-list__item"><span>抽盘</span><strong>指定物料</strong></div>
            <div class="inv-mini-list__item"><span>按产品</span><strong>单物料全仓</strong></div>
          </div>
          <div class="inv-note" style="margin-top: 8px">
            账面数量在创建时快照，盘点期间的出入库不影响本次盘点口径。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        盘点单
        <span class="cfg-muted">共 {{ stocktakes.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="stocktakes.loading.value"
          empty="没有符合条件的盘点单"
          testid="inv-stocktakes"
        >
          <template #cell-stNo="{ row }">
            <button class="cfg-link" type="button" @click="openPanel(row)">{{ row.stNo }}</button>
          </template>
          <template #cell-warehouseName="{ row }">{{ row.warehouseName ?? '—' }}</template>
          <template #cell-countMode="{ row }">{{ row.countModeLabel ?? row.countMode }}</template>
          <template #cell-lineCount="{ row }">{{ row.lineCount }}</template>
          <template #cell-countedLines="{ row }">{{ row.countedLines ?? 0 }}</template>
          <template #cell-diffCount="{ row }">{{ row.diffCount }}</template>
          <template #cell-diffQty="{ row }">
            <span
              :class="Number(row.diffQty ?? 0) > 0 ? 'inv-diff-up' : Number(row.diffQty ?? 0) < 0 ? 'inv-diff-down' : ''"
            >
              {{ formatQty(row.diffQty) }}
            </span>
          </template>
          <template #cell-diffRate="{ row }">
            <span :class="Math.abs(Number(row.diffRate ?? 0)) > 0.05 ? 'cfg-danger' : ''">
              {{ formatPercent(row.diffRate) }}
            </span>
          </template>
          <template #cell-diffAmount="{ row }">{{ formatMoney(row.diffAmount) }}</template>
          <template #cell-status="{ row }">
            <InvStatusTag
              :code="row.status"
              :dict="STOCKTAKE_STATUS"
              :tones="STOCKTAKE_STATUS_TONE"
              dot
            />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" @click="openPanel(row)">
                {{ ['DRAFT', 'COUNTING'].includes(row.status) ? '录数' : '查看' }}
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="stocktakes.data.value.total"
          @change="stocktakes.reload()"
        />
      </div>
    </div>
  </CfgLayout>

  <AppModal
    :open="createOpen"
    title="新建盘点单"
    :loading="creating"
    confirm-text="创建盘点单"
    @close="createOpen = false"
    @confirm="submitCreate"
  >
    <div class="inv-form-grid">
      <CfgField label="盘点仓库" required>
        <select v-model="form.warehouseId" class="cfg-select">
          <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField label="盘点方式" required>
        <select v-model="form.countMode" class="cfg-select">
          <option v-for="item in MODE_OPTIONS" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
    </div>
    <CfgField
      v-if="form.countMode === 'PARTIAL'"
      label="抽盘物料"
      required
      hint="按住 Ctrl / Shift 多选"
    >
      <select v-model="selectedProducts" class="cfg-select" multiple size="6">
        <option v-for="item in products" :key="item.id" :value="item.id">
          {{ item.code }} · {{ item.label }}
        </option>
      </select>
    </CfgField>
    <CfgField label="备注">
      <textarea v-model="form.remark" class="cfg-input" rows="2" placeholder="可选" />
    </CfgField>
    <div v-if="createError" class="cfg-danger">{{ createError }}</div>
  </AppModal>

  <InvStocktakePanel
    :open="panelOpen"
    :stocktake-id="panelId"
    @close="panelOpen = false"
    @changed="onPanelChanged"
  />
</template>
