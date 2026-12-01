<script setup lang="ts">
/**
 * PUR-02 采购收货（来料入库）
 *
 * 数据源：
 * - `GET /purchase/receipts`（分页，支持 keyword/status/supplierId/poId/receiptDateStart/End）
 * - `GET /purchase/receipts/{id}` 详情（含不良处置、可执行事件）
 * - `GET /purchase/orders/{id}/remaining` 建单时拉可收货行
 * 写操作：新建、审核（合格品入库 + 不良自动生成退货草稿）、删除草稿。
 * 规则（AC-PUR-010/011）：合格数 + 不良数必须等于收货数量；审核时才要求不良行填处置方式。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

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
  purchaseApi,
  toNumber,
} from '@/services/purchaseApi'
import type { ApiOption } from '@/services/purchaseApi'
import {
  DISPOSAL,
  PO_STATUS,
  RECEIPT_STATUS,
  toOptions,
} from '@/services/purchaseTypes'
import type {
  OrderRemainingLine,
  PurchaseOrder,
  PurchaseReceipt,
  ReceiptLine,
} from '@/services/purchaseTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import PurPrintNote from '@/modules/pur/components/PurPrintNote.vue'
import PurStatusTag from '@/modules/pur/components/PurStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const store = useAppStore()
const route = useRoute()
const router = useRouter()

const STATUS_OPTIONS = toOptions(RECEIPT_STATUS)
const DISPOSAL_OPTIONS = toOptions(DISPOSAL)
const DELETABLE = ['DRAFT']

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  supplierId: '' as string | number,
  receiptDateStart: '',
  receiptDateEnd: '',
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
    receiptDateStart: filters.receiptDateStart || undefined,
    receiptDateEnd: filters.receiptDateEnd || undefined,
  }
}

const receipts = useAsyncData(() => purchaseApi.receipts(query()), emptyPage<PurchaseReceipt>())

const counts = useAsyncData(
  async () => {
    const [draft, audited, total] = await Promise.all([
      purchaseApi.receipts({ page: 1, pageSize: 1, status: 'DRAFT' }),
      purchaseApi.receipts({ page: 1, pageSize: 1, status: 'AUDITED' }),
      purchaseApi.receipts({ page: 1, pageSize: 1 }),
    ])
    return { draft: draft.total, audited: audited.total, total: total.total }
  },
  { draft: 0, audited: 0, total: 0 },
)

const suppliers = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])
const openOrders = ref<PurchaseOrder[]>([])

const rows = computed(() => receipts.data.value.list)
const defectCount = computed(() => rows.value.filter((row) => row.hasDefect).length)
const totalAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0))

const columns: TableColumn[] = [
  { key: 'receiptNo', title: '收货单号', minWidth: 152 },
  { key: 'poNo', title: '采购单号', minWidth: 146 },
  { key: 'supplierName', title: '供应商', minWidth: 158 },
  { key: 'receiptDate', title: '收货日期', width: 112 },
  { key: 'totalQty', title: '收货数量', width: 96, align: 'right', type: 'number' },
  { key: 'totalAmount', title: '金额', width: 118, align: 'right', type: 'number' },
  { key: 'defect', title: '来料质量', width: 104 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 208, fixed: 'right' },
]

function reloadAll(): void {
  receipts.reload()
  counts.reload()
}

function applyFilters(): void {
  page.value = 1
  receipts.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.supplierId = ''
  filters.receiptDateStart = ''
  filters.receiptDateEnd = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `采购收货-${new Date().toISOString().slice(0, 10)}`,
    ['收货单号', '采购单号', '供应商', '收货日期', '收货数量', '金额', '来料质量', '状态'],
    ['receiptNo', 'poNo', 'supplierName', 'receiptDate', 'totalQty', 'totalAmount'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建收货单 */
