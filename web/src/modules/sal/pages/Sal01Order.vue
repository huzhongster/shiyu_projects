<script setup lang="ts">
/**
 * SAL-01 销售订单
 *
 * 数据源：
 * - `GET /sales/orders`（分页，支持 keyword/status/customerId/orderDateStart/orderDateEnd）
 * - `GET /sales/orders/{id}` 详情、`GET /sales/orders/{id}/credit` 信用额度
 * 写操作：新建/修改（仅草稿）、提交、审核、驳回、关闭、取消、删除、生成生产工单。
 * 规则：草稿可编辑；审核后按「可生产明细」批量生成生产工单；超信用额度审核时给出提示。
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
  salesApi,
  toNumber,
} from '@/services/salesApi'
import type { ApiOption } from '@/services/salesApi'
import {
  SO_STATUS,
  SO_STATUS_TONE,
  RISK_RULES,
  toOptions,
} from '@/services/salesTypes'
import type { CreditView, SalesOrder, SalesOrderLine } from '@/services/salesTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import SalKpi from '@/modules/sal/components/SalKpi.vue'
import SalStatusTag from '@/modules/sal/components/SalStatusTag.vue'
import { toChineseAmount } from '@/modules/sal/utils/money'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/sal/sal.css'

const store = useAppStore()
const router = useRouter()

const STATUS_OPTIONS = toOptions(SO_STATUS)
const EDITABLE = ['DRAFT']
const SUBMITTABLE = ['DRAFT', 'REJECTED']
const AUDITABLE = ['PENDING_AUDIT']

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  customerId: '' as string | number,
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
    customerId: filters.customerId || undefined,
    orderDateStart: filters.orderDateStart || undefined,
    orderDateEnd: filters.orderDateEnd ? `${filters.orderDateEnd} 23:59:59` : undefined,
  }
}

const orders = useAsyncData(() => salesApi.orders(query()), emptyPage<SalesOrder>())

const counts = useAsyncData(
  async () => {
    const [draft, pending, audited, partial, closed] = await Promise.all([
      salesApi.orders({ page: 1, pageSize: 1, status: 'DRAFT' }),
      salesApi.orders({ page: 1, pageSize: 1, status: 'PENDING_AUDIT' }),
      salesApi.orders({ page: 1, pageSize: 1, status: 'AUDITED' }),
      salesApi.orders({ page: 1, pageSize: 1, status: 'PARTIALLY_EXECUTED' }),
      salesApi.orders({ page: 1, pageSize: 1, status: 'CLOSED' }),
    ])
    return {
      draft: draft.total,
      pending: pending.total,
      running: audited.total + partial.total,
      closed: closed.total,
    }
  },
  { draft: 0, pending: 0, running: 0, closed: 0 },
)

const customers = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])

const rows = computed(() => orders.data.value.list)
const totalAmount = computed(() =>
  rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0),
)

const columns: TableColumn[] = [
  { key: 'soNo', title: '订单号', minWidth: 150 },
  { key: 'customerName', title: '客户', minWidth: 170 },
  { key: 'orderDate', title: '下单日期', width: 112 },
  { key: 'deliveryDate', title: '交货日期', width: 112 },
  { key: 'totalQty', title: '数量', width: 90, align: 'right', type: 'number' },
  { key: 'shippedQty', title: '已发货', width: 150 },
  { key: 'totalAmount', title: '金额', width: 120, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 104 },
  { key: 'ops', title: '操作', width: 230, fixed: 'right' },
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
  filters.customerId = ''
  filters.orderDateStart = ''
  filters.orderDateEnd = ''
  applyFilters()
}

function shipRatio(row: SalesOrder): number {
  const total = toNumber(row.totalQty)
  if (!total) return 0
  return Math.min(100, (toNumber(row.shippedQty) / total) * 100)
}

function isOverdue(row: SalesOrder): boolean {
  if (!row.deliveryDate) return false
  if (['CLOSED', 'CANCELLED'].includes(row.status)) return false
  return new Date(`${row.deliveryDate.slice(0, 10)}T23:59:59`).getTime() < Date.now()
}

function exportCsv(): void {
  downloadCsv(
    `销售订单-${new Date().toISOString().slice(0, 10)}`,
    ['订单号', '客户', '下单日期', '交货日期', '数量', '已发货', '金额', '状态'],
    ['soNo', 'customerName', 'orderDate', 'deliveryDate', 'totalQty', 'shippedQty', 'totalAmount', 'statusLabel'],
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
  deliveryDate: string
  isMakeToOrder: boolean
}

const drawerOpen = ref(false)
const editing = ref<SalesOrder | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive({
  customerId: '' as string | number,
  orderDate: new Date().toISOString().slice(0, 10),
  deliveryDate: '',
  warehouseId: '' as string | number,
  address: '',
  note: '',
})
const formLines = ref<FormLine[]>([])

function blankLine(): FormLine {
  return {
    productId: '',
    unitId: null,
    qty: 1,
    price: 0,
    deliveryDate: form.deliveryDate,
    isMakeToOrder: false,
  }
}

function openCreate(): void {
  editing.value = null
  formError.value = ''
  form.customerId = ''
  form.orderDate = new Date().toISOString().slice(0, 10)
  form.deliveryDate = ''
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.address = ''
  form.note = ''
  formLines.value = [blankLine()]
  drawerOpen.value = true
}

async function openEdit(row: SalesOrder): Promise<void> {
  formError.value = ''
  editing.value = row
  const detail = await salesApi.orderDetail(row.id)
  form.customerId = detail.customerId ?? ''
  form.orderDate = (detail.orderDate ?? '').slice(0, 10)
  form.deliveryDate = (detail.deliveryDate ?? '').slice(0, 10)
  form.warehouseId = detail.warehouseId ?? ''
  form.address = detail.address ?? ''
  form.note = detail.note ?? ''
  formLines.value = (detail.lines ?? []).map((line) => ({
    productId: line.productId ?? '',
    unitId: line.unitId ?? null,
    qty: line.qty,
    price: line.price,
    deliveryDate: (line.deliveryDate ?? detail.deliveryDate ?? '').slice(0, 10),
    isMakeToOrder: Boolean(line.isMakeToOrder),
  }))
  if (!formLines.value.length) formLines.value = [blankLine()]
  drawerOpen.value = true
}

function pickProduct(line: FormLine): void {
  const option = products.value.find((item) => item.id === Number(line.productId))
  if (option && !toNumber(line.price)) line.price = 0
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

const formTotalQty = computed(() =>
  formLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0),
)
const formTotalAmount = computed(() =>
  formLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function save(): Promise<void> {
  formError.value = ''
  if (!form.customerId) {
    formError.value = '请选择客户'
    return
  }
  if (!form.orderDate) {
    formError.value = '请选择下单日期'
    return
  }
  const lines = formLines.value
    .filter((line) => line.productId && toNumber(line.qty) > 0)
    .map((line) => {
      const option = products.value.find((item) => item.id === Number(line.productId))
      return {
        productId: Number(line.productId),
        productCode: option?.code ?? null,
        productName: option?.label ?? null,
        unitId: line.unitId ?? undefined,
        qty: toNumber(line.qty),
        price: toNumber(line.price),
        deliveryDate: line.deliveryDate || form.deliveryDate || form.orderDate,
        isMakeToOrder: line.isMakeToOrder,
      }
    })
  if (!lines.length) {
    formError.value = '至少需要一行有效明细（产品 + 数量 > 0）'
    return
  }
  const payload = {
    customerId: Number(form.customerId),
    orderDate: form.orderDate,
    deliveryDate: form.deliveryDate || form.orderDate,
    warehouseId: form.warehouseId ? Number(form.warehouseId) : undefined,
    address: form.address || null,
    note: form.note || null,
    lines,
  }
  saving.value = true
  try {
    if (editing.value) {
      await salesApi.updateOrder(editing.value.id, payload)
      store.notify('销售订单已保存', 'success')
    } else {
      await salesApi.createOrder(payload)
      store.notify('销售订单已创建', 'success')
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
const detail = ref<SalesOrder | null>(null)
const detailLoading = ref(false)
const credit = ref<CreditView | null>(null)

async function openDetail(row: SalesOrder): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  credit.value = null
  try {
    detail.value = (await salesApi.orderDetail(row.id)) ?? row
    credit.value = await salesApi.orderCredit(row.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<SalesOrderLine[]>(() => detail.value?.lines ?? [])

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  const id = detail.value.id
  detail.value = await salesApi.orderDetail(id)
  credit.value = await salesApi.orderCredit(id).catch(() => null)
  reloadAll()
}

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function runAction(row: SalesOrder, action: () => Promise<unknown>, success: string): Promise<void> {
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

function submit(row: SalesOrder): void {
  runAction(row, () => salesApi.submitOrder(row.id), '订单已提交审核')
}

function audit(row: SalesOrder): void {
  runAction(row, () => salesApi.auditOrder(row.id), '订单已审核通过')
}

function close(row: SalesOrder): void {
  runAction(row, () => salesApi.closeOrder(row.id), '订单已关闭')
}

function remove(row: SalesOrder): void {
  runAction(row, () => salesApi.deleteOrder(row.id), '订单已删除')
}

function makeWorkOrders(row: SalesOrder): void {
  runAction(row, () => salesApi.generateWorkOrders(row.id), '已按剩余明细生成生产工单')
}

/* 驳回 / 取消需要填写原因 */
const reasonOpen = ref(false)
const reasonMode = ref<'reject' | 'cancel'>('reject')
const reasonTarget = ref<SalesOrder | null>(null)
const reasonText = ref('')
const reasonError = ref('')
const reasonSaving = ref(false)

