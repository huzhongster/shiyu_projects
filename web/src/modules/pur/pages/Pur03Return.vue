<script setup lang="ts">
/**
 * PUR-03 采购退货
 *
 * 数据源：
 * - `GET /purchase/returns`（分页，支持 keyword/status/supplierId/receiptId/returnDateStart/End）
 * - `GET /purchase/returns/{id}` 详情
 * - `GET /purchase/receipts/{id}/returnable` 按收货单生成退货时的可退明细
 * 写操作：新建（可关联收货单）、审核（扣减库存）、删除草稿。
 * 规则：退货数量不能超过「已收货 - 已退货」；审核时必须有足够库存，否则 40904。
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
  RETURN_REASON,
  RETURN_STATUS,
  toOptions,
} from '@/services/purchaseTypes'
import type {
  PurchaseReceipt,
  PurchaseReturn,
  ReturnableLine,
  ReturnLine,
} from '@/services/purchaseTypes'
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
const route = useRoute()
const router = useRouter()

const STATUS_OPTIONS = toOptions(RETURN_STATUS)
const REASON_OPTIONS = toOptions(RETURN_REASON)

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  supplierId: '' as string | number,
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
    supplierId: filters.supplierId || undefined,
    returnDateStart: filters.returnDateStart || undefined,
    returnDateEnd: filters.returnDateEnd || undefined,
  }
}

const returns = useAsyncData(() => purchaseApi.returns(query()), emptyPage<PurchaseReturn>())

const counts = useAsyncData(
  async () => {
    const [draft, audited, total] = await Promise.all([
      purchaseApi.returns({ page: 1, pageSize: 1, status: 'DRAFT' }),
      purchaseApi.returns({ page: 1, pageSize: 1, status: 'AUDITED' }),
      purchaseApi.returns({ page: 1, pageSize: 1 }),
    ])
    return { draft: draft.total, audited: audited.total, total: total.total }
  },
  { draft: 0, audited: 0, total: 0 },
)

const suppliers = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])
const auditedReceipts = ref<PurchaseReceipt[]>([])

const rows = computed(() => returns.data.value.list)
const totalAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0))
const autoCount = computed(() => rows.value.filter((row) => Boolean(row.receiptId)).length)

const columns: TableColumn[] = [
  { key: 'returnNo', title: '退货单号', minWidth: 152 },
  { key: 'supplierName', title: '供应商', minWidth: 158 },
  { key: 'source', title: '来源单据', minWidth: 160 },
  { key: 'returnDate', title: '退货日期', width: 112 },
  { key: 'reason', title: '退货原因', width: 130 },
  { key: 'totalQty', title: '退货数量', width: 96, align: 'right', type: 'number' },
  { key: 'totalAmount', title: '金额', width: 118, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 176, fixed: 'right' },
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
  filters.supplierId = ''
  filters.returnDateStart = ''
  filters.returnDateEnd = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `采购退货-${new Date().toISOString().slice(0, 10)}`,
    ['退货单号', '供应商', '收货单号', '退货日期', '退货原因', '退货数量', '金额', '状态'],
    ['returnNo', 'supplierName', 'receiptNo', 'returnDate', 'reason', 'totalQty', 'totalAmount', 'statusLabel'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建退货 */
interface FormLine {
  receiptLineId: number | null
  productId: number
  productCode: string | null
  productName: string | null
  /** 录入单位；null = 按产品主单位录入 */
  unitId: number | null
  qty: string | number
  price: string | number
  returnableQty: number
  batchNo: string
}

const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const loadingReturnable = ref(false)
const form = reactive({
  receiptId: '' as string | number,
  supplierId: '' as string | number,
  warehouseId: '' as string | number,
  returnDate: new Date().toISOString().slice(0, 10),
  reason: 'QUALITY',
  note: '',
})
const formLines = ref<FormLine[]>([])

