<script setup lang="ts">
/**
 * RPT-01 报工列表
 *
 * 数据源 `/api/v1/work-reports`（`work_report` 表序列化）：
 * - `approveStatus`：PENDING 待审批 / APPROVED 已通过 / REJECTED 已驳回 / NONE 免审；
 * - `counted`（后端计算）= 已计入产量累计，冲销后即为 false；
 * - `wageAmount` 由计价引擎在报工时算好并固化快照，列表不再二次计算。
 *
 * 筛选参数必须用仓储 `SearchSpec` 认识的键名（区间用 `XxxStart`/`XxxEnd`），
 * 早期版本传的是 `dateFrom`/`dateTo`，后端会按契约静默忽略 —— 这里已修正为
 * `createdAtStart`/`createdAtEnd`。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import { useAppStore } from '@/app/store'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useTerm } from '@/composables/useTerm'
import { formatDateTime } from '@/services/sysApi'
import { formatMoney, formatQty } from '@/services/workOrderApi'
import { workReportsApi } from '@/services/workReportApi'
import type { WorkReport } from '@/services/workReportApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '@/modules/wo/components/WoKpi.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/wo/wo.css'

const store = useAppStore()
const term = useTerm()

const APPROVE_LABELS: Record<string, string> = {
  NONE: '免审',
  PENDING: '待审批',
  APPROVED: '已通过',
  REJECTED: '已驳回',
}

const APPROVE_TONES: Record<string, 'neutral' | 'warning' | 'done' | 'delay'> = {
  NONE: 'neutral',
  PENDING: 'warning',
  APPROVED: 'done',
  REJECTED: 'delay',
}

const page = ref(1)
const pageSize = ref(20)
const filters = reactive({
  keyword: '',
  approveStatus: '',
  createdFrom: '',
  createdTo: '',
})
const acting = ref(0)
const selected = ref<Array<string | number>>([])
const scanCode = ref('')
const scanLoading = ref(false)

const list = useAsyncData(
  () =>
    workReportsApi.list({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      approveStatus: filters.approveStatus || undefined,
      createdAtStart: filters.createdFrom || undefined,
      createdAtEnd: filters.createdTo || undefined,
    }),
  { list: [] as WorkReport[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(
  async () => {
    const [pending, approved, reversed] = await Promise.all([
      workReportsApi.list({ approveStatus: 'PENDING', pageSize: 1 }),
      workReportsApi.list({ approveStatus: 'APPROVED', pageSize: 1 }),
      workReportsApi.list({ isReverse: 1, pageSize: 1 }),
    ])
    return { pending: pending.total, approved: approved.total, reversed: reversed.total }
  },
  { pending: 0, approved: 0, reversed: 0 },
)

const rows = computed<WorkReport[]>(() => list.data.value.list)
const pageGood = computed(() => rows.value.reduce((sum, row) => sum + Number(row.goodQty ?? 0), 0))
const pageWage = computed(() => rows.value.reduce((sum, row) => sum + Number(row.wageAmount ?? 0), 0))

const columns = computed<TableColumn[]>(() => [
  { key: 'reportNo', title: term.label('work_report', 'code', '报工单号'), width: 150 },
  { key: 'woNo', title: term.label('work_order', 'code', '工单号'), width: 150 },
  { key: 'processName', title: term.label('work_report', 'processName', '工序'), width: 120 },
  { key: 'reporterName', title: term.label('work_report', 'reporterName', '报工人'), width: 110 },
  { key: 'goodQty', title: term.label('work_report', 'goodQty', '合格数'), width: 96, align: 'right' },
  { key: 'defectQty', title: term.label('work_report', 'defectQty', '不良数'), width: 96, align: 'right' },
  { key: 'wageAmount', title: term.label('work_report', 'wageAmount', '计件工资'), width: 110, align: 'right' },
  { key: 'approveStatus', title: term.label('work_report', 'statusLabel', '审批状态'), width: 110 },
  { key: 'sourceLabel', title: '来源', width: 90 },
  { key: 'reportDate', title: term.label('work_report', 'reportDate', '归属日期'), width: 120 },
  { key: 'createdAt', title: '创建时间', minWidth: 160 },
  { key: 'ops', title: '操作', width: 200, fixed: 'right' },
])

const loading = computed(() => list.loading.value)
const errorText = computed(() => list.error.value)

async function reload(): Promise<void> {
  await list.reload()
  void counts.reload()
}

function search(): void {
  page.value = 1
  selected.value = []
  void reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.approveStatus = ''
  filters.createdFrom = ''
  filters.createdTo = ''
  search()
}

watch(pageSize, () => {
  page.value = 1
  void reload()
})

/* ------------------------------------------------------------------ 批量审批 */
const pendingSelected = computed(() =>
  rows.value
    .filter((row) => selected.value.map(String).includes(String(row.id)))
    .filter((row) => row.approveStatus === 'PENDING')
    .map((row) => row.id),
)

const batchBusy = ref(false)

