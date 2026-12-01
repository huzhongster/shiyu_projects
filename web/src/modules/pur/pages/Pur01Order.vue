<script setup lang="ts">
/**
 * PUR-01 采购订单
 *
 * 数据源：
 * - `GET /purchase/orders`（分页，支持 keyword/status/supplierId/orderDateStart/orderDateEnd）
 * - `GET /purchase/orders/{id}` 详情（含每行到货进度、行状态、可执行事件）
 * - `GET /purchase/orders/{id}/remaining` 可收货行（详情里展示）
 * 写操作：新建/修改（仅草稿）、提交、审核、关闭、取消、删除。
 * 规则（BR-PUR-002/003/004）：草稿可编辑；审核后才允许收货；已有收货不能取消。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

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
  purchaseApi,
  toNumber,
} from '@/services/purchaseApi'
import type { ApiOption } from '@/services/purchaseApi'
import {
  LINE_STATUS,
  LINE_STATUS_TONE,
  PO_STATUS,
  PO_STATUS_TONE,
  toOptions,
} from '@/services/purchaseTypes'
import type { OrderRemainingLine, PurchaseOrder, PurchaseOrderLine } from '@/services/purchaseTypes'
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

const STATUS_OPTIONS = toOptions(PO_STATUS)
const EDITABLE = ['DRAFT']
const SUBMITTABLE = ['DRAFT', 'REJECTED']
const AUDITABLE = ['PENDING_AUDIT']
const RECEIVABLE = ['AUDITED', 'PARTIALLY_EXECUTED']
const CANCELLABLE = ['DRAFT', 'PENDING_AUDIT', 'AUDITED', 'PARTIALLY_EXECUTED']
const DELETABLE = ['DRAFT', 'CANCELLED', 'REJECTED']

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  supplierId: '' as string | number,
  orderDateStart: '',
  orderDateEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    supplierId: filters.supplierId || undefined,
    orderDateStart: filters.orderDateStart || undefined,
    orderDateEnd: filters.orderDateEnd || undefined,
  }
}

const orders = useAsyncData(() => purchaseApi.orders(query()), emptyPage<PurchaseOrder>())

const counts = useAsyncData(
  async () => {
    const [draft, pending, audited, partial, closed, cancelled] = await Promise.all([
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'DRAFT' }),
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'PENDING_AUDIT' }),
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'AUDITED' }),
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'PARTIALLY_EXECUTED' }),
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'CLOSED' }),
      purchaseApi.orders({ page: 1, pageSize: 1, status: 'CANCELLED' }),
    ])
    return {
      draft: draft.total,
      pending: pending.total,
      running: audited.total + partial.total,
      closed: closed.total,
      cancelled: cancelled.total,
    }
  },
  { draft: 0, pending: 0, running: 0, closed: 0, cancelled: 0 },
)

const suppliers = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])
const employees = ref<ApiOption[]>([])

const rows = computed(() => orders.data.value.list)
const totalAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0))
const overdueCount = computed(() => rows.value.filter((row) => isOverdue(row)).length)

const columns: TableColumn[] = [
  { key: 'poNo', title: '采购单号', minWidth: 152 },
  { key: 'supplierName', title: '供应商', minWidth: 168 },
  { key: 'orderDate', title: '下单日期', width: 112 },
  { key: 'expectDate', title: '要求到货', width: 112 },
  { key: 'totalQty', title: '订购数量', width: 96, align: 'right', type: 'number' },
  { key: 'receivedQty', title: '到货进度', width: 158 },
  { key: 'totalAmount', title: '金额', width: 118, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 104 },
  { key: 'ops', title: '操作', width: 246, fixed: 'right' },
]

function reloadAll(): void {
  orders.reload()
  counts.reload()
}

function applyFilters(): void {
  page.value = 1
  orders.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.supplierId = ''
  filters.orderDateStart = ''
  filters.orderDateEnd = ''
  applyFilters()
}

function receivedRatio(row: PurchaseOrder): number {
  const total = toNumber(row.totalQty)
  if (!total) return 0
  return Math.min(100, (toNumber(row.receivedQty) / total) * 100)
}

function isOverdue(row: PurchaseOrder): boolean {
  if (!row.expectDate) return false
  if (['CLOSED', 'CANCELLED', 'REJECTED', 'DELETED'].includes(row.status)) return false
  if (toNumber(row.remainQty) <= 0) return false
  return new Date(`${row.expectDate.slice(0, 10)}T23:59:59`).getTime() < Date.now()
}

function exportCsv(): void {
  downloadCsv(
    `采购订单-${new Date().toISOString().slice(0, 10)}`,
    ['采购单号', '供应商', '下单日期', '要求到货', '订购数量', '已到货', '未到货', '金额', '状态', '逾期天数'],
    ['poNo', 'supplierName', 'orderDate', 'expectDate', 'totalQty', 'receivedQty', 'remainQty', 'totalAmount', 'statusLabel', 'delayDays'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
interface FormLine {
  productId: string | number
  /** 录入单位；null = 按产品主单位录入 */
  unitId: number | null
  qty: string | number
  price: string | number
  expectDate: string
}