function openReason(row: SalesOrder, mode: 'reject' | 'cancel'): void {
  reasonTarget.value = row
  reasonMode.value = mode
  reasonText.value = ''
  reasonError.value = ''
  reasonOpen.value = true
}

async function submitReason(): Promise<void> {
  const target = reasonTarget.value
  if (!target) return
  if (!reasonText.value.trim()) {
    reasonError.value = reasonMode.value === 'reject' ? '驳回必须填写原因' : '取消订单必须填写原因'
    return
  }
  reasonSaving.value = true
  try {
    if (reasonMode.value === 'reject') {
      await salesApi.rejectOrder(target.id, { reason: reasonText.value.trim() })
      store.notify('订单已驳回', 'success')
    } else {
      await salesApi.cancelOrder(target.id, reasonText.value.trim())
      store.notify('订单已取消', 'success')
    }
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
function goFulfillment(): void {
  router.push({ name: 'sal-03' })
}

onMounted(async () => {
  reloadAll()
  const [customerList, productList, warehouseList] = await Promise.all([
    fetchOptions('customer'),
    fetchOptions('product'),
    fetchOptions('warehouse'),
  ])
  customers.value = customerList
  products.value = productList
  warehouses.value = warehouseList
})
</script>

<template>
  <CfgLayout
    page-id="SAL-01"
    :loading="orders.loading.value && !orders.data.value.list.length"
    :error="orders.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="草稿" :value="counts.data.value.draft" />
      <SalKpi label="待审核" :value="counts.data.value.pending" tone="warn" />
      <SalKpi label="执行中" :value="counts.data.value.running" tone="brand" />
      <SalKpi label="已关闭" :value="counts.data.value.closed" />
      <SalKpi label="本页金额合计" :value="formatMoney(totalAmount)" />
      <span class="cfg-muted">
        订单 → 审核 → 生成生产工单 / 发货；审核校验客户信用额度，驳回与取消必须填写原因。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="factory" @click="goFulfillment">履约助手</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建订单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="订单号 / 客户名称">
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
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="客户">
              <select v-model="filters.customerId" class="cfg-select" @change="applyFilters">
                <option value="">全部客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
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
          <div class="sal-note">
            交货日期早于今天且未关闭的订单一律标记为逾期；审核通过后可在详情里「生成生产工单」，按剩余数量排产。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        销售订单
        <span class="cfg-muted">共 {{ orders.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="orders.loading.value"
          empty="没有符合条件的销售订单"
          testid="sal-orders"
        >
          <template #cell-soNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.soNo }}</button>
          </template>
          <template #cell-customerName="{ row }">
            <span>{{ row.customerName ?? '—' }}</span>
            <span v-if="row.customerName" class="cfg-muted" />
          </template>
          <template #cell-orderDate="{ row }">{{ formatDate(row.orderDate) }}</template>
          <template #cell-deliveryDate="{ row }">
            <span :class="isOverdue(row) ? 'cfg-danger' : ''">{{ formatDate(row.deliveryDate) }}</span>
          </template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-shippedQty="{ row }">
            <div class="sal-progress" :title="`已发 ${formatQty(row.shippedQty)} / ${formatQty(row.totalQty)}`">
              <div class="sal-progress__bar" :style="{ width: `${shipRatio(row)}%` }" />
            </div>
            <span class="cfg-muted">{{ formatQty(row.shippedQty) }} / {{ formatQty(row.totalQty) }}</span>
          </template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-status="{ row }">
            <SalStatusTag :code="row.status" :dict="SO_STATUS" :tones="SO_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction v-if="EDITABLE.includes(row.status)" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction v-if="SUBMITTABLE.includes(row.status)" tone="brand" @click="submit(row)">提交</CfgAction>
              <CfgAction v-if="AUDITABLE.includes(row.status)" tone="brand" @click="audit(row)">审核</CfgAction>
              <CfgAction v-if="AUDITABLE.includes(row.status)" tone="warn" @click="openReason(row, 'reject')">驳回</CfgAction>
              <CfgAction v-if="EDITABLE.includes(row.status)" tone="danger" @click="remove(row)">删除</CfgAction>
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
            <div class="sal-mini-list">
              <div v-for="(label, code) in SO_STATUS" :key="code" class="sal-mini-list__item">
                <span class="cfg-muted">{{ code }}</span>
                <span>{{ label }}</span>
              </div>
            </div>
            <div class="cfg-muted">草稿可自由修改；提交后进入待审核；审核通过才允许发货与排产。</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">履约风险规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="rule in RISK_RULES" :key="rule" class="sal-note">{{ rule }}</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑订单 ${editing.soNo}` : '新建销售订单'"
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

      <div class="sal-section-title">订单信息</div>
      <div class="sal-form-grid">
        <CfgField label="客户" required>
          <select v-model="form.customerId" class="cfg-select">
            <option value="">请选择客户</option>
            <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="下单日期" required>
          <input v-model="form.orderDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="交货日期">
          <input v-model="form.deliveryDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="发货仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="收货地址">
        <input v-model="form.address" class="cfg-input" type="text" placeholder="默认取客户档案地址" />
      </CfgField>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="交期约定、包装要求等（选填）" />
      </CfgField>

      <div class="sal-section-title">订单明细</div>
      <div class="sal-lines">
        <div class="sal-lines__head">
          <span>#</span>
          <span>产品</span>
          <span>数量</span>
          <span>单位</span>
          <span>单价</span>
          <span>交货日期</span>
          <span />
        </div>
        <div v-for="(line, index) in formLines" :key="index" class="sal-lines__row">
          <span class="sal-lines__seq">{{ index + 1 }}</span>
          <select v-model="line.productId" class="cfg-select" @change="pickProduct(line)">
            <option value="">请选择产品</option>
            <option v-for="item in products" :key="item.id" :value="item.id">
              {{ item.label }}（{{ item.code }}）
            </option>
          </select>
          <input v-model="line.qty" class="cfg-input" type="number" min="0" step="1" />
          <ProductUnitPicker v-model="line.unitId" :product-id="line.productId" />
          <input v-model="line.price" class="cfg-input" type="number" min="0" step="0.01" />
          <input v-model="line.deliveryDate" class="cfg-input" type="date" />
          <CfgAction tone="danger" @click="removeLine(index)">删</CfgAction>
        </div>
      </div>
      <div class="sal-lines__foot">
        <CfgButton variant="ghost" icon="plus" @click="addLine">添加明细行</CfgButton>
        <div class="sal-total">
          <span>合计数量 <strong>{{ formatQty(formTotalQty) }}</strong></span>
          <span>合计金额 <strong>{{ formatMoney(formTotalAmount) }}</strong></span>
        </div>
      </div>
      <div class="sal-note">金额大写：{{ toChineseAmount(formTotalAmount) }}</div>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `订单 ${detail.soNo}` : '订单详情'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <SalStatusTag :code="detail.status" :dict="SO_STATUS" :tones="SO_STATUS_TONE" dot size="md" />
        <span class="cfg-muted">下单 {{ formatDate(detail.orderDate) }} · 交货 {{ formatDate(detail.deliveryDate) }}</span>
      </div>

      <div class="sal-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">客户</span>
          <span class="cfg-kv__value">{{ detail.customerName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">业务员</span>
          <span class="cfg-kv__value">{{ detail.salesmanName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">仓库</span>
          <span class="cfg-kv__value">{{ detail.warehouseName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">收货地址</span>
          <span class="cfg-kv__value">{{ detail.address ?? '—' }}</span>
        </div>
      </div>

      <div v-if="credit" class="cfg-panel">
        <div class="cfg-panel__head">信用额度</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-risk-bar">
              <div
                class="sal-risk-bar__seg"
                :class="credit.over ? 'sal-risk-bar__seg--overdue' : 'sal-risk-bar__seg--normal'"
                :style="{ width: `${Math.min(100, credit.unlimited || !credit.creditLimit ? 0 : (credit.projected / credit.creditLimit) * 100)}%` }"
              />
            </div>
            <div class="cfg-inline" style="justify-content: space-between">
              <span class="cfg-muted">额度 {{ credit.unlimited ? '不限' : formatMoney(credit.creditLimit) }}</span>
              <span class="cfg-muted">已占用 {{ formatMoney(credit.creditUsed) }}</span>
              <span class="cfg-muted">本单 {{ formatMoney(credit.orderAmount) }}</span>
              <span :class="credit.over ? 'cfg-danger' : ''">
                可用 {{ credit.unlimited ? '不限' : formatMoney(credit.available) }}
              </span>
            </div>
            <div v-if="credit.over" class="cfg-alert cfg-alert--danger">
              <span class="cfg-alert__text">本单金额已超出客户可用额度，审核时需信用专项授权。</span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">订单明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'seq', title: '#', width: 48 },
              { key: 'productName', title: '产品', minWidth: 150 },
              { key: 'qty', title: '数量', width: 84, align: 'right', type: 'number' },
              { key: 'shippedQty', title: '已发', width: 84, align: 'right', type: 'number' },
              { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
              { key: 'amount', title: '金额', width: 110, align: 'right', type: 'number' },
              { key: 'deliveryDate', title: '交货', width: 104 },
            ]"
            row-key="id"
            empty="没有明细"
          >
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
            <template #cell-shippedQty="{ row }">{{ formatQty(row.shippedQty) }}</template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
            <template #cell-deliveryDate="{ row }">{{ formatDate(row.deliveryDate) }}</template>
          </AppTable>
        </div>
      </div>

      <div class="cfg-inline" style="justify-content: space-between">
        <span class="cfg-muted">合计 {{ formatQty(detail.totalQty) }} · {{ formatMoney(detail.totalAmount) }}</span>
        <span class="sal-cash">{{ toChineseAmount(detail.totalAmount) }}</span>
      </div>
      <div v-if="detail.note" class="sal-note">备注：{{ detail.note }}</div>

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
        <CfgButton v-if="AUDITABLE.includes(detail.status)" variant="soft" @click="openReason(detail, 'reject')">
          驳回
        </CfgButton>
        <CfgButton
          v-if="['AUDITED', 'PARTIALLY_EXECUTED'].includes(detail.status)"
          variant="soft"
          :loading="busyId === detail.id"
          @click="makeWorkOrders(detail)"
        >
          生成生产工单
        </CfgButton>
        <CfgButton
          v-if="['AUDITED', 'PARTIALLY_EXECUTED'].includes(detail.status)"
          variant="ghost"
          :loading="busyId === detail.id"
          @click="close(detail)"
        >
          关闭订单
        </CfgButton>
        <CfgButton
          v-if="!['CLOSED', 'CANCELLED'].includes(detail.status)"
          variant="ghost"
          @click="openReason(detail, 'cancel')"
        >
          取消订单
        </CfgButton>
      </div>
    </div>
  </AppDrawer>

  <!-- 驳回 / 取消原因 -->
  <AppModal
    :open="reasonOpen"
    :title="reasonMode === 'reject' ? '驳回销售订单' : '取消销售订单'"
    :width="480"
    :loading="reasonSaving"
    :confirm-text="reasonMode === 'reject' ? '确认驳回' : '确认取消'"
    confirm-variant="danger"
    @close="reasonOpen = false"
    @confirm="submitReason"
  >
    <div class="cfg-stack">
      <div v-if="reasonError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ reasonError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">订单号</span>
        <span class="cfg-kv__value cfg-mono">{{ reasonTarget?.soNo }}</span>
      </div>
      <CfgField label="原因" required hint="原因会写入订单操作日志">
        <textarea v-model="reasonText" class="cfg-input" rows="3" placeholder="请填写原因" />
      </CfgField>
    </div>
  </AppModal>
</template>
