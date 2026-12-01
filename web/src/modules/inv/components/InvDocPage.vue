<script setup lang="ts">
/**
 * 库存单据页通用骨架：INV-02 入库单 / INV-03 出库单 / INV-04 调拨单 / INV-06 调整单。
 *
 * 四张单据的唯一差别是 `orderType`，因此共用一套列表 + 抽屉表单 + 详情 + 状态流转：
 * - 列表：`GET /stock/orders`（keyword/status/warehouseId/dateFrom/dateTo）+
 *   `GET /stock/overview` 取 KPI；
 * - 新建/编辑：`POST /stock/orders`、`PUT /stock/orders/{id}`（仅草稿，BR-INV-010）；
 * - 确认：`POST /stock/orders/{id}/confirm`（过账并写结存/流水/批次）；
 * - 作废：`POST /stock/orders/{id}/void`（必须填原因，回滚库存）；
 * - 删除：`DELETE /stock/orders/{id}`（仅草稿）。
 *
 * 业务校验（前端提前拦截，后端同样校验）：
 * - 调拨：调出仓 ≠ 调入仓；
 * - 调整：必须填写调整原因（remark）；
 * - 任一单据至少一行明细，数量 > 0。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  fetchOptions,
  formatDate,
  formatMoney,
  formatQty,
  inventoryApi,
  toNumber,
} from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import {
  BIZ_TYPE,
  BIZ_TYPE_BY_ORDER,
  ORDER_STATUS,
  ORDER_STATUS_TONE,
  ORDER_TYPE,
  toOptions,
} from '@/services/inventoryTypes'
import type { InvOrder, InvOrderPayload } from '@/services/inventoryTypes'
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

const props = withDefaults(
  defineProps<{
    pageId: string
    orderType: 'IN' | 'OUT' | 'TRANSFER' | 'ADJUST'
    title: string
    description?: string
  }>(),
  { description: '' },
)

const store = useAppStore()

const IS_TRANSFER = computed(() => props.orderType === 'TRANSFER')
const IS_ADJUST = computed(() => props.orderType === 'ADJUST')
/** 出库（含调拨调出）才会校验批次效期，需允许填覆盖原因 */
const IS_OUT = computed(() => props.orderType === 'OUT' || props.orderType === 'TRANSFER')
const STATUS_OPTIONS = toOptions(ORDER_STATUS)
const BIZ_OPTIONS = computed(() =>
  (BIZ_TYPE_BY_ORDER[props.orderType] ?? []).map((code) => ({
    value: code,
    label: BIZ_TYPE[code] ?? code,
  })),
)

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({
  keyword: '',
  status: '',
  warehouseId: '' as string | number,
  dateFrom: '',
  dateTo: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    orderType: props.orderType,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    warehouseId: filters.warehouseId || undefined,
    dateFrom: filters.dateFrom || undefined,
    dateTo: filters.dateTo || undefined,
  }
}

const orders = useAsyncData(() => inventoryApi.orders(query()), emptyPage<InvOrder>())
const overview = useAsyncData(() => inventoryApi.overview(), null)

const counts = useAsyncData(
  async () => {
    const [draft, confirmed, voided] = await Promise.all([
      inventoryApi.orders({ page: 1, pageSize: 1, orderType: props.orderType, status: 'DRAFT' }),
      inventoryApi.orders({ page: 1, pageSize: 1, orderType: props.orderType, status: 'CONFIRMED' }),
      inventoryApi.orders({ page: 1, pageSize: 1, orderType: props.orderType, status: 'VOID' }),
    ])
    return { draft: draft.total, confirmed: confirmed.total, voided: voided.total }
  },
  { draft: 0, confirmed: 0, voided: 0 },
)

const products = ref<ApiOption[]>([])
const warehouses = ref<ApiOption[]>([])

const rows = computed(() => orders.data.value.list)
const pageQty = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.totalQty), 0))
const pageAmount = computed(() =>
  rows.value.reduce((sum, row) => sum + toNumber(row.totalAmount), 0),
)

