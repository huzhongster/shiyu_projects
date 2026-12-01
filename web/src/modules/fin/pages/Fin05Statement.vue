<script setup lang="ts">
/**
 * FIN-05 客户对账单。
 *
 * 按客户 + 期间生成对账单，逐笔列出期初、本期发生、本期已收与期末余额；
 * 状态流转：草稿 → 已发出 → 客户确认 / 提出异议 → 作废。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  emptyPage,
  financeApi,
  formatDate,
  formatMoney,
  monthStart,
  toNumber,
  today,
} from '@/services/financeApi'
import type { FinanceStatement, StatementLine } from '@/services/financeApi'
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

const store = useAppStore()

const filters = reactive({ keyword: '', status: '', periodStart: '', periodEnd: '' })
const page = ref(1)
const pageSize = ref(20)

const list = useAsyncData(
  () =>
    financeApi.statements({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      periodStart: filters.periodStart || undefined,
      periodEnd: filters.periodEnd || undefined,
    }),
  emptyPage<FinanceStatement>(),
)

const rows = computed(() => list.data.value.list)
const totals = computed(() => {
  let amount = 0
  let settled = 0
  let closing = 0
  for (const row of rows.value) {
    amount += toNumber(row.periodAmount)
    settled += toNumber(row.periodSettled)
    closing += toNumber(row.closingBalance)
  }
  return { amount, settled, closing }
})

const STATUS_OPTIONS: SelectOption[] = [
  { label: '全部状态', value: '' },
  { label: '草稿', value: 'DRAFT' },
  { label: '已发出', value: 'SENT' },
  { label: '已确认', value: 'CONFIRMED' },
  { label: '有异议', value: 'DISPUTED' },
  { label: '已作废', value: 'CANCELLED' },
]

const columns: TableColumn[] = [
  { key: 'statementNo', title: '对账单号', minWidth: 160, primary: true },
  { key: 'partnerName', title: '客户', minWidth: 170 },
  { key: 'period', title: '期间', minWidth: 190 },
  { key: 'invoiceCount', title: '单据数', width: 88, align: 'right', type: 'number' },
  { key: 'openingBalance', title: '期初', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'periodAmount', title: '本期应收', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'periodSettled', title: '本期已收', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'closingBalance', title: '期末', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'statusLabel', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 156, fixed: 'right' },
]

function reload(): void {
  list.reload()
}

function applyFilters(): void {
  page.value = 1
  list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.periodStart = ''
  filters.periodEnd = ''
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

/* -------------------------------------------------------------- 生成 */
const customers = ref<ApiOption[]>([])
const createOpen = ref(false)
const saving = ref(false)
const createError = ref('')
const form = reactive({
  partnerId: '' as string | number,
  periodStart: monthStart(),
  periodEnd: today(),
  remark: '',
})

