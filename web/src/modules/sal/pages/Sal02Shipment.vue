<script setup lang="ts">
/**
 * SAL-02 销售发货
 *
 * 数据源：`GET /sales/shipments`（分页，keyword/status/customerId/shipmentDateStart/End）、
 * `GET /sales/orders/{id}/remaining`（可发明细）、`GET /sales/shipments/{id}`（详情）。
 * 写操作：新建（承运商与运单号选填）、审核（扣减库存并回写订单已发数量）、删除草稿。
 * 规则：单行发货数量默认取剩余数量，超过剩余 5% 需「超发」权限。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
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
import { SHIPMENT_STATUS, toOptions } from '@/services/salesTypes'
import type { Shipment, ShipmentLine, SalesOrder } from '@/services/salesTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import SalKpi from '@/modules/sal/components/SalKpi.vue'
import SalStatusTag from '@/modules/sal/components/SalStatusTag.vue'
import SalDeliveryNote from '@/modules/sal/components/SalDeliveryNote.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/sal/sal.css'

const store = useAppStore()
const route = useRoute()

const STATUS_OPTIONS = toOptions(SHIPMENT_STATUS)
const SHIPMENT_TONES = { DRAFT: 'idle', AUDITED: 'done', CANCELLED: 'neutral' } as const

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  customerId: '' as string | number,
  shipmentDateStart: '',
  shipmentDateEnd: '',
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
    shipmentDateStart: filters.shipmentDateStart || undefined,
    shipmentDateEnd: filters.shipmentDateEnd || undefined,
  }
}

const shipments = useAsyncData(() => salesApi.shipments(query()), emptyPage<Shipment>())

const counts = useAsyncData(
  async () => {
    const [draft, audited, total] = await Promise.all([
      salesApi.shipments({ page: 1, pageSize: 1, status: 'DRAFT' }),
      salesApi.shipments({ page: 1, pageSize: 1, status: 'AUDITED' }),
      salesApi.shipments({ page: 1, pageSize: 1 }),
    ])
    return { draft: draft.total, audited: audited.total, total: total.total }
  },
  { draft: 0, audited: 0, total: 0 },
)

const customers = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])
const rows = computed(() => shipments.data.value.list)
const pageAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0))

const columns: TableColumn[] = [
  { key: 'shipmentNo', title: '发货单号', minWidth: 150 },
  { key: 'customerName', title: '客户', minWidth: 165 },
  { key: 'soNo', title: '关联订单', minWidth: 140 },
  { key: 'shipmentDate', title: '发货日期', width: 112 },
  { key: 'totalQty', title: '发货数量', width: 96, align: 'right', type: 'number' },
  { key: 'totalAmount', title: '金额', width: 116, align: 'right', type: 'number' },
  { key: 'carrier', title: '承运商', width: 110 },
  { key: 'logisticsNo', title: '运单号', minWidth: 140 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 210, fixed: 'right' },
]

function reloadAll(): void {
  shipments.reload()
  counts.reload()
}

function applyFilters(): void {
  page.value = 1
  shipments.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.customerId = ''
  filters.shipmentDateStart = ''
  filters.shipmentDateEnd = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `销售发货单-${new Date().toISOString().slice(0, 10)}`,
    ['发货单号', '客户', '关联订单', '发货日期', '数量', '金额', '承运商', '运单号', '状态'],
    ['shipmentNo', 'customerName', 'soNo', 'shipmentDate', 'totalQty', 'totalAmount', 'carrier', 'logisticsNo', 'status'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建发货 */
