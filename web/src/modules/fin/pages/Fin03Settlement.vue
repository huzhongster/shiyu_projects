<script setup lang="ts">
/**
 * FIN-03 收付款核销。
 *
 * 收款单（RECEIPT）核销应收、付款单（PAYMENT）核销应付：
 * 录入收付款 → 确认 → 按剩余余额分配到具体单据 → 可作废。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import { useAppStore } from '@/app/store'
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
  FinanceSettlement,
  SettlementDirection,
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

const route = useRoute()
const store = useAppStore()

const direction = ref<SettlementDirection>(
  route.query.direction === 'PAYMENT' ? 'PAYMENT' : 'RECEIPT',
)
const isReceipt = computed(() => direction.value === 'RECEIPT')
const partnerLabel = computed(() => (isReceipt.value ? '客户' : '供应商'))
const partnerKind = computed(() => (isReceipt.value ? 'customer' : 'supplier'))
const invoiceDirection = computed(() => (isReceipt.value ? 'AR' : 'AP') as 'AR' | 'AP')

const meta = useAsyncData(() => financeApi.meta(), null)
const methodOptions = computed<SelectOption[]>(() =>
  (meta.data.value?.settlement.methods ?? []).map((item) => ({
    label: item.label,
    value: item.value,
  })),
)

const filters = reactive({ keyword: '', status: '', docDateStart: '', docDateEnd: '' })
const page = ref(1)
const pageSize = ref(20)

const list = useAsyncData(
  () =>
    financeApi.settlements(
      {
        page: page.value,
        pageSize: pageSize.value,
        keyword: filters.keyword || undefined,
        status: filters.status || undefined,
        docDateStart: filters.docDateStart || undefined,
        docDateEnd: filters.docDateEnd || undefined,
      },
      direction.value,
    ),
  emptyPage<FinanceSettlement>(),
)
const prepay = useAsyncData(
  () => financeApi.prepayments(direction.value),
  { direction: direction.value, count: 0, balance: 0, list: [] as FinanceSettlement[] },
)

const rows = computed(() => list.data.value.list)
const totals = computed(() => {
  let amount = 0
  let allocated = 0
  for (const row of rows.value) {
    amount += toNumber(row.amount)
    allocated += toNumber(row.allocatedAmount)
  }
  return { amount, allocated, open: amount - allocated }
})

const STATUS_OPTIONS = computed<SelectOption[]>(() => [
  { label: '全部状态', value: '' },
  { label: '待确认', value: 'DRAFT' },
  { label: '已确认', value: 'CONFIRMED' },
  { label: '已作废', value: 'CANCELLED' },
])

const columns = computed<TableColumn[]>(() => [
  { key: 'docNo', title: '单号', minWidth: 160, primary: true },
  { key: 'partnerName', title: partnerLabel.value, minWidth: 150 },
  { key: 'docDate', title: '日期', width: 110, format: (v) => formatDate(v) },
  { key: 'methodLabel', title: '方式', width: 100 },
  { key: 'amount', title: '金额', width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'allocatedAmount', title: '已核销', width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'balance', title: '未核销', width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'statusLabel', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 210, fixed: 'right' },
])

function reloadAll(): void {
  list.reload()
  prepay.reload()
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

/* --------------------------------------------------------------- 新建 */
const partners = ref<ApiOption[]>([])
const createOpen = ref(false)
const saving = ref(false)
const createError = ref('')
const form = reactive({
  partnerId: '' as string | number,
  amount: '',
  docDate: today(),
  method: 'BANK',
  bankRef: '',
  remark: '',
})

function openCreate(): void {
  form.partnerId = (route.query.partnerId as string) || ''
  form.amount = ''
  form.docDate = today()
  form.method = methodOptions.value[0]?.value as string || 'BANK'
  form.bankRef = ''
  form.remark = ''
  createError.value = ''
  createOpen.value = true
}

function partnerNameOf(value: string | number): string {
  return partners.value.find((item) => String(item.id) === String(value))?.label ?? ''
}

