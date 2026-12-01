<script setup lang="ts">
/**
 * RPT-05 工资调整单。
 *
 * 调整单是绩效之外的人工加减项：金额正数进加项、负数进扣项，
 * 已批准的调整单会在工资核算时并入当月（后端 `approved_sum` 按正负分桶）。
 *
 * 必须尊重的后端规则：
 * - 工资期间 `LOCKED` 时不能新建（`PERIOD_LOCKED`），页面把已锁定月份置灰；
 * - 调整金额不能为 0（`QTY_RULE`）；
 * - 驳回原因必填；
 * - 已批准的调整单不允许删除。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import { useAppStore } from '@/app/store'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { formatDateTime } from '@/services/sysApi'
import { formatMoney } from '@/services/workOrderApi'
import {
  ADJUSTMENT_EVENTS,
  ADJUSTMENT_EVENT_LABEL,
  ADJUSTMENT_STATUS_LABEL,
  ADJUST_TYPES,
  ADJUST_TYPE_LABEL,
  wageApi,
} from '@/services/wageApi'
import type {
  AdjustmentEvent,
  AdjustmentStatus,
  EmployeeOption,
  WageAdjustmentRow,
  WagePeriod,
} from '@/services/wageApi'
import type { StatusTone, TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '@/modules/wo/components/WoKpi.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/wo/wo.css'

const store = useAppStore()

const STATUS_TONES: Record<string, StatusTone> = {
  DRAFT: 'idle',
  PENDING: 'warning',
  APPROVED: 'done',
  REJECTED: 'delay',
}

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)
const selected = ref<Array<string | number>>([])
const filters = reactive({
  keyword: '',
  approvalStatus: '' as AdjustmentStatus | '',
  employeeId: 0,
  periodMonth: '',
  adjustType: '',
})

const list = useAsyncData(
  () =>
    wageApi.adjustments({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      approvalStatus: filters.approvalStatus,
      employeeId: filters.employeeId || undefined,
      periodMonth: filters.periodMonth || undefined,
      adjustType: filters.adjustType || undefined,
    }),
  { list: [] as WageAdjustmentRow[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(
  async () => {
    const [pending, approved] = await Promise.all([
      wageApi.adjustments({ approvalStatus: 'PENDING', pageSize: 1 }),
      wageApi.adjustments({ approvalStatus: 'APPROVED', pageSize: 1 }),
    ])
    return { pending: pending.total, approved: approved.total }
  },
  { pending: 0, approved: 0 },
)

const rows = computed(() => list.data.value.list)
const pageAdd = computed(() =>
  rows.value.reduce((sum, row) => sum + Math.max(Number(row.amount ?? 0), 0), 0),
)
const pageDeduct = computed(() =>
  rows.value.reduce((sum, row) => sum + Math.min(Number(row.amount ?? 0), 0), 0),
)

const selectedPending = computed(() =>
  rows.value
    .filter((row) => selected.value.map(String).includes(String(row.id)))
    .filter((row) => row.approvalStatus === 'PENDING')
    .map((row) => row.id),
)

const columns: TableColumn[] = [
  { key: 'adjustNo', title: '调整单号 / 员工', minWidth: 200 },
  { key: 'periodMonth', title: '工资期间', width: 108 },
  { key: 'adjustType', title: '调整类型', width: 120 },
  { key: 'amount', title: '金额', width: 120, align: 'right' },
  { key: 'reason', title: '事由', minWidth: 180 },
  { key: 'approvalStatus', title: '状态', width: 100 },
  { key: 'createdAt', title: '创建时间', width: 160 },
  { key: 'ops', title: '操作', width: 250, fixed: 'right' },
]

/* ------------------------------------------------------------------ 下拉数据 */
const employees = ref<EmployeeOption[]>([])
const periods = ref<WagePeriod[]>([])
const periodOptions = computed(() =>
  periods.value
    .slice()
    .sort((a, b) => (a.periodMonth < b.periodMonth ? 1 : -1))
    .map((item) => ({
      value: item.periodMonth,
      label: `${item.periodMonth}${item.status === 'LOCKED' ? '（已锁定）' : ''}`,
      locked: item.status === 'LOCKED',
    })),
)