interface FormLine {
  poLineId: number | null
  productId: number
  productCode: string | null
  productName: string | null
  /** 录入单位；null = 按产品主单位录入 */
  unitId: number | null
  qty: string | number
  price: string | number
  qualifiedQty: string | number
  defectQty: string | number
  disposal: string
  batchNo: string
  /** 到期日（选填，留空则由产品保质期自动推算） */
  expireAt: string
}

const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const loadingRemaining = ref(false)
const form = reactive({
  poId: '' as string | number,
  warehouseId: '' as string | number,
  receiptDate: new Date().toISOString().slice(0, 10),
  note: '',
})
const formLines = ref<FormLine[]>([])

function resetForm(poId: string | number = ''): void {
  formError.value = ''
  form.poId = poId
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.receiptDate = new Date().toISOString().slice(0, 10)
  form.note = ''
  formLines.value = []
}

async function loadRemaining(poId: string | number): Promise<void> {
  formLines.value = []
  if (!poId) return
  loadingRemaining.value = true
  try {
    const lines: OrderRemainingLine[] = await purchaseApi.orderRemaining(Number(poId))
    const order = openOrders.value.find((item) => item.id === Number(poId))
    if (order?.warehouseId) form.warehouseId = order.warehouseId
    formLines.value = lines.map((line) => ({
      poLineId: line.poLineId,
      productId: line.productId,
      productCode: line.productCode ?? null,
      productName: line.productName ?? null,
      unitId: line.unitId ?? null,
      qty: line.qty,
      price: line.price,
      qualifiedQty: line.qty,
      defectQty: 0,
      disposal: '',
      batchNo: '',
      expireAt: '',
    }))
    if (!formLines.value.length) formError.value = '该采购订单已无可收货数量'
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    loadingRemaining.value = false
  }
}

async function openCreate(poId: string | number = ''): Promise<void> {
  resetForm(poId)
  drawerOpen.value = true
  if (!openOrders.value.length) await loadOpenOrders()
  if (poId) await loadRemaining(poId)
}

async function loadOpenOrders(): Promise<void> {
  const [audited, partial] = await Promise.all([
    purchaseApi.orders({ page: 1, pageSize: 100, status: 'AUDITED' }),
    purchaseApi.orders({ page: 1, pageSize: 100, status: 'PARTIALLY_EXECUTED' }),
  ])
  openOrders.value = [...(audited.list ?? []), ...(partial.list ?? [])]
}

watch(
  () => form.poId,
  (value) => {
    if (drawerOpen.value) void loadRemaining(value)
  },
)

function syncQualified(line: FormLine): void {
  const qty = toNumber(line.qty)
  const defect = toNumber(line.defectQty)
  line.qualifiedQty = Math.max(0, Number((qty - defect).toFixed(4)))
}

