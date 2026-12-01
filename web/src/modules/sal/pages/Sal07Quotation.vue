<script setup lang="ts">
/**
 * SAL-07 报价单
 *
 * 数据源：`GET /sales/quotations`（列表）、`/stats`（KPI）、`/{id}`（详情含成本构成 /
 * 历史价参考 / 价格建议）、`/{id}/versions`（版本链）、`/{id}/print`（打印数据）。
 * 状态流转：草稿 → 待审核 → 已审核 → 转单，另有驳回 / 作废 / 过期三条支线，
 * 全部走后端 `biz_doc` 状态机，前端只按状态决定按钮可见性。
 * 金额口径：行级毛利 = (行含税金额 - 行成本) / 行含税金额，与后端 `margin_of` 一致。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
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
  toNumber,
} from '@/services/salesApi'
import type { ApiOption } from '@/services/salesApi'
import { quotationApi } from '@/services/quotationApi'
import {
  COST_CATEGORY,
  COST_SOURCE,
  PRICE_SOURCE,
  QUOTE_CONVERTIBLE,
  QUOTE_EDITABLE,
  QUOTE_STATUS,
  QUOTE_STATUS_TONES,
  QUOTE_SUBMITTABLE,
} from '@/services/quotationTypes'
import type {
  QuoteCostLine,
  QuotePayload,
  QuotePrintData,
  Quotation,
  QuoteStats,
  QuoteVersion,
} from '@/services/quotationTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import SalKpi from '@/modules/sal/components/SalKpi.vue'
import SalQuotePrint from '@/modules/sal/components/SalQuotePrint.vue'
import SalStatusTag from '@/modules/sal/components/SalStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/sal/sal.css'

const store = useAppStore()

const STATUS_OPTIONS = Object.entries(QUOTE_STATUS)
  .filter(([code]) => code !== 'DELETED')
  .map(([value, label]) => ({ value, label }))
const CURRENCY_OPTIONS = ['CNY', 'USD', 'EUR', 'HKD']

function pct(value: unknown): string {
  return `${(toNumber(value) * 100).toFixed(2)}%`
}

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', customerId: '' as string | number })
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    customerId: filters.customerId || undefined,
  }
}

const lists = useAsyncData(() => quotationApi.list(query()), emptyPage<Quotation>())
const customers = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])

const rows = computed(() => lists.data.value.list)
const customerMap = computed(() => new Map(customers.value.map((item) => [item.id, item.label])))

const EMPTY_STATS: QuoteStats = {
  total: 0,
  buckets: [],
  quotedAmount: 0,
  quotedCost: 0,
  quotedMargin: 0,
  expiringIn7Days: 0,
  expiredCount: 0,
}
const stats = ref<QuoteStats>({ ...EMPTY_STATS })
const statsLoading = ref(false)

async function loadStats(): Promise<void> {
  statsLoading.value = true
  try {
    stats.value = await quotationApi.stats({ customerId: filters.customerId || undefined })
  } catch {
    stats.value = { ...EMPTY_STATS }
  } finally {
    statsLoading.value = false
  }
}

const pendingCount = computed(
  () => stats.value.buckets.find((bucket) => bucket.status === 'PENDING_AUDIT')?.count ?? 0,
)
const bucketMax = computed(() =>
  Math.max(1, ...stats.value.buckets.map((bucket) => bucket.count)),
)

const columns: TableColumn[] = [
  { key: 'quoteNo', title: '报价单号', minWidth: 170 },
  { key: 'customerName', title: '客户', minWidth: 160 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'versionNo', title: '版本', width: 70, align: 'right' },
  { key: 'totalQty', title: '数量', width: 100, align: 'right', type: 'number' },
  { key: 'totalAmount', title: '含税金额', width: 130, align: 'right', type: 'number' },
  { key: 'costTotal', title: '成本', width: 120, align: 'right', type: 'number' },
  { key: 'grossMargin', title: '毛利率', width: 100, align: 'right' },
  { key: 'priceSource', title: '取价方式', width: 100 },
  { key: 'validUntil', title: '有效期至', width: 120 },
  { key: 'ops', title: '操作', width: 250, fixed: 'right' },
]

function reloadAll(): void {
  lists.reload()
  loadStats()
}

function applyFilters(): void {
  page.value = 1
  reloadAll()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.customerId = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `报价单-${new Date().toISOString().slice(0, 10)}`,
    ['报价单号', '客户', '状态', '版本', '数量', '含税金额', '成本', '毛利率', '有效期至'],
    ['quoteNo', 'customerName', 'status', 'versionNo', 'totalQty', 'totalAmount', 'costTotal', 'grossMargin', 'validUntil'],
    rows.value as unknown as Record<string, unknown>[],
  )
}

function customerLabel(row: Quotation): string {
  if (row.customerName) return row.customerName
  if (row.customerId) return customerMap.value.get(row.customerId) ?? `#${row.customerId}`
  return '临时客户'
}

function canEdit(row: Quotation | null): boolean {
  if (!row) return false
  return QUOTE_EDITABLE.has(row.status) && !row.lockedAt
}

function canSubmit(row: Quotation | null): boolean {
  if (!row) return false
  return QUOTE_SUBMITTABLE.has(row.status) && !row.lockedAt
}

function canAudit(row: Quotation | null): boolean {
  if (!row) return false
  return row.status === 'PENDING_AUDIT'
}

function canConvert(row: Quotation | null): boolean {
  if (!row) return false
  return QUOTE_CONVERTIBLE.has(row.status) && !row.convertedOrderId
}

function canCancel(row: Quotation | null): boolean {
  if (!row) return false
  return ['DRAFT', 'PENDING_AUDIT', 'AUDITED'].includes(row.status) && !row.convertedOrderId
}

function doPrint(): void {
  window.print()
}

/* -------------------------------------------------------------- 状态流转 */
const busyId = ref<number | null>(null)

