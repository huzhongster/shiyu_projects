<script setup lang="ts">
/**
 * INV-07 库存收发明细
 *
 * - `GET /stock/transactions` 流水分页（productId/warehouseId/direction/bizType/occurredAt/关键字）
 * - `GET /stock/transactions/identity` 恒等式校验面板（AC-INV-060）
 * - `GET /stock/trace` 批次/序列号正反向追溯
 * - `GET /stock/batches` 批次台账
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppPagination from '@/components/ui/AppPagination.vue'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  fetchOptions,
  formatDateTime,
  formatQty,
  inventoryApi,
  toNumber,
} from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import { BIZ_TYPE, DIRECTION, toOptions } from '@/services/inventoryTypes'
import type { InvBatch, InvExpiryRow, InvExpiryResult, InvTraceResult, InvTxnIdentity, InvTxnRow } from '@/services/inventoryTypes'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import InvStatusTag from '@/modules/inv/components/InvStatusTag.vue'
import InvTxnTable from '@/modules/inv/components/InvTxnTable.vue'
import { BATCH_STATUS, BATCH_STATUS_TONE } from '@/services/inventoryTypes'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const DIRECTION_OPTIONS = toOptions(DIRECTION)
const BIZ_OPTIONS = toOptions(BIZ_TYPE)

const filters = reactive({
  keyword: '',
  productId: '' as string | number,
  warehouseId: '' as string | number,
  direction: '',
  bizType: '',
  dateFrom: '',
  dateTo: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    productId: filters.productId || undefined,
    warehouseId: filters.warehouseId || undefined,
    direction: filters.direction || undefined,
    bizType: filters.bizType || undefined,
    dateFrom: filters.dateFrom || undefined,
    dateTo: filters.dateTo || undefined,
  }
}

const txns = useAsyncData(() => inventoryApi.transactions(query()), emptyPage<InvTxnRow>())
const batches = useAsyncData(
  () =>
    inventoryApi.batches({
      page: 1,
      pageSize: 8,
      productId: filters.productId || undefined,
    }),
  emptyPage<InvBatch>(),
)

/** 效期清单（F-PLT-003）：批次台账中标注到期日与临期/过期状态。 */
const expiry = useAsyncData(
  () => inventoryApi.expiry({ productId: filters.productId || undefined }),
  { list: [], total: 0, summary: { EXPIRED: 0, NEAR: 0, FRESH: 0 } } as InvExpiryResult,
)
const expiryMap = computed(() => {
  const map = new Map<string, InvExpiryRow>()
  for (const row of expiry.data.value.list) map.set(row.batchNo, row)
  return map
})
const expiryAlerts = computed(() =>
  expiry.data.value.summary.EXPIRED + expiry.data.value.summary.NEAR,
)

const products = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])

const rows = computed(() => txns.data.value.list)
const inQty = computed(() =>
  rows.value.filter((row) => Number(row.direction) > 0).reduce((sum, row) => sum + toNumber(row.qty), 0),
)
const outQty = computed(() =>
  rows.value.filter((row) => Number(row.direction) < 0).reduce((sum, row) => sum + toNumber(row.qty), 0),
)

function reloadAll(): void {
  txns.reload()
  batches.reload()
  expiry.reload()
}