interface DraftLine {
  soLineId: number
  productId: number
  productCode?: string | null
  productName?: string | null
  orderQty: number
  shippedQty: number
  remainQty: number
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
const orderOptions = ref<SalesOrder[]>([])
const remainingLoading = ref(false)
const draftLines = ref<DraftLine[]>([])
const form = reactive({
  soId: '' as string | number,
  warehouseId: '' as string | number,
  shipmentDate: new Date().toISOString().slice(0, 10),
  carrier: '',
  logisticsNo: '',
  contactName: '',
  contactPhone: '',
  address: '',
  note: '',
})

const selectedOrder = computed(() => orderOptions.value.find((row) => row.id === Number(form.soId)) ?? null)

const pickedLines = computed(() => draftLines.value.filter((line) => line.picked))
const draftQty = computed(() => pickedLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0))
const draftAmount = computed(() =>
  pickedLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function loadOrders(): Promise<void> {
  const [audited, partial] = await Promise.all([
    salesApi.orders({ page: 1, pageSize: 200, status: 'AUDITED' }),
    salesApi.orders({ page: 1, pageSize: 200, status: 'PARTIALLY_EXECUTED' }),
  ])
  orderOptions.value = [...audited.list, ...partial.list]
}

async function loadRemaining(soId: number | string): Promise<void> {
  draftLines.value = []
  if (!soId) return
  remainingLoading.value = true
  try {
    const lines = await salesApi.orderRemaining(Number(soId))
    draftLines.value = (lines as unknown as Array<Record<string, unknown>>).map((line) => ({
      soLineId: Number(line.soLineId ?? line.id),
      productId: Number(line.productId),
      productCode: (line.productCode as string) ?? null,
      productName: (line.productName as string) ?? null,
      orderQty: toNumber(line.orderQty ?? line.qty),
      shippedQty: toNumber(line.shippedQty),
      remainQty: toNumber(line.remainQty ?? line.qty),
      unitId: line.unitId == null ? null : Number(line.unitId),
      qty: toNumber(line.remainQty ?? line.qty),
      price: toNumber(line.price),
      batchNo: '',
      picked: true,
    }))
    if (!draftLines.value.length) formError.value = '该订单没有可发货的剩余明细'
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    remainingLoading.value = false
  }
}

async function openCreate(): Promise<void> {
  formError.value = ''
  form.soId = ''
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.shipmentDate = new Date().toISOString().slice(0, 10)
  form.carrier = ''
  form.logisticsNo = ''
  form.contactName = ''
  form.contactPhone = ''
  form.address = ''
  form.note = ''
  draftLines.value = []
  drawerOpen.value = true
  if (!orderOptions.value.length) await loadOrders()
  const preset = route.query.soId
  if (preset) {
    form.soId = String(preset)
    await onOrderChange()
  }
}

async function onOrderChange(): Promise<void> {
  formError.value = ''
  const order = selectedOrder.value
  if (order) {
    form.address = order.address ?? form.address
    form.warehouseId = order.warehouseId ?? form.warehouseId
  }
  await loadRemaining(form.soId)
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.soId) {
    formError.value = '请选择要发货的销售订单'
    return
  }
  const lines = pickedLines.value
    .filter((line) => toNumber(line.qty) > 0)
    .map((line) => ({
      soLineId: line.soLineId,
      productId: line.productId,
      unitId: line.unitId ?? undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price),
      batchNo: line.batchNo || null,
    }))
  if (!lines.length) {
    formError.value = '请至少勾选一行并填写发货数量'
    return
  }
  const over = pickedLines.value.find((line) => toNumber(line.qty) > line.remainQty * 1.05)
  if (over) {
    formError.value = `「${over.productName ?? ''}」发货数量超过剩余数量的 5%，请调整或申请超发权限`
    return
  }
  saving.value = true
  try {
    await salesApi.createShipment({
      soId: Number(form.soId),
      warehouseId: form.warehouseId ? Number(form.warehouseId) : undefined,
      shipmentDate: form.shipmentDate,
      carrier: form.carrier || null,
      logisticsNo: form.logisticsNo || null,
      contactName: form.contactName || null,
      contactPhone: form.contactPhone || null,
      address: form.address || null,
      note: form.note || null,
      lines,
    })
    store.notify('发货单已创建，请审核后出库', 'success')
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 详情 / 打印 */
const detailOpen = ref(false)
const detail = ref<Shipment | null>(null)
const detailLoading = ref(false)

async function openDetail(row: Shipment): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = (await salesApi.shipmentDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<ShipmentLine[]>(() => detail.value?.lines ?? [])

const printOpen = ref(false)

function doPrint(): void {
  window.print()
}

async function openPrint(row: Shipment): Promise<void> {
  try {
    detail.value = (await salesApi.shipmentDetail(row.id)) ?? row
    printOpen.value = true
    await new Promise((resolve) => setTimeout(resolve, 120))
    window.print()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function runAction(row: Shipment, action: () => Promise<unknown>, success: string): Promise<void> {
  busyId.value = row.id
  try {
    await action()
    store.notify(success, 'success')
    if (detail.value?.id === row.id) detail.value = (await salesApi.shipmentDetail(row.id)) ?? row
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function audit(row: Shipment): void {
  runAction(row, () => salesApi.auditShipment(row.id), '发货单已审核，库存已出库')
}

function remove(row: Shipment): void {
  if (!window.confirm(`确认删除发货单 ${row.shipmentNo}？`)) return
  runAction(row, () => salesApi.deleteShipment(row.id), '发货单已删除')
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
    page-id="SAL-02"
    :loading="shipments.loading.value && !shipments.data.value.list.length"
    :error="shipments.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="待审核" :value="counts.data.value.draft" tone="warn" />
      <SalKpi label="已审核" :value="counts.data.value.audited" tone="brand" />
      <SalKpi label="发货单总数" :value="counts.data.value.total" />
      <SalKpi label="本页发货金额" :value="formatMoney(pageAmount)" />
      <span class="cfg-muted">发货单审核后才扣减成品库存，并回写订单已发数量与行状态。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建发货单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="发货单号 / 订单号 / 运单号">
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
            <CfgField label="发货日期从">
              <input v-model="filters.shipmentDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.shipmentDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">发货规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-note">只有「已审核 / 部分执行」的销售订单可以发货；承运商与运单号为选填项。</div>
            <div class="sal-note">单行发货数量不得超过剩余数量的 105%，否则需要超发权限。</div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        销售发货单
        <span class="cfg-muted">共 {{ shipments.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="shipments.loading.value"
          empty="没有符合条件的发货单"
          testid="sal-shipments"
        >
          <template #cell-shipmentNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.shipmentNo }}</button>
          </template>
          <template #cell-customerName="{ row }">{{ row.customerName ?? '—' }}</template>
          <template #cell-soNo="{ row }"><span class="cfg-mono">{{ row.soNo ?? '—' }}</span></template>
          <template #cell-shipmentDate="{ row }">{{ formatDate(row.shipmentDate) }}</template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-carrier="{ row }">{{ row.carrier ?? '—' }}</template>
          <template #cell-logisticsNo="{ row }"><span class="cfg-mono">{{ row.logisticsNo ?? '—' }}</span></template>
          <template #cell-status="{ row }">
            <SalStatusTag :code="row.status" :dict="SHIPMENT_STATUS" :tones="SHIPMENT_TONES" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction tone="neutral" @click="openPrint(row)">送货单</CfgAction>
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
          :total="shipments.data.value.total"
          @change="shipments.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-mini-list">
              <div v-for="(label, code) in SHIPMENT_STATUS" :key="code" class="sal-mini-list__item">
                <span class="cfg-muted">{{ code }}</span>
                <span>{{ label }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建发货单 -->
  <AppDrawer
    :open="drawerOpen"
    title="新建销售发货单"
    :width="640"
    :loading="saving"
    confirm-text="创建发货单"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="sal-section-title">发货信息</div>
      <div class="sal-form-grid">
        <CfgField label="销售订单" required>
          <select v-model="form.soId" class="cfg-select" @change="onOrderChange">
            <option value="">请选择已审核订单</option>
            <option v-for="item in orderOptions" :key="item.id" :value="item.id">
              {{ item.soNo }} · {{ item.customerName }}
            </option>
          </select>
        </CfgField>
        <CfgField label="发货仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="发货日期">
          <input v-model="form.shipmentDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="承运商" hint="选填">
          <input v-model="form.carrier" class="cfg-input" type="text" placeholder="如：顺丰速运" />
        </CfgField>
        <CfgField label="运单号">
          <input v-model="form.logisticsNo" class="cfg-input" type="text" placeholder="如：SF1234567890" />
        </CfgField>
        <CfgField label="联系人">
          <input v-model="form.contactName" class="cfg-input" type="text" />
        </CfgField>
        <CfgField label="联系电话">
          <input v-model="form.contactPhone" class="cfg-input" type="text" />
        </CfgField>
        <CfgField label="收货地址">
          <input v-model="form.address" class="cfg-input" type="text" placeholder="默认取订单地址" />
        </CfgField>
      </div>

      <div class="sal-section-title">可发明细 <span v-if="remainingLoading" class="cfg-muted">加载中…</span></div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="draftLines"
            :columns="[
              { key: 'picked', title: '发', width: 52 },
              { key: 'productName', title: '产品', minWidth: 150 },
              { key: 'orderQty', title: '订单', width: 76, align: 'right', type: 'number' },
              { key: 'shippedQty', title: '已发', width: 76, align: 'right', type: 'number' },
              { key: 'remainQty', title: '剩余', width: 76, align: 'right', type: 'number' },
              { key: 'qty', title: '本次发货', width: 110 },
              { key: 'unitId', title: '单位', width: 130 },
              { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
              { key: 'batchNo', title: '批次号', width: 130 },
            ]"
            row-key="soLineId"
            :empty="form.soId ? '没有可发货明细' : '请先选择销售订单'"
          >
            <template #cell-picked="{ row }">
              <input v-model="row.picked" type="checkbox" />
            </template>
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-orderQty="{ row }">{{ formatQty(row.orderQty) }}</template>
            <template #cell-shippedQty="{ row }">{{ formatQty(row.shippedQty) }}</template>
            <template #cell-remainQty="{ row }">{{ formatQty(row.remainQty) }}</template>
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
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="物流安排、随货文件等（选填）" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `发货单 ${detail.shipmentNo}` : '发货单详情'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <SalStatusTag :code="detail.status" :dict="SHIPMENT_STATUS" :tones="SHIPMENT_TONES" dot size="md" />
        <span class="cfg-muted">发货日期 {{ formatDate(detail.shipmentDate) }}</span>
      </div>
      <div class="sal-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">客户</span>
          <span class="cfg-kv__value">{{ detail.customerName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">关联订单</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.soNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">承运商</span>
          <span class="cfg-kv__value">{{ detail.carrier ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">运单号</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.logisticsNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">联系人</span>
          <span class="cfg-kv__value">{{ detail.contactName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">联系电话</span>
          <span class="cfg-kv__value">{{ detail.contactPhone ?? '—' }}</span>
        </div>
      </div>
      <div v-if="detail.address" class="cfg-kv">
        <span class="cfg-kv__label">收货地址</span>
        <span class="cfg-kv__value">{{ detail.address }}</span>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">发货明细</div>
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
        <span class="sal-cash">{{ formatMoney(detail.totalAmount) }}</span>
      </div>

      <div class="cfg-inline">
        <CfgButton variant="soft" icon="file" @click="openPrint(detail)">打印送货单</CfgButton>
        <CfgButton
          v-if="detail.status === 'DRAFT'"
          variant="primary"
          :loading="busyId === detail.id"
          @click="audit(detail)"
        >
          审核出库
        </CfgButton>
      </div>
    </div>
  </AppDrawer>

  <!-- 送货单打印 -->
  <AppModal :open="printOpen" title="送货单预览" :width="960" :show-footer="false" @close="printOpen = false">
    <SalDeliveryNote :shipment="detail" />
    <div class="cfg-inline" style="justify-content: flex-end; margin-top: 12px">
      <CfgButton variant="ghost" @click="printOpen = false">关闭</CfgButton>
      <CfgButton variant="primary" icon="file" @click="doPrint">打印</CfgButton>
    </div>
  </AppModal>
</template>