const drawerOpen = ref(false)
const editing = ref<PurchaseOrder | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive({
  supplierId: '' as string | number,
  orderDate: new Date().toISOString().slice(0, 10),
  expectDate: '',
  warehouseId: '' as string | number,
  buyerId: '' as string | number,
  note: '',
})
const formLines = ref<FormLine[]>([])

function blankLine(): FormLine {
  return { productId: '', unitId: null, qty: 1, price: 0, expectDate: form.expectDate }
}

function openCreate(): void {
  editing.value = null
  formError.value = ''
  form.supplierId = ''
  form.orderDate = new Date().toISOString().slice(0, 10)
  form.expectDate = ''
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.buyerId = ''
  form.note = ''
  formLines.value = [blankLine()]
  drawerOpen.value = true
}

async function openEdit(row: PurchaseOrder): Promise<void> {
  formError.value = ''
  editing.value = row
  try {
    const detail = await purchaseApi.orderDetail(row.id)
    form.supplierId = detail.supplierId ?? ''
    form.orderDate = (detail.orderDate ?? '').slice(0, 10)
    form.expectDate = (detail.expectDate ?? '').slice(0, 10)
    form.warehouseId = detail.warehouseId ?? ''
    form.buyerId = detail.buyerId ?? ''
    form.note = detail.note ?? ''
    formLines.value = (detail.lines ?? []).map((line) => ({
      productId: line.productId ?? '',
      unitId: line.unitId ?? null,
      qty: line.qty,
      price: line.price,
      expectDate: (line.expectDate ?? detail.expectDate ?? '').slice(0, 10),
    }))
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    formLines.value = []
  }
  if (!formLines.value.length) formLines.value = [blankLine()]
  drawerOpen.value = true
}

function addLine(): void {
  formLines.value.push(blankLine())
}

function removeLine(index: number): void {
  if (formLines.value.length === 1) {
    formLines.value = [blankLine()]
    return
  }
  formLines.value.splice(index, 1)
}