const columns = computed<TableColumn[]>(() => {
  const list: TableColumn[] = [
    { key: 'orderNo', title: '单据编号', minWidth: 168 },
    { key: 'warehouseName', title: IS_TRANSFER.value ? '调出仓' : '仓库', width: 120 },
  ]
  if (IS_TRANSFER.value) list.push({ key: 'toWarehouseName', title: '调入仓', width: 120 })
  list.push(
    { key: 'bizType', title: '业务类型', width: 116 },
    { key: 'totalQty', title: '数量', width: 100, align: 'right', type: 'number' },
    { key: 'totalAmount', title: '金额', width: 118, align: 'right', type: 'number' },
    { key: 'createdAt', title: '创建时间', width: 148 },
    { key: 'status', title: '状态', width: 100 },
    { key: 'ops', title: '操作', width: 214, fixed: 'right' },
  )
  return list
})

function reloadAll(): void {
  orders.reload()
  counts.reload()
  overview.reload()
}

function applyFilters(): void {
  page.value = 1
  orders.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.warehouseId = ''
  filters.dateFrom = ''
  filters.dateTo = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `${props.title}-${new Date().toISOString().slice(0, 10)}`,
    ['单据编号', '仓库', '业务类型', '数量', '金额', '状态', '创建时间', '备注'],
    ['orderNo', 'warehouseName', 'bizTypeLabel', 'totalQty', 'totalAmount', 'statusLabel',
      'createdAt', 'remark'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 表单 */
interface FormLine {
  productId: string | number
  qty: string | number
  price: string | number
  batchNo: string
}

const drawerOpen = ref(false)
const editing = ref<InvOrder | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive({
  bizType: '' as string,
  warehouseId: '' as string | number,
  toWarehouseId: '' as string | number,
  partnerName: '',
  remark: '',
  /** 过期批次出库的覆盖原因（F-PLT-003） */
  expiryOverrideReason: '',
  confirmNow: false,
})
const formLines = ref<FormLine[]>([])

function blankLine(): FormLine {
  return { productId: '', qty: 1, price: 0, batchNo: '' }
}

function resetForm(): void {
  formError.value = ''
  form.bizType = BIZ_OPTIONS.value[0]?.value ?? ''
  form.warehouseId = warehouses.value[0]?.id ?? ''
  form.toWarehouseId = warehouses.value[1]?.id ?? warehouses.value[0]?.id ?? ''
  form.partnerName = ''
  form.remark = ''
  form.expiryOverrideReason = ''
  form.confirmNow = false
  formLines.value = [blankLine()]
}

function openCreate(): void {
  editing.value = null
  resetForm()
  drawerOpen.value = true
}

async function openEdit(row: InvOrder): Promise<void> {
  editing.value = row
  resetForm()
  try {
    const detail = await inventoryApi.orderDetail(row.id)
    form.bizType = detail.bizType ?? form.bizType
    form.warehouseId = detail.warehouseId ?? ''
    form.toWarehouseId = detail.toWarehouseId ?? form.toWarehouseId
    form.partnerName = detail.partnerName ?? ''
    form.remark = detail.remark ?? ''
    form.expiryOverrideReason = detail.expiryOverrideReason ?? ''
    formLines.value = (detail.lines ?? []).map((line) => ({
      productId: line.productId,
      qty: line.qty,
      price: line.price,
      batchNo: line.batchNo ?? '',
    }))
  } catch (error) {
    formError.value = errorMessage(error)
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

const formLineTotal = computed(() =>
  formLines.value.reduce(
    (sum, line) => sum + toNumber(line.qty) * toNumber(line.price),
    0,
  ),
)

function validate(): string {
  if (!form.warehouseId) return '请选择仓库'
  if (IS_TRANSFER.value && !form.toWarehouseId) return '请选择调入仓库'
  if (IS_TRANSFER.value && String(form.toWarehouseId) === String(form.warehouseId)) {
    return '调拨的调出与调入仓库不能相同'
  }
  if (IS_ADJUST.value && !form.remark.trim()) return '调整单必须填写调整原因'
  const items = formLines.value.filter((line) => line.productId !== '' && toNumber(line.qty) > 0)
  if (!items.length) return '请至少录入一行有效明细（数量需大于 0）'
  return ''
}

function buildPayload(): InvOrderPayload {
  return {
    orderType: props.orderType,
    bizType: form.bizType || undefined,
    warehouseId: Number(form.warehouseId),
    toWarehouseId: IS_TRANSFER.value ? Number(form.toWarehouseId) : null,
    partnerName: form.partnerName || null,
    remark: form.remark || null,
    expiryOverrideReason: IS_OUT.value ? form.expiryOverrideReason.trim() || null : null,
    lines: formLines.value
      .filter((line) => line.productId !== '' && toNumber(line.qty) > 0)
      .map((line) => ({
        productId: Number(line.productId),
        qty: toNumber(line.qty),
        price: toNumber(line.price),
        batchNo: line.batchNo || null,
      })),
  }
}

async function save(): Promise<void> {
  const message = validate()
  if (message) {
    formError.value = message
    return
  }
  saving.value = true
  formError.value = ''
  const payload = buildPayload()
  try {
    if (editing.value) {
      await inventoryApi.updateOrder(editing.value.id, payload)
      store.notify(`${props.title}已更新`, 'success')
    } else {
      await inventoryApi.createOrder(payload, form.confirmNow)
      store.notify(form.confirmNow ? `${props.title}已创建并过账` : `${props.title}草稿已保存`, 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 详情与动作 */
const detailOpen = ref(false)
const detail = ref<InvOrder | null>(null)
const detailLoading = ref(false)

async function openDetail(row: InvOrder): Promise<void> {
  detailLoading.value = true
  detailOpen.value = true
  detail.value = row
  try {
    detail.value = await inventoryApi.orderDetail(row.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailLoading.value = false
  }
}

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  try {
    detail.value = await inventoryApi.orderDetail(detail.value.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

async function confirmRow(row: InvOrder): Promise<void> {
  try {
    await inventoryApi.confirmOrder(row.id)
    store.notify(`${row.orderNo} 已确认过账`, 'success')
    reloadAll()
    if (detail.value?.id === row.id) await refreshDetail()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

async function confirmDetail(): Promise<void> {
  if (!detail.value) return
  await confirmRow(detail.value)
}

function voidDetail(): void {
  if (!detail.value) return
  openVoid(detail.value)
}

async function deleteRow(row: InvOrder): Promise<void> {
  try {
    await inventoryApi.deleteOrder(row.id)
    store.notify(`${row.orderNo} 已删除`, 'success')
    if (detail.value?.id === row.id) detailOpen.value = false
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

const voidOpen = ref(false)
const voidTarget = ref<InvOrder | null>(null)
const voidReason = ref('')
const voidError = ref('')
const voidSaving = ref(false)

function openVoid(row: InvOrder): void {
  voidTarget.value = row
  voidReason.value = ''
  voidError.value = ''
  voidOpen.value = true
}

async function submitVoid(): Promise<void> {
  const target = voidTarget.value
  if (!target) return
  if (!voidReason.value.trim()) {
    voidError.value = '作废必须填写原因'
    return
  }
  voidSaving.value = true
  try {
    await inventoryApi.voidOrder(target.id, voidReason.value.trim())
    store.notify(`${target.orderNo} 已作废并回滚库存`, 'success')
    voidOpen.value = false
    reloadAll()
    if (detail.value?.id === target.id) await refreshDetail()
  } catch (error) {
    voidError.value = errorMessage(error)
  } finally {
    voidSaving.value = false
  }
}

/* ------------------------------------------------------------------ 辅助 */
function lineLabel(line: { productCode?: string | null; productName?: string | null }): string {
  return [line.productCode, line.productName].filter(Boolean).join(' · ') || '—'
}

watch(
  () => props.orderType,
  () => {
    resetForm()
    applyFilters()
  },
)

onMounted(async () => {
  reloadAll()
  const [productList, warehouseList] = await Promise.all([
    fetchOptions('product'),
    fetchOptions('warehouse'),
  ])
  products.value = productList
  warehouses.value = warehouseList
  resetForm()
})
</script>

<template>
  <CfgLayout
    :page-id="pageId"
    :loading="orders.loading.value && !orders.data.value.list.length"
    :error="orders.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="草稿" :value="counts.data.value.draft" />
      <InvKpi label="已审核" :value="counts.data.value.confirmed" tone="brand" />
      <InvKpi label="已作废" :value="counts.data.value.voided" />
      <InvKpi label="本页数量" :value="formatQty(pageQty)" />
      <InvKpi label="本页金额" :value="formatMoney(pageAmount)" />
      <span class="cfg-muted">
        {{ orderType === 'TRANSFER' ? '调拨单同时生成调出与调入两笔流水。' : '确认后立即过账' }}
        <template v-if="IS_ADJUST">，调整单必须填写调整原因。</template>
        <template v-else>；作废会回滚结存与批次台账。</template>
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建{{ title }}</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="单据编号 / 备注">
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
            <CfgField :label="IS_TRANSFER ? '调出仓' : '仓库'">
              <select v-model="filters.warehouseId" class="cfg-select" @change="applyFilters">
                <option value="">全部仓库</option>
                <option v-for="item in warehouses" :key="item.id" :value="item.id">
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
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">规则提示</div>
        <div class="cfg-panel__body">
          <div class="inv-note">{{ description }}</div>
          <div class="inv-note" style="margin-top: 8px">
            出库/调拨/盘亏按「可用量 = 结存 − 锁定」预检，不足直接拒绝（
            <code>40904</code>）；草稿可改可删，已审核只能作废。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        {{ title }}
        <span class="cfg-muted">共 {{ orders.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="orders.loading.value"
          :empty="`没有符合条件的${title}`"
          :testid="`${pageId.toLowerCase()}-orders`"
        >
          <template #cell-orderNo="{ row }">
            <button class="cfg-link" type="button" @click="openDetail(row)">{{ row.orderNo }}</button>
            <div class="cfg-muted">
              <span class="inv-doc-type" :class="`inv-doc-type--${row.orderType.toLowerCase()}`">
                {{ row.orderTypeLabel || ORDER_TYPE[row.orderType] }}
              </span>
            </div>
          </template>
          <template #cell-warehouseName="{ row }">{{ row.warehouseName ?? '—' }}</template>
          <template #cell-toWarehouseName="{ row }">{{ row.toWarehouseName ?? '—' }}</template>
          <template #cell-bizType="{ row }">{{ row.bizTypeLabel || row.bizType }}</template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">{{ formatMoney(row.totalAmount) }}</template>
          <template #cell-createdAt="{ row }">{{ formatDate(row.createdAt) }}</template>
          <template #cell-status="{ row }">
            <InvStatusTag :code="row.status" :dict="ORDER_STATUS" :tones="ORDER_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">详情</CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" tone="brand" @click="confirmRow(row)">确认</CfgAction>
              <CfgAction v-if="row.status === 'CONFIRMED'" tone="danger" @click="openVoid(row)">作废</CfgAction>
              <CfgAction v-if="row.status === 'DRAFT'" tone="danger" @click="deleteRow(row)">删除</CfgAction>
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
        <div class="cfg-panel__head">本仓概览</div>
        <div class="cfg-panel__body">
          <div class="inv-mini-list">
            <div class="inv-mini-list__item">
              <span>在库 SKU</span><strong>{{ overview.data.value?.skuCount ?? '—' }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>结存数量</span><strong>{{ formatQty(overview.data.value?.totalQty) }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>结存金额</span><strong>{{ formatMoney(overview.data.value?.totalAmount) }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>低于安全库存</span>
              <strong class="inv-shortage">{{ overview.data.value?.belowSafetyCount ?? '—' }}</strong>
            </div>
            <div class="inv-mini-list__item">
              <span>待处理预警</span>
              <strong>{{ overview.data.value?.openAlertCount ?? '—' }}</strong>
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑${title}` : `新建${title}`"
    :width="640"
    :loading="saving"
    show-footer
    :confirm-text="editing ? '保存' : '保存草稿'"
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div v-if="formError" class="cfg-danger" style="margin-bottom: 8px">{{ formError }}</div>
    <div class="inv-section-title">单据信息</div>
    <div class="inv-form-grid">
      <CfgField label="业务类型">
        <select v-model="form.bizType" class="cfg-select">
          <option v-for="item in BIZ_OPTIONS" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField :label="IS_TRANSFER ? '调出仓库' : '仓库'">
        <select v-model="form.warehouseId" class="cfg-select">
          <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField v-if="IS_TRANSFER" label="调入仓库">
        <select v-model="form.toWarehouseId" class="cfg-select">
          <option v-for="item in warehouses" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField label="往来单位">
        <input v-model="form.partnerName" class="cfg-input" placeholder="可选" />
      </CfgField>
    </div>

    <div class="inv-section-title">明细</div>
    <div class="inv-lines">
      <div class="inv-lines__head inv-lines__row">
        <span>#</span><span>物料</span><span>数量</span><span>单价</span><span>批次</span><span />
      </div>
      <div
        v-for="(line, index) in formLines"
        :key="index"
        class="inv-lines__row"
      >
        <span class="inv-lines__seq">{{ index + 1 }}</span>
        <select v-model="line.productId" class="cfg-select">
          <option value="">请选择物料</option>
          <option v-for="item in products" :key="item.id" :value="item.id">
            {{ item.code }} · {{ item.label }}
          </option>
        </select>
        <input v-model="line.qty" class="cfg-input" type="number" min="0" step="0.0001" />
        <input v-model="line.price" class="cfg-input" type="number" min="0" step="0.01" />
        <input v-model="line.batchNo" class="cfg-input" placeholder="批次（可选）" />
        <button class="cfg-link" type="button" @click="removeLine(index)">×</button>
      </div>
    </div>
    <div class="inv-lines__foot">
      <CfgButton variant="soft" icon="plus" @click="addLine">添加一行</CfgButton>
      <div class="inv-total">
        <span>合计数量 <strong>{{ formatQty(formLines.reduce((sum, l) => sum + toNumber(l.qty), 0)) }}</strong></span>
        <span>合计金额 <strong>{{ formatMoney(formLineTotal) }}</strong></span>
      </div>
    </div>

    <div class="inv-section-title">备注</div>
    <textarea
      v-model="form.remark"
      class="cfg-input"
      rows="3"
      :placeholder="IS_ADJUST ? '调整原因（必填）' : '备注（可选）'"
    />
    <template v-if="IS_OUT">
      <div class="inv-section-title">过期批次覆盖</div>
      <input
        v-model="form.expiryOverrideReason"
        class="cfg-input"
        placeholder="默认留空；若确实需要发出已过期批次，请填写覆盖原因"
        data-testid="expiry-override-reason"
      />
      <div class="cfg-muted" style="margin-top: 4px; font-size: 12px">
        出库遇到已过期批次会被拒绝，填写原因后才允许放行（会记录到单据上）。
      </div>
    </template>
    <label v-if="!editing" class="cfg-inline" style="margin-top: 12px">
      <input v-model="form.confirmNow" type="checkbox" />
      <span>保存后立即确认过账</span>
    </label>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer :open="detailOpen" :title="`${title}详情`" :width="640" @close="detailOpen = false">
    <div v-if="detailLoading" class="cfg-muted">加载中…</div>
    <template v-else-if="detail">
      <dl class="inv-kv-tight">
        <div><dt>单据编号</dt><dd>{{ detail.orderNo }}</dd></div>
        <div><dt>单据类型</dt><dd>{{ detail.orderTypeLabel || ORDER_TYPE[detail.orderType] }}</dd></div>
        <div><dt>业务类型</dt><dd>{{ detail.bizTypeLabel || detail.bizType }}</dd></div>
        <div><dt>状态</dt><dd>{{ detail.statusLabel || ORDER_STATUS[detail.status] }}</dd></div>
        <div><dt>{{ IS_TRANSFER ? '调出仓' : '仓库' }}</dt><dd>{{ detail.warehouseName ?? '—' }}</dd></div>
        <div v-if="IS_TRANSFER"><dt>调入仓</dt><dd>{{ detail.toWarehouseName ?? '—' }}</dd></div>
        <div><dt>合计数量</dt><dd>{{ formatQty(detail.totalQty) }}</dd></div>
        <div><dt>合计金额</dt><dd>{{ formatMoney(detail.totalAmount) }}</dd></div>
        <div><dt>创建时间</dt><dd>{{ formatDate(detail.createdAt) }}</dd></div>
        <div><dt>确认时间</dt><dd>{{ detail.confirmedAt ? formatDate(detail.confirmedAt) : '—' }}</dd></div>
        <div v-if="detail.voidedAt"><dt>作废时间</dt><dd>{{ formatDate(detail.voidedAt) }}</dd></div>
        <div v-if="detail.voidReason"><dt>作废原因</dt><dd>{{ detail.voidReason }}</dd></div>
        <div v-if="detail.expiryOverrideReason">
          <dt>过期覆盖原因</dt><dd>{{ detail.expiryOverrideReason }}</dd>
        </div>
        <div><dt>备注</dt><dd>{{ detail.remark || '—' }}</dd></div>
      </dl>

      <div class="inv-section-title">明细（{{ detail.lines?.length ?? 0 }} 行）</div>
      <table class="cfg-table">
        <thead>
          <tr>
            <th>#</th><th>物料</th><th class="inv-num">数量</th>
            <th class="inv-num">单价</th><th class="inv-num">金额</th><th>批次</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="line in detail.lines ?? []" :key="line.id">
            <td>{{ line.seq }}</td>
            <td>{{ lineLabel(line) }}</td>
            <td class="inv-num">{{ formatQty(line.qty) }}</td>
            <td class="inv-num">{{ formatMoney(line.price) }}</td>
            <td class="inv-num">{{ formatMoney(line.amount) }}</td>
            <td>
              <span v-if="line.batchNo" class="inv-batch-chip">{{ line.batchNo }}</span>
              <span v-else class="cfg-muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>

      <div class="cfg-inline" style="margin-top: 12px">
        <CfgButton v-if="detail.status === 'DRAFT'" variant="primary" @click="confirmDetail">
          确认过账
        </CfgButton>
        <CfgButton v-if="detail.status === 'CONFIRMED'" variant="soft" @click="voidDetail">
          作废
        </CfgButton>
      </div>
    </template>
  </AppDrawer>

  <!-- 作废 -->
  <AppModal
    :open="voidOpen"
    title="作废单据"
    :loading="voidSaving"
    confirm-variant="danger"
    confirm-text="确认作废"
    @close="voidOpen = false"
    @confirm="submitVoid"
  >
    <p class="cfg-muted">
      作废会回滚该单据产生的全部库存流水、结存与批次台账，操作不可撤销。
    </p>
    <CfgField label="作废原因" required>
      <textarea v-model="voidReason" class="cfg-input" rows="3" placeholder="请填写作废原因" />
    </CfgField>
    <div v-if="voidError" class="cfg-danger">{{ voidError }}</div>
  </AppModal>
</template>