async function submitQuote(row: Quotation | null): Promise<void> {
  if (!row) return
  busyId.value = row.id
  try {
    await quotationApi.submit(row.id)
    store.notify(`报价单 ${row.quoteNo} 已提交审核`, 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function auditQuote(row: Quotation | null): Promise<void> {
  if (!row) return
  busyId.value = row.id
  try {
    await quotationApi.audit(row.id)
    store.notify(`报价单 ${row.quoteNo} 审核通过`, 'success')
    reloadAll()
    if (detail.value?.id === row.id) await openDetail(row)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function convertQuote(row: Quotation | null): Promise<void> {
  if (!row) return
  if (!window.confirm(`确认将报价单 ${row.quoteNo} 转为正式销售订单？转单后报价单锁定。`)) return
  busyId.value = row.id
  try {
    const result = await quotationApi.convert(row.id)
    store.notify(`已生成销售订单 ${result.convertedOrderNo ?? ''}`.trim(), 'success')
    reloadAll()
    if (detail.value?.id === row.id) detail.value = result
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function expireQuote(row: Quotation | null): Promise<void> {
  if (!row) return
  if (!window.confirm(`确认将报价单 ${row.quoteNo} 标记为已过期？`)) return
  busyId.value = row.id
  try {
    await quotationApi.expire(row.id)
    store.notify('已标记过期', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function newVersion(row: Quotation | null): Promise<void> {
  if (!row) return
  if (!window.confirm(`基于 ${row.quoteNo} 生成新版本？旧版本将转为历史版本。`)) return
  busyId.value = row.id
  try {
    const created = await quotationApi.newVersion(row.id)
    store.notify(`已生成新版本 ${created.quoteNo}`, 'success')
    reloadAll()
    detailOpen.value = false
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function markFinal(row: Quotation | null): Promise<void> {
  if (!row) return
  busyId.value = row.id
  try {
    await quotationApi.markFinal(row.id)
    store.notify('已标记为终版', 'success')
    if (detail.value?.id === row.id) await openDetail(row)
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function removeQuote(row: Quotation | null): Promise<void> {
  if (!row) return
  if (!window.confirm(`确认删除报价单 ${row.quoteNo}？删除后不可恢复。`)) return
  busyId.value = row.id
  try {
    await quotationApi.remove(row.id)
    store.notify('报价单已删除', 'success')
    if (detail.value?.id === row.id) detailOpen.value = false
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

async function scanExpired(): Promise<void> {
  busyId.value = -1
  try {
    const result = await quotationApi.expireScan()
    store.notify(
      result.count ? `已标记 ${result.count} 张过期报价单` : '没有需要标记过期的报价单',
      result.count ? 'success' : 'info',
    )
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    busyId.value = null
  }
}

/* ------------------------------------------------- 驳回 / 作废 / 调价抽屉 */
type OpKind = 'reject' | 'cancel' | 'adjust'

const opOpen = ref(false)
const opKind = ref<OpKind>('reject')
const opTarget = ref<Quotation | null>(null)
const opLoading = ref(false)
const opError = ref('')
const opForm = reactive({ reason: '', rate: '' })

const OP_TITLES: Record<OpKind, string> = {
  reject: '驳回报价单',
  cancel: '作废报价单',
  adjust: '报价调价',
}

const opTitle = computed(() =>
  opTarget.value ? `${OP_TITLES[opKind.value]} ${opTarget.value.quoteNo}` : OP_TITLES[opKind.value],
)

function openOp(kind: OpKind, row: Quotation | null): void {
  if (!row) return
  opKind.value = kind
  opTarget.value = row
  opError.value = ''
  opForm.reason = ''
  opForm.rate = ''
  opOpen.value = true
}

async function confirmOp(): Promise<void> {
  const target = opTarget.value
  if (!target) return
  opError.value = ''
  opLoading.value = true
  try {
    if (opKind.value === 'reject') {
      if (!opForm.reason.trim()) {
        opError.value = '请填写驳回原因'
        return
      }
      await quotationApi.reject(target.id, opForm.reason.trim())
      store.notify('报价单已驳回', 'success')
    } else if (opKind.value === 'cancel') {
      await quotationApi.cancel(target.id, opForm.reason.trim())
      store.notify('报价单已作废', 'success')
    } else {
      const rate = toNumber(opForm.rate)
      if (!rate) {
        opError.value = '请填写调价比例（正数上调，负数下调）'
        return
      }
      const result = await quotationApi.adjustPrice(target.id, {
        rate: rate / 100,
        reason: opForm.reason.trim() || undefined,
      })
      store.notify(`已调整 ${result.lines?.length ?? 0} 行价格`, 'success')
      if (detail.value?.id === target.id) detail.value = result
    }
    opOpen.value = false
    reloadAll()
  } catch (error) {
    opError.value = errorMessage(error)
  } finally {
    opLoading.value = false
  }
}

/* ------------------------------------------------------------- 新建 / 编辑 */
interface DraftLine {
  productId: string | number
  qty: string | number
  price: string | number
  remark: string
}

const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const formLoading = ref(false)
const editingId = ref<number | null>(null)
const draftLines = ref<DraftLine[]>([])
const form = reactive({
  customerId: '' as string | number,
  inquiryNo: '',
  currency: 'CNY',
  taxRate: 13 as string | number,
  validFrom: '',
  validUntil: '',
  validDays: '' as string | number,
  minMarginRate: '' as string | number,
  note: '',
})

const formTitle = computed(() => (editingId.value ? '编辑报价单' : '新建报价单'))
const draftAmount = computed(() =>
  draftLines.value.reduce(
    (sum, line) => sum + toNumber(line.qty) * toNumber(line.price),
    0,
  ),
)
const draftPricedCount = computed(
  () => draftLines.value.filter((line) => toNumber(line.price) > 0).length,
)

function emptyLine(): DraftLine {
  return { productId: '', qty: 1, price: '', remark: '' }
}

function resetForm(): void {
  editingId.value = null
  formError.value = ''
  form.customerId = ''
  form.inquiryNo = ''
  form.currency = 'CNY'
  form.taxRate = 13
  form.validFrom = new Date().toISOString().slice(0, 10)
  form.validUntil = ''
  form.validDays = ''
  form.minMarginRate = ''
  form.note = ''
  draftLines.value = [emptyLine()]
}

function openCreate(): void {
  resetForm()
  formOpen.value = true
}

async function openEdit(row: Quotation | null): Promise<void> {
  if (!row) return
  resetForm()
  editingId.value = row.id
  formOpen.value = true
  formLoading.value = true
  try {
    const detail = await quotationApi.detail(row.id)
    form.customerId = detail.customerId ?? ''
    form.inquiryNo = detail.inquiryNo ?? ''
    form.currency = detail.currency ?? 'CNY'
    form.taxRate = Number((toNumber(detail.taxRate) * 100).toFixed(2))
    form.validFrom = detail.validFrom ? detail.validFrom.slice(0, 10) : ''
    form.validUntil = detail.validUntil ? detail.validUntil.slice(0, 10) : ''
    form.minMarginRate = detail.minMarginRate
      ? Number((toNumber(detail.minMarginRate) * 100).toFixed(2))
      : ''
    form.note = detail.note ?? ''
    draftLines.value = (detail.lines ?? []).map((line) => ({
      productId: line.productId ?? '',
      qty: line.qty,
      price: line.price,
      remark: line.remark ?? '',
    }))
    if (!draftLines.value.length) draftLines.value = [emptyLine()]
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    formLoading.value = false
  }
}

function addLine(): void {
  draftLines.value.push(emptyLine())
}

function removeLine(index: number): void {
  draftLines.value.splice(index, 1)
  if (!draftLines.value.length) addLine()
}

async function save(): Promise<void> {
  formError.value = ''
  const lines = draftLines.value
    .filter((line) => line.productId !== '' && line.productId !== null)
    .map((line) => ({
      productId: Number(line.productId),
      qty: toNumber(line.qty),
      price: toNumber(line.price) > 0 ? toNumber(line.price) : null,
      remark: line.remark || null,
    }))
  if (!lines.length) {
    formError.value = '请至少添加一行明细并选择产品'
    return
  }
  if (lines.some((line) => !(line.qty > 0))) {
    formError.value = '明细数量必须大于 0'
    return
  }
  const payload: QuotePayload = {
    customerId: form.customerId ? Number(form.customerId) : null,
    inquiryNo: form.inquiryNo.trim() || null,
    currency: form.currency,
    taxRate: toNumber(form.taxRate),
    validFrom: form.validFrom || null,
    validUntil: form.validUntil || null,
    validDays: toNumber(form.validDays) > 0 ? toNumber(form.validDays) : null,
    minMarginRate: toNumber(form.minMarginRate) > 0 ? toNumber(form.minMarginRate) / 100 : 0,
    note: form.note.trim() || null,
    lines,
  }
  saving.value = true
  try {
    if (editingId.value) {
      await quotationApi.update(editingId.value, payload)
      store.notify('报价单已更新', 'success')
    } else {
      await quotationApi.create(payload)
      store.notify('报价单已创建', 'success')
    }
    formOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref<Quotation | null>(null)
const versions = ref<QuoteVersion[]>([])

async function openDetail(row: Quotation | null): Promise<void> {
  if (!row) return
  detailOpen.value = true
  detailLoading.value = true
  detail.value = row
  versions.value = []
  try {
    const [data, chain] = await Promise.all([
      quotationApi.detail(row.id),
      quotationApi.versions(row.id).catch(() => [] as QuoteVersion[]),
    ])
    detail.value = data
    versions.value = chain
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailLoading.value = false
  }
}

const detailLines = computed(() => detail.value?.lines ?? [])

interface CostGroup {
  category: string
  label: string
  amount: number
  items: QuoteCostLine[]
}

const costGroups = computed<CostGroup[]>(() => {
  const groups = new Map<string, CostGroup>()
  const push = (item: QuoteCostLine) => {
    const key = item.category || 'OTHER'
    const group = groups.get(key) ?? {
      category: key,
      label: COST_CATEGORY[key] ?? key,
      amount: 0,
      items: [],
    }
    group.amount += toNumber(item.amount)
    group.items.push(item)
    groups.set(key, group)
  }
  detailLines.value.forEach((line) => (line.costLines ?? []).forEach(push))
  ;(detail.value?.commonCosts ?? []).forEach(push)
  return [...groups.values()].sort((a, b) => b.amount - a.amount)
})

const detailPriceRefs = computed(() => {
  const merged = [
    ...(detail.value?.priceRefs ?? []),
    ...detailLines.value.flatMap((line) => line.priceRefs ?? []),
  ]
  const seen = new Set<string>()
  return merged.filter((ref) => {
    const key = `${ref.refType}-${ref.refNo ?? ''}-${ref.refPrice}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
})

const belowFloorLines = computed(() => detail.value?.advice?.belowFloorLines ?? [])

/* ------------------------------------------------------------------ 打印 */
const printOpen = ref(false)
const printLoading = ref(false)
const printData = ref<QuotePrintData | null>(null)

async function openPrint(row: Quotation | null): Promise<void> {
  if (!row) return
  printOpen.value = true
  printLoading.value = true
  printData.value = null
  try {
    printData.value = (await quotationApi.print(row.id)) as unknown as QuotePrintData
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    printLoading.value = false
  }
}

onMounted(async () => {
  reloadAll()
  const [customerList, productList] = await Promise.all([
    fetchOptions('customer').catch(() => []),
    fetchOptions('product').catch(() => []),
  ])
  customers.value = customerList
  products.value = productList
})
</script>

<template>
  <CfgLayout
    page-id="SAL-07"
    :loading="lists.loading.value && !lists.data.value.list.length"
    :error="lists.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <SalKpi label="报价单总数" :value="stats.total" />
      <SalKpi label="待审核" :value="pendingCount" tone="warn" />
      <SalKpi label="已审金额" :value="formatMoney(stats.quotedAmount)" tone="brand" />
      <SalKpi label="平均毛利率" :value="pct(stats.quotedMargin)" />
      <SalKpi label="7 天内到期" :value="stats.expiringIn7Days" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="ghost" icon="reset" :loading="busyId === -1" @click="scanExpired">
        批量标记过期
      </CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建报价单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="报价单号 / 询价单号 / 客户">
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
        报价单
        <span class="cfg-muted">共 {{ lists.data.value.total }} 条</span>
        <span v-if="stats.expiredCount" class="cfg-muted">
          · {{ stats.expiredCount }} 张已过有效期待处理
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="lists.loading.value"
          empty="没有符合条件的报价单"
          testid="sal-quotations"
        >
          <template #cell-quoteNo="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openDetail(row)">
              {{ row.quoteNo }}
            </button>
          </template>
          <template #cell-customerName="{ row }">{{ customerLabel(row) }}</template>
          <template #cell-status="{ row }">
            <SalStatusTag :code="row.status" :dict="QUOTE_STATUS" :tones="QUOTE_STATUS_TONES" dot />
          </template>
          <template #cell-versionNo="{ row }">
            V{{ row.versionNo ?? 1 }}<span v-if="row.isFinal" class="cfg-muted">（终版）</span>
          </template>
          <template #cell-totalQty="{ row }">{{ formatQty(row.totalQty) }}</template>
          <template #cell-totalAmount="{ row }">
            <span class="cfg-mono">{{ formatMoney(row.totalAmount) }}</span>
          </template>
          <template #cell-costTotal="{ row }">
            <span class="cfg-mono cfg-muted">{{ formatMoney(row.costTotal) }}</span>
          </template>
          <template #cell-grossMargin="{ row }">
            <span :class="toNumber(row.grossMargin) < 0 ? 'sal-risk-bar' : ''">
              {{ pct(row.grossMargin) }}
            </span>
          </template>
          <template #cell-priceSource="{ row }">
            {{ PRICE_SOURCE[row.priceSource ?? ''] ?? row.priceSource ?? '—' }}
          </template>
          <template #cell-validUntil="{ row }">
            {{ row.validUntil ? formatDate(row.validUntil) : '长期' }}
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openDetail(row)">明细</CfgAction>
              <CfgAction v-if="canEdit(row)" tone="brand" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction v-if="canSubmit(row)" tone="brand" @click="submitQuote(row)">提交</CfgAction>
              <CfgAction v-if="canAudit(row)" tone="brand" @click="auditQuote(row)">审核</CfgAction>
              <CfgAction v-if="canAudit(row)" tone="warn" @click="openOp('reject', row)">驳回</CfgAction>
              <CfgAction v-if="canConvert(row)" tone="brand" @click="convertQuote(row)">转单</CfgAction>
              <CfgAction tone="neutral" @click="openPrint(row)">打印</CfgAction>
              <CfgAction
                v-if="['DRAFT', 'REJECTED', 'CANCELLED'].includes(row.status)"
                tone="danger"
                @click="removeQuote(row)"
              >
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="lists.data.value.total"
          @change="lists.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          状态分布
          <span v-if="statsLoading" class="cfg-muted">统计中…</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="bucket in stats.buckets" :key="bucket.status" class="cfg-kv">
              <span class="cfg-kv__label">{{ bucket.statusLabel }}</span>
              <span class="cfg-kv__value">
                {{ bucket.count }} 张 · {{ formatMoney(bucket.amount) }}
                <span class="sal-progress">
                  <i :style="{ width: `${Math.round((bucket.count / bucketMax) * 100)}%` }" />
                </span>
              </span>
            </div>
            <div v-if="!stats.buckets.length" class="cfg-muted">暂无报价数据</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">报价规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sal-note">单价留空时由系统按「客户专属价目表 → 通用价目表 → 标准售价」自动取价。</div>
            <div class="sal-note">毛利与成本随明细自动测算，成本 = 材料（BOM 展开）+ 人工 + 委外 + 包装 + 制造费用。</div>
            <div class="sal-note">最低毛利率低于配置阈值时提交会被拦截（可由审核权限强制提交）。</div>
            <div class="sal-note">只有「已审核 / 部分转单」状态可转正式销售订单，转单后报价锁定。</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="formOpen"
    :title="formTitle"
    :width="1040"
    :loading="saving"
    :confirm-text="editingId ? '保存修改' : '创建报价单'"
    show-footer
    @close="formOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>
      <div v-if="formLoading" class="cfg-muted">加载明细…</div>

      <div class="sal-section-title">基本信息</div>
      <div class="sal-form-grid sal-form-grid--wide">
        <CfgField label="客户" hint="留空表示临时客户，可后续补录">
          <select v-model="form.customerId" class="cfg-select">
            <option value="">临时客户</option>
            <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="询价单号">
          <input v-model="form.inquiryNo" class="cfg-input" type="text" placeholder="客户询价编号" />
        </CfgField>
        <CfgField label="币种">
          <select v-model="form.currency" class="cfg-select">
            <option v-for="item in CURRENCY_OPTIONS" :key="item" :value="item">{{ item }}</option>
          </select>
        </CfgField>
        <CfgField label="税率(%)" hint="13 表示 13%">
          <input v-model="form.taxRate" class="cfg-input" type="number" min="0" max="100" step="0.01" />
        </CfgField>
        <CfgField label="有效期起">
          <input v-model="form.validFrom" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="有效期止" hint="留空按系统默认有效期天数推算">
          <input v-model="form.validUntil" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="有效天数" hint="与有效期止二选一">
          <input v-model="form.validDays" class="cfg-input" type="number" min="1" step="1" placeholder="例如 30" />
        </CfgField>
        <CfgField label="最低毛利率(%)" hint="低于该毛利率提交时拦截">
          <input
            v-model="form.minMarginRate"
            class="cfg-input"
            type="number"
            min="0"
            max="99"
            step="0.01"
            placeholder="例如 15"
          />
        </CfgField>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="报价说明、付款条件等" />
      </CfgField>

      <div class="sal-section-title">报价明细（{{ draftLines.length }} 行）</div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="draftLines"
            :columns="[
              { key: 'productId', title: '产品', minWidth: 230 },
              { key: 'qty', title: '数量', width: 110 },
              { key: 'price', title: '含税单价', width: 130 },
              { key: 'amount', title: '金额', width: 130, align: 'right' },
              { key: 'remark', title: '备注', minWidth: 160 },
              { key: 'ops', title: '', width: 70 },
            ]"
            row-key="productId"
            empty="请添加报价明细"
          >
            <template #cell-productId="{ row }">
              <select v-model="row.productId" class="cfg-select">
                <option value="">选择产品</option>
                <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </template>
            <template #cell-qty="{ row }">
              <input v-model="row.qty" class="cfg-input" type="number" min="0.0001" step="1" />
            </template>
            <template #cell-price="{ row }">
              <input v-model="row.price" class="cfg-input" type="number" min="0" step="0.01" placeholder="自动取价" />
            </template>
            <template #cell-amount="{ row }">
              <span class="cfg-mono">
                {{ toNumber(row.price) > 0 ? formatMoney(toNumber(row.qty) * toNumber(row.price)) : '待取价' }}
              </span>
            </template>
            <template #cell-remark="{ row }">
              <input v-model="row.remark" class="cfg-input" type="text" placeholder="选填" />
            </template>
            <template #cell-ops="{ rowIndex }">
              <CfgAction tone="danger" @click="removeLine(rowIndex)">删除</CfgAction>
            </template>
          </AppTable>
        </div>
      </div>
      <div class="cfg-inline" style="justify-content: space-between">
        <CfgButton variant="soft" icon="plus" @click="addLine">添加明细行</CfgButton>
        <span class="sal-total">
          已定价 {{ draftPricedCount }} / {{ draftLines.length }} 行 · 参考合计
          <b>{{ formatMoney(draftAmount) }}</b>
        </span>
      </div>
      <div class="sal-note">
        单价留空将由后端按价目表自动取价，并同步测算成本、毛利与建议价；提交前可在详情中查看成本构成。
      </div>
    </div>
  </AppDrawer>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="detail ? `报价单 ${detail.quoteNo}` : '报价单详情'"
    :width="1040"
    :loading="detailLoading"
    show-footer
    @close="detailOpen = false"
    @confirm="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-inline" style="justify-content: space-between">
        <span class="cfg-mono" style="font-size: 15px">{{ detail.quoteNo }}</span>
        <div class="cfg-ops">
          <SalStatusTag :code="detail.status" :dict="QUOTE_STATUS" :tones="QUOTE_STATUS_TONES" dot size="md" />
          <SalStatusTag v-if="detail.isFinal" code="FINAL" :dict="{ FINAL: '终版' }" size="md" />
          <SalStatusTag v-if="detail.expired" code="EXPIRE" :dict="{ EXPIRE: '已过有效期' }" size="md" />
        </div>
      </div>

      <div class="sal-form-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">客户</span>
          <span class="cfg-kv__value">{{ customerLabel(detail) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">询价单号</span>
          <span class="cfg-kv__value">{{ detail.inquiryNo || '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">版本</span>
          <span class="cfg-kv__value">V{{ detail.versionNo ?? 1 }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">取价方式</span>
          <span class="cfg-kv__value">{{ PRICE_SOURCE[detail.priceSource ?? ''] ?? detail.priceSource ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">有效期</span>
          <span class="cfg-kv__value">
            {{ formatDate(detail.validFrom) }} ~ {{ detail.validUntil ? formatDate(detail.validUntil) : '长期' }}
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">币种 / 税率</span>
          <span class="cfg-kv__value">{{ detail.currency ?? 'CNY' }} / {{ pct(detail.taxRate) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">业务员</span>
          <span class="cfg-kv__value">{{ detail.applicantName || '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">审核时间</span>
          <span class="cfg-kv__value">{{ detail.auditedAt ? formatDate(detail.auditedAt) : '未审核' }}</span>
        </div>
        <div v-if="detail.convertedOrderNo" class="cfg-kv">
          <span class="cfg-kv__label">已转订单</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.convertedOrderNo }}</span>
        </div>
        <div v-if="detail.minMarginRate" class="cfg-kv">
          <span class="cfg-kv__label">最低毛利率</span>
          <span class="cfg-kv__value">{{ pct(detail.minMarginRate) }}</span>
        </div>
      </div>

      <div v-if="detail.rejectedReason" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">驳回原因：{{ detail.rejectedReason }}</span>
      </div>
      <div v-if="detail.advice?.belowFloor" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">
          整单毛利率 {{ pct(detail.advice.grossMargin) }} 低于底线 {{ pct(detail.advice.minMarginRate) }}，
          保底价 {{ formatMoney(detail.advice.floorPrice) }}，缺口 {{ formatMoney(detail.advice.gapToFloor) }}。
        </span>
      </div>
      <div v-else-if="belowFloorLines.length" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">第 {{ belowFloorLines.join('、') }} 行毛利低于底线，请复核定价值。</span>
      </div>

      <div class="sal-kpis">
        <SalKpi label="含税金额" :value="formatMoney(detail.totalAmount)" tone="brand" />
        <SalKpi label="成本合计" :value="formatMoney(detail.costTotal)" />
        <SalKpi label="毛利额" :value="formatMoney(detail.grossAmount ?? 0)" />
        <SalKpi
          label="毛利率"
          :value="pct(detail.grossMargin)"
          :tone="toNumber(detail.grossMargin) < 0 ? 'danger' : 'default'"
        />
        <SalKpi label="不含税金额" :value="formatMoney(detail.amountExTax ?? 0)" />
      </div>

      <div class="sal-section-title">报价明细</div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailLines"
            :columns="[
              { key: 'seq', title: '#', width: 50 },
              { key: 'productName', title: '产品', minWidth: 220 },
              { key: 'qty', title: '数量', width: 100, align: 'right', type: 'number' },
              { key: 'price', title: '含税单价', width: 110, align: 'right', type: 'number' },
              { key: 'amount', title: '金额', width: 120, align: 'right', type: 'number' },
              { key: 'costAmount', title: '成本', width: 110, align: 'right', type: 'number' },
              { key: 'grossMargin', title: '毛利率', width: 100, align: 'right' },
              { key: 'leadDays', title: '交期(天)', width: 90, align: 'right' },
            ]"
            row-key="id"
            :show-index="false"
            empty="没有报价明细"
          >
            <template #cell-productName="{ row }">
              <div>{{ row.productName || '临时产品' }}</div>
              <div class="cfg-muted">{{ row.productCode || '—' }}{{ row.spec ? ` · ${row.spec}` : '' }}</div>
            </template>
            <template #cell-qty="{ row }">{{ formatQty(row.qty) }} {{ row.unitName || '' }}</template>
            <template #cell-price="{ row }">{{ formatMoney(row.price) }}</template>
            <template #cell-amount="{ row }">
              <span class="cfg-mono">{{ formatMoney(row.amount) }}</span>
            </template>
            <template #cell-costAmount="{ row }">
              <span class="cfg-mono cfg-muted">{{ formatMoney(row.costAmount) }}</span>
            </template>
            <template #cell-grossMargin="{ row }">
              <span :class="toNumber(row.grossMargin) < 0 ? 'sal-risk-bar' : ''">{{ pct(row.grossMargin) }}</span>
            </template>
          </AppTable>
        </div>
      </div>

      <div class="sal-section-title">成本构成</div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="costGroups"
            :columns="[
              { key: 'label', title: '成本类别', width: 140 },
              { key: 'items', title: '明细项', minWidth: 260 },
              { key: 'amount', title: '金额', width: 130, align: 'right', type: 'number' },
              { key: 'share', title: '占比', width: 100, align: 'right' },
            ]"
            row-key="category"
            :show-index="false"
            empty="暂无成本数据"
          >
            <template #cell-items="{ row }">
              <div class="sal-mini-list">
                <span v-for="item in row.items.slice(0, 4)" :key="item.id ?? item.itemName" class="cfg-muted">
                  {{ item.itemName || item.category }}
                  <em v-if="item.source">（{{ COST_SOURCE[item.source] ?? item.source }}）</em>
                </span>
                <span v-if="row.items.length > 4" class="cfg-muted">等 {{ row.items.length }} 项</span>
              </div>
            </template>
            <template #cell-amount="{ row }">
              <span class="cfg-mono">{{ formatMoney(row.amount) }}</span>
            </template>
            <template #cell-share="{ row }">
              <span class="cfg-muted">
                {{ toNumber(detail?.costTotal) > 0 ? pct(row.amount / toNumber(detail?.costTotal)) : '—' }}
              </span>
            </template>
          </AppTable>
        </div>
      </div>

      <div class="sal-section-title">历史价参考</div>
      <div class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="detailPriceRefs"
            :columns="[
              { key: 'refType', title: '来源', width: 110 },
              { key: 'refNo', title: '单据号', minWidth: 160 },
              { key: 'customerName', title: '客户', minWidth: 140 },
              { key: 'refQty', title: '数量', width: 100, align: 'right', type: 'number' },
              { key: 'refPrice', title: '成交价', width: 120, align: 'right', type: 'number' },
              { key: 'refDate', title: '日期', width: 120 },
            ]"
            row-key="id"
            :show-index="false"
            empty="没有可参考的历史成交价"
          >
            <template #cell-refType="{ row }">
              {{ PRICE_SOURCE[row.refType] ?? (row.refType === 'ORDER' ? '销售订单' : '报价单') }}
            </template>
            <template #cell-refPrice="{ row }">
              <span class="cfg-mono">{{ formatMoney(row.refPrice) }}</span>
            </template>
            <template #cell-refDate="{ row }">{{ formatDate(row.refDate) }}</template>
          </AppTable>
        </div>
      </div>

      <div v-if="versions.length > 1" class="sal-section-title">版本链</div>
      <div v-if="versions.length > 1" class="cfg-panel">
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="item in versions" :key="item.id" class="cfg-inline" style="justify-content: space-between">
              <span class="cfg-mono">
                V{{ item.versionNo }} · {{ item.quoteNo }}
                <em v-if="item.isFinal" class="cfg-muted">（终版）</em>
              </span>
              <span class="cfg-muted">
                {{ formatMoney(item.totalAmount) }} · {{ QUOTE_STATUS[item.status] ?? item.status }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <CfgField v-if="detail.note" label="备注">
        <div class="sal-note">{{ detail.note }}</div>
      </CfgField>
    </div>

    <template #footer>
      <div class="cfg-inline" style="justify-content: flex-end; width: 100%">
        <CfgButton variant="ghost" @click="detailOpen = false">关闭</CfgButton>
        <CfgButton v-if="detail" variant="ghost" icon="file" @click="openPrint(detail)">打印</CfgButton>
        <CfgButton v-if="detail && canEdit(detail)" variant="ghost" icon="edit" @click="openEdit(detail)">
          编辑
        </CfgButton>
        <CfgButton
          v-if="detail && canCancel(detail)"
          variant="ghost"
          @click="openOp('cancel', detail)"
        >
          作废
        </CfgButton>
        <CfgButton v-if="detail" variant="ghost" @click="expireQuote(detail)">标记过期</CfgButton>
        <CfgButton v-if="detail" variant="ghost" icon="copy" @click="newVersion(detail)">新版本</CfgButton>
        <CfgButton
          v-if="detail && !detail.isFinal"
          variant="ghost"
          icon="star"
          @click="markFinal(detail)"
        >
          标记终版
        </CfgButton>
        <CfgButton v-if="detail" variant="soft" icon="sliders" @click="openOp('adjust', detail)">
          调价
        </CfgButton>
        <CfgButton
          v-if="detail && canAudit(detail)"
          variant="soft"
          @click="openOp('reject', detail)"
        >
          驳回
        </CfgButton>
        <CfgButton v-if="detail && canAudit(detail)" variant="primary" @click="auditQuote(detail)">
          审核通过
        </CfgButton>
        <CfgButton
          v-else-if="detail && canSubmit(detail)"
          variant="primary"
          @click="submitQuote(detail)"
        >
          提交审核
        </CfgButton>
        <CfgButton
          v-else-if="detail && canConvert(detail)"
          variant="primary"
          icon="check"
          @click="convertQuote(detail)"
        >
          转销售订单
        </CfgButton>
      </div>
    </template>
  </AppDrawer>

  <!-- 驳回 / 作废 / 调价 -->
  <AppDrawer
    :open="opOpen"
    :title="opTitle"
    :width="480"
    :loading="opLoading"
    :confirm-text="opKind === 'adjust' ? '确认调价' : '确认'"
    show-footer
    @close="opOpen = false"
    @confirm="confirmOp"
  >
    <div class="cfg-stack">
      <div v-if="opError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ opError }}</span>
      </div>
      <CfgField
        v-if="opKind === 'adjust'"
        label="调价比例(%)"
        required
        hint="正数上调、负数下调，例如 5 表示整体上浮 5%"
      >
        <input v-model="opForm.rate" class="cfg-input" type="number" step="0.01" placeholder="例如 -3.5" />
      </CfgField>
      <CfgField
        :label="opKind === 'reject' ? '驳回原因' : '说明'"
        :required="opKind === 'reject'"
        :hint="opKind === 'adjust' ? '会写入报价单备注，用于审计留痕' : ''"
      >
        <textarea
          v-model="opForm.reason"
          class="cfg-input"
          rows="3"
          :placeholder="opKind === 'reject' ? '请说明驳回原因，便于业务员修正' : '选填'"
        />
      </CfgField>
      <div v-if="opKind === 'adjust' && opTarget" class="sal-note">
        当前含税金额 {{ formatMoney(opTarget.totalAmount) }}，按比例调整后行单价与毛利将整体重算。
      </div>
    </div>
  </AppDrawer>

  <!-- 打印 -->
  <AppDrawer
    :open="printOpen"
    title="报价单打印预览"
    :width="880"
    :loading="printLoading"
    @close="printOpen = false"
  >
    <div v-if="printLoading" class="cfg-muted">生成打印数据…</div>
    <SalQuotePrint v-else :data="printData" />
    <div class="cfg-inline" style="justify-content: flex-end; margin-top: 12px">
      <CfgButton variant="ghost" @click="printOpen = false">关闭</CfgButton>
      <CfgButton variant="primary" icon="file" @click="doPrint">打印</CfgButton>
    </div>
  </AppDrawer>
</template>
