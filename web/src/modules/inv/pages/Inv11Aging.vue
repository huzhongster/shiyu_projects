<script setup lang="ts">
/**
 * INV-11 库存账龄分析（WM-034 库龄 / WM-031 呆滞）
 *
 * - `GET /stock/aging` FIFO 队列分解，分桶边界取 `settings.inv_aging_buckets`
 * - `GET /stock/slow-moving` 长期无出库呆滞清单
 * - 前端口径与后端一致：库龄 = 今天 − 该层入库日期，出库优先冲销最老层位
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import {
  formatDate,
  formatMoney,
  formatQty,
  toNumber,
} from '@/services/inventoryApi'
import {
  invBatchApi,
} from '@/services/invBatchApi'
import type {
  InvAgingRow,
  InvAgingResult,
  InvAgingLot,
  InvSlowMovingResult,
} from '@/services/invBatchApi'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions } from '@/services/salesApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const EMPTY_AGING: InvAgingResult = {
  list: [],
  total: 0,
  page: 1,
  pageSize: 20,
  totalPages: 0,
  buckets: [],
  summary: {
    asOf: '',
    productCount: 0,
    totalQty: 0,
    totalAmount: 0,
    avgAgeDays: 0,
    maxAgeDays: 0,
    slowCount: 0,
  },
  chart: { type: 'bar', categories: [], series: [] },
}

const EMPTY_SLOW: InvSlowMovingResult = {
  list: [],
  total: 0,
  page: 1,
  pageSize: 8,
  totalPages: 0,
  summary: {
    days: 90,
    minQty: 0,
    asOf: '',
    count: 0,
    neverOutCount: 0,
    totalQty: 0,
    totalAmount: 0,
    maxDaysNoOut: 0,
  },
  chart: { type: 'bar', categories: [], series: [] },
}

const filters = reactive({
  asOf: '',
  warehouseId: '' as string | number,
  keyword: '',
  slowOnly: '',
})
const page = ref(1)
const pageSize = ref(20)

const warehouses = ref<Array<{ id: number; label: string }>>([])

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    asOf: filters.asOf || undefined,
    warehouseId: filters.warehouseId || undefined,
    keyword: filters.keyword || undefined,
    slowOnly: filters.slowOnly === 'yes' ? true : undefined,
  }
}

const aging = useAsyncData(() => invBatchApi.aging(query()), EMPTY_AGING)
const slow = useAsyncData(
  () => invBatchApi.slowMoving({ page: 1, pageSize: 8 }),
  EMPTY_SLOW,
)

const buckets = computed(() => aging.data.value.buckets ?? [])
const summary = computed(() => aging.data.value.summary ?? EMPTY_AGING.summary)

/** 把 `bucketQty` 摊平成 `bq_<key>` 列，交给 AppTable 的 format 渲染。 */
const rows = computed<Array<InvAgingRow & Record<string, unknown>>>(() => {
  const list = aging.data.value.list ?? []
  return list.map((row) => {
    const flat: Record<string, unknown> = { ...row }
    Object.entries(row.bucketQty ?? {}).forEach(([key, value]) => {
      flat[`bq_${key}`] = toNumber(value)
    })
    flat.slowLabel = row.slowFlag ? '呆滞' : '正常'
    return flat as InvAgingRow & Record<string, unknown>
  })
})

const slowRows = computed(() => slow.data.value.list ?? [])
const maxBucketQty = computed(() =>
  Math.max(1, ...buckets.value.map((bucket) => toNumber(bucket.qty))),
)

function bucketRatio(value: unknown): number {
  return Math.max(2, Math.round((toNumber(value) / maxBucketQty.value) * 100))
}

const columns = computed<TableColumn[]>(() => [
  { key: 'product', title: '物料', minWidth: 208 },
  { key: 'qty', title: '结存数量', width: 104, align: 'right', type: 'number' },
  { key: 'amount', title: '结存金额', width: 116, align: 'right', type: 'number' },
  ...buckets.value.map<TableColumn>((bucket) => ({
    key: `bq_${bucket.key}`,
    title: bucket.label,
    width: 104,
    align: 'right',
    type: 'number',
    format: (value: unknown) => formatQty(value),
  })),
  { key: 'avgAgeDays', title: '平均库龄', width: 96, align: 'right', type: 'number' },
  { key: 'oldestDays', title: '最长库龄', width: 96, align: 'right', type: 'number' },
  { key: 'slowLabel', title: '呆滞', width: 84 },
  { key: 'ops', title: '操作', width: 96, fixed: 'right' },
])

/* ------------------------------------------------------------------ 层位明细 */
const detailOpen = ref(false)
const detail = ref<InvAgingRow | null>(null)