async function loadAuditedReceipts(): Promise<void> {
  const data = await purchaseApi.receipts({ page: 1, pageSize: 100, status: 'AUDITED' })
  auditedReceipts.value = data.list ?? []
}

async function loadReturnable(receiptId: string | number): Promise<void> {
  formLines.value = []
  if (!receiptId) return
  loadingReturnable.value = true
  try {
    const view = await purchaseApi.receiptReturnable(Number(receiptId))
    form.supplierId = view.supplierId ?? ''
    form.warehouseId = view.warehouseId ?? warehouses.value[0]?.id ?? ''
    formLines.value = (view.lines ?? [])
      .filter((line: ReturnableLine) => toNumber(line.returnableQty) > 0)
      .map((line: ReturnableLine) => ({
        receiptLineId: line.receiptLineId,
        productId: line.productId,
        productCode: line.productCode ?? null,
        productName: line.productName ?? null,
        unitId: line.unitId ?? null,
        qty: line.returnableQty,
        price: line.price,
        returnableQty: toNumber(line.returnableQty),
        batchNo: line.batchNo ?? '',
      }))
    if (!formLines.value.length) formError.value = '该收货单没有可退货数量（可能已全部退货）'
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    loadingReturnable.value = false
  }
}

async function openCreate(receiptId: string | number = ''): Promise<void> {
  formError.value = ''
  form.receiptId = receiptId
  form.supplierId = ''
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.returnDate = new Date().toISOString().slice(0, 10)
  form.reason = 'QUALITY'
  form.note = ''
  formLines.value = []
  drawerOpen.value = true
  if (!auditedReceipts.value.length) await loadAuditedReceipts()
  if (receiptId) await loadReturnable(receiptId)
}

watch(
  () => form.receiptId,
  (value) => {
    if (drawerOpen.value) void loadReturnable(value)
  },
)