async function loadRefs(): Promise<void> {
  try {
    const [emps, pers] = await Promise.all([wageApi.employees(), wageApi.periods()])
    employees.value = emps
    periods.value = pers
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function employeeLabel(id: number): string {
  return employees.value.find((item) => item.id === id)?.label ?? `#${id}`
}

async function reload(): Promise<void> {
  await Promise.all([list.reload(), counts.reload()])
}

function search(): void {
  page.value = 1
  selected.value = []
  void list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.approvalStatus = ''
  filters.employeeId = 0
  filters.periodMonth = ''
  filters.adjustType = ''
  search()
}

function changePage(next: number): void {
  page.value = next
  selected.value = []
  void list.reload()
}

function changePageSize(next: number): void {
  pageSize.value = next
  page.value = 1
  selected.value = []
  void list.reload()
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const createSaving = ref(false)
const employeeKeyword = ref('')
const employeeHits = ref<EmployeeOption[]>([])

const createForm = reactive({
  employeeId: 0,
  month: '',
  adjustType: 'BONUS',
  amount: '',
  reason: '',
  secondLevel: false,
})

const currentEmployee = computed(
  () => employeeHits.value.find((item) => item.id === createForm.employeeId) ?? null,
)

function searchEmployees(): void {
  const keyword = employeeKeyword.value.trim().toLowerCase()
  employeeHits.value = keyword
    ? employees.value.filter((item) =>
        `${item.label}${item.code ?? ''}`.toLowerCase().includes(keyword),
      )
    : employees.value
}

function openCreate(): void {
  createForm.employeeId = 0
  createForm.adjustType = 'BONUS'
  createForm.amount = ''
  createForm.reason = ''
  createForm.secondLevel = false
  const open = periodOptions.value.find((item) => !item.locked)
  createForm.month = open?.value ?? new Date().toISOString().slice(0, 7)
  employeeKeyword.value = ''
  employeeHits.value = employees.value
  createOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!createForm.employeeId) {
    store.notify('请选择调整员工', 'warning')
    return
  }
  if (!createForm.month) {
    store.notify('请选择工资期间', 'warning')
    return
  }
  const amount = Number(createForm.amount)
  if (!Number.isFinite(amount) || amount === 0) {
    store.notify('调整金额不能为 0', 'warning')
    return
  }
  createSaving.value = true
  try {
    const created = await wageApi.createAdjustment({
      employeeId: createForm.employeeId,
      month: createForm.month,
      adjustType: createForm.adjustType,
      amount,
      reason: createForm.reason.trim() || undefined,
      secondLevel: createForm.secondLevel || undefined,
    })
    createOpen.value = false
    store.notify(`调整单 ${created.adjustNo} 已创建（草稿）`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    createSaving.value = false
  }
}

/* ------------------------------------------------------------------ 状态流转 */
async function runEvent(row: WageAdjustmentRow, event: AdjustmentEvent): Promise<void> {
  if (event === 'REJECT') {
    rejectTarget.value = row
    rejectReason.value = ''
    rejectOpen.value = true
    return
  }
  if (event === 'DELETE') {
    deleteTarget.value = row
    deleteOpen.value = true
    return
  }
  acting.value = row.id
  try {
    if (event === 'SUBMIT') await wageApi.submitAdjustment(row.id)
    if (event === 'APPROVE') await wageApi.approveAdjustment(row.id)
    store.notify(`${row.adjustNo} ${ADJUSTMENT_EVENT_LABEL[event]}成功`, 'success')
    if (detailOpen.value) detailOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const rejectOpen = ref(false)
const rejectReason = ref('')
const rejectTarget = ref<WageAdjustmentRow | null>(null)

async function submitReject(): Promise<void> {
  const row = rejectTarget.value
  if (!row) return
  if (!rejectReason.value.trim()) {
    store.notify('驳回原因必填', 'warning')
    return
  }
  acting.value = row.id
  try {
    await wageApi.rejectAdjustment(row.id, rejectReason.value.trim())
    rejectOpen.value = false
    store.notify(`${row.adjustNo} 已驳回`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const deleteOpen = ref(false)
const deleteTarget = ref<WageAdjustmentRow | null>(null)

async function submitDelete(): Promise<void> {
  const row = deleteTarget.value
  if (!row) return
  acting.value = row.id
  try {
    await wageApi.deleteAdjustment(row.id)
    deleteOpen.value = false
    store.notify(`${row.adjustNo} 已删除`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

/* ------------------------------------------------------------------ 批量批准 */
const batchBusy = ref(false)

async function batchApprove(): Promise<void> {
  const ids = [...selectedPending.value]
  if (!ids.length) {
    store.notify('请先勾选待审批的调整单', 'warning')
    return
  }
  batchBusy.value = true
  try {
    const result = await wageApi.batchApprove(ids)
    const failed = result.failed?.length ?? 0
    store.notify(
      failed ? `批量批准：成功 ${result.success} 条，失败 ${failed} 条` : `批量批准 ${result.success} 条`,
      failed ? 'warning' : 'success',
    )
    selected.value = []
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    batchBusy.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detail = ref<WageAdjustmentRow | null>(null)

function openDetail(row: Record<string, unknown>): void {
  const id = Number(row.id)
  const found = rows.value.find((item) => item.id === id)
  if (!found) return
  detail.value = found
  detailOpen.value = true
}

function eventsOf(row: WageAdjustmentRow | null): AdjustmentEvent[] {
  if (!row) return []
  return ADJUSTMENT_EVENTS[row.approvalStatus] ?? []
}

/** 表格 slot 传入的 row 是宽松类型，索引前先收窄成 AdjustmentStatus */
function statusLabel(row: Record<string, unknown>): string {
  const code = String(row.approvalStatus ?? '')
  return ADJUSTMENT_STATUS_LABEL[code as AdjustmentStatus] ?? (code || '—')
}

function amountClass(value: number | string): string {
  return Number(value) < 0 ? 'rpt-neg' : 'rpt-pos'
}

onMounted(() => {
  void loadRefs()
  void reload()
})
</script>

<template>
  <CfgLayout
    page-id="RPT-05"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    flush
    @retry="reload"
  >
    <template #head>
      <div class="wo-kpi-row">
        <WoKpi label="待审批" :value="counts.data.value.pending" unit="条" tone="warn" />
        <WoKpi label="已批准" :value="counts.data.value.approved" unit="条" tone="done" />
        <WoKpi label="本页加项" :value="formatMoney(pageAdd)" tone="brand" />
        <WoKpi label="本页扣项" :value="formatMoney(pageDeduct)" tone="danger" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton
        variant="soft"
        icon="check"
        :disabled="!selectedPending.length"
        :loading="batchBusy"
        @click="batchApprove"
      >
        批量批准{{ selectedPending.length ? `（${selectedPending.length}）` : '' }}
      </CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建调整单</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <div class="cfg-toolbar">
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="调整单号 / 员工 / 事由"
            style="width: 220px"
            @keyup.enter="search"
          />
          <select v-model="filters.approvalStatus" class="cfg-select" style="width: 120px" @change="search">
            <option value="">全部状态</option>
            <option v-for="(label, code) in ADJUSTMENT_STATUS_LABEL" :key="code" :value="code">{{ label }}</option>
          </select>
          <select v-model.number="filters.employeeId" class="cfg-select" style="width: 160px" @change="search">
            <option :value="0">全部员工</option>
            <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
          <select v-model="filters.periodMonth" class="cfg-select" style="width: 140px" @change="search">
            <option value="">全部期间</option>
            <option v-for="item in periodOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
          <select v-model="filters.adjustType" class="cfg-select" style="width: 130px" @change="search">
            <option value="">全部类型</option>
            <option v-for="item in ADJUST_TYPES" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
          <CfgButton variant="soft" size="sm" icon="filter" @click="search">查询</CfgButton>
          <CfgButton variant="ghost" size="sm" icon="reset" @click="resetFilters">重置</CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body">
        <div class="rpt-hint">
          金额正数进加项、负数进扣项；已批准即并入当月工资核算，已锁定的工资期间不能新建调整单。
        </div>

        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          selectable
          v-model:selected-keys="selected"
          :loading="list.loading.value"
          :empty="{ type: 'default', title: '还没有工资调整单', description: '奖励、扣款、质量奖惩都可以在这里登记' }"
          @row-click="openDetail"
        >
          <template #cell-adjustNo="{ row }">
            <div class="rpt-cell-main">{{ row.adjustNo }}</div>
            <div class="rpt-cell-sub">{{ row.employeeName ?? employeeLabel(row.employeeId) }}</div>
          </template>
          <template #cell-periodMonth="{ row }">
            <span class="cfg-mono">{{ row.periodMonth }}</span>
          </template>
          <template #cell-adjustType="{ row }">
            {{ ADJUST_TYPE_LABEL[row.adjustType] ?? row.adjustType }}
            <span v-if="Number(row.secondLevel)" class="rpt-badge">二级审批</span>
          </template>
          <template #cell-amount="{ row }">
            <span class="cfg-mono" :class="amountClass(row.amount)">{{ formatMoney(row.amount) }}</span>
          </template>
          <template #cell-reason="{ row }">
            <span :class="row.reason ? '' : 'cfg-muted'">{{ row.reason ?? '—' }}</span>
          </template>
          <template #cell-approvalStatus="{ row }">
            <AppTag :tone="STATUS_TONES[row.approvalStatus] ?? 'neutral'">
              {{ statusLabel(row) }}
            </AppTag>
          </template>
          <template #cell-createdAt="{ row }">
            <span class="cfg-muted">{{ row.createdAt ? formatDateTime(row.createdAt) : '—' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgButton
                v-for="event in eventsOf(row)"
                :key="event"
                size="sm"
                :variant="event === 'APPROVE' ? 'primary' : event === 'REJECT' || event === 'DELETE' ? 'soft' : 'ghost'"
                :loading="acting === row.id"
                @click.stop="runEvent(row, event)"
              >
                {{ ADJUSTMENT_EVENT_LABEL[event] }}
              </CfgButton>
              <CfgButton size="sm" variant="ghost" icon="file" @click.stop="openDetail(row)">
                详情
              </CfgButton>
            </div>
          </template>
        </AppTable>

        <div class="rpt-pager">
          <AppPagination
            :page="page"
            :page-size="pageSize"
            :total="list.data.value.total"
            @update:page="changePage"
            @update:page-size="changePageSize"
          />
        </div>
      </div>
    </div>

    <!-- 新建调整单 -->
    <AppModal
      :open="createOpen"
      title="新建工资调整单"
      :width="720"
      :loading="createSaving"
      confirm-text="保存草稿"
      @close="createOpen = false"
      @confirm="submitCreate"
    >
      <div class="rpt-grid">
        <div class="rpt-grid__full">
          <CfgField label="调整员工" required>
            <input
              v-model="employeeKeyword"
              class="cfg-input"
              placeholder="输入姓名或工号筛选"
              @input="searchEmployees"
            />
          </CfgField>
          <div v-if="employeeHits.length" class="rpt-picker">
            <button
              v-for="item in employeeHits.slice(0, 40)"
              :key="item.id"
              type="button"
              class="rpt-picker__item"
              :class="{ 'is-active': createForm.employeeId === item.id }"
              @click="createForm.employeeId = item.id"
            >
              {{ item.label }}
              <span v-if="item.code" class="rpt-picker__code">{{ item.code }}</span>
            </button>
          </div>
          <div v-else class="cfg-muted">没有匹配的员工</div>
          <div v-if="currentEmployee" class="rpt-picked">已选：{{ currentEmployee.label }}</div>
        </div>

        <CfgField label="工资期间" required hint="已锁定的月份不可选">
          <select v-model="createForm.month" class="cfg-select">
            <option v-for="item in periodOptions" :key="item.value" :value="item.value" :disabled="item.locked">
              {{ item.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="调整类型">
          <select v-model="createForm.adjustType" class="cfg-select">
            <option v-for="item in ADJUST_TYPES" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="调整金额" required hint="正数为加项，负数为扣项">
          <input v-model="createForm.amount" class="cfg-input" type="number" step="0.01" placeholder="例如 200 或 -50" />
        </CfgField>
        <CfgField label="审批层级">
          <label class="rpt-check">
            <input v-model="createForm.secondLevel" type="checkbox" />
            需要二级审批
          </label>
        </CfgField>
        <div class="rpt-grid__full">
          <CfgField label="调整事由">
            <textarea v-model="createForm.reason" class="cfg-input" rows="3" placeholder="例如：本月全勤奖、来料不良扣款" />
          </CfgField>
        </div>
      </div>
    </AppModal>

    <!-- 驳回 -->
    <AppModal
      :open="rejectOpen"
      title="驳回调整单"
      :width="480"
      :loading="!!acting"
      confirm-text="确认驳回"
      @close="rejectOpen = false"
      @confirm="submitReject"
    >
      <div class="cfg-stack">
        <div class="rpt-brief">
          {{ rejectTarget?.adjustNo }} · {{ rejectTarget?.employeeName ?? '—' }} ·
          {{ formatMoney(rejectTarget?.amount) }}
        </div>
        <CfgField label="驳回原因" required>
          <textarea v-model="rejectReason" class="cfg-input" rows="3" placeholder="说明驳回理由，申请人可修改后重新提交" />
        </CfgField>
      </div>
    </AppModal>

    <!-- 删除 -->
    <AppModal
      :open="deleteOpen"
      title="删除调整单"
      :width="480"
      :loading="!!acting"
      confirm-text="确认删除"
      confirm-variant="danger"
      @close="deleteOpen = false"
      @confirm="submitDelete"
    >
      <div class="cfg-stack">
        <div class="rpt-brief">
          {{ deleteTarget?.adjustNo }} · {{ deleteTarget?.employeeName ?? '—' }} ·
          {{ formatMoney(deleteTarget?.amount) }}
        </div>
        <p class="cfg-muted">已批准的调整单不能删除，删除后不可恢复。</p>
      </div>
    </AppModal>

    <!-- 详情 -->
    <AppDrawer :open="detailOpen" title="工资调整单" :width="640" @close="detailOpen = false">
      <div v-if="detail" class="cfg-stack">
        <div class="rpt-detail-head">
          <div>
            <div class="rpt-detail-no">{{ detail.adjustNo }}</div>
            <div class="rpt-cell-sub">{{ detail.employeeName ?? '—' }} · {{ detail.periodMonth }}</div>
          </div>
          <AppTag :tone="STATUS_TONES[detail.approvalStatus] ?? 'neutral'">
            {{ ADJUSTMENT_STATUS_LABEL[detail.approvalStatus] ?? detail.approvalStatus }}
          </AppTag>
        </div>

        <div class="rpt-kv">
          <div><span>调整类型</span><b>{{ ADJUST_TYPE_LABEL[detail.adjustType] ?? detail.adjustType }}</b></div>
          <div><span>调整金额</span><b :class="amountClass(detail.amount)">{{ formatMoney(detail.amount) }}</b></div>
          <div><span>工资期间</span><b>{{ detail.periodMonth }}</b></div>
          <div><span>二级审批</span><b>{{ Number(detail.secondLevel) ? '是' : '否' }}</b></div>
          <div>
            <span>计入工资</span>
            <b>{{ detail.approvalStatus === 'APPROVED' ? '已并入当月核算' : '待批准后计入' }}</b>
          </div>
          <div><span>审批时间</span><b>{{ detail.approvedAt ? formatDateTime(detail.approvedAt) : '—' }}</b></div>
          <div><span>创建时间</span><b>{{ detail.createdAt ? formatDateTime(detail.createdAt) : '—' }}</b></div>
          <div><span>更新时间</span><b>{{ detail.updatedAt ? formatDateTime(detail.updatedAt) : '—' }}</b></div>
        </div>

        <CfgField v-if="detail.reason" label="调整事由">
          <div class="rpt-text">{{ detail.reason }}</div>
        </CfgField>
        <CfgField v-if="detail.rejectReason" label="驳回原因">
          <div class="rpt-text rpt-text--warn">{{ detail.rejectReason }}</div>
        </CfgField>

        <div v-if="eventsOf(detail).length" class="rpt-detail-ops">
          <CfgButton
            v-for="event in eventsOf(detail)"
            :key="event"
            :variant="event === 'APPROVE' ? 'primary' : event === 'REJECT' || event === 'DELETE' ? 'soft' : 'ghost'"
            :loading="acting === detail.id"
            @click="runEvent(detail, event)"
          >
            {{ ADJUSTMENT_EVENT_LABEL[event] }}
          </CfgButton>
        </div>
      </div>
    </AppDrawer>
  </CfgLayout>
</template>

<style scoped>
.rpt-hint {
  padding: var(--sp-2) var(--sp-3);
  margin-bottom: var(--sp-2);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-12);
  color: var(--text-3);
}
.rpt-cell-main { font-weight: 600; }
.rpt-cell-sub { font-size: var(--fs-12); color: var(--text-3); }
.rpt-pos { color: var(--success, #F2681F); }
.rpt-neg { color: var(--danger); }
.rpt-badge {
  margin-left: 5px;
  padding: 0 5px;
  font-size: var(--fs-10);
  color: var(--brand-ink);
  background: var(--brand-50);
  border-radius: var(--r-xs);
}
.rpt-pager { display: flex; justify-content: flex-end; padding: var(--sp-3) 0; }
.rpt-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}
.rpt-grid__full { grid-column: 1 / -1; }
.rpt-picker {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin-top: var(--sp-2);
  max-height: 150px;
  overflow-y: auto;
}
.rpt-picker__item {
  padding: 4px 10px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
  font-size: var(--fs-12);
  color: var(--text-2);
  cursor: pointer;
}
.rpt-picker__item.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-ink);
  font-weight: 600;
}
.rpt-picker__code { margin-left: 5px; color: var(--text-3); font-family: ui-monospace, monospace; }
.rpt-picked { margin-top: var(--sp-2); font-size: var(--fs-12); color: var(--brand-ink); }
.rpt-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-13); }
.rpt-brief {
  padding: var(--sp-2) var(--sp-3);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
}
.rpt-detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--line);
}
.rpt-detail-no { font-size: var(--fs-16); font-weight: 700; }
.rpt-kv {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-2) var(--sp-3);
  font-size: var(--fs-13);
}
.rpt-kv > div { display: flex; flex-direction: column; gap: 2px; }
.rpt-kv span { color: var(--text-3); font-size: var(--fs-12); }
.rpt-text {
  padding: var(--sp-2);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
  white-space: pre-wrap;
}
.rpt-text--warn { color: var(--danger); }
.rpt-detail-ops { display: flex; flex-wrap: wrap; gap: var(--sp-2); }
</style>