function openDetail(row: unknown): void {
  detail.value = row as InvAgingRow
  detailOpen.value = true
}

function lotTier(lot: InvAgingLot): string {
  const key = String(lot.bucket ?? '')
  const hit = buckets.value.find((bucket) => bucket.key === key)
  return hit?.label ?? key
}

/* ------------------------------------------------------------------ 动作 */
function reloadAll(): void {
  aging.reload()
  slow.reload()
}

function applyFilters(): void {
  page.value = 1
  aging.reload()
}

function resetFilters(): void {
  filters.asOf = ''
  filters.warehouseId = ''
  filters.keyword = ''
  filters.slowOnly = ''
  applyFilters()
}

function exportCsv(): void {
  const headers = [
    '物料编码',
    '物料名称',
    '规格',
    '单位',
    '结存数量',
    '结存金额',
    '平均库龄(天)',
    '最长库龄(天)',
    ...buckets.value.map((bucket) => `${bucket.label}数量`),
    '呆滞',
  ]
  const keys = [
    'productCode',
    'productName',
    'productSpec',
    'unitName',
    'bq_qty',
    'amount',
    'avgAgeDays',
    'oldestDays',
    ...buckets.value.map((bucket) => `bq_${bucket.key}`),
    'slowLabel',
  ]
  const data = rows.value.map((row) => ({ ...row, bq_qty: row.qty }))
  downloadCsv(
    `库存账龄-${new Date().toISOString().slice(0, 10)}`,
    headers,
    keys,
    data as unknown as Array<Record<string, unknown>>,
  )
}

onMounted(async () => {
  reloadAll()
  warehouses.value = await fetchOptions('warehouse')
})
</script>