const formTotalQty = computed(() => formLines.value.reduce((sum, line) => sum + toNumber(line.qty), 0))
const formTotalAmount = computed(() =>
  formLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

async function save(): Promise<void> {
  formError.value = ''
  const lines = formLines.value.filter((line) => toNumber(line.qty) > 0)
  if (!lines.length) {
    formError.value = '至少需要一行退货数量大于 0 的明细'
    return
  }
  for (const [index, line] of lines.entries()) {
    if (line.returnableQty && toNumber(line.qty) > line.returnableQty) {
      formError.value = `第 ${index + 1} 行：退货数量不能超过可退数量 ${line.returnableQty}`
      return
    }
  }
  if (!form.supplierId && !form.receiptId) {
    formError.value = '请选择供应商或关联收货单'
    return
  }
  const payload = {
    receiptId: form.receiptId ? Number(form.receiptId) : null,
    supplierId: form.supplierId ? Number(form.supplierId) : null,
    warehouseId: form.warehouseId ? Number(form.warehouseId) : null,
    returnDate: form.returnDate || null,
    reason: form.reason || null,
    note: form.note || null,
    lines: lines.map((line) => ({
      productId: line.productId,
      receiptLineId: line.receiptLineId,
      unitId: line.unitId ?? undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price),
      batchNo: line.batchNo || null,
    })),
  }
  saving.value = true
  try {
    await purchaseApi.createReturn(payload)
    store.notify('退货单已创建（草稿），审核后扣减库存', 'success')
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
const detail = ref<PurchaseReturn | null>(null)
const detailLoading = ref(false)

async function openDetail(row: PurchaseReturn): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = (await purchaseApi.returnDetail(row.id)) ?? row
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detail.value = row
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed<ReturnLine[]>(() => detail.value?.lines ?? [])

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  detail.value = (await purchaseApi.returnDetail(detail.value.id)) ?? null
  reloadAll()
}

/* ------------------------------------------------------------------ 状态流转 */
const busyId = ref<number | null>(null)

async function audit(row: PurchaseReturn): Promise<void> {
  busyId.value = row.id
  try {
    await purchaseApi.auditReturn(row.id)
    store.notify('退货单已审核，库存已扣减', 'success')
    if (detail.value?.id === row.id) await refreshDetail()
    else reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function remove(row: PurchaseReturn): Promise<void> {
  if (!window.confirm(`确认删除退货单 ${row.returnNo}？`)) return
  busyId.value = row.id
  try {
    await purchaseApi.deleteReturn(row.id)
    store.notify('退货单已删除', 'success')
    detailOpen.value = false
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

function goReceipt(): void {
  router.push({ name: 'pur-02' })
}

onMounted(async () => {
  reloadAll()
  const [supplierList, warehouseList] = await Promise.all([
    fetchOptions('supplier'),
    fetchOptions('warehouse'),
  ])
  suppliers.value = supplierList
  warehouses.value = warehouseList
  const presetReceipt = route.query.receiptId
  if (presetReceipt) void openCreate(String(presetReceipt))
})
</script>

<template>
  <CfgLayout
    page-id="PUR-03"
    :loading="returns.loading.value && !returns.data.value.list.length"
    :error="returns.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <PurKpi label="退货单总数" :value="counts.data.value.total" />
      <PurKpi label="待审核" :value="counts.data.value.draft" tone="warn" />
      <PurKpi label="已退库" :value="counts.data.value.audited" tone="brand" />
      <PurKpi label="本页来自收货单" :value="autoCount" />
      <PurKpi label="本页金额合计" :value="formatMoney(totalAmount)" />
      <span class="cfg-muted">来料不良处置为「退货」时，系统审核收货单会自动生成退货草稿。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="inbox" @click="goReceipt">采购收货</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate()">新建退货单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="退货单号 / 收货单号 / 供应商">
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
            <CfgField label="退货日期">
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
        <div class="cfg-panel__head">退货口径</div>
        <div class="cfg-panel__body">
          <div class="pur-note">
            关联收货单时可退数量 = 已收货数量 − 已退货数量；审核退货会按数量扣减对应仓库库存。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        采购退货单
        <span class="cfg-muted">共 {{ returns.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="returns.loading.value"
          empty="没有符合条件的退货单"
          testid="pur-returns"
        >
          <template #cell-returnNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.returnNo }}</button>
          </template>
          <template #cell-supplierName="{ row }">{{ row.supplierName ?? '—' }}</template>
          <template #cell-source="{ row }">
            <span class="cfg-mono">{{ row.receiptNo ?? '手工创建' }}</span>
            <div v-if="row.poNo" class="cfg-muted">{{ row.poNo }}</div>
          </template>
          <template #cell-returnDate="{ row }">{{ formatDate(row.returnDate) }}</template>
          <template #cell-reason="{ row }">{{ RETURN_REASON[row.reason ?? ''] ?? row.reason ?? '—' }}</template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-status="{ row }">
            <PurStatusTag :code="row.status" :dict="RETURN_STATUS" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" tone="brand" :disabled="busyId === row.id" @click="audit(row)">
                审核退货
              </CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" tone="danger" @click="remove(row)">删除</CfgAction>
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
        <div class="cfg-panel__head">退货原因</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="(label, code) in RETURN_REASON" :key="code" class="pur-mini-list__item">
              <span class="cfg-muted">{{ code }}</span>
              <span>{{ label }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">审核影响</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="pur-note">审核退货单会生成出库流水并扣减库存；库存不足时审核会被拒绝。</div>
            <div class="pur-note">退货不影响原采购订单的已收数量，只影响可退余额。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建退货单 -->
  <AppDrawer
    :open="drawerOpen"
    title="新建采购退货单"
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

      <div class="pur-section-title">退货信息</div>
      <div class="pur-form-grid">
        <CfgField label="关联收货单" hint="选择后自动带出可退明细">
          <select v-model="form.receiptId" class="cfg-select">
            <option value="">手工创建（不关联）</option>
            <option v-for="item in auditedReceipts" :key="item.id" :value="item.id">
              {{ item.receiptNo }} · {{ item.supplierName }}
            </option>
          </select>
        </CfgField>
        <CfgField label="供应商">
          <select v-model="form.supplierId" class="cfg-select" :disabled="Boolean(form.receiptId)">
            <option value="">请选择供应商</option>
            <option v-for="item in suppliers" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="退货日期">
          <input v-model="form.returnDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="退货仓库">
          <select v-model="form.warehouseId" class="cfg-select">
            <option value="">默认仓库</option>
            <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="退货原因">
          <select v-model="form.reason" class="cfg-select">
            <option v-for="item in REASON_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="退货物流单号、处理约定等（选填）" />
      </CfgField>

      <div class="pur-section-title">退货明细</div>
      <div v-if="loadingReturnable" class="cfg-muted">正在加载可退明细…</div>
      <div v-else-if="!formLines.length" class="pur-note">请选择关联收货单以带出可退明细行。</div>
      <div v-else class="cfg-stack">
        <div v-for="(line, index) in formLines" :key="index" class="pur-lines__row">
          <span class="pur-lines__seq">{{ index + 1 }}</span>
          <div>
            <div>{{ line.productName ?? '—' }}</div>
            <span class="cfg-muted cfg-mono">{{ line.productCode ?? '' }} · 可退 {{ formatQty(line.returnableQty) }}</span>
          </div>
          <input v-model="line.qty" class="cfg-input" type="number" min="0" step="1" />
          <ProductUnitPicker v-model="line.unitId" :product-id="line.productId" />
          <span class="cfg-mono">{{ formatMoney(line.price) }}</span>
          <span />
          <CfgAction tone="danger" @click="formLines.splice(index, 1)">删</CfgAction>
        </div>
      </div>

      <div class="pur-lines__foot">
        <div class="pur-total">
          <span>退货数量 <strong>{{ formatQty(formTotalQty) }}</strong></span>
          <span>退货金额 <strong>{{ formatMoney(formTotalAmount) }}</strong></span>
        </div>
      </div>
      <div class="pur-note">创建后为草稿，审核通过才扣减库存。</div>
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
        <PurStatusTag :code="detail.status" :dict="RETURN_STATUS" dot size="md" />
        <span class="cfg-muted">退货 {{ formatDate(detail.returnDate) }}</span>
      </div>
      <div class="pur-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">供应商</span>
          <span class="cfg-kv__value">{{ detail.supplierName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源收货单</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.receiptNo ?? '手工创建' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">退货原因</span>
          <span class="cfg-kv__value">{{ RETURN_REASON[detail.reason ?? ''] ?? detail.reason ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">退货金额</span>
          <span class="cfg-kv__value">{{ formatMoney(detail.totalAmount) }}</span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">退货明细</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'productName', title: '物料', minWidth: 150 },
              { key: 'qty', title: '退货数量', width: 100, align: 'right', type: 'number' },
              { key: 'price', title: '单价', width: 96, align: 'right', type: 'number' },
              { key: 'amount', title: '金额', width: 110, align: 'right', type: 'number' },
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
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-amount="{ row }">{{ formatMoney(row.amount) }}</template>
            <template #cell-batchNo="{ row }">{{ row.batchNo ?? '—' }}</template>
          </AppTable>
        </div>
      </div>

      <div v-if="detail.remark" class="pur-note">备注：{{ detail.remark }}</div>

      <div class="cfg-inline">
        <CfgButton v-if="detail.status === 'DRAFT'" variant="primary" :loading="busyId === detail.id" @click="audit(detail)">
          审核退货
        </CfgButton>
        <CfgButton v-if="detail.status === 'DRAFT'" variant="ghost" @click="remove(detail)">删除</CfgButton>
      </div>
    </div>
  </AppDrawer>
</template>
