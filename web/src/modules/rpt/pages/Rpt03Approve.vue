<script setup lang="ts">
/**
 * RPT-03 报工审批（审批工作台）。
 *
 * 与 RPT-01 报工列表的分工：这里是「待办队列」视角 —— 默认只看待审批，
 * 支持逐条通过 / 填写原因驳回，以及勾选后批量通过（后端
 * `POST /work-reports/batch-approve` 会逐条返回失败原因，页面原样展示）。
 *
 * 注意后端规则：审批通过后该报工才计入产量与工资（`isCounted`），
 * 驳回不会回退产量，只标记为不计入；如果要回退已生效的产量必须走 RPT-04 冲销。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import { useAppStore } from '@/app/store'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { formatDateTime } from '@/services/sysApi'
import { formatMoney, formatQty } from '@/services/workOrderApi'
import { workReportsApi } from '@/services/workReportApi'
import type { WorkReport } from '@/services/workReportApi'
import type { StatusTone, TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '@/modules/wo/components/WoKpi.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/wo/wo.css'

const store = useAppStore()

const APPROVE_LABELS: Record<string, string> = {
  NONE: '免审',
  PENDING: '待审批',
  APPROVED: '已通过',
  REJECTED: '已驳回',
  REVERSED: '已冲销',
}

const APPROVE_TONES: Record<string, StatusTone> = {
  NONE: 'neutral',
  PENDING: 'warning',
  APPROVED: 'done',
  REJECTED: 'delay',
  REVERSED: 'idle',
}

type QueueTab = 'PENDING' | 'APPROVED' | 'REJECTED'

const TABS: { value: QueueTab; label: string }[] = [
  { value: 'PENDING', label: '待审批' },
  { value: 'APPROVED', label: '已通过' },
  { value: 'REJECTED', label: '已驳回' },
]

const tab = ref<QueueTab>('PENDING')
const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)
const selected = ref<Array<string | number>>([])
const filters = reactive({
  keyword: '',
  createdFrom: '',
  createdTo: '',
})

const list = useAsyncData(
  () =>
    workReportsApi.list({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      approveStatus: tab.value,
      createdAtStart: filters.createdFrom || undefined,
      createdAtEnd: filters.createdTo || undefined,
    }),
  { list: [] as WorkReport[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(
  async () => {
    const [pending, approved, rejected] = await Promise.all([
      workReportsApi.list({ approveStatus: 'PENDING', pageSize: 1 }),
      workReportsApi.list({ approveStatus: 'APPROVED', pageSize: 1 }),
      workReportsApi.list({ approveStatus: 'REJECTED', pageSize: 1 }),
    ])
    return { pending: pending.total, approved: approved.total, rejected: rejected.total }
  },
  { pending: 0, approved: 0, rejected: 0 },
)

const rows = computed(() => list.data.value.list)
const pageWage = computed(() =>
  rows.value.reduce((sum, row) => sum + Number(row.wageAmount ?? 0), 0),
)
const pageGood = computed(() =>
  rows.value.reduce((sum, row) => sum + Number(row.goodQty ?? 0), 0),
)
const total = computed(() => counts.data.value.pending + counts.data.value.approved + counts.data.value.rejected)
const doneRate = computed(() =>
  total.value ? Math.round(((total.value - counts.data.value.pending) / total.value) * 100) : 100,
)

const selectedPending = computed(() =>
  rows.value
    .filter((row) => selected.value.map(String).includes(String(row.id)))
    .filter((row) => row.approveStatus === 'PENDING')
    .map((row) => row.id),
)

const columns: TableColumn[] = [
  { key: 'reportNo', title: '报工单号 / 工单', minWidth: 210 },
  { key: 'processName', title: '工序', width: 120 },
  { key: 'reporterName', title: '报工人', width: 100 },
  { key: 'goodQty', title: '合格 / 不良', width: 130, align: 'right' },
  { key: 'durationMin', title: '工时(分)', width: 96, align: 'right' },
  { key: 'wageAmount', title: '计件工资', width: 110, align: 'right' },
  { key: 'approveStatus', title: '审批状态', width: 100 },
  { key: 'createdAt', title: '提交时间', width: 160 },
  { key: 'ops', title: '操作', width: 210, fixed: 'right' },
]

async function reload(): Promise<void> {
  await Promise.all([list.reload(), counts.reload()])
}

function switchTab(next: QueueTab): void {
  if (tab.value === next) return
  tab.value = next
  page.value = 1
  selected.value = []
  void list.reload()
}

function search(): void {
  page.value = 1
  selected.value = []
  void list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.createdFrom = ''
  filters.createdTo = ''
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

/* ------------------------------------------------------------------ 通过 / 驳回 */
async function approve(row: WorkReport): Promise<void> {
  acting.value = row.id
  try {
    await workReportsApi.approve(row.id, {})
    store.notify(`${row.reportNo} 审批通过`, 'success')
    if (detail.value?.id === row.id) detail.value = await workReportsApi.detail(row.id)
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const rejectOpen = ref(false)
const rejectReason = ref('')
const rejectTarget = ref<WorkReport | null>(null)

function openReject(row: WorkReport): void {
  rejectTarget.value = row
  rejectReason.value = ''
  rejectOpen.value = true
}

async function submitReject(): Promise<void> {
  const row = rejectTarget.value
  if (!row) return
  if (!rejectReason.value.trim()) {
    store.notify('驳回原因必填', 'warning')
    return
  }
  acting.value = row.id
  try {
    await workReportsApi.reject(row.id, { reason: rejectReason.value.trim() })
    rejectOpen.value = false
    if (detail.value?.id === row.id) detail.value = await workReportsApi.detail(row.id)
    store.notify(`${row.reportNo} 已驳回`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

/* ------------------------------------------------------------------ 批量通过 */
const batchOpen = ref(false)
const batchBusy = ref(false)
const batchRemark = ref('')
const batchFailed = ref<{ id: number; message: string }[]>([])

function openBatch(): void {
  if (!selectedPending.value.length) {
    store.notify('请先勾选待审批的报工记录', 'warning')
    return
  }
  batchRemark.value = ''
  batchFailed.value = []
  batchOpen.value = true
}

async function submitBatch(): Promise<void> {
  const ids = [...selectedPending.value]
  if (!ids.length) return
  batchBusy.value = true
  try {
    const result = await workReportsApi.batchApprove({
      ids,
      remark: batchRemark.value.trim() || undefined,
    })
    batchFailed.value = (result.failed ?? []).map((item) => ({
      id: item.id,
      message: item.message || `错误码 ${item.code}`,
    }))
    if (batchFailed.value.length) {
      store.notify(`批量通过：成功 ${result.success} 条，失败 ${batchFailed.value.length} 条`, 'warning')
    } else {
      batchOpen.value = false
      store.notify(`批量通过 ${result.success} 条`, 'success')
      selected.value = []
    }
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    batchBusy.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detail = ref<WorkReport | null>(null)
const detailLoading = ref(false)

async function openDetail(row: Record<string, unknown>): Promise<void> {
  const id = Number(row.id)
  if (!Number.isFinite(id) || id <= 0) return
  detail.value = null
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = await workReportsApi.detail(id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    detailOpen.value = false
  } finally {
    detailLoading.value = false
  }
}

function auditText(log: Record<string, unknown>): string {
  const action = String(log.action ?? '操作')
  const from = log.fromStatus ? String(log.fromStatus) : ''
  const to = log.toStatus ? String(log.toStatus) : ''
  if (!from && !to) return action
  return `${action}：${APPROVE_LABELS[from] ?? (from || '—')} → ${APPROVE_LABELS[to] ?? (to || '—')}`
}

onMounted(() => {
  void reload()
})
</script>

<template>
  <CfgLayout
    page-id="RPT-03"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    flush
    @retry="reload"
  >
    <template #head>
      <div class="wo-kpi-row">
        <WoKpi label="待审批" :value="counts.data.value.pending" unit="条" tone="warn" />
        <WoKpi label="已通过" :value="counts.data.value.approved" unit="条" tone="done" />
        <WoKpi label="已驳回" :value="counts.data.value.rejected" unit="条" tone="danger" />
        <WoKpi label="处理进度" :value="doneRate" unit="%" tone="brand" />
        <WoKpi label="本页合格数" :value="formatQty(pageGood)" />
        <WoKpi label="本页计件工资" :value="formatMoney(pageWage)" tone="brand" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton
        variant="primary"
        icon="check"
        :disabled="!selectedPending.length"
        @click="openBatch"
      >
        批量通过{{ selectedPending.length ? `（${selectedPending.length}）` : '' }}
      </CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <div class="cfg-seg">
          <button
            v-for="item in TABS"
            :key="item.value"
            type="button"
            class="cfg-seg__item"
            :class="{ 'is-active': tab === item.value }"
            @click="switchTab(item.value)"
          >
            {{ item.label }}
          </button>
        </div>
        <div class="cfg-toolbar">
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="报工单号 / 工单号 / 报工人"
            style="width: 230px"
            @keyup.enter="search"
          />
          <input v-model="filters.createdFrom" class="cfg-input" type="date" style="width: 148px" />
          <span class="cfg-muted">至</span>
          <input v-model="filters.createdTo" class="cfg-input" type="date" style="width: 148px" />
          <CfgButton variant="soft" size="sm" icon="filter" @click="search">查询</CfgButton>
          <CfgButton variant="ghost" size="sm" icon="reset" @click="resetFilters">重置</CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body">
        <div class="rpt-hint">
          <span>通过后计入产量与工资；驳回只标记不计入，已生效的产量回退请走「报工冲销」。</span>
          <span v-if="selected.length" class="rpt-hint__sel">
            已选 {{ selected.length }} 条，其中可审批 {{ selectedPending.length }} 条
          </span>
        </div>

        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          selectable
          v-model:selected-keys="selected"
          :loading="list.loading.value"
          :empty="{ type: 'filtered', title: '当前队列没有记录', description: '切换上方标签或调整筛选条件' }"
          @row-click="openDetail"
        >
          <template #cell-reportNo="{ row }">
            <div class="rpt-cell-main">{{ row.reportNo }}</div>
            <div class="rpt-cell-sub">
              {{ row.woNo ?? '—' }}
              <span v-if="row.sourceLabel" class="rpt-chip">{{ row.sourceLabel }}</span>
            </div>
          </template>
          <template #cell-processName="{ row }">
            {{ row.processName ?? '—' }}
          </template>
          <template #cell-reporterName="{ row }">
            {{ row.reporterName ?? '—' }}
          </template>
          <template #cell-goodQty="{ row }">
            <div class="rpt-cell-main">{{ formatQty(row.goodQty) }}</div>
            <div class="rpt-cell-sub">
              不良 {{ formatQty(row.defectQty) }}
            </div>
          </template>
          <template #cell-durationMin="{ row }">
            <span class="cfg-muted">{{ row.durationMin ?? '—' }}</span>
          </template>
          <template #cell-wageAmount="{ row }">
            <span class="cfg-mono">{{ formatMoney(row.wageAmount) }}</span>
            <span v-if="Number(row.priceMissing)" class="rpt-warn-dot" title="未匹配到计件单价">!</span>
          </template>
          <template #cell-approveStatus="{ row }">
            <AppTag :tone="APPROVE_TONES[row.approveStatus ?? 'NONE'] ?? 'neutral'">
              {{ row.approveStatusLabel || APPROVE_LABELS[row.approveStatus ?? ''] || row.approveStatus }}
            </AppTag>
          </template>
          <template #cell-createdAt="{ row }">
            <span class="cfg-muted">{{ row.createdAt ? formatDateTime(row.createdAt) : '—' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <template v-if="row.approveStatus === 'PENDING'">
                <CfgButton
                  size="sm"
                  variant="primary"
                  icon="check"
                  :loading="acting === row.id"
                  @click.stop="approve(row)"
                >
                  通过
                </CfgButton>
                <CfgButton size="sm" variant="soft" icon="close" @click.stop="openReject(row)">
                  驳回
                </CfgButton>
              </template>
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

    <!-- 批量通过 -->
    <AppModal
      :open="batchOpen"
      title="批量审批通过"
      :width="560"
      :loading="batchBusy"
      confirm-text="确认通过"
      @close="batchOpen = false"
      @confirm="submitBatch"
    >
      <div class="cfg-stack">
        <div class="rpt-brief">
          将对 {{ selectedPending.length }} 条报工执行「审批通过」，通过后立即计入产量与工资。
        </div>
        <CfgField label="审批备注" hint="会写入审批留痕，可留空">
          <input v-model="batchRemark" class="cfg-input" placeholder="例如：班组长复核无误" />
        </CfgField>
        <div v-if="batchFailed.length" class="rpt-failed">
          <div class="rpt-failed__title">以下 {{ batchFailed.length }} 条未通过：</div>
          <ul>
            <li v-for="item in batchFailed" :key="item.id">#{{ item.id }} —— {{ item.message }}</li>
          </ul>
        </div>
      </div>
    </AppModal>

    <!-- 驳回 -->
    <AppModal
      :open="rejectOpen"
      title="驳回报工"
      :width="480"
      :loading="!!acting"
      confirm-text="确认驳回"
      @close="rejectOpen = false"
      @confirm="submitReject"
    >
      <div class="cfg-stack">
        <div class="rpt-brief">
          {{ rejectTarget?.reportNo }} · {{ rejectTarget?.processName ?? '—' }} ·
          合格 {{ formatQty(rejectTarget?.goodQty) }}
        </div>
        <CfgField label="驳回原因" required>
          <textarea v-model="rejectReason" class="cfg-input" rows="3" placeholder="例如：数量与实物不符，请核对后重报" />
        </CfgField>
      </div>
    </AppModal>

    <!-- 详情 -->
    <AppDrawer :open="detailOpen" title="报工详情" :width="640" @close="detailOpen = false">
      <div v-if="detailLoading" class="cfg-muted">加载中…</div>
      <div v-else-if="detail" class="cfg-stack">
        <div class="rpt-detail-head">
          <div>
            <div class="rpt-detail-no">{{ detail.reportNo }}</div>
            <div class="rpt-cell-sub">{{ detail.woNo ?? '—' }} · {{ detail.processName ?? '—' }}</div>
          </div>
          <AppTag :tone="APPROVE_TONES[detail.approveStatus ?? 'NONE'] ?? 'neutral'">
            {{ detail.approveStatusLabel || APPROVE_LABELS[detail.approveStatus ?? ''] || detail.approveStatus }}
          </AppTag>
        </div>

        <div class="rpt-kv">
          <div><span>报工人</span><b>{{ detail.reporterName ?? '—' }}</b></div>
          <div><span>班组</span><b>{{ detail.teamName ?? '—' }}</b></div>
          <div><span>合格数</span><b>{{ formatQty(detail.goodQty) }}</b></div>
          <div><span>不良数</span><b>{{ formatQty(detail.defectQty) }}</b></div>
          <div><span>工时(分)</span><b>{{ detail.durationMin ?? '—' }}</b></div>
          <div><span>计件工资</span><b>{{ formatMoney(detail.wageAmount) }}</b></div>
          <div><span>单价</span><b>{{ detail.unitPrice ?? '—' }}</b></div>
          <div><span>是否计入</span><b>{{ detail.counted ? '已计入' : '未计入' }}</b></div>
          <div><span>归属日期</span><b>{{ detail.reportDate ?? '—' }}</b></div>
          <div><span>来源</span><b>{{ detail.sourceLabel ?? '—' }}</b></div>
          <div><span>审批人</span><b>{{ detail.approverName ?? '—' }}</b></div>
          <div><span>审批时间</span><b>{{ detail.approvedAt ? formatDateTime(detail.approvedAt) : '—' }}</b></div>
        </div>

        <CfgField v-if="detail.rejectReason" label="驳回原因">
          <div class="rpt-text rpt-text--warn">{{ detail.rejectReason }}</div>
        </CfgField>
        <CfgField v-if="detail.remark" label="报工备注">
          <div class="rpt-text">{{ detail.remark }}</div>
        </CfgField>

        <div v-if="detail.defects?.length" class="cfg-stack">
          <div class="rpt-section-title">不良明细</div>
          <div v-for="(item, index) in detail.defects" :key="index" class="rpt-line">
            <span>{{ (item as Record<string, unknown>).defectItemName ?? (item as Record<string, unknown>).defectName ?? '不良项' }}</span>
            <b>{{ formatQty((item as Record<string, unknown>).qty) }}</b>
          </div>
        </div>

        <div class="cfg-stack">
          <div class="rpt-section-title">审批留痕</div>
          <div v-if="!detail.auditLogs?.length" class="cfg-muted">暂无记录</div>
          <div v-for="(log, index) in detail.auditLogs" :key="index" class="rpt-log">
            <span class="rpt-log__main">{{ auditText(log as Record<string, unknown>) }}</span>
            <span class="rpt-log__time">{{ formatDateTime((log as Record<string, unknown>).createdAt) }}</span>
            <span v-if="(log as Record<string, unknown>).reason" class="rpt-log__reason">
              {{ (log as Record<string, unknown>).reason }}
            </span>
          </div>
        </div>

        <div v-if="detail.approveStatus === 'PENDING'" class="rpt-detail-ops">
          <CfgButton variant="primary" icon="check" :loading="acting === detail.id" @click="approve(detail)">
            通过
          </CfgButton>
          <CfgButton variant="soft" icon="close" @click="openReject(detail)">驳回</CfgButton>
        </div>
      </div>
    </AppDrawer>
  </CfgLayout>
</template>

<style scoped>
.cfg-seg {
  display: inline-flex;
  padding: 2px;
  background: var(--fill-2);
  border-radius: var(--r-sm);
  gap: 2px;
}
.cfg-seg__item {
  padding: 4px 14px;
  border: 0;
  border-radius: calc(var(--r-sm) - 2px);
  background: transparent;
  font-size: var(--fs-12);
  color: var(--text-3);
  cursor: pointer;
}
.cfg-seg__item.is-active {
  background: var(--surface);
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: var(--shadow-sm);
}
.rpt-hint {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  margin-bottom: var(--sp-2);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-12);
  color: var(--text-3);
}
.rpt-hint__sel { color: var(--brand-ink); font-weight: 600; }
.rpt-cell-main { font-weight: 600; }
.rpt-cell-sub { font-size: var(--fs-12); color: var(--text-3); }
.rpt-chip {
  margin-left: var(--sp-2);
  padding: 0 5px;
  font-size: var(--fs-10);
  background: var(--fill-2);
  border-radius: var(--r-xs);
}
.rpt-warn-dot {
  margin-left: 4px;
  padding: 0 4px;
  font-size: var(--fs-10);
  color: #fff;
  background: var(--warn);
  border-radius: 50%;
}
.rpt-pager { display: flex; justify-content: flex-end; padding: var(--sp-3) 0; }
.rpt-brief {
  padding: var(--sp-2) var(--sp-3);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
}
.rpt-failed {
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--danger);
  border-radius: var(--r-sm);
  font-size: var(--fs-12);
  color: var(--danger);
}
.rpt-failed__title { font-weight: 600; margin-bottom: 4px; }
.rpt-failed ul { margin: 0; padding-left: 1.1em; }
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
.rpt-section-title { font-size: var(--fs-13); font-weight: 600; color: var(--text-2); }
.rpt-line {
  display: flex;
  justify-content: space-between;
  padding: 4px var(--sp-2);
  font-size: var(--fs-13);
  border-bottom: 1px dashed var(--line);
}
.rpt-log {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px var(--sp-2);
  font-size: var(--fs-12);
  border-bottom: 1px dashed var(--line);
}
.rpt-log__main { color: var(--text-2); }
.rpt-log__time { margin-left: auto; color: var(--text-3); }
.rpt-log__reason { flex-basis: 100%; color: var(--text-3); }
.rpt-detail-ops { display: flex; gap: var(--sp-2); }
</style>
