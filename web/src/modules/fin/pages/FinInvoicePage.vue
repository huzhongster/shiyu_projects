<script setup lang="ts">
/**
 * FIN-01 应收账款 / FIN-02 应付账款 的共用页面。
 *
 * 差异只在 `direction`（AR/AP）与文案：接口、字段、交互完全同构，
 * 所以做成一个组件，用两个薄页面传方向。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  emptyPage,
  financeApi,
  formatDate,
  formatMoney,
  toNumber,
  today,
} from '@/services/financeApi'
import type {
  FinanceInvoice,
  InvoiceDirection,
  InvoiceStats,
} from '@/services/financeApi'
import { fetchOptions } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import FinKpi from '@/modules/fin/components/FinKpi.vue'
import type { SelectOption, TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/fin/fin.css'

const props = defineProps<{ direction: InvoiceDirection }>()

const store = useAppStore()
const router = useRouter()

const isAr = computed(() => props.direction === 'AR')
const pageTitle = computed(() => (isAr.value ? '应收账款' : '应付账款'))
const partnerLabel = computed(() => (isAr.value ? '客户' : '供应商'))
const partnerKind = computed(() => (isAr.value ? 'customer' : 'supplier'))
const settledWord = computed(() => (isAr.value ? '已收' : '已付'))
const remainWord = computed(() => (isAr.value ? '待收' : '待付'))

const EMPTY_STATS: InvoiceStats = {
  direction: props.direction,
  count: 0,
  totalAmount: 0,
  settledAmount: 0,
  balance: 0,
  overdueCount: 0,
  overdueAmount: 0,
  badDebtAmount: 0,
  buckets: [],
}

const filters = reactive({
  keyword: '',
  status: '',
  docDateStart: '',
  docDateEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    docDateStart: filters.docDateStart || undefined,
    docDateEnd: filters.docDateEnd || undefined,
  }
}

const list = useAsyncData(
  () => financeApi.invoices(query(), props.direction),
  emptyPage<FinanceInvoice>(),
)
const stats = useAsyncData(
  () => financeApi.invoiceStats(props.direction),
  EMPTY_STATS,
)

const rows = computed(() => list.data.value.list)
const statsData = computed(() => stats.data.value)
const bucketMax = computed(() =>
  Math.max(1, ...statsData.value.buckets.map((item) => toNumber(item.amount))),
)

const STATUS_OPTIONS: SelectOption[] = [
  { label: '全部状态', value: '' },
  { label: '未收/付清', value: 'OPEN' },
  { label: '部分结算', value: 'PARTIAL' },
  { label: '已结清', value: 'SETTLED' },
  { label: '坏账', value: 'BAD_DEBT' },
  { label: '已作废', value: 'CANCELLED' },
]

const columns = computed<TableColumn[]>(() => [
  { key: 'docNo', title: '单据号', minWidth: 160, primary: true },
  { key: 'partnerName', title: partnerLabel.value, minWidth: 150 },
  { key: 'sourceNo', title: '来源单号', minWidth: 140 },
  { key: 'docDate', title: '立账日期', width: 110, format: (v) => formatDate(v) },
  { key: 'dueDate', title: '到期日', width: 110, format: (v) => formatDate(v) },
  { key: 'amount', title: '金额', width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'settledAmount', title: settledWord.value, width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'balance', title: remainWord.value, width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'agingDays', title: '账龄(天)', width: 92, align: 'right', type: 'number' },
  { key: 'statusLabel', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 168, fixed: 'right' },
])

function reloadAll(): void {
  list.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.docDateStart = ''
  filters.docDateEnd = ''
  applyFilters()
}

function changePage(next: number): void {
  page.value = next
  list.reload()
}

function changePageSize(size: number): void {
  pageSize.value = size
  page.value = 1
  list.reload()
}

/* ---------------------------------------------------------------- 新建 */
const partners = ref<ApiOption[]>([])
const createOpen = ref(false)
const saving = ref(false)
const form = reactive({
  partnerId: '' as string | number,
  amount: '',
  docDate: today(),
  dueDate: '',
  creditDays: '',
  remark: '',
})
const formError = ref('')