<template>
  <CfgLayout
    page-id="INV-11"
    :loading="aging.loading.value && !aging.data.value.list.length"
    :error="aging.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="结存金额" :value="formatMoney(summary.totalAmount)" unit="元" tone="brand" />
      <InvKpi label="平均库龄" :value="summary.avgAgeDays" unit="天" />
      <InvKpi label="最长库龄" :value="summary.maxAgeDays" unit="天" tone="warn" />
      <InvKpi label="呆滞物料" :value="summary.slowCount" unit="个" tone="danger" />
      <span class="cfg-muted">
        库龄按 FIFO 层位计算：出库优先冲销最老层位，分桶边界取系统配置
        <template v-if="summary.asOf"> · 统计日 {{ summary.asOf }}</template>
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="filter" @click="applyFilters">重新计算</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="统计日期">
              <input v-model="filters.asOf" class="cfg-input" type="date" @change="applyFilters" />
            </CfgField>
            <CfgField label="关键字">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="物料编码 / 名称 / 规格"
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
            <CfgField label="呆滞筛选">
              <select v-model="filters.slowOnly" class="cfg-select" @change="applyFilters">
                <option value="">全部物料</option>
                <option value="yes">只看呆滞</option>
              </select>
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
        库龄分布
        <span class="cfg-muted">数量合计 {{ formatQty(summary.totalQty) }} 件</span>
      </div>
      <div class="cfg-panel__body">
        <div class="inv-aging-bars" data-testid="inv-aging-buckets">
          <div v-for="bucket in buckets" :key="bucket.key" class="inv-aging-bar">
            <span class="inv-aging-bar__label">{{ bucket.label }}</span>
            <div class="inv-aging-bar__track">
              <div
                class="inv-aging-bar__fill"
                :style="{ width: `${bucketRatio(bucket.qty)}%` }"
                :title="`${bucket.label}：${formatQty(bucket.qty)} 件`"
              />
            </div>
            <span class="inv-aging-bar__value">{{ formatQty(bucket.qty) }}</span>
            <span class="inv-aging-bar__amount">{{ formatMoney(bucket.amount) }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        物料账龄
        <span class="cfg-muted">共 {{ aging.data.value.total }} 个物料</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="productId"
          :loading="aging.loading.value"
          empty="没有符合条件的库存"
          testid="inv-aging"
          @row-click="openDetail"
        >
          <template #cell-product="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">
              {{ row.productCode ?? '—' }}
              <template v-if="row.productSpec"> · {{ row.productSpec }}</template>
            </div>
          </template>
          <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
          <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
          <template #cell-avgAgeDays="{ row }">{{ row.avgAgeDays }} 天</template>
          <template #cell-oldestDays="{ row }">
            <span :class="row.oldestDays > 180 ? 'cfg-danger' : ''">{{ row.oldestDays }} 天</span>
          </template>
          <template #cell-slowLabel="{ row }">
            <AppTag :tone="row.slowFlag ? 'delay' : 'done'" size="sm">
              {{ row.slowFlag ? '呆滞' : '正常' }}
            </AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" @click.stop="openDetail(row)">层位明细</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="aging.data.value.total"
          @change="aging.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">呆滞 TOP {{ slowRows.length }}</div>
        <div class="cfg-panel__body">
          <div class="inv-mini-list">
            <div v-for="item in slowRows" :key="item.productId" class="inv-mini-list__item">
              <span>
                {{ item.productName ?? item.productCode }}
                <small class="cfg-muted">{{ item.daysNoOut }} 天无出库</small>
              </span>
              <strong>{{ formatQty(item.qty) }}</strong>
            </div>
            <div v-if="!slowRows.length" class="cfg-muted">暂无呆滞物料</div>
          </div>
          <div class="cfg-muted" style="margin-top: 8px">
            呆滞口径：结存大于 {{ slow.data.value.summary.minQty }} 且
            {{ slow.data.value.summary.days }} 天以上无出库。
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">分桶口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="bucket in buckets" :key="bucket.key" class="cfg-kv">
              <span>{{ bucket.label }}</span>
              <strong>{{ bucket.percent }}%</strong>
            </div>
            <div class="cfg-muted">
              金额占比按结存金额计算，数量占比按结存数量计算；两者合计均为 100%。
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="detailOpen"
    :title="detail ? `${detail.productName ?? '物料'} · 库龄层位` : '库龄层位'"
    :width="880"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline">
        <span class="cfg-muted">{{ detail.productCode }} · {{ detail.productSpec }}</span>
        <AppTag tone="neutral" size="sm">{{ detail.unitName || '件' }}</AppTag>
      </div>
      <div class="cfg-kv">
        <span>结存数量</span><strong>{{ formatQty(detail.qty) }}</strong>
      </div>
      <div class="cfg-kv">
        <span>结存金额</span><strong>{{ formatMoney(detail.amount) }}</strong>
      </div>
      <div class="cfg-kv">
        <span>加权平均单位成本</span><strong>{{ formatMoney(detail.avgCost) }}</strong>
      </div>
      <div class="cfg-kv">
        <span>平均库龄 / 最长库龄</span>
        <strong>{{ detail.avgAgeDays }} 天 / {{ detail.oldestDays }} 天</strong>
      </div>
      <table class="app-table" data-testid="inv-aging-lots">
        <thead>
          <tr>
            <th scope="col">批号</th>
            <th scope="col">入库时间</th>
            <th scope="col" class="is-right">数量</th>
            <th scope="col" class="is-right">单位成本</th>
            <th scope="col" class="is-right">金额</th>
            <th scope="col" class="is-right">库龄</th>
            <th scope="col">层位</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(lot, index) in detail.lots" :key="`${lot.batchNo}-${index}`">
            <td>{{ lot.batchNo || '—' }}</td>
            <td>{{ formatDate(lot.occurredAt) }}</td>
            <td class="is-right">{{ formatQty(lot.qty) }}</td>
            <td class="is-right">{{ formatMoney(lot.unitCost) }}</td>
            <td class="is-right">{{ formatMoney(lot.amount) }}</td>
            <td class="is-right">{{ lot.ageDays }} 天</td>
            <td>
              <AppTag :tone="Number(lot.ageDays) > 90 ? 'warning' : 'neutral'" size="sm">
                {{ lotTier(lot) }}
              </AppTag>
            </td>
          </tr>
          <tr v-if="!detail.lots.length">
            <td colspan="7" class="cfg-muted">该物料暂无在库层位</td>
          </tr>
        </tbody>
      </table>
      <div class="cfg-muted">
        <template v-if="detail.slowFlag">
          标记为呆滞：结存大于阈值且长期无出库，建议促销或改用途。
        </template>
        <template v-else>库龄结构健康，无需特殊处理。</template>
      </div>
    </div>
  </AppDrawer>
</template>

<style scoped>
.inv-aging-bars {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.inv-aging-bar {
  display: grid;
  grid-template-columns: 108px 1fr 96px 120px;
  gap: 10px;
  align-items: center;
  font-size: 13px;
}

.inv-aging-bar__label {
  color: var(--muted-foreground, #6b7280);
}

.inv-aging-bar__track {
  height: 10px;
  border-radius: 999px;
  background: var(--muted, #eef1f5);
  overflow: hidden;
}

.inv-aging-bar__fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--brand, #F2681F), #FBBF94);
}

.inv-aging-bar__value,
.inv-aging-bar__amount {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.inv-aging-bar__amount {
  color: var(--muted-foreground, #6b7280);
}
</style>