function openCreate(): void {
  form.partnerId = ''
  form.periodStart = monthStart()
  form.periodEnd = today()
  form.remark = ''
  createError.value = ''
  createOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!form.partnerId) {
    createError.value = '请选择客户'
    return
  }
  if (!form.periodStart || !form.periodEnd) {
    createError.value = '请选择对账期间'
    return
  }
  if (form.periodStart > form.periodEnd) {
    createError.value = '开始日期不能晚于结束日期'
    return
  }
  saving.value = true
  try {
    const created = await financeApi.createStatement({
      partnerId: form.partnerId,
      periodStart: form.periodStart,
      periodEnd: form.periodEnd,
      remark: form.remark || undefined,
    })
    store.notify(`已生成 ${created.statementNo}`, 'success')
    createOpen.value = false
    list.reload()
    void loadDetail(created)
  } catch (err) {
    createError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* -------------------------------------------------------------- 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref<FinanceStatement | null>(null)
const actionBusy = ref(false)

async function loadDetail(row: FinanceStatement): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  detail.value = row
  try {
    detail.value = await financeApi.statement(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    detailLoading.value = false
  }
}

/** 表格传的是泛型行，统一转成业务类型后再加载。 */
function openDetail(raw: Record<string, unknown>): Promise<void> {
  return loadDetail(raw as unknown as FinanceStatement)
}

const lines = computed<StatementLine[]>(() => detail.value?.lines ?? [])
const lineColumns: TableColumn[] = [
  { key: 'seq', title: '#', width: 56, align: 'right', type: 'number' },
  { key: 'invoiceNo', title: '单据号', minWidth: 150, primary: true },
  { key: 'sourceNo', title: '来源单号', minWidth: 130 },
  { key: 'docDate', title: '日期', width: 108, format: (v) => formatDate(v) },
  { key: 'dueDate', title: '到期日', width: 108, format: (v) => formatDate(v) },
  { key: 'amount', title: '金额', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'settledAmount', title: '已收', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'balance', title: '余额', width: 112, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
]

async function runAction(kind: 'issue' | 'confirm' | 'dispute' | 'cancel'): Promise<void> {
  const target = detail.value
  if (!target) return
  if (kind === 'cancel' && !window.confirm(`确认作废 ${target.statementNo}？`)) return
  let note = ''
  if (kind === 'dispute') {
    note = window.prompt('请输入客户异议说明') ?? ''
    if (!note.trim()) return
  }
  actionBusy.value = true
  try {
    if (kind === 'issue') await financeApi.issueStatement(target.id)
    if (kind === 'confirm') await financeApi.confirmStatement(target.id, '客户端确认')
    if (kind === 'dispute') await financeApi.disputeStatement(target.id, note.trim())
    if (kind === 'cancel') await financeApi.cancelStatement(target.id)
    store.notify('操作成功', 'success')
    detail.value = await financeApi.statement(target.id)
    list.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    actionBusy.value = false
  }
}

/** 列表行上的快捷操作：先把详情拉下来，再统一走状态机。 */
async function rowAction(row: FinanceStatement,
  kind: 'issue' | 'confirm'): Promise<void> {
  await loadDetail(row)
  await runAction(kind)
}

onMounted(async () => {
  list.reload()
  customers.value = await fetchOptions('customer').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="FIN-05"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reload"
  >
    <template #head>
      <FinKpi label="对账单数" :value="list.data.value.total" />
      <FinKpi label="本页本期应收" :value="formatMoney(totals.amount)" tone="brand" />
      <FinKpi label="本页本期已收" :value="formatMoney(totals.settled)" />
      <FinKpi label="本页期末余额" :value="formatMoney(totals.closing)" tone="warn" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="soft" icon="plus" @click="openCreate">生成对账单</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        筛选
        <span class="cfg-muted">{{ list.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body">
        <div class="fin-form-grid fin-form-grid--wide">
          <CfgField label="关键字">
            <AppInput
              v-model="filters.keyword"
              type="search"
              placeholder="对账单号 / 客户"
              @keyup.enter="applyFilters"
            />
          </CfgField>
          <CfgField label="状态">
            <AppSelect v-model="filters.status" :options="STATUS_OPTIONS" />
          </CfgField>
          <CfgField label="期间起">
            <AppInput v-model="filters.periodStart" type="date" />
          </CfgField>
          <CfgField label="期间止">
            <AppInput v-model="filters.periodEnd" type="date" />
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
      empty="暂无对账单"
      testid="fin-statements"
      @row-click="openDetail"
    >
      <template #cell-period="{ row }">
        {{ formatDate(row.periodStart) }} ~ {{ formatDate(row.periodEnd) }}
      </template>
      <template #cell-closingBalance="{ row }">
        <span class="fin-strong">{{ formatMoney(row.closingBalance) }}</span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgAction tone="brand" @click="openDetail(row)">详情</CfgAction>
          <CfgAction v-if="row.status === 'DRAFT'" @click="rowAction(row, 'issue')">发出</CfgAction>
          <CfgAction
            v-if="row.status === 'SENT'"
            @click="rowAction(row, 'confirm')"
          >确认</CfgAction>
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
    title="生成客户对账单"
    :width="480"
    show-footer
    :loading="saving"
    confirm-text="生成"
    @close="createOpen = false"
    @confirm="submitCreate"
  >
    <div class="fin-form-grid">
      <CfgField label="客户" required>
        <AppSelect
          v-model="form.partnerId"
          :options="customers.map((item) => ({ label: item.label, value: item.id }))"
          placeholder="请选择"
        />
      </CfgField>
      <CfgField label="期间起" required>
        <AppInput v-model="form.periodStart" type="date" />
      </CfgField>
      <CfgField label="期间止" required>
        <AppInput v-model="form.periodEnd" type="date" />
      </CfgField>
    </div>
    <div class="fin-form-grid" style="margin-top: var(--sp-3)">
      <CfgField label="备注">
        <AppInput v-model="form.remark" placeholder="选填" />
      </CfgField>
    </div>
    <p class="fin-note">
      期初取期间开始前未结清余额；本期发生含期间内立账单据；已收含期间内核销金额。
    </p>
    <p v-if="createError" class="cfg-field__error">{{ createError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="detailOpen"
    :title="detail?.statementNo || '对账单详情'"
    :width="640"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="fin-detail">
      <div class="fin-detail__row"><span>客户</span><strong>{{ detail.partnerName }}</strong></div>
      <div class="fin-detail__row"><span>期间</span><strong>{{ formatDate(detail.periodStart) }} ~ {{ formatDate(detail.periodEnd) }}</strong></div>
      <div class="fin-detail__row"><span>期初余额</span><strong>{{ formatMoney(detail.openingBalance) }}</strong></div>
      <div class="fin-detail__row"><span>本期应收</span><strong>{{ formatMoney(detail.periodAmount) }}</strong></div>
      <div class="fin-detail__row"><span>本期已收</span><strong>{{ formatMoney(detail.periodSettled) }}</strong></div>
      <div class="fin-detail__row"><span>期末余额</span><strong class="fin-strong">{{ formatMoney(detail.closingBalance) }}</strong></div>
      <div class="fin-detail__row"><span>状态</span><strong>{{ detail.statusLabel }}</strong></div>
      <div v-if="detail.confirmNote" class="fin-detail__row"><span>客户意见</span><strong>{{ detail.confirmNote }}</strong></div>
    </div>
    <div class="fin-inline" style="margin: var(--sp-3) 0">
      <CfgButton
        v-if="detail?.status === 'DRAFT'"
        variant="soft"
        size="sm"
        :loading="actionBusy"
        @click="runAction('issue')"
      >发出给客户</CfgButton>
      <CfgButton
        v-if="detail?.status === 'SENT' || detail?.status === 'DISPUTED'"
        variant="soft"
        size="sm"
        :loading="actionBusy"
        @click="runAction('confirm')"
      >标记已确认</CfgButton>
      <CfgButton
        v-if="detail?.status === 'SENT'"
        variant="ghost"
        size="sm"
        :loading="actionBusy"
        @click="runAction('dispute')"
      >登记异议</CfgButton>
      <CfgButton
        v-if="detail && detail.status !== 'CANCELLED'"
        variant="ghost"
        size="sm"
        :loading="actionBusy"
        @click="runAction('cancel')"
      >作废</CfgButton>
    </div>
    <div class="fin-section-title">对账明细</div>
    <div v-if="detailLoading" class="fin-note">加载中…</div>
    <AppTable
      v-else
      :rows="lines"
      :columns="lineColumns"
      row-key="invoiceId"
      empty="期间内没有发生额"
      testid="fin-statement-lines"
    />
  </AppDrawer>
</template>