function openCreate(): void {
  form.partnerId = ''
  form.amount = ''
  form.docDate = today()
  form.dueDate = ''
  form.creditDays = ''
  form.remark = ''
  formError.value = ''
  createOpen.value = true
}

function partnerNameOf(value: string | number): string {
  const hit = partners.value.find((item) => String(item.id) === String(value))
  return hit?.label ?? ''
}

async function submitCreate(): Promise<void> {
  if (!form.amount || toNumber(form.amount) <= 0) {
    formError.value = '金额必须大于 0'
    return
  }
  saving.value = true
  try {
    await financeApi.createInvoice({
      partnerId: form.partnerId || undefined,
      partnerName: partnerNameOf(form.partnerId),
      amount: toNumber(form.amount),
      docDate: form.docDate || undefined,
      dueDate: form.dueDate || undefined,
      creditDays: form.creditDays ? toNumber(form.creditDays) : undefined,
      remark: form.remark || undefined,
    }, props.direction)
    store.notify(`已新增一笔记账${pageTitle.value.slice(-2)}`, 'success')
    createOpen.value = false
    reloadAll()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ---------------------------------------------------------------- 调整 */
const adjustOpen = ref(false)
const adjustTarget = ref<FinanceInvoice | null>(null)
const adjustForm = reactive({ reason: '', delta: '' })
const adjustError = ref('')

function openAdjust(row: FinanceInvoice): void {
  adjustTarget.value = row
  adjustForm.reason = ''
  adjustForm.delta = ''
  adjustError.value = ''
  adjustOpen.value = true
}

async function submitAdjust(): Promise<void> {
  const target = adjustTarget.value
  if (!target) return
  if (!adjustForm.reason.trim()) {
    adjustError.value = '请填写调整原因'
    return
  }
  if (!adjustForm.delta || toNumber(adjustForm.delta) === 0) {
    adjustError.value = '调整金额不能为 0'
    return
  }
  saving.value = true
  try {
    await financeApi.adjustInvoice(target.id, {
      reason: adjustForm.reason.trim(),
      delta: toNumber(adjustForm.delta),
    }, props.direction)
    store.notify('已调整余额', 'success')
    adjustOpen.value = false
    reloadAll()
  } catch (err) {
    adjustError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ---------------------------------------------------------------- 作废 */
async function cancel(row: FinanceInvoice): Promise<void> {
  if (!window.confirm(`确认作废 ${row.docNo}？`)) return
  try {
    await financeApi.cancelInvoice(row.id, '页面作废', props.direction)
    store.notify('已作废', 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* ---------------------------------------------------------------- 详情 */
const detailOpen = ref(false)
const detail = ref<FinanceInvoice | null>(null)
const detailLoading = ref(false)

async function openDetail(raw: Record<string, unknown>): Promise<void> {
  const row = raw as unknown as FinanceInvoice
  detailOpen.value = true
  detailLoading.value = true
  detail.value = row
  try {
    detail.value = await financeApi.invoice(row.id, props.direction)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    detailLoading.value = false
  }
}

function goSettlement(row: FinanceInvoice): void {
  router.push({
    path: isAr.value ? '/fin/FIN-03' : '/fin/FIN-03',
    query: {
      direction: isAr.value ? 'RECEIPT' : 'PAYMENT',
      partnerId: row.partnerId ? String(row.partnerId) : undefined,
    },
  })
}

function exportCsv(): void {
  downloadCsv(
    `${pageTitle.value}-${today()}`,
    ['单据号', partnerLabel.value, '来源单号', '立账日期', '到期日', '金额',
      settledWord.value, remainWord.value, '账龄(天)', '状态'],
    ['docNo', 'partnerName', 'sourceNo', 'docDate', 'dueDate', 'amount',
      'settledAmount', 'balance', 'agingDays', 'statusLabel'],
    rows.value as unknown as Array<Record<string, unknown>>,
  )
}

onMounted(async () => {
  reloadAll()
  partners.value = await fetchOptions(partnerKind.value as 'customer').catch(() => [])
})
</script>

<template>
  <CfgLayout
    :page-id="isAr ? 'FIN-01' : 'FIN-02'"
    :loading="list.loading.value && rows.length === 0"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <FinKpi label="单据笔数" :value="statsData.count" />
      <FinKpi label="累计金额" :value="formatMoney(statsData.totalAmount)" tone="brand" />
      <FinKpi :label="settledWord + '金额'" :value="formatMoney(statsData.settledAmount)" />
      <FinKpi :label="remainWord + '余额'" :value="formatMoney(statsData.balance)" tone="warn" />
      <FinKpi label="逾期笔数" :value="statsData.overdueCount" tone="danger" />
      <FinKpi label="逾期金额" :value="formatMoney(statsData.overdueAmount)" tone="danger" />
      <FinKpi label="坏账" :value="formatMoney(statsData.badDebtAmount)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="plus" @click="openCreate">
        新增{{ isAr ? '应收' : '应付' }}
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">账龄分档</div>
        <div class="cfg-panel__body">
          <div class="fin-bucket">
            <div
              v-for="bucket in statsData.buckets"
              :key="bucket.key"
              class="fin-bucket__row"
            >
              <span>{{ bucket.label }}</span>
              <span class="fin-bucket__track">
                <span
                  class="fin-bucket__bar"
                  :class="bucket.key === 'b90p' ? 'fin-bucket__bar--danger' : ''"
                  :style="{ width: `${Math.round((toNumber(bucket.amount) / bucketMax) * 100)}%` }"
                />
              </span>
              <span class="fin-bucket__amount">{{ formatMoney(bucket.amount) }}</span>
            </div>
          </div>
          <p class="fin-note">
            账龄按「到期日 → 今天」计算；逾期金额含全部未结清余额，坏账单独统计不计入逾期。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        筛选
        <span class="cfg-muted">{{ list.data.value.total }} 笔</span>
      </div>
      <div class="cfg-panel__body">
        <div class="fin-form-grid fin-form-grid--wide">
          <CfgField label="关键字">
            <AppInput
              v-model="filters.keyword"
              type="search"
              placeholder="单据号 / 往来单位 / 来源单号"
              @keyup.enter="applyFilters"
            />
          </CfgField>
          <CfgField label="状态">
            <AppSelect v-model="filters.status" :options="STATUS_OPTIONS" />
          </CfgField>
          <CfgField label="立账日期起">
            <AppInput v-model="filters.docDateStart" type="date" />
          </CfgField>
          <CfgField label="立账日期止">
            <AppInput v-model="filters.docDateEnd" type="date" />
          </CfgField>
        </div>
        <div class="fin-inline" style="margin-top: var(--sp-3)">
          <CfgButton variant="soft" icon="filter" @click="applyFilters">查询</CfgButton>
          <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
        </div>
      </div>
    </div>

    <AppTable
      :rows="rows"
      :columns="columns"
      row-key="id"
      :loading="list.loading.value"
      :page-start="(page - 1) * pageSize"
      empty="暂无单据"
      testid="fin-invoices"
      @row-click="openDetail"
    >
      <template #cell-balance="{ row }">
        <span :class="toNumber(row.balance) > 0 ? 'fin-loss' : ''">
          {{ formatMoney(row.balance) }}
        </span>
      </template>
      <template #cell-statusLabel="{ row }">
        <span :class="row.isOverdue ? 'fin-loss' : ''">{{ row.statusLabel }}</span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgAction tone="brand" @click="openDetail(row)">详情</CfgAction>
          <CfgAction
            v-if="row.status !== 'SETTLED' && row.status !== 'CANCELLED'"
            @click="goSettlement(row)"
          >去核销</CfgAction>
          <CfgAction
            v-if="row.status === 'SETTLED'"
            @click="openAdjust(row)"
          >调整</CfgAction>
          <CfgAction
            v-if="row.status !== 'CANCELLED'"
            tone="danger"
            @click="cancel(row)"
          >作废</CfgAction>
        </div>
      </template>
    </AppTable>

    <AppPagination
      :page="page"
      :page-size="pageSize"
      :total="list.data.value.total"
      @update:page="changePage"
      @update:page-size="changePageSize"
    />
  </CfgLayout>

  <AppDrawer
    :open="createOpen"
    :title="`新增${isAr ? '应收' : '应付'}单据`"
    :width="480"
    show-footer
    :loading="saving"
    confirm-text="保存"
    @close="createOpen = false"
    @confirm="submitCreate"
  >
    <div class="fin-form-grid">
      <CfgField :label="partnerLabel" hint="不选则记为散客/临时往来">
        <AppSelect
          v-model="form.partnerId"
          :options="partners.map((item) => ({ label: item.label, value: item.id }))"
          placeholder="请选择"
        />
      </CfgField>
      <CfgField label="金额" required>
        <AppInput v-model="form.amount" type="number" inputmode="decimal" placeholder="0.00" />
      </CfgField>
      <CfgField label="立账日期">
        <AppInput v-model="form.docDate" type="date" />
      </CfgField>
      <CfgField label="到期日" hint="与账期二选一">
        <AppInput v-model="form.dueDate" type="date" />
      </CfgField>
      <CfgField label="账期(天)">
        <AppInput v-model="form.creditDays" type="number" placeholder="30" />
      </CfgField>
      <CfgField label="备注">
        <AppInput v-model="form.remark" placeholder="选填" />
      </CfgField>
    </div>
    <p v-if="formError" class="cfg-field__error">{{ formError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="adjustOpen"
    title="调整余额"
    :width="400"
    show-footer
    :loading="saving"
    @close="adjustOpen = false"
    @confirm="submitAdjust"
  >
    <div class="fin-detail" v-if="adjustTarget">
      <div class="fin-detail__row"><span>单据号</span><strong>{{ adjustTarget.docNo }}</strong></div>
      <div class="fin-detail__row"><span>当前余额</span><strong>{{ formatMoney(adjustTarget.balance) }}</strong></div>
    </div>
    <div class="fin-form-grid" style="margin-top: var(--sp-3)">
      <CfgField label="调整原因" required>
        <AppInput v-model="adjustForm.reason" placeholder="如：折让 / 差异调整" />
      </CfgField>
      <CfgField label="调整金额" required hint="正数增加余额，负数减少">
        <AppInput v-model="adjustForm.delta" type="number" inputmode="decimal" />
      </CfgField>
    </div>
    <p v-if="adjustError" class="cfg-field__error">{{ adjustError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="detailOpen"
    :title="`${pageTitle}详情`"
    :width="640"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="fin-detail">
      <div class="fin-detail__row"><span>单据号</span><strong>{{ detail.docNo }}</strong></div>
      <div class="fin-detail__row"><span>{{ partnerLabel }}</span><strong>{{ detail.partnerName || '—' }}</strong></div>
      <div class="fin-detail__row"><span>来源</span><strong>{{ detail.sourceLabel }} {{ detail.sourceNo || '' }}</strong></div>
      <div class="fin-detail__row"><span>关联订单</span><strong>{{ detail.orderNo || '—' }}</strong></div>
      <div class="fin-detail__row"><span>立账 / 到期</span><strong>{{ formatDate(detail.docDate) }} → {{ formatDate(detail.dueDate) }}</strong></div>
      <div class="fin-detail__row"><span>金额</span><strong>{{ formatMoney(detail.amount) }}</strong></div>
      <div class="fin-detail__row"><span>{{ settledWord }}</span><strong>{{ formatMoney(detail.settledAmount) }}</strong></div>
      <div class="fin-detail__row"><span>{{ remainWord }}余额</span><strong class="fin-loss">{{ formatMoney(detail.balance) }}</strong></div>
      <div class="fin-detail__row"><span>状态</span><strong>{{ detail.statusLabel }}</strong></div>
      <div class="fin-detail__row"><span>账龄</span><strong>{{ detail.agingDays ?? '—' }} 天</strong></div>
      <div v-if="detail.remark" class="fin-detail__row"><span>备注</span><strong>{{ detail.remark }}</strong></div>
    </div>
    <div class="fin-section-title">核销记录</div>
    <div v-if="detailLoading" class="fin-note">加载中…</div>
    <div v-else-if="!detail?.allocations?.length" class="fin-note">暂无核销记录</div>
    <div v-else class="fin-detail">
      <div v-for="item in detail.allocations" :key="item.id" class="fin-detail__row">
        <span>{{ item.docNo }} · {{ formatDate(item.docDate) }}</span>
        <strong>{{ formatMoney(item.amount) }}</strong>
      </div>
    </div>
  </AppDrawer>
</template>
