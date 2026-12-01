<script setup lang="ts">
/**
 * RPT-04 报工冲销。
 *
 * 冲销 = 把一条已生效（或待审/已驳回）的报工作废，后端会：
 * 1. 把原单标记为 `REVERSED`（`approveStatus`），`isCounted` 归零、产量累计回退；
 * 2. 生成一张数量与工资为负的镜像报工单（`isReverse = 1`）留痕，工资合计自然抵消。
 *
 * 因此「已冲销」的原单与负数镜像单都只读，不能再次冲销（后端会返回 40013）。
 * 冲销原因必填，会写入双向单据的审批留痕。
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

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)
const filters = reactive({
  keyword: '',
  reverseState: '' as '' | '0' | '1',
  approveStatus: '',
  createdFrom: '',
  createdTo: '',
})

const list = useAsyncData(
  () =>
    workReportsApi.list({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      approveStatus: filters.approveStatus || undefined,
      isReverse: filters.reverseState === '' ? undefined : Number(filters.reverseState),
      createdAtStart: filters.createdFrom || undefined,
      createdAtEnd: filters.createdTo || undefined,
    }),
  { list: [] as WorkReport[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(
  async () => {
    const [live, reversed] = await Promise.all([
      workReportsApi.list({ isReverse: 0, pageSize: 1 }),
      workReportsApi.list({ isReverse: 1, pageSize: 1 }),
    ])
    return { live: live.total, reversed: reversed.total }
  },
  { live: 0, reversed: 0 },
)

const rows = computed(() => list.data.value.list)
const pageWage = computed(() =>
  rows.value.reduce((sum, row) => sum + Number(row.wageAmount ?? 0), 0),
)
const reversibleOnPage = computed(() => rows.value.filter((row) => canReverse(row)).length)

const columns: TableColumn[] = [
  { key: 'reportNo', title: '报工单号 / 工单', minWidth: 210 },
  { key: 'processName', title: '工序', width: 120 },
  { key: 'reporterName', title: '报工人', width: 100 },
  { key: 'goodQty', title: '合格 / 不良', width: 130, align: 'right' },
  { key: 'wageAmount', title: '计件工资', width: 110, align: 'right' },
  { key: 'approveStatus', title: '审批状态', width: 104 },
  { key: 'isReverse', title: '冲销标记', width: 104 },
  { key: 'createdAt', title: '创建时间', width: 160 },
  { key: 'ops', title: '操作', width: 180, fixed: 'right' },
]

function canReverse(row: WorkReport): boolean {
  return !Number(row.isReverse) && row.approveStatus !== 'REVERSED'
}

async function reload(): Promise<void> {
  await Promise.all([list.reload(), counts.reload()])
}

function search(): void {
  page.value = 1
  void list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.reverseState = ''
  filters.approveStatus = ''
  filters.createdFrom = ''
  filters.createdTo = ''
  search()
}

function changePage(next: number): void {
  page.value = next
  void list.reload()
}

function changePageSize(next: number): void {
  pageSize.value = next
  page.value = 1
  void list.reload()
}

/* ------------------------------------------------------------------ 冲销 */
const reverseOpen = ref(false)
const reverseReason = ref('')
const reverseTarget = ref<WorkReport | null>(null)

function openReverse(row: WorkReport): void {
  reverseTarget.value = row
  reverseReason.value = ''
  reverseOpen.value = true
}