async function submitCreate(): Promise<void> {
  if (!form.partnerId) {
    createError.value = `请选择${partnerLabel.value}`
    return
  }
  if (toNumber(form.amount) <= 0) {
    createError.value = '金额必须大于 0'
    return
  }
  saving.value = true
  try {
    await financeApi.createSettlement(
      {
        partnerId: form.partnerId,
        partnerName: partnerNameOf(form.partnerId),
        amount: toNumber(form.amount),
        docDate: form.docDate || undefined,
        method: form.method,
        bankRef: form.bankRef || undefined,
        remark: form.remark || undefined,
      },
      direction.value,
    )
    store.notify('已创建收付款单', 'success')
    createOpen.value = false
    reloadAll()
  } catch (err) {
    createError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* --------------------------------------------------------------- 确认 */
async function confirm(row: FinanceSettlement): Promise<void> {
  try {
    await financeApi.confirmSettlement(row.id, direction.value)
    store.notify('已确认', 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function cancel(row: FinanceSettlement): Promise<void> {
  if (!window.confirm(`确认作废 ${row.docNo}？已核销的金额会退回单据余额。`)) return
  try {
    await financeApi.cancelSettlement(row.id, direction.value)
    store.notify('已作废', 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* --------------------------------------------------------------- 核销 */
const allocOpen = ref(false)
const allocTarget = ref<FinanceSettlement | null>(null)
const candidates = ref<FinanceInvoice[]>([])
const allocLoading = ref(false)
const allocError = ref('')
const allocDraft = reactive<Record<number, string>>({})

const allocAvailable = computed(() => {
  const target = allocTarget.value
  if (!target) return 0
  return Math.max(0, toNumber(target.amount) - toNumber(target.allocatedAmount))
})
const allocTyped = computed(() =>
  Object.values(allocDraft).reduce((sum, value) => sum + toNumber(value), 0),
)
const allocRemain = computed(() => allocAvailable.value - allocTyped.value)

async function openAlloc(row: FinanceSettlement): Promise<void> {
  allocOpen.value = true
  allocTarget.value = row
  allocError.value = ''
  allocLoading.value = true
  Object.keys(allocDraft).forEach((key) => delete allocDraft[Number(key)])
  try {
    const partnerId = row.partnerId
    const data = await financeApi.invoices(
      { partnerId: partnerId ?? undefined, pageSize: 200, page: 1 },
      invoiceDirection.value,
    )
    candidates.value = data.list
      .filter((item) => toNumber(item.balance) > 0 && item.status !== 'CANCELLED')
      .sort((a, b) => toNumber(b.balance) - toNumber(a.balance))
  } catch (err) {
    allocError.value = errorMessage(err)
  } finally {
    allocLoading.value = false
  }
}

function autoAllocate(): void {
  let left = allocAvailable.value
  for (const item of candidates.value) {
    if (left <= 0) {
      delete allocDraft[item.id]
      continue
    }
    const amount = Math.min(left, toNumber(item.balance))
    allocDraft[item.id] = String(Number(amount.toFixed(2)))
    left -= amount
  }
}

function fillRow(item: FinanceInvoice): void {
  const amount = Math.min(allocRemain.value, toNumber(item.balance))
  allocDraft[item.id] = String(Number(amount.toFixed(2)))
}

async function submitAlloc(): Promise<void> {
  const target = allocTarget.value
  if (!target) return
  const allocations = Object.entries(allocDraft)
    .map(([key, value]) => ({ invoiceId: Number(key), amount: toNumber(value) }))
    .filter((item) => item.amount > 0)
  if (!allocations.length) {
    allocError.value = '请填写至少一条核销金额'
    return
  }
  if (allocTyped.value - allocAvailable.value > 0.005) {
    allocError.value = `核销总额不能超过可核销 ${formatMoney(allocAvailable.value)}`
    return
  }
  saving.value = true
  try {
    await financeApi.applySettlement(target.id, allocations, direction.value)
    store.notify('已核销', 'success')
    allocOpen.value = false
    reloadAll()
  } catch (err) {
    allocError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* --------------------------------------------------------------- 详情 */
const detailOpen = ref(false)
const detail = ref<FinanceSettlement | null>(null)
const detailLoading = ref(false)

async function openDetail(raw: Record<string, unknown>): Promise<void> {
  const row = raw as unknown as FinanceSettlement
  detailOpen.value = true
  detailLoading.value = true
  detail.value = row
  try {
    detail.value = await financeApi.settlement(row.id, direction.value)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    detailLoading.value = false
  }
}

function switchDirection(key: string): void {
  const next = key === 'PAYMENT' ? 'PAYMENT' : 'RECEIPT'
  if (next === direction.value) return
  direction.value = next
  page.value = 1
  prepay.reload()
  list.reload()
  void fetchOptions(partnerKind.value as 'customer')
    .then((data) => (partners.value = data))
    .catch(() => (partners.value = []))
}

watch(direction, () => {
  page.value = 1
  list.reload()
})

onMounted(async () => {
  reloadAll()
  partners.value = await fetchOptions(partnerKind.value as 'customer').catch(() => [])
})
</script>

<template>
  <CfgLayout
    page-id="FIN-03"
    :loading="list.loading.value && rows.length === 0"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <FinKpi label="本页单数" :value="list.data.value.total" />
      <FinKpi :label="isReceipt ? '收款总额' : '付款总额'" :value="formatMoney(totals.amount)" tone="brand" />
      <FinKpi label="已核销" :value="formatMoney(totals.allocated)" />
      <FinKpi label="未核销" :value="formatMoney(totals.open)" tone="warn" />
      <FinKpi
        :label="isReceipt ? '预收余额' : '预付余额'"
        :value="formatMoney(prepay.data.value.balance)"
        :hint="`${prepay.data.value.count} 笔`"
      />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="soft" icon="plus" @click="openCreate">
        新建{{ isReceipt ? '收款单' : '付款单' }}
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">预收/预付</div>
        <div class="cfg-panel__body">
          <div v-if="!prepay.data.value.list.length" class="fin-note">暂无未核销余额</div>
          <div v-else class="fin-detail">
            <div v-for="item in prepay.data.value.list.slice(0, 8)" :key="item.id" class="fin-detail__row">
              <span>{{ item.docNo }}</span>
              <strong>{{ formatMoney(item.balance) }}</strong>
            </div>
          </div>
          <p class="fin-note">未指定单据的收付款即形成预收/预付，可后续核销。</p>
        </div>
      </div>
    </template>

    <AppTabs
      :items="[{ key: 'RECEIPT', label: '收款核销' }, { key: 'PAYMENT', label: '付款核销' }]"
      :model-value="direction"
      @update:model-value="switchDirection"
    />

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
              placeholder="单号 / 往来单位 / 银行流水号"
              @keyup.enter="applyFilters"
            />
          </CfgField>
          <CfgField label="状态">
            <AppSelect v-model="filters.status" :options="STATUS_OPTIONS" />
          </CfgField>
          <CfgField label="日期起">
            <AppInput v-model="filters.docDateStart" type="date" />
          </CfgField>
          <CfgField label="日期止">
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
      empty="暂无收付款单"
      testid="fin-settlements"
      @row-click="openDetail"
    >
      <template #cell-balance="{ row }">
        <span :class="toNumber(row.balance) > 0 ? 'fin-gain' : 'cfg-muted'">
          {{ formatMoney(row.balance) }}
        </span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgAction tone="brand" @click="openDetail(row)">详情</CfgAction>
          <CfgAction v-if="row.status === 'DRAFT'" @click="confirm(row)">确认</CfgAction>
          <CfgAction
            v-if="row.status !== 'CANCELLED' && toNumber(row.balance) > 0"
            @click="openAlloc(row)"
          >核销</CfgAction>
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
    :title="`新建${isReceipt ? '收款单' : '付款单'}`"
    :width="480"
    show-footer
    :loading="saving"
    @close="createOpen = false"
    @confirm="submitCreate"
  >
    <div class="fin-form-grid">
      <CfgField :label="partnerLabel" required>
        <AppSelect
          v-model="form.partnerId"
          :options="partners.map((item) => ({ label: item.label, value: item.id }))"
          placeholder="请选择"
        />
      </CfgField>
      <CfgField label="金额" required>
        <AppInput v-model="form.amount" type="number" inputmode="decimal" placeholder="0.00" />
      </CfgField>
      <CfgField label="日期">
        <AppInput v-model="form.docDate" type="date" />
      </CfgField>
      <CfgField label="结算方式">
        <AppSelect v-model="form.method" :options="methodOptions" />
      </CfgField>
      <CfgField label="银行流水号">
        <AppInput v-model="form.bankRef" placeholder="选填" />
      </CfgField>
      <CfgField label="备注">
        <AppInput v-model="form.remark" placeholder="选填" />
      </CfgField>
    </div>
    <p class="fin-note">保存后可点「核销」把金额分配到具体单据，未分配部分形成预收/预付。</p>
    <p v-if="createError" class="cfg-field__error">{{ createError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="allocOpen"
    title="核销分配"
    :width="640"
    show-footer
    :loading="saving"
    confirm-text="提交核销"
    @close="allocOpen = false"
    @confirm="submitAlloc"
  >
    <div class="fin-detail" v-if="allocTarget">
      <div class="fin-detail__row"><span>单号</span><strong>{{ allocTarget.docNo }}</strong></div>
      <div class="fin-detail__row"><span>金额</span><strong>{{ formatMoney(allocTarget.amount) }}</strong></div>
      <div class="fin-detail__row"><span>可核销</span><strong>{{ formatMoney(allocAvailable) }}</strong></div>
      <div class="fin-detail__row">
        <span>本次填写</span>
        <strong :class="allocRemain < -0.005 ? 'fin-loss' : ''">{{ formatMoney(allocTyped) }}</strong>
      </div>
    </div>
    <div class="fin-inline" style="margin: var(--sp-3) 0">
      <CfgButton variant="ghost" @click="autoAllocate">按余额自动分配</CfgButton>
      <span class="fin-note">剩余可分配 {{ formatMoney(Math.max(0, allocRemain)) }}</span>
    </div>
    <div v-if="allocLoading" class="fin-note">加载待核销单据…</div>
    <div v-else-if="!candidates.length" class="fin-note">
      该{{ partnerLabel }}没有未结清单据，可直接保存为预收/预付。
    </div>
    <div v-else>
      <div v-for="item in candidates" :key="item.id" class="fin-alloc">
        <div class="fin-alloc__main">
          <b>{{ item.docNo }}</b>
          <span>
            {{ formatDate(item.docDate) }} 到期 {{ formatDate(item.dueDate) }} ·
            余额 {{ formatMoney(item.balance) }}
            <span v-if="item.isOverdue" class="fin-loss"> · 逾期 {{ item.overdueDays }} 天</span>
          </span>
        </div>
        <AppInput
          :model-value="allocDraft[item.id] ?? ''"
          type="number"
          inputmode="decimal"
          placeholder="0.00"
          @update:model-value="(value: string) => (allocDraft[item.id] = value)"
        />
        <CfgAction @click="fillRow(item)">填满</CfgAction>
      </div>
    </div>
    <p v-if="allocError" class="cfg-field__error">{{ allocError }}</p>
  </AppDrawer>

  <AppDrawer
    :open="detailOpen"
    :title="isReceipt ? '收款单详情' : '付款单详情'"
    :width="640"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="fin-detail">
      <div class="fin-detail__row"><span>单号</span><strong>{{ detail.docNo }}</strong></div>
      <div class="fin-detail__row"><span>{{ partnerLabel }}</span><strong>{{ detail.partnerName || '—' }}</strong></div>
      <div class="fin-detail__row"><span>日期 / 方式</span><strong>{{ formatDate(detail.docDate) }} · {{ detail.methodLabel }}</strong></div>
      <div class="fin-detail__row"><span>金额</span><strong>{{ formatMoney(detail.amount) }}</strong></div>
      <div class="fin-detail__row"><span>已核销</span><strong>{{ formatMoney(detail.allocatedAmount) }}</strong></div>
      <div class="fin-detail__row"><span>未核销</span><strong>{{ formatMoney(detail.balance) }}</strong></div>
      <div class="fin-detail__row"><span>状态</span><strong>{{ detail.statusLabel }}</strong></div>
      <div v-if="detail.bankRef" class="fin-detail__row"><span>银行流水</span><strong>{{ detail.bankRef }}</strong></div>
      <div v-if="detail.remark" class="fin-detail__row"><span>备注</span><strong>{{ detail.remark }}</strong></div>
    </div>
    <div class="fin-section-title">核销明细</div>
    <div v-if="detailLoading" class="fin-note">加载中…</div>
    <div v-else-if="!detail?.allocations?.length" class="fin-note">尚未核销任何单据</div>
    <div v-else class="fin-detail">
      <div v-for="item in detail.allocations" :key="item.invoiceId" class="fin-detail__row">
        <span>{{ item.invoiceNo }} · {{ formatDate(item.allocatedAt) }}</span>
        <strong>{{ formatMoney(item.amount) }}</strong>
      </div>
    </div>
  </AppDrawer>
</template>