const formTotalQty = computed(() => formLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0))
const formTotalAmount = computed(() =>
  formLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function save(): Promise<void> {
  formError.value = ''
  if (!form.supplierId) {
    formError.value = '请选择供应商'
    return
  }
  if (!form.orderDate) {
    formError.value = '请选择下单日期'
    return
  }
  const lines = formLines.value
    .filter((line) => line.productId && toNumber(line.qty) > 0)
    .map((line) => ({
      productId: Number(line.productId),
      unitId: line.unitId ?? undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price),
      expectDate: line.expectDate || form.expectDate || null,
    }))
  if (!lines.length) {
    formError.value = '至少需要一行有效明细（物料 + 数量 > 0）'
    return
  }
  const payload = {
    supplierId: Number(form.supplierId),
    orderDate: form.orderDate,
    expectDate: form.expectDate || null,
    warehouseId: form.warehouseId ? Number(form.warehouseId) : null,
    buyerId: form.buyerId ? Number(form.buyerId) : null,
    note: form.note || null,
    lines,
  }
  saving.value = true
  try {
    if (editing.value) {
      await purchaseApi.updateOrder(editing.value.id, payload)
      store.notify('采购订单已保存', 'success')
    } else {
      await purchaseApi.createOrder(payload)
      store.notify('采购订单已创建', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 详情抽屉 */
const detailOpen = ref(false)
const detail = ref<PurchaseOrder | null>(null)
const detailLoading = ref(false)
const remaining = ref<OrderRemainingLine[]>([])

async function openDetail(row: PurchaseOrder): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  remaining.value = []
  try {
    detail.value = (await purchaseApi.orderDetail(row.id)) ?? row
    if (RECEIVABLE.includes(detail.value.status)) {
      remaining.value = await purchaseApi.orderRemaining(row.id).catch(() => [])
    }
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<PurchaseOrderLine[]>(() => detail.value?.lines ?? [])

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  const id = detail.value.id
  detail.value = await purchaseApi.orderDetail(id)
  remaining.value = RECEIVABLE.includes(detail.value.status)
    ? await purchaseApi.orderRemaining(id).catch(() => [])
    : []
  reloadAll()
}

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function runAction(row: PurchaseOrder, action: () => Promise<unknown>, success: string): Promise<void> {
  busyId.value = row.id
  try {
    await action()
    store.notify(success, 'success')
    if (detail.value?.id === row.id) await refreshDetail()
    else reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function submit(row: PurchaseOrder): void {
  runAction(row, () => purchaseApi.submitOrder(row.id), '采购订单已提交审核')
}

function audit(row: PurchaseOrder): void {
  runAction(row, () => purchaseApi.auditOrder(row.id), '采购订单已审核')
}

function close(row: PurchaseOrder): void {
  runAction(row, () => purchaseApi.closeOrder(row.id), '采购订单已关闭')
}

function remove(row: PurchaseOrder): void {
  if (!window.confirm(`确认删除采购订单 ${row.poNo}？删除后不可恢复。`)) return
  runAction(row, () => purchaseApi.deleteOrder(row.id), '采购订单已删除')
}

/* 取消需要填写原因 */
const reasonOpen = ref(false)
const reasonTarget = ref<PurchaseOrder | null>(null)
const reasonText = ref('')
const reasonError = ref('')
const reasonSaving = ref(false)

function openCancel(row: PurchaseOrder): void {
  reasonTarget.value = row
  reasonText.value = ''
  reasonError.value = ''
  reasonOpen.value = true
}

async function submitCancel(): Promise<void> {
  const target = reasonTarget.value
  if (!target) return
  if (!reasonText.value.trim()) {
    reasonError.value = '取消订单必须填写原因'
    return
  }
  reasonSaving.value = true
  try {
    await purchaseApi.cancelOrder(target.id, reasonText.value.trim())
    store.notify('采购订单已取消', 'success')
    reasonOpen.value = false
    if (detail.value?.id === target.id) await refreshDetail()
    else reloadAll()
  } catch (error) {
    reasonError.value = errorMessage(error)
  } finally {
    reasonSaving.value = false
  }
}

/* ------------------------------------------------------------------ 其他 */
function goReceipt(poId?: number): void {
  router.push({ name: 'pur-02', query: poId ? { poId: String(poId) } : {} })
}

onMounted(async () => {
  reloadAll()
  const [supplierList, productList, warehouseList, employeeList] = await Promise.all([
    fetchOptions('supplier'),
    fetchOptions('product'),
    fetchOptions('warehouse'),
    fetchOptions('employee'),
  ])
  suppliers.value = supplierList
  products.value = productList
  warehouses.value = warehouseList
  employees.value = employeeList
})
</script>

<template>
  <CfgLayout
    page-id="PUR-01"
    :loading="orders.loading.value && !orders.data.value.list.length"
    :error="orders.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="草稿" :value="counts.data.value.draft" />
      <PurKpi label="待审核" :value="counts.data.value.pending" tone="warn" />
      <PurKpi label="执行中" :value="counts.data.value.running" tone="brand" />
      <PurKpi label="已关闭" :value="counts.data.value.closed" />
      <PurKpi label="本页金额合计" :value="formatMoney(totalAmount)" />
      <span class="cfg-muted">
        采购订单 → 审核 → 收货；审核后才允许入库，已发生收货的订单不能取消。
        <template v-if="overdueCount">本页 {{ overdueCount }} 张已逾期到货。</template>
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="inbox" @click="goReceipt()">采购收货</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="采购单号 / 供应商">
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
            <CfgField label="供应商">
              <select v-model="filters.supplierId" class="cfg-select" @change="applyFilters">
                <option value="">全部供应商</option>
                <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="下单日期">
              <input v-model="filters.orderDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.orderDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">业务提示</div>
        <div class="cfg-panel__body">
          <div class="pur-note">
            要求到货日期早于今天且仍有未到数量的订单标记为逾期；草稿可修改明细，提交后明细锁定，需驳回后才能改。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        采购订单
        <span class="cfg-muted">共 {{ orders.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="orders.loading.value"
          empty="没有符合条件的采购订单"
          testid="pur-orders"
        >
          <template #cell-poNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.poNo }}</button>
            <div v-if="row.delayDays" class="cfg-muted">逾期 {{ row.delayDays }} 天</div>
          </template>
          <template #cell-supplierName="{ row }">{{ row.supplierName ?? '—' }}</template>
          <template #cell-orderDate="{ row }">{{ formatDate(row.orderDate) }}</template>
          <template #cell-expectDate="{ row }">
            <span :class="isOverdue(row) ? 'cfg-danger' : ''">{{ formatDate(row.expectDate) }}</span>
          </template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-receivedQty="{ row }">
            <div class="pur-cell-progress">
              <div class="pur-progress">
                <div class="pur-progress__bar" :style="{ width: `${receivedRatio(row)}%` }" />
              </div>
              <span>{{ formatQty(row.receivedQty) }} / {{ formatQty(row.totalQty) }}</span>
            </div>
          </template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-status="{ row }">
            <PurStatusTag :code="row.status" :dict="PO_STATUS" :tones="PO_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction v-if="EDITABLE.includes(row.status)" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction v-if="SUBMITTABLE.includes(row.status)" tone="brand" @click="submit(row)">提交</CfgAction>
              <CfgAction v-if="AUDITABLE.includes(row.status)" tone="brand" @click="audit(row)">审核</CfgAction>
              <CfgAction v-if="RECEIVABLE.includes(row.status)" tone="brand" @click="goReceipt(row.id)">收货</CfgAction>
              <CfgAction v-if="DELETABLE.includes(row.status)" tone="danger" @click="remove(row)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="orders.data.value.total"
          @change="orders.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-mini-list">
              <div v-for="(label, code) in PO_STATUS" :key="code" class="pur-mini-list__item">
                <span class="cfg-muted">{{ code }}</span>
                <span>{{ label }}</span>
              </div>
            </div>
            <div class="cfg-muted">草稿可改明细；提交后锁定；审核通过才能收货，收货后状态自动推进。</div>
          </div>
        </div>
      </div>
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
            <div class="cfg-muted">行状态由「已到货 + 已关闭」与订购数量的比较自动推导。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑采购订单 ${editing.poNo}` : '新建采购订单'"
    :width="640"
    :loading="saving"
    :confirm-text="editing ? '保存修改' : '创建订单'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="pur-section-title">订单信息</div>
      <div class="pur-form-grid">
        <CfgField label="供应商" required>
          <select v-model="form.supplierId" class="cfg-select">
            <option value="">请选择供应商</option>
            <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="下单日期" required>
          <input v-model="form.orderDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="要求到货日期">
          <input v-model="form.expectDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="收货仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="采购员">
          <select v-model="form.buyerId" class="cfg-select">
            <option value="">未指定</option>
            <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="交期约定、包装要求等（选填）" />
      </CfgField>

      <div class="pur-section-title">订单明细</div>
      <div class="pur-lines">
        <div class="pur-lines__head">
          <span>#</span>
          <span>物料</span>
          <span>数量</span>
          <span>单位</span>
          <span>单价</span>
          <span>要求到货</span>
          <span />
        </div>
        <div v-for="(line, index) in formLines" :key="index" class="pur-lines__row">
          <span class="pur-lines__seq">{{ index + 1 }}</span>
          <select v-model="line.productId" class="cfg-select">
            <option value="">请选择物料</option>
            <option v-for="item in products" :key="item.id" :value="item.id">
              {{ item.label }}（{{ item.code }}）
            </option>
          </select>
          <input v-model="line.qty" class="cfg-input" type="number" min="0" step="1" />
          <ProductUnitPicker v-model="line.unitId" :product-id="line.productId" />
          <input v-model="line.price" class="cfg-input" type="number" min="0" step="0.01" />
          <input v-model="line.expectDate" class="cfg-input" type="date" />
          <CfgAction tone="danger" @click="removeLine(index)">删</CfgAction>
        </div>
      </div>
      <div class="pur-lines__foot">
        <CfgButton variant="ghost" icon="plus" @click="addLine">添加明细行</CfgButton>
        <div class="pur-total">
          <span>合计数量 <strong>{{ formatQty(formTotalQty) }}</strong></span>
          <span>合计金额 <strong>{{ formatMoney(formTotalAmount) }}</strong></span>
        </div>
      </div>
      <div class="pur-note">保存后为草稿，需提交并审核通过才能执行收货。</div>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `采购订单 ${detail.poNo}` : '采购订单详情'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <PurStatusTag :code="detail.status" :dict="PO_STATUS" :tones="PO_STATUS_TONE" dot size="md" />
        <span class="cfg-muted">
          下单 {{ formatDate(detail.orderDate) }} · 要求到货 {{ formatDate(detail.expectDate) }}
        </span>
      </div>

      <div class="pur-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">供应商</span>
          <span class="cfg-kv__value">{{ detail.supplierName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">到货进度</span>
          <span class="cfg-kv__value">
            {{ formatQty(detail.receivedQty) }} / {{ formatQty(detail.totalQty) }}（{{ detail.progress ?? 0 }}%）
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">未到数量</span>
          <span class="cfg-kv__value">{{ formatQty(detail.remainQty) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">逾期天数</span>
          <span class="cfg-kv__value" :class="detail.delayDays ? 'cfg-danger' : ''">
            {{ detail.delayDays ? `${detail.delayDays} 天` : '未逾期' }}
          </span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">订单明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'seq', title: '#', width: 44 },
              { key: 'productName', title: '物料', minWidth: 150 },
              { key: 'qty', title: '数量', width: 88, align: 'right', type: 'number' },
              { key: 'receivedQty', title: '已到', width: 80, align: 'right', type: 'number' },
              { key: 'closedQty', title: '已关', width: 80, align: 'right', type: 'number' },
              { key: 'price', title: '单价', width: 92, align: 'right', type: 'number' },
              { key: 'amount', title: '金额', width: 108, align: 'right', type: 'number' },
              { key: 'status', title: '行状态', width: 96 },
            ]"
            row-key="id"
            empty="没有明细"
          >
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
            <template #cell-receivedQty="{ row }">{{ formatQty(row.receivedQty) }}</template>
            <template #cell-closedQty="{ row }">{{ formatQty(row.closedQty) }}</template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
            <template #cell-status="{ row }">
              <PurStatusTag :code="row.status" :dict="LINE_STATUS" :tones="LINE_STATUS_TONE" dot />
            </template>
          </AppTable>
        </div>
      </div>

      <div v-if="remaining.length" class="cfg-panel">
        <div class="cfg-panel__head">可收货明细</div>
        <div class="cfg-panel__body">
          <div class="pur-mini-list">
            <div v-for="line in remaining" :key="line.poLineId" class="pur-mini-list__item">
              <span>{{ line.productName ?? line.productCode ?? '—' }}</span>
              <span class="cfg-mono">可收 {{ formatQty(line.qty) }} · 单价 {{ formatMoney(line.price) }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-inline" style="justify-content: space-between">
        <span class="cfg-muted">合计 {{ formatQty(detail.totalQty) }} · {{ formatMoney(detail.totalAmount) }}</span>
        <span class="cfg-muted">状态事件：{{ (detail.allowedEvents ?? []).join(' / ') || '—' }}</span>
      </div>
      <div v-if="detail.note" class="pur-note">备注：{{ detail.note }}</div>

      <div class="cfg-inline">
        <CfgButton v-if="EDITABLE.includes(detail.status)" variant="soft" @click="openEdit(detail)">编辑</CfgButton>
        <CfgButton
          v-if="SUBMITTABLE.includes(detail.status)"
          variant="primary"
          :loading="busyId === detail.id"
          @click="submit(detail)"
        >
          提交审核
        </CfgButton>
        <CfgButton
          v-if="AUDITABLE.includes(detail.status)"
          variant="primary"
          :loading="busyId === detail.id"
          @click="audit(detail)"
        >
          审核通过
        </CfgButton>
        <CfgButton
          v-if="RECEIVABLE.includes(detail.status)"
          variant="soft"
          @click="goReceipt(detail.id)"
        >
          去收货
        </CfgButton>
        <CfgButton
          v-if="RECEIVABLE.includes(detail.status)"
          variant="ghost"
          :loading="busyId === detail.id"
          @click="close(detail)"
        >
          关闭订单
        </CfgButton>
        <CfgButton
          v-if="CANCELLABLE.includes(detail.status)"
          variant="ghost"
          @click="openCancel(detail)"
        >
          取消订单
        </CfgButton>
      </div>
    </div>
  </AppDrawer>

  <!-- 取消原因 -->
  <AppModal
    :open="reasonOpen"
    title="取消采购订单"
    :width="480"
    :loading="reasonSaving"
    confirm-text="确认取消"
    confirm-variant="danger"
    @close="reasonOpen = false"
    @confirm="submitCancel"
  >
    <div class="cfg-stack">
      <div v-if="reasonError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ reasonError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">采购单号</span>
        <span class="cfg-kv__value cfg-mono">{{ reasonTarget?.poNo }}</span>
      </div>
      <CfgField label="原因" required hint="原因会写入订单操作日志">
        <textarea v-model="reasonText" class="cfg-input" rows="3" placeholder="请填写取消原因" />
      </CfgField>
    </div>
  </AppModal>
</template>