async function submitReverse(): Promise<void> {
  const row = reverseTarget.value
  if (!row) return
  if (!reverseReason.value.trim()) {
    store.notify('冲销原因必填', 'warning')
    return
  }
  acting.value = row.id
  try {
    await workReportsApi.reverse(row.id, { reason: reverseReason.value.trim() })
    reverseOpen.value = false
    if (detail.value?.id === row.id) detail.value = await workReportsApi.detail(row.id)
    store.notify(`${row.reportNo} 已冲销，产量与工资已回退`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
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
    page-id="RPT-04"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    flush
    @retry="reload"
  >
    <template #head>
      <div class="wo-kpi-row">
        <WoKpi label="未冲销单据" :value="counts.data.value.live" unit="条" tone="brand" />
        <WoKpi label="已冲销镜像" :value="counts.data.value.reversed" unit="条" />
        <WoKpi label="本页可冲销" :value="reversibleOnPage" unit="条" tone="warn" />
        <WoKpi label="本页工资合计" :value="formatMoney(pageWage)" tone="brand" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reload">刷新</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <div class="cfg-toolbar">
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="报工单号 / 工单号 / 报工人"
            style="width: 230px"
            @keyup.enter="search"
          />
          <select v-model="filters.reverseState" class="cfg-select" style="width: 130px" @change="search">
            <option value="">全部标记</option>
            <option value="0">未冲销</option>
            <option value="1">已冲销镜像</option>
          </select>
          <select v-model="filters.approveStatus" class="cfg-select" style="width: 130px" @change="search">
            <option value="">全部状态</option>
            <option v-for="(label, code) in APPROVE_LABELS" :key="code" :value="code">{{ label }}</option>
          </select>
          <input v-model="filters.createdFrom" class="cfg-input" type="date" style="width: 148px" />
          <span class="cfg-muted">至</span>
          <input v-model="filters.createdTo" class="cfg-input" type="date" style="width: 148px" />
          <CfgButton variant="soft" size="sm" icon="filter" @click="search">查询</CfgButton>
          <CfgButton variant="ghost" size="sm" icon="reset" @click="resetFilters">重置</CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body">
        <div class="rpt-hint">
          冲销会回退已计入的产量并生成一张等额负数报工单，原单与镜像单都不可再次冲销。
        </div>

        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="list.loading.value"
          :empty="{ type: 'default', title: '没有符合条件的报工记录', description: '调整筛选条件后重试' }"
          @row-click="openDetail"
        >
          <template #cell-reportNo="{ row }">
            <div class="rpt-cell-main">
              {{ row.reportNo }}
              <span v-if="Number(row.isReverse)" class="rpt-badge rpt-badge--warn">负数镜像</span>
            </div>
            <div class="rpt-cell-sub">{{ row.woNo ?? '—' }}</div>
          </template>
          <template #cell-processName="{ row }">{{ row.processName ?? '—' }}</template>
          <template #cell-reporterName="{ row }">{{ row.reporterName ?? '—' }}</template>
          <template #cell-goodQty="{ row }">
            <div class="rpt-cell-main" :class="Number(row.goodQty) < 0 ? 'rpt-neg' : ''">
              {{ formatQty(row.goodQty) }}
            </div>
            <div class="rpt-cell-sub">不良 {{ formatQty(row.defectQty) }}</div>
          </template>
          <template #cell-wageAmount="{ row }">
            <span class="cfg-mono" :class="Number(row.wageAmount) < 0 ? 'rpt-neg' : ''">
              {{ formatMoney(row.wageAmount) }}
            </span>
          </template>
          <template #cell-approveStatus="{ row }">
            <AppTag :tone="APPROVE_TONES[row.approveStatus ?? 'NONE'] ?? 'neutral'">
              {{ row.approveStatusLabel || APPROVE_LABELS[row.approveStatus ?? ''] || row.approveStatus }}
            </AppTag>
          </template>
          <template #cell-isReverse="{ row }">
            <AppTag v-if="Number(row.isReverse)" tone="warning">镜像单</AppTag>
            <span v-else class="cfg-muted">原单</span>
          </template>
          <template #cell-createdAt="{ row }">
            <span class="cfg-muted">{{ row.createdAt ? formatDateTime(row.createdAt) : '—' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgButton
                v-if="canReverse(row)"
                size="sm"
                variant="danger"
                icon="power"
                :loading="acting === row.id"
                @click.stop="openReverse(row)"
              >
                冲销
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

    <!-- 冲销确认 -->
    <AppModal
      :open="reverseOpen"
      title="确认冲销报工"
      :width="560"
      :loading="!!acting"
      confirm-text="确认冲销"
      confirm-variant="danger"
      @close="reverseOpen = false"
      @confirm="submitReverse"
    >
      <div class="cfg-stack">
        <div class="rpt-brief">
          {{ reverseTarget?.reportNo }} · {{ reverseTarget?.processName ?? '—' }} ·
          合格 {{ formatQty(reverseTarget?.goodQty) }} · 工资 {{ formatMoney(reverseTarget?.wageAmount) }}
        </div>
        <ul class="rpt-warn-list">
          <li>产量累计会立即回退 {{ formatQty(reverseTarget?.goodQty) }}。</li>
          <li>将生成一张等额负数报工单用于留痕，工资合计随之抵消。</li>
          <li>冲销不可撤销，如需重报请重新创建报工。</li>
        </ul>
        <CfgField label="冲销原因" required>
          <textarea v-model="reverseReason" class="cfg-input" rows="3" placeholder="例如：重复报工，需作废重新录入" />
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
          <div><span>计件工资</span><b>{{ formatMoney(detail.wageAmount) }}</b></div>
          <div><span>是否计入</span><b>{{ detail.counted ? '已计入' : '未计入' }}</b></div>
          <div><span>冲销标记</span><b>{{ Number(detail.isReverse) ? '负数镜像单' : '原单' }}</b></div>
          <div><span>归属日期</span><b>{{ detail.reportDate ?? '—' }}</b></div>
          <div><span>审批人</span><b>{{ detail.approverName ?? '—' }}</b></div>
          <div><span>审批时间</span><b>{{ detail.approvedAt ? formatDateTime(detail.approvedAt) : '—' }}</b></div>
        </div>

        <CfgField v-if="detail.remark" label="备注">
          <div class="rpt-text">{{ detail.remark }}</div>
        </CfgField>

        <div class="cfg-stack">
          <div class="rpt-section-title">流转留痕</div>
          <div v-if="!detail.auditLogs?.length" class="cfg-muted">暂无记录</div>
          <div v-for="(log, index) in detail.auditLogs" :key="index" class="rpt-log">
            <span class="rpt-log__main">{{ auditText(log as Record<string, unknown>) }}</span>
            <span class="rpt-log__time">{{ formatDateTime((log as Record<string, unknown>).createdAt) }}</span>
            <span v-if="(log as Record<string, unknown>).reason" class="rpt-log__reason">
              {{ (log as Record<string, unknown>).reason }}
            </span>
          </div>
        </div>

        <div v-if="canReverse(detail)" class="rpt-detail-ops">
          <CfgButton variant="danger" icon="power" @click="openReverse(detail)">冲销此报工</CfgButton>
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
.rpt-neg { color: var(--danger); }
.rpt-badge {
  margin-left: 6px;
  padding: 0 5px;
  font-size: var(--fs-10);
  border-radius: var(--r-xs);
  font-weight: 500;
}
.rpt-badge--warn { color: #fff; background: var(--warn); }
.rpt-pager { display: flex; justify-content: flex-end; padding: var(--sp-3) 0; }
.rpt-brief {
  padding: var(--sp-2) var(--sp-3);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
}
.rpt-warn-list {
  margin: 0;
  padding-left: 1.2em;
  font-size: var(--fs-12);
  line-height: 1.7;
  color: var(--danger);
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
.rpt-section-title { font-size: var(--fs-13); font-weight: 600; color: var(--text-2); }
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