async function batchApprove(): Promise<void> {
  const ids = pendingSelected.value
  if (!ids.length) {
    store.notify('请先勾选待审批的报工记录', 'warning')
    return
  }
  batchBusy.value = true
  try {
    const result = await workReportsApi.batchApprove({ ids })
    const failed = result.failed?.length ?? 0
    store.notify(
      failed
        ? `批量审批：成功 ${result.success} 条，失败 ${failed} 条`
        : `批量审批：成功 ${result.success} 条`,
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

/* ------------------------------------------------------------------ 扫码 */
async function doScan(): Promise<void> {
  const code = scanCode.value.trim()
  if (!code) return
  scanLoading.value = true
  try {
    const result = await workReportsApi.scan(code)
    const wo = result.workOrder as { woNo?: string } | undefined
    if (result.type === 'WORK_ORDER' && wo?.woNo) {
      filters.keyword = wo.woNo
      store.notify(`已定位到工单 ${wo.woNo} 的报工记录`, 'success')
    }
    scanCode.value = ''
    search()
  } catch {
    // 不是合法二维码时退化为关键字搜索，现场手输单号同样可用
    filters.keyword = code
    scanCode.value = ''
    search()
  } finally {
    scanLoading.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detail = ref<WorkReport | null>(null)
const detailOpen = ref(false)

async function openDetail(row: WorkReport): Promise<void> {
  detailOpen.value = true
  detail.value = row
  try {
    detail.value = await workReportsApi.detail(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* ------------------------------------------------------------------ 审批 */
async function approve(row: WorkReport, pass: boolean): Promise<void> {
  acting.value = row.id
  try {
    if (pass) {
      await workReportsApi.approve(row.id, {})
      store.notify('报工已审批通过', 'success')
    } else {
      await workReportsApi.reject(row.id, { reason: '列表快捷驳回' })
      store.notify('报工已驳回', 'success')
    }
    await reload()
    if (detail.value?.id === row.id) {
      detail.value = await workReportsApi.detail(row.id)
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

async function reverse(row: WorkReport): Promise<void> {
  acting.value = row.id
  try {
    await workReportsApi.reverse(row.id, {})
    store.notify('报工已冲销，产量累计已回退', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const canApprove = (row: WorkReport): boolean => row.approveStatus === 'PENDING'
const canReverse = (row: WorkReport): boolean => Boolean(row.counted) && !row.isReverse

onMounted(() => {
  void reload()
  void term.load()
})
</script>

<template>
  <CfgLayout page-id="RPT-01" :loading="loading" :error="errorText" flush @retry="reload">
    <template #head>
      <div class="wo-kpi-row">
        <WoKpi label="待审批" :value="counts.data.value.pending" unit="条" tone="warn" />
        <WoKpi label="已通过" :value="counts.data.value.approved" unit="条" tone="done" />
        <WoKpi label="已冲销" :value="counts.data.value.reversed" unit="条" tone="default" />
        <WoKpi label="本页合格数" :value="formatQty(pageGood)" tone="brand" />
        <WoKpi label="本页计件工资" :value="formatMoney(pageWage)" tone="brand" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton
        variant="primary"
        icon="plus"
        @click="$router.push('/rpt/RPT-02')"
      >
        新建报工
      </CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <div class="cfg-toolbar">
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="搜索报工单号 / 工单号 / 报工人"
            style="width: 240px"
            @keyup.enter="search"
          />
          <select v-model="filters.approveStatus" class="cfg-select" style="width: 130px">
            <option value="">全部状态</option>
            <option v-for="(label, code) in APPROVE_LABELS" :key="code" :value="code">
              {{ label }}
            </option>
          </select>
          <input v-model="filters.createdFrom" class="cfg-input" type="date" style="width: 150px" />
          <span class="cfg-muted">至</span>
          <input v-model="filters.createdTo" class="cfg-input" type="date" style="width: 150px" />
          <CfgButton variant="soft" size="sm" icon="filter" @click="search">查询</CfgButton>
          <CfgButton variant="ghost" size="sm" icon="reset" @click="resetFilters">重置</CfgButton>
        </div>
        <div class="cfg-toolbar">
          <input
            v-model="scanCode"
            class="cfg-input"
            placeholder="扫码定位工单"
            style="width: 180px"
            @keyup.enter="doScan"
          />
          <CfgButton variant="ghost" size="sm" icon="hash" :loading="scanLoading" @click="doScan">
            扫码
          </CfgButton>
          <CfgButton
            variant="soft"
            size="sm"
            icon="check"
            :loading="batchBusy"
            :disabled="!pendingSelected.length"
            @click="batchApprove"
          >
            批量审批{{ pendingSelected.length ? `(${pendingSelected.length})` : '' }}
          </CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div class="cfg-toolbar wo-toolbar-note">
          <span class="cfg-muted">
            报工数量按录入单位换算为主单位落库，工资在报工时由计价引擎计算并固化快照 · 共
            {{ list.data.value.total }} 条
          </span>
        </div>
        <AppTable
          v-model:selected-keys="selected"
          :rows="list.data.value.list as unknown as Record<string, unknown>[]"
          :columns="columns"
          row-key="id"
          selectable
          :loading="loading"
          testid="rpt-01-table"
          :empty="{
            type: 'default',
            title: '暂无报工记录',
            description: '在「创建报工」中登记后可在此查看与审批',
          }"
        >
          <template #cell-woNo="{ value }">
            <span class="cfg-mono">{{ value ?? '-' }}</span>
          </template>
          <template #cell-goodQty="{ value }">
            <span class="cfg-strong">{{ value ?? 0 }}</span>
          </template>
          <template #cell-defectQty="{ value }">
            <span :class="Number(value) > 0 ? 'cfg-danger' : 'cfg-muted'">{{ value ?? 0 }}</span>
          </template>
          <template #cell-wageAmount="{ value }">
            <span class="cfg-mono">{{ value ?? '0.00' }}</span>
          </template>
          <template #cell-approveStatus="{ row, value }">
            <AppTag :tone="APPROVE_TONES[String(value)] ?? 'neutral'" size="sm">
              {{ APPROVE_LABELS[String(value)] ?? value }}
            </AppTag>
            <span v-if="(row as unknown as WorkReport).isReverse" class="wo-inline-tag">已冲销</span>
          </template>
          <template #cell-sourceLabel="{ value }">
            <span class="cfg-muted">{{ value ?? '-' }}</span>
          </template>
          <template #cell-createdAt="{ value }">
            <span class="cfg-mono cfg-muted">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-inline">
              <CfgButton
                variant="ghost"
                size="sm"
                icon="file"
                @click="openDetail(row as unknown as WorkReport)"
              >
                详情
              </CfgButton>
              <CfgButton
                v-if="canApprove(row as unknown as WorkReport)"
                variant="soft"
                size="sm"
                icon="check"
                :loading="acting === Number(row.id)"
                @click="approve(row as unknown as WorkReport, true)"
              >
                通过
              </CfgButton>
              <CfgButton
                v-if="canReverse(row as unknown as WorkReport)"
                variant="ghost"
                size="sm"
                icon="reset"
                :loading="acting === Number(row.id)"
                @click="reverse(row as unknown as WorkReport)"
              >
                冲销
              </CfgButton>
            </div>
          </template>
        </AppTable>
        <div class="cfg-toolbar" style="justify-content: flex-end; padding: var(--sp-3) var(--sp-4)">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="list.data.value.total"
            @change="reload"
          />
        </div>
      </div>
    </div>

    <AppDrawer :open="detailOpen" title="报工明细" :width="640" @close="detailOpen = false">
      <div v-if="detail" class="cfg-stack">
        <div class="cfg-kv">
          <span class="cfg-kv__label">报工单号</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.reportNo }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">工单 / 工序</span>
          <span class="cfg-kv__value">
            {{ detail.woNo ?? '-' }}
            <span class="cfg-muted"> / {{ detail.processName ?? '-' }}</span>
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">报工人</span>
          <span class="cfg-kv__value">
            {{ detail.reporterName ?? '-' }}
            <span v-if="detail.teamName" class="cfg-muted"> · {{ detail.teamName }}</span>
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">合格 / 不良</span>
          <span class="cfg-kv__value cfg-mono">{{ detail.goodQty }} / {{ detail.defectQty }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">计件工资</span>
          <span class="cfg-kv__value cfg-strong">{{ detail.wageAmount }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">审批状态</span>
          <span class="cfg-kv__value">
            <AppTag :tone="APPROVE_TONES[String(detail.approveStatus)] ?? 'neutral'" size="sm">
              {{ detail.approveStatusLabel || APPROVE_LABELS[String(detail.approveStatus)] || detail.approveStatus }}
            </AppTag>
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源 / 设备</span>
          <span class="cfg-kv__value cfg-muted">
            {{ detail.sourceLabel ?? detail.source ?? '-' }} · {{ detail.deviceLabel ?? '—' }}
          </span>
        </div>
        <CfgField v-if="detail.rejectReason" label="驳回原因">
          <span class="cfg-danger">{{ detail.rejectReason }}</span>
        </CfgField>
        <div v-if="detail.priceMissing" class="cfg-alert">
          <span class="cfg-alert__icon">!</span>
          <span class="cfg-alert__text">该报工未匹配到计价方案，工资为 0，请检查 BAS-09 配置。</span>
        </div>
        <div class="cfg-panel">
          <div class="cfg-panel__head">操作留痕</div>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div v-if="!detail.auditLogs?.length" class="cfg-empty">无留痕记录</div>
            <div v-for="(log, index) in detail.auditLogs" :key="index" class="cfg-list__item">
              <span class="cfg-list__item-main">
                {{ (log as Record<string, unknown>).action ?? '操作' }}
                <span class="cfg-list__item-sub">
                  {{ formatDateTime((log as Record<string, unknown>).createdAt) }}
                </span>
              </span>
            </div>
          </div>
        </div>
      </div>
    </AppDrawer>
  </CfgLayout>
</template>
