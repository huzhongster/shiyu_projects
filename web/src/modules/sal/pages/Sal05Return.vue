<script setup lang="ts">
/**
 * SAL-05 销售退货
 *
 * 数据源：`GET /sales/returns`（分页，keyword/status/customerId/returnDateStart/End）、
 * `GET /sales/shipments/{id}/returnable`（可退明细：已发 / 已退 / 可退）、`GET /sales/returns/{id}`。
 * 写操作：新建（可关联发货单）、审核（成品入库）、删除草稿。
 * 规则：可退数量 = 已发 − 已退；勾选「返工处理」时审核后生成返工单。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import ProductUnitPicker from '@/components/business/ProductUnitPicker.vue'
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
  RETURN_REASON,
  RETURN_STATUS,
  toOptions,
} from '@/services/salesTypes'
import type { ReturnLine, ReturnableView, SalesReturn, Shipment } from '@/services/salesTypes'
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

const STATUS_OPTIONS = toOptions(RETURN_STATUS)
const REASON_OPTIONS = toOptions(RETURN_REASON)
const RETURN_TONES = { DRAFT: 'idle', PENDING_AUDIT: 'warning', AUDITED: 'done', CANCELLED: 'neutral' } as const

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  customerId: '' as string | number,
  returnDateStart: '',
  returnDateEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    customerId: filters.customerId || undefined,
    returnDateStart: filters.returnDateStart || undefined,
    returnDateEnd: filters.returnDateEnd || undefined,
  }
}

const returns = useAsyncData(() => salesApi.returns(query()), emptyPage<SalesReturn>())

const counts = useAsyncData(
  async () => {
    const [draft, audited, total] = await Promise.all([
      salesApi.returns({ page: 1, pageSize: 1, status: 'DRAFT' }),
      salesApi.returns({ page: 1, pageSize: 1, status: 'AUDITED' }),
      salesApi.returns({ page: 1, pageSize: 1 }),
    ])
    return { draft: draft.total, audited: audited.total, total: total.total }
  },
  { draft: 0, audited: 0, total: 0 },
)

const customers = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])
const rows = computed(() => returns.data.value.list)
const pageAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0))
const reworkCount = computed(() => rows.value.filter((row) => Boolean(row.isRework)).length)

const columns: TableColumn[] = [
  { key: 'returnNo', title: '退货单号', minWidth: 150 },
  { key: 'customerName', title: '客户', minWidth: 165 },
  { key: 'sourceShipmentNo', title: '来源发货单', minWidth: 140 },
  { key: 'returnDate', title: '退货日期', width: 112 },
  { key: 'totalQty', title: '退货数量', width: 96, align: 'right', type: 'number' },
  { key: 'totalAmount', title: '金额', width: 116, align: 'right', type: 'number' },
  { key: 'reason', title: '退货原因', width: 110 },
  { key: 'isRework', title: '返工', width: 76 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 190, fixed: 'right' },
]

function reloadAll(): void {
  returns.reload()
  counts.reload()
}

function applyFilters(): void {
  page.value = 1
  returns.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.customerId = ''
  filters.returnDateStart = ''
  filters.returnDateEnd = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `销售退货单-${new Date().toISOString().slice(0, 10)}`,
    ['退货单号', '客户', '来源发货单', '退货日期', '数量', '金额', '原因', '返工', '状态'],
    ['returnNo', 'customerName', 'sourceShipmentNo', 'returnDate', 'totalQty', 'totalAmount', 'reason', 'isRework', 'status'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建退货 */
interface DraftLine {
  productId: number
  productCode?: string | null
  productName?: string | null
  shippedQty: number
  returnedQty: number
  returnableQty: number
  /** 录入单位；null = 按产品主单位录入 */
  unitId: number | null
  qty: string | number
  price: string | number
  batchNo: string
  picked: boolean
}

const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const shipmentOptions = ref<Shipment[]>([])
const returnableLoading = ref(false)
const draftLines = ref<DraftLine[]>([])
const form = reactive({
  sourceShipmentId: '' as string | number,
  returnDate: new Date().toISOString().slice(0, 10),
  reason: 'QUALITY',
  warehouseId: '' as string | number,
  isRework: false,
  note: '',
})