const formTotalQty = computed(() => formLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0))
const formDefectQty = computed(() => formLines.value.reduce((sum, line) => sum + toNumber(line.defectQty), 0))
const formTotalAmount = computed(() =>
  formLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function save(): Promise<void> {
  formError.value = ''
  if (!form.poId) {
    formError.value = '请选择采购订单'
    return
  }
  const lines = formLines.value.filter((line) => toNumber(line.qty) > 0)
  if (!lines.length) {
    formError.value = '至少需要一行收货数量大于 0 的明细'
    return
  }
  for (const [index, line] of lines.entries()) {
    const qualified = toNumber(line.qualifiedQty)
    const defect = toNumber(line.defectQty)
    if (Math.abs(qualified + defect - toNumber(line.qty)) > 1e-6) {
      formError.value = `第 ${index + 1} 行：合格数 ${qualified} + 不良数 ${defect} 必须等于收货数量 ${toNumber(line.qty)}`
      return
    }
  }
  const payload = {
    poId: Number(form.poId),
    warehouseId: form.warehouseId ? Number(form.warehouseId) : null,
    receiptDate: form.receiptDate || null,
    note: form.note || null,
    lines: lines.map((line) => ({
      productId: line.productId,
      poLineId: line.poLineId,
      unitId: line.unitId ?? undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price),
      qualifiedQty: toNumber(line.qualifiedQty),
      defectQty: toNumber(line.defectQty),
      disposal: toNumber(line.defectQty) > 0 ? line.disposal || null : null,
      batchNo: line.batchNo || null,
      expireAt: line.expireAt || null,
    })),
  }
  saving.value = true
  try {
    await purchaseApi.createReceipt(payload)
    store.notify('收货单已创建（草稿），审核后才会入库', 'success')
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
const detail = ref<PurchaseReceipt | null>(null)
const detailLoading = ref(false)
const printOpen = ref(false)

async function openDetail(row: PurchaseReceipt): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = (await purchaseApi.receiptDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<ReceiptLine[]>(() => detail.value?.lines ?? [])

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  detail.value = (await purchaseApi.receiptDetail(detail.value.id)) ?? null
  reloadAll()
}

async function openPrint(row: PurchaseReceipt): Promise<void> {
  printOpen.value = true
  try {
    detail.value = (await purchaseApi.receiptDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  }
}

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function audit(row: PurchaseReceipt): Promise<void> {
  busyId.value = row.id
  try {
    await purchaseApi.auditReceipt(row.id)
    store.notify('收货单已审核，合格品已入库', 'success')
    if (detail.value?.id === row.id) await refreshDetail()
    else reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function remove(row: PurchaseReceipt): Promise<void> {
  if (!window.confirm(`确认删除收货单 ${row.receiptNo}？`)) return
  busyId.value = row.id
  try {
    await purchaseApi.deleteReceipt(row.id)
    store.notify('收货单已删除', 'success')
    detailOpen.value = false
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function goReturn(receiptId: number): void {
  router.push({ name: 'pur-03', query: { receiptId: String(receiptId) } })
}

function goOrder(): void {
  router.push({ name: 'pur-01' })
}

onMounted(async () => {
  reloadAll()
  const [supplierList, warehouseList] = await Promise.all([
    fetchOptions('supplier'),
    fetchOptions('warehouse'),
  ])
  suppliers.value = supplierList
  warehouses.value = warehouseList
  const presetPo = route.query.poId
  if (presetPo) void openCreate(String(presetPo))
})
</script>

<template>
  <CfgLayout
    page-id="PUR-02"
    :loading="receipts.loading.value && !receipts.data.value.list.length"
    :error="receipts.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="收货单总数" :value="counts.data.value.total" />
      <PurKpi label="待审核" :value="counts.data.value.draft" tone="warn" />
      <PurKpi label="已入库" :value="counts.data.value.audited" tone="brand" />
      <PurKpi label="本页含不良" :value="defectCount" :tone="defectCount ? 'danger' : 'default'" />
      <PurKpi label="本页金额合计" :value="formatMoney(totalAmount)" />
      <span class="cfg-muted">合格品审核后入库；不良品按处置方式自动生成退货草稿。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="truck" @click="goOrder">采购订单</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate()">新建收货单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="收货单号 / 采购单号 / 供应商">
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
            <CfgField label="收货日期">
              <input v-model="filters.receiptDateStart" class="cfg-input" type="date" />
            </CfgField>
            <CfgField label="至">
              <input v-model="filters.receiptDateEnd" class="cfg-input" type="date" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">来料检验口径</div>
        <div class="cfg-panel__body">
          <div class="pur-note">
            每行填写「合格数量 + 不良数量 = 收货数量」；不良数量大于 0 时必须选择处置方式，否则审核被拦截。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        采购收货单
        <span class="cfg-muted">共 {{ receipts.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="receipts.loading.value"
          empty="没有符合条件的收货单"
          testid="pur-receipts"
        >
          <template #cell-receiptNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.receiptNo }}</button>
          </template>
          <template #cell-poNo="{ row }"><span class="cfg-mono">{{ row.poNo ?? '—' }}</span></template>
          <template #cell-supplierName="{ row }">{{ row.supplierName ?? '—' }}</template>
          <template #cell-receiptDate="{ row }">{{ formatDate(row.receiptDate) }}</template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-defect="{ row }">
            <span v-if="row.hasDefect" class="cfg-danger">含不良品</span>
            <span v-else class="cfg-muted">全检合格</span>
          </template>
          <template #cell-status="{ row }">
            <PurStatusTag :code="row.status" :dict="RECEIPT_STATUS" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" tone="brand" :disabled="busyId === row.id" @click="audit(row)">
                审核入库
              </CfgAction>
              <CfgAction tone="neutral" @click="openPrint(row)">打印</CfgAction>
              <CfgAction v-if="row.status === 'AUDITED'" tone="warn" @click="goReturn(row.id)">退货</CfgAction>
              <CfgAction v-if="DELETABLE.includes(row.status)" tone="danger" @click="remove(row)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="receipts.data.value.total"
          @change="receipts.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">处置方式</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="(label, code) in DISPOSAL" :key="code" class="pur-mini-list__item">
              <span class="cfg-muted">{{ code }}</span>
              <span>{{ label }}</span>
            </div>
            <div class="cfg-muted">仅「退货」会自动生成采购退货草稿，其余处置只记录不影响库存。</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">入库规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-note">审核收货单时只把合格数量写入库存，不良数量不增加可用库存。</div>
            <div class="pur-note">收货数量累计不能超过订单未收数量，超出会直接报错。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建收货单 -->
  <AppDrawer
    :open="drawerOpen"
    title="新建采购收货单"
    :width="640"
    :loading="saving"
    confirm-text="创建收货单"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="pur-section-title">收货信息</div>
      <div class="pur-form-grid">
        <CfgField label="采购订单" required>
          <select v-model="form.poId" class="cfg-select">
            <option value="">请选择采购订单</option>
            <option v-for="item in openOrders" :key="item.id" :value="item.id">
              {{ item.poNo }} · {{ item.supplierName }}（{{ PO_STATUS[item.status] ?? item.status }}）
            </option>
          </select>
        </CfgField>
        <CfgField label="收货日期">
          <input v-model="form.receiptDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="收货仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="到货批次、送货车号等（选填）" />
      </CfgField>

      <div class="pur-section-title">收货明细</div>
      <div v-if="loadingRemaining" class="cfg-muted">正在加载可收货明细…</div>
      <div v-else-if="!formLines.length" class="pur-note">先选择采购订单，系统会自动带出可收货明细行。</div>
      <div v-else class="cfg-stack">
        <div class="pur-defect-grid pur-defect-grid__head">
          <span>#</span>
          <span>收货数量</span>
          <span>合格数</span>
          <span>不良数</span>
          <span>不良处置</span>
          <span />
        </div>
        <div v-for="(line, index) in formLines" :key="index" class="pur-defect-grid">
          <span class="pur-lines__seq">{{ index + 1 }}</span>
          <input v-model="line.qty" class="cfg-input" type="number" min="0" step="1" @change="syncQualified(line)" />
          <input v-model="line.qualifiedQty" class="cfg-input" type="number" min="0" step="1" />
          <input
            v-model="line.defectQty"
            class="cfg-input"
            type="number"
            min="0"
            step="1"
            @change="syncQualified(line)"
          />
          <select v-model="line.disposal" class="cfg-select" :disabled="!toNumber(line.defectQty)">
            <option value="">—</option>
            <option v-for="item in DISPOSAL_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
          <span />
          <div style="grid-column: 2 / -1" class="cfg-muted">
            {{ line.productName ?? line.productCode }} · 可收 {{ formatQty(line.qty) }} · 单价
            {{ formatMoney(line.price) }}
          </div>
          <div style="grid-column: 2 / -1; display: flex; gap: var(--sp-2)">
            <input
              v-model="line.batchNo"
              class="cfg-input"
              placeholder="批次号（选填）"
              data-testid="receipt-batch-no"
            />
            <ProductUnitPicker v-model="line.unitId" :product-id="line.productId" />
            <input
              v-model="line.expireAt"
              class="cfg-input"
              type="date"
              title="到期日（留空按产品保质期推算）"
              data-testid="receipt-expire-at"
            />
          </div>
        </div>
      </div>

      <div class="pur-lines__foot">
        <div class="pur-total">
          <span>收货 <strong>{{ formatQty(formTotalQty) }}</strong></span>
          <span>不良 <strong>{{ formatQty(formDefectQty) }}</strong></span>
          <span>金额 <strong>{{ formatMoney(formTotalAmount) }}</strong></span>
        </div>
      </div>
      <div class="pur-note">创建后为草稿，审核通过才写入库存；退货处置会同时生成退货草稿。</div>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `收货单 ${detail.receiptNo}` : '收货单详情'"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <PurStatusTag :code="detail.status" :dict="RECEIPT_STATUS" dot size="md" />
        <span class="cfg-muted">收货 {{ formatDate(detail.receiptDate) }}</span>
      </div>
      <div class="pur-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">供应商</span>
          <span class="cfg-kv__value">{{ detail.supplierName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">采购订单</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.poNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">收货数量</span>
          <span class="cfg-kv__value">{{ formatQty(detail.totalQty) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">金额</span>
          <span class="cfg-kv__value">{{ formatMoney(detail.totalAmount) }}</span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">收货明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'productName', title: '物料', minWidth: 150 },
              { key: 'qty', title: '收货', width: 84, align: 'right', type: 'number' },
              { key: 'qualifiedQty', title: '合格', width: 84, align: 'right', type: 'number' },
              { key: 'defectQty', title: '不良', width: 84, align: 'right', type: 'number' },
              { key: 'disposal', title: '处置', width: 100 },
              { key: 'batchNo', title: '批次', width: 110 },
            ]"
            row-key="id"
            empty="没有明细"
          >
            <template #cell-productName="{ row }">
              <div>{{ row.productName ?? '—' }}</div>
              <span class="cfg-muted cfg-mono">{{ row.productCode ?? '' }}</span>
            </template>
            <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
            <template #cell-qualifiedQty="{ row }">{{ formatQty(row.qualifiedQty ?? row.qty) }}</template>
            <template #cell-defectQty="{ row }">
              <span :class="toNumber(row.defectQty) > 0 ? 'cfg-danger' : 'cfg-muted'">
                {{ formatQty(row.defectQty ?? 0) }}
              </span>
            </template>
            <template #cell-disposal="{ row }">{{ row.disposalLabel ?? '—' }}</template>
            <template #cell-batchNo="{ row }">{{ row.batchNo ?? '—' }}</template>
          </AppTable>
        </div>
      </div>

      <div v-if="detail.note" class="pur-note">备注：{{ detail.note }}</div>

      <div class="cfg-inline">
        <CfgButton v-if="detail.status === 'DRAFT'" variant="primary" :loading="busyId === detail.id" @click="audit(detail)">
          审核入库
        </CfgButton>
        <CfgButton variant="soft" @click="openPrint(detail)">打印收货单</CfgButton>
        <CfgButton v-if="detail.status === 'AUDITED'" variant="soft" @click="goReturn(detail.id)">发起退货</CfgButton>
        <CfgButton v-if="DELETABLE.includes(detail.status)" variant="ghost" @click="remove(detail)">删除</CfgButton>
      </div>
    </div>
  </AppDrawer>

  <!-- 打印 -->
  <AppDrawer :open="printOpen" title="收货单打印预览" :width="640" @close="printOpen = false">
    <PurPrintNote :receipt="detail" />
  </AppDrawer>
</template>