function applyFilters(): void {
  page.value = 1
  reloadAll()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.productId = ''
  filters.warehouseId = ''
  filters.direction = ''
  filters.bizType = ''
  filters.dateFrom = ''
  filters.dateTo = ''
  identity.value = null
  trace.value = null
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `库存收发明细-${new Date().toISOString().slice(0, 10)}`,
    ['发生时间', '物料编码', '物料名称', '仓库', '方向', '业务类型', '数量', '结存',
      '来源单号', '批次'],
    ['occurredAt', 'productCode', 'productName', 'warehouseName', 'directionLabel',
      'bizTypeLabel', 'qty', 'balanceAfter', 'bizNo', 'batchNo'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* -------------------------------------------------------------- 恒等式 & 追溯 */
const identity = ref<InvTxnIdentity | null>(null)
const identityError = ref('')
const identityLoading = ref(false)

async function loadIdentity(): Promise<void> {
  if (!filters.productId) {
    identityError.value = '请先选择物料'
    return
  }
  identityLoading.value = true
  identityError.value = ''
  try {
    identity.value = await inventoryApi.txnIdentity({
      productId: filters.productId,
      warehouseId: filters.warehouseId || undefined,
      dateFrom: filters.dateFrom || undefined,
      dateTo: filters.dateTo || undefined,
    })
  } catch (error) {
    identity.value = null
    identityError.value = errorMessage(error)
  } finally {
    identityLoading.value = false
  }
}

const trace = ref<InvTraceResult | null>(null)
const traceError = ref('')
const batchNo = ref('')

async function loadTrace(): Promise<void> {
  if (!filters.productId) {
    traceError.value = '请先选择物料'
    return
  }
  traceError.value = ''
  try {
    trace.value = await inventoryApi.trace({
      productId: filters.productId,
      batchNo: batchNo.value || undefined,
      direction: 'BOTH',
    })
  } catch (error) {
    trace.value = null
    traceError.value = errorMessage(error)
  }
}

onMounted(async () => {
  reloadAll()
  const [productList, warehouseList] = await Promise.all([
    fetchOptions('product'),
    fetchOptions('warehouse'),
  ])
  products.value = productList
  warehouses.value = warehouseList
  const first = products.value[0]
  if (first) {
    filters.productId = first.id
    await Promise.all([loadIdentity(), loadTrace()])
  }
})

function onProductChange(): void {
  applyFilters()
  identity.value = null
  trace.value = null
  void loadIdentity()
  void loadTrace()
}
</script>

<template>
  <CfgLayout
    page-id="INV-07"
    :loading="txns.loading.value && !txns.data.value.list.length"
    :error="txns.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="本页流水" :value="txns.data.value.total" />
      <InvKpi label="本页入库数量" :value="formatQty(inQty)" tone="brand" />
      <InvKpi label="本页出库数量" :value="formatQty(outQty)" tone="danger" />
      <InvKpi label="本页净变动" :value="formatQty(inQty - outQty)" />
      <span class="cfg-muted">
        每笔流水都记录发生后的结存数量，可与结存表逐条核对（AC-INV-060）。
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
            <CfgField label="物料" required>
              <select v-model="filters.productId" class="cfg-select" @change="onProductChange">
                <option value="">全部物料</option>
                <option v-for="item in products" :key="item.id" :value="item.id">
                  {{ item.code }} · {{ item.label }}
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
            <CfgField label="方向">
              <select v-model="filters.direction" class="cfg-select" @change="applyFilters">
                <option value="">全部方向</option>
                <option v-for="item in DIRECTION_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="业务类型">
              <select v-model="filters.bizType" class="cfg-select" @change="applyFilters">
                <option value="">全部业务</option>
                <option v-for="item in BIZ_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="开始日期">
              <input v-model="filters.dateFrom" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.dateTo" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="关键字">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="流水号 / 来源单号"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">收发对账</div>
        <div class="cfg-panel__body">
          <CfgButton variant="soft" icon="refresh" :loading="identityLoading" @click="loadIdentity">
            按当前条件对账
          </CfgButton>
          <div v-if="identityError" class="cfg-danger" style="margin-top: 8px">
            {{ identityError }}
          </div>
          <div v-if="identity" class="inv-identity" data-testid="inv-txn-identity">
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
              <div class="inv-identity__label">结存</div>
              <div class="inv-identity__value">{{ formatQty(identity.balanceQty) }}</div>
            </div>
            <div class="inv-identity__cell">
              <div class="inv-identity__label">差异</div>
              <div class="inv-identity__value" :class="identity.ok ? '' : 'inv-identity__value--diff'">
                {{ formatQty(identity.diffQty) }}
              </div>
            </div>
          </div>
          <div
            v-if="identity"
            class="inv-identity__verdict"
            :class="identity.ok ? 'inv-identity__verdict--ok' : 'inv-identity__verdict--bad'"
          >
            {{ identity.ok ? '账实相符 ✓' : '账实不符，请核查' }}
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">批次追溯</div>
        <div class="cfg-panel__body">
          <CfgField label="批次号">
            <input v-model="batchNo" class="cfg-input" placeholder="留空则查全部批次" />
          </CfgField>
          <CfgButton variant="soft" icon="layers" @click="loadTrace">追溯</CfgButton>
          <div v-if="traceError" class="cfg-danger" style="margin-top: 8px">{{ traceError }}</div>
          <div v-if="trace" class="cfg-stack" style="margin-top: 8px">
            <div class="inv-note">
              批次 {{ trace.batchNo || '（全部）' }} 共 {{ trace.list.length }} 笔流水
            </div>
            <div v-for="item in trace.list" :key="item.id" class="inv-mini-list__item">
              <span>{{ formatDateTime(item.occurredAt) }}</span>
              <strong :class="Number(item.direction) > 0 ? 'inv-diff-up' : 'inv-diff-down'">
                {{ Number(item.direction) > 0 ? '+' : '−' }}{{ formatQty(item.qty) }}
              </strong>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          批次台账
          <span v-if="expiryAlerts" class="cfg-muted" data-testid="expiry-summary">
            过期 {{ expiry.data.value.summary.EXPIRED }} · 临期
            {{ expiry.data.value.summary.NEAR }}
          </span>
        </div>
        <div class="cfg-panel__body">
          <div v-for="item in batches.data.value.list" :key="item.id" class="inv-mini-list__item">
            <span>
              <InvStatusTag
                :code="item.status"
                :dict="BATCH_STATUS"
                :tones="BATCH_STATUS_TONE"
                size="sm"
              />
              <span class="inv-batch-chip">{{ item.batchNo }}</span>
              <span
                v-if="expiryMap.get(item.batchNo)"
                class="inv-batch-chip"
                :class="expiryMap.get(item.batchNo)!.state === 'FRESH' ? '' : 'inv-batch-chip--warn'"
                data-testid="expiry-chip"
              >
                到期 {{ expiryMap.get(item.batchNo)!.expireAt }}
                <template v-if="expiryMap.get(item.batchNo)!.state !== 'FRESH'">
                  · {{ expiryMap.get(item.batchNo)!.stateLabel }}
                </template>
              </span>
            </span>
            <strong>{{ formatQty(item.qty) }}</strong>
          </div>
          <div v-if="!batches.data.value.list.length" class="cfg-muted">暂无批次记录</div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        库存收发明细
        <span class="cfg-muted">共 {{ txns.data.value.total }} 笔</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <InvTxnTable
          :rows="rows"
          :loading="txns.loading.value"
          empty="没有符合条件的库存流水"
          testid="inv-txn-table"
        />
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="txns.data.value.total"
          @change="txns.reload()"
        />
      </div>
    </div>
  </CfgLayout>
</template>