const pickedLines = computed(() => draftLines.value.filter((line) => line.picked))
const draftQty = computed(() => pickedLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0))
const draftAmount = computed(() =>
  pickedLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function loadShipments(): Promise<void> {
  const data = await salesApi.shipments({ page: 1, pageSize: 200, status: 'AUDITED' })
  shipmentOptions.value = data.list
}

async function onShipmentChange(): Promise<void> {
  formError.value = ''
  draftLines.value = []
  if (!form.sourceShipmentId) return
  returnableLoading.value = true
  try {
    const view: ReturnableView = await salesApi.shipmentReturnable(Number(form.sourceShipmentId))
    draftLines.value = (view.lines ?? []).map((line) => ({
      productId: line.productId,
      productCode: line.productCode ?? null,
      productName: line.productName ?? null,
      shippedQty: toNumber(line.shippedQty),
      returnedQty: toNumber(line.returnedQty),
      returnableQty: toNumber(line.returnableQty),
      unitId: line.unitId ?? null,
      qty: toNumber(line.returnableQty),
      price: toNumber(line.price),
      batchNo: line.batchNo ?? '',
      picked: toNumber(line.returnableQty) > 0,
    }))
    if (!draftLines.value.some((line) => line.returnableQty > 0)) {
      formError.value = '该发货单没有可退数量'
    }
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    returnableLoading.value = false
  }
}

async function openCreate(): Promise<void> {
  formError.value = ''
  form.sourceShipmentId = ''
  form.returnDate = new Date().toISOString().slice(0, 10)
  form.reason = 'QUALITY'
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.isRework = false
  form.note = ''
  draftLines.value = []
  drawerOpen.value = true
  if (!shipmentOptions.value.length) await loadShipments().catch(() => undefined)
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.sourceShipmentId) {
    formError.value = '请选择来源发货单（退货必须回溯到已审核的发货单）'
    return
  }
  const lines = pickedLines.value
    .filter((line) => toNumber(line.qty) > 0)
    .map((line) => ({
      productId: line.productId,
      unitId: line.unitId ?? undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price),
      batchNo: line.batchNo || null,
    }))
  if (!lines.length) {
    formError.value = '请至少勾选一行并填写退货数量'
    return
  }
  const over = pickedLines.value.find((line) => toNumber(line.qty) > line.returnableQty)
  if (over) {
    formError.value = `「${over.productName ?? ''}」退货数量超过可退数量 ${formatQty(over.returnableQty)}`
    return
  }
  saving.value = true
  try {
    const shipment = shipmentOptions.value.find((row) => row.id === Number(form.sourceShipmentId))
    await salesApi.createReturn({
      customerId: shipment?.customerId ?? null,
      customerName: shipment?.customerName ?? null,
      returnDate: form.returnDate,
      reason: form.reason,
      warehouseId: form.warehouseId ? Number(form.warehouseId) : undefined,
      sourceShipmentId: Number(form.sourceShipmentId),
      isRework: form.isRework,
      note: form.note || null,
      lines,
    })
    store.notify('退货单已创建，审核后成品入库', 'success')
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detail = ref<SalesReturn | null>(null)
const detailLoading = ref(false)

async function openDetail(row: SalesReturn): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = (await salesApi.returnDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<ReturnLine[]>(() => detail.value?.lines ?? [])

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function runAction(row: SalesReturn, action: () => Promise<unknown>, success: string): Promise<void> {
  busyId.value = row.id
  try {
    await action()
    store.notify(success, 'success')
    if (detail.value?.id === row.id) detail.value = (await salesApi.returnDetail(row.id)) ?? row
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function audit(row: SalesReturn): void {
  runAction(row, () => salesApi.auditReturn(row.id), '退货单已审核，成品已入库')
}

function remove(row: SalesReturn): void {
  if (!window.confirm(`确认删除退货单 ${row.returnNo}？`)) return
  runAction(row, () => salesApi.deleteReturn(row.id), '退货单已删除')
}

onMounted(async () => {
  reloadAll()
  const [customerList, warehouseList] = await Promise.all([
    fetchOptions('customer').catch(() => []),
    fetchOptions('warehouse').catch(() => []),
  ])
  customers.value = customerList
  warehouses.value = warehouseList
})
</script>

<template>
  <CfgLayout
    page-id="SAL-05"
    :loading="returns.loading.value && !returns.data.value.list.length"
    :error="returns.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="待审核" :value="counts.data.value.draft" tone="warn" />
      <SalKpi label="已审核" :value="counts.data.value.audited" tone="brand" />
      <SalKpi label="退货单总数" :value="counts.data.value.total" />
      <SalKpi label="本页返工单" :value="reworkCount" />
      <SalKpi label="本页退货金额" :value="formatMoney(pageAmount)" />
      <span class="cfg-muted">退货必须回溯到已审核的发货单，可退数量 = 已发 − 已退。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建退货单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="退货单号 / 客户名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="客户">
              <select v-model="filters.customerId" class="cfg-select" @change="applyFilters">
                <option value="">全部客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="退货日期从">
              <input v-model="filters.returnDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.returnDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">退货原因分布（本页）</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="(label, code) in RETURN_REASON" :key="code" class="sal-mini-list__item">
              <span class="cfg-muted">{{ label }}</span>
              <span class="cfg-mono">{{ rows.filter((row) => row.reason === code).length }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        销售退货单
        <span class="cfg-muted">共 {{ returns.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="returns.loading.value"
          empty="没有符合条件的退货单"
          testid="sal-returns"
        >
          <template #cell-returnNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.returnNo }}</button>
          </template>
          <template #cell-customerName="{ row }">{{ row.customerName ?? '—' }}</template>
          <template #cell-sourceShipmentNo="{ row }">
            <span class="cfg-mono">{{ row.sourceShipmentNo ?? '—' }}</span>
          </template>
          <template #cell-returnDate="{ row }">{{ formatDate(row.returnDate) }}</template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-reason="{ row }">
            {{ row.reason ? (RETURN_REASON[row.reason] ?? row.reason) : '—' }}
          </template>
          <template #cell-isRework="{ row }">
            <SalStatusTag
              :code="row.isRework ? 'YES' : 'NO'"
              :dict="{ YES: '返工', NO: '直接入库' }"
              :tones="{ YES: 'warning', NO: 'neutral' }"
            />
          </template>
          <template #cell-status="{ row }">
            <SalStatusTag :code="row.status" :dict="RETURN_STATUS" :tones="RETURN_TONES" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction
                v-if="row.status === 'DRAFT'"
                tone="brand"
                :disabled="busyId === row.id"
                @click="audit(row)"
              >
                审核
              </CfgAction>
              <CfgAction
                v-if="row.status === 'DRAFT'"
                tone="danger"
                :disabled="busyId === row.id"
                @click="remove(row)"
              >
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="returns.data.value.total"
          @change="returns.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-mini-list">
              <div v-for="(label, code) in RETURN_STATUS" :key="code" class="sal-mini-list__item">
                <span class="cfg-muted">{{ code }}</span>
                <span>{{ label }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">处理说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-note">审核后成品按退货数量入库，订单行状态回退为「部分执行」。</div>
            <div class="sal-note">勾选「返工处理」的退货审核后自动生成返工单，由质量模块跟进。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建退货单 -->
  <AppDrawer
    :open="drawerOpen"
    title="新建销售退货单"
    :width="640"
    :loading="saving"
    confirm-text="创建退货单"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="sal-section-title">退货信息</div>
      <div class="sal-form-grid">
        <CfgField label="来源发货单" required hint="只能选择已审核的发货单">
          <select v-model="form.sourceShipmentId" class="cfg-select" @change="onShipmentChange">
            <option value="">请选择发货单</option>
            <option v-for="item in shipmentOptions" :key="item.id" :value="item.id">
              {{ item.shipmentNo }} · {{ item.customerName }}
            </option>
          </select>
        </CfgField>
        <CfgField label="退货日期">
          <input v-model="form.returnDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="退货原因">
          <select v-model="form.reason" class="cfg-select">
            <option v-for="item in REASON_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="入库仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="处理方式">
          <label class="cfg-inline" style="gap: 6px">
            <input v-model="form.isRework" type="checkbox" />
            <span>返工处理（审核后生成返工单）</span>
          </label>
        </CfgField>
      </div>

      <div class="sal-section-title">可退明细 <span v-if="returnableLoading" class="cfg-muted">加载中…</span></div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="draftLines"
            :columns="[
              { key: 'picked', title: '退', width: 52 },
              { key: 'productName', title: '产品', minWidth: 150 },
              { key: 'shippedQty', title: '已发', width: 76, align: 'right', type: 'number' },
              { key: 'returnedQty', title: '已退', width: 76, align: 'right', type: 'number' },
              { key: 'returnableQty', title: '可退', width: 76, align: 'right', type: 'number' },
              { key: 'qty', title: '本次退货', width: 110 },
              { key: 'unitId', title: '单位', width: 130 },
              { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
              { key: 'batchNo', title: '批次号', width: 130 },
            ]"
            row-key="productId"
            :empty="form.sourceShipmentId ? '没有可退明细' : '请先选择来源发货单'"
          >
            <template #cell-picked="{ row }">
              <input v-model="row.picked" type="checkbox" :disabled="row.returnableQty <= 0" />
            </template>
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-shippedQty="{ row }">{{ formatQty(row.shippedQty) }}</template>
            <template #cell-returnedQty="{ row }">{{ formatQty(row.returnedQty) }}</template>
            <template #cell-returnableQty="{ row }">{{ formatQty(row.returnableQty) }}</template>
            <template #cell-qty="{ row }">
              <input v-model="row.qty" class="cfg-input" type="number" min="0" step="1" />
            </template>
            <template #cell-unitId="{ row }">
              <ProductUnitPicker v-model="row.unitId" :product-id="row.productId" />
            </template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-batchNo="{ row }">
              <input v-model="row.batchNo" class="cfg-input" type="text" placeholder="选填" />
            </template>
          </AppTable>
        </div>
      </div>
      <div class="sal-total">
        <span>已选 <strong>{{ pickedLines.length }}</strong> 行</span>
        <span>合计数量 <strong>{{ formatQty(draftQty) }}</strong></span>
        <span>合计金额 <strong>{{ formatMoney(draftAmount) }}</strong></span>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="退货说明、客户反馈等（选填）" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `退货单 ${detail.returnNo}` : '退货单详情'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <SalStatusTag :code="detail.status" :dict="RETURN_STATUS" :tones="RETURN_TONES" dot size="md" />
        <span class="cfg-muted">退货日期 {{ formatDate(detail.returnDate) }}</span>
      </div>
      <div class="sal-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">客户</span>
          <span class="cfg-kv__value">{{ detail.customerName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源发货单</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.sourceShipmentNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">退货原因</span>
          <span class="cfg-kv__value">{{ detail.reason ? (RETURN_REASON[detail.reason] ?? detail.reason) : '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">处理方式</span>
          <span class="cfg-kv__value">{{ detail.isRework ? '返工处理' : '直接入库' }}</span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">退货明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'productName', title: '产品', minWidth: 160 },
              { key: 'qty', title: '数量', width: 84, align: 'right', type: 'number' },
              { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
              { key: 'amount', title: '金额', width: 110, align: 'right', type: 'number' },
              { key: 'batchNo', title: '批次', width: 120 },
            ]"
            row-key="id"
            empty="没有明细"
          >
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
            <template #cell-batchNo="{ row }">{{ row.batchNo ?? '—' }}</template>
          </AppTable>
        </div>
      </div>

      <div class="cfg-inline" style="justify-content: space-between">
        <span class="cfg-muted">合计 {{ formatQty(detail.totalQty) }} · {{ formatMoney(detail.totalAmount) }}</span>
      </div>
      <div v-if="detail.note" class="sal-note">备注：{{ detail.note }}</div>

      <div class="cfg-inline">
        <CfgButton
          v-if="detail.status === 'DRAFT'"
          variant="primary"
          :loading="busyId === detail.id"
          @click="audit(detail)"
        >
          审核入库
        </CfgButton>
      </div>
    </div>
  </AppDrawer>
</template>
