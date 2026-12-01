<script setup lang="ts">
/**
 * WO-05 工序任务列表。
 *
 * 行内动作完全由后端 `allowedEvents` / `canDispatch|canStart|canFinish` 驱动，
 * 前端不重复实现状态机；不允许的动作直接不渲染按钮。
 *
 * 筛选中「工单号」不是后端字段（`TaskRepo` 只认 `woId`），这里先用工单列表接口把
 * 工单号解析成 id，再按 id 过滤，避免为了一个输入框加接口。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/sysApi'
import { formatDate, formatQty, taskApi, toNumber, workOrderApi } from '@/services/workOrderApi'
import type { WorkOrderTask } from '@/services/workOrderApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoDispatchDrawer from '../components/WoDispatchDrawer.vue'
import WoKpi from '../components/WoKpi.vue'
import WoProgress from '../components/WoProgress.vue'
import { TASK_STATUS_LABELS, taskStatusLabel, taskStatusTone } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const router = useRouter()
const store = useAppStore()

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)

const filters = reactive({
  keyword: '',
  status: '',
  woNo: '',
  woId: 0,
  assigneeType: '',
  planEndFrom: '',
  planEndTo: '',
})

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    woId: filters.woId || undefined,
    assigneeType: filters.assigneeType || undefined,
    planEndAtStart: filters.planEndFrom || undefined,
    planEndAtEnd: filters.planEndTo || undefined,
  }
}

const list = useAsyncData(
  () => taskApi.list(query()),
  { list: [] as WorkOrderTask[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(async () => {
  const codes = ['PENDING', 'READY', 'DISPATCHED', 'RUNNING', 'DONE'] as const
  const pages = await Promise.all(codes.map((status) => taskApi.list({ status, pageSize: 1 })))
  return codes.reduce<Record<string, number>>((acc, code, index) => {
    acc[code] = pages[index]?.total ?? 0
    return acc
  }, {})
}, {} as Record<string, number>)

const rows = computed(() => list.data.value.list)
const columns: TableColumn[] = [
  { key: 'woNo', title: '工单 / 工序', minWidth: 190 },
  { key: 'taskTypeLabel', title: '类型', width: 96 },
  { key: 'status', title: '状态', width: 104 },
  { key: 'qty', title: '计划 / 已派 / 已完', width: 190 },
  { key: 'percent', title: '进度', width: 132 },
  { key: 'assigneeName', title: '负责人', width: 104 },
  { key: 'planEndAt', title: '计划完成', width: 112 },
  { key: 'ops', title: '操作', width: 240, fixed: 'right' },
]

function hasEvent(row: WorkOrderTask, code: string): boolean {
  return (row.allowedEvents ?? []).includes(code)
}

async function reloadAll(): Promise<void> {
  await Promise.all([list.reload(), counts.reload()])
}

async function search(): Promise<void> {
  page.value = 1
  const woNo = filters.woNo.trim()
  if (woNo) {
    try {
      const found = await workOrderApi.list({ keyword: woNo, pageSize: 1 })
      const hit = found.list[0]
      if (!hit) {
        store.notify(`未找到工单 ${woNo}`, 'warning')
        filters.woId = -1
      } else {
        filters.woId = hit.id
      }
    } catch (err) {
      store.notify(errorMessage(err), 'error')
    }
  } else {
    filters.woId = 0
  }
  await list.reload()
}

async function resetFilters(): Promise<void> {
  filters.keyword = ''
  filters.status = ''
  filters.woNo = ''
  filters.woId = 0
  filters.assigneeType = ''
  filters.planEndFrom = ''
  filters.planEndTo = ''
  await search()
}

async function act(row: WorkOrderTask, run: () => Promise<unknown>, message: string): Promise<void> {
  acting.value = row.id
  try {
    await run()
    store.notify(`${row.processName ?? '任务'} ${message}`, 'success')
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

/* ------------------------------------------------------------------ 派工 / 改派 */
const dispatchOpen = ref(false)
const dispatchMode = ref<'dispatch' | 'reassign'>('dispatch')
const currentTask = ref<WorkOrderTask | null>(null)

function openDispatch(row: WorkOrderTask, mode: 'dispatch' | 'reassign'): void {
  currentTask.value = row
  dispatchMode.value = mode
  dispatchOpen.value = true
}

/* ------------------------------------------------------------------ 完工 / 跳过 */
const finishOpen = ref(false)
const finishForm = reactive({ goodQty: '0', defectQty: '0', remark: '' })

function openFinish(row: WorkOrderTask): void {
  currentTask.value = row
  finishForm.goodQty = String(row.remainingQty ?? toNumber(row.planQty) - toNumber(row.goodQty))
  finishForm.defectQty = '0'
  finishForm.remark = ''
  finishOpen.value = true
}

async function submitFinish(): Promise<void> {
  const task = currentTask.value
  if (!task) return
  acting.value = task.id
  try {
    await taskApi.finish(task.id, {
      goodQty: toNumber(finishForm.goodQty),
      defectQty: toNumber(finishForm.defectQty),
      remark: finishForm.remark || undefined,
    })
    finishOpen.value = false
    store.notify('任务已完成', 'success')
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const skipOpen = ref(false)
const skipReason = ref('')

function openSkip(row: WorkOrderTask): void {
  currentTask.value = row
  skipReason.value = ''
  skipOpen.value = true
}

async function submitSkip(): Promise<void> {
  const task = currentTask.value
  if (!task) return
  acting.value = task.id
  try {
    await taskApi.skip(task.id, { reason: skipReason.value.trim() || undefined })
    skipOpen.value = false
    store.notify('任务已跳过', 'success')
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

function openWorkOrder(row: WorkOrderTask): void {
  void router.push({ path: '/wo/WO-04', query: { id: row.woId } })
}

/** 流转卡打印在 WO-07；已按工单号筛过就带上 id，直接出预览省一次搜索 */
function openLabels(): void {
  const woId = filters.woId > 0 ? filters.woId : undefined
  void router.push({ path: '/wo/WO-07', query: woId ? { id: woId } : undefined })
}

/* ------------------------------------------------------------------ 任务详情 */
interface TaskDispatchRecord {
  id: number
  action?: string
  actionLabel?: string
  fromName?: string | null
  toName?: string | null
  qty?: number | string
  reason?: string | null
  createdAt?: string | null
}

interface TaskDetailData extends WorkOrderTask {
  remainingQty?: number
  dispatchRecords?: TaskDispatchRecord[]
  workOrder?: {
    id: number
    woNo: string
    productName?: string | null
    planQty?: number | string
  } | null
}

const detailOpen = ref(false)
const detailData = ref<TaskDetailData | null>(null)
const detailLoading = ref(false)

async function openDetail(row: WorkOrderTask): Promise<void> {
  currentTask.value = row
  detailData.value = null
  detailOpen.value = true
  detailLoading.value = true
  try {
    detailData.value = (await taskApi.detail(row.id)) as unknown as TaskDetailData
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    detailOpen.value = false
  } finally {
    detailLoading.value = false
  }
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="WO-05"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <WoKpi label="待派工" :value="(counts.data.value.PENDING ?? 0) + (counts.data.value.READY ?? 0)" tone="warn" />
      <WoKpi label="已派工" :value="counts.data.value.DISPATCHED ?? 0" />
      <WoKpi label="进行中" :value="counts.data.value.RUNNING ?? 0" tone="brand" />
      <WoKpi label="已完成" :value="counts.data.value.DONE ?? 0" tone="done" />
      <WoKpi label="本页任务" :value="rows.length" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="soft" icon="factory" @click="router.push('/wo/WO-01')">工单列表</CfgButton>
      <CfgButton variant="soft" icon="clipboard" @click="openLabels">流转卡打印</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="工序名称 / 负责人">
              <input v-model="filters.keyword" class="cfg-input" type="search" placeholder="回车查询" @keyup.enter="search" />
            </CfgField>
            <CfgField label="工单号">
              <input v-model="filters.woNo" class="cfg-input" placeholder="如 WO20250101" @keyup.enter="search" />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="search">
                <option value="">全部状态</option>
                <option v-for="(label, code) in TASK_STATUS_LABELS" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <CfgField label="指派对象">
              <select v-model="filters.assigneeType" class="cfg-select" @change="search">
                <option value="">全部</option>
                <option value="EMPLOYEE">员工</option>
                <option value="TEAM">班组</option>
                <option value="DEVICE">设备</option>
              </select>
            </CfgField>
            <CfgField label="计划完成">
              <div class="cfg-stack">
                <input v-model="filters.planEndFrom" class="cfg-input" type="date" @change="search" />
                <input v-model="filters.planEndTo" class="cfg-input" type="date" @change="search" />
              </div>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="search">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">操作提示</div>
        <div class="cfg-panel__body">
          <p class="wo-toolbar-note">
            工序按工艺路线顺序解锁：前道工序未完成时本道工序无法开工（可强制开工）。
            已完成的任务在有效报工存在时不可重置，只能重开。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        工序任务
        <span class="cfg-muted">共 {{ list.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows as unknown as Record<string, unknown>[]"
          :columns="columns"
          row-key="id"
          :loading="list.loading.value"
          :show-index="false"
          testid="wo-05-table"
          empty="没有符合条件的工序任务"
        >
          <template #cell-woNo="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openWorkOrder(row as unknown as WorkOrderTask)">
              {{ row.woNo ?? `工单 #${row.woId}` }}
            </button>
            <div>
              {{ row.processName ?? '—' }}
              <AppTag v-if="row.isKey" tone="warning" size="sm">关键</AppTag>
            </div>
            <div class="cfg-muted">{{ row.productCode ?? '' }} {{ row.productName ?? '' }}</div>
          </template>
          <template #cell-taskTypeLabel="{ value }">
            <span class="cfg-muted">{{ value ?? '正常' }}</span>
          </template>
          <template #cell-status="{ row }">
            <AppTag :tone="taskStatusTone(row.status)" size="sm">{{ row.statusLabel || taskStatusLabel(row.status) }}</AppTag>
            <div v-if="row.outsourceStatus" class="cfg-muted">委外 {{ row.outsourceStatus }}</div>
          </template>
          <template #cell-qty="{ row }">
            <span class="num">{{ formatQty(row.planQty) }}</span>
            <span class="cfg-muted"> / </span>
            <span class="num">{{ formatQty(row.dispatchedQty) }}</span>
            <span class="cfg-muted"> / </span>
            <span class="num">{{ formatQty(row.goodQty) }}</span>
          </template>
          <template #cell-percent="{ row }">
            <WoProgress
              :percent="toNumber(row.planQty) ? (toNumber(row.goodQty) / toNumber(row.planQty)) * 100 : 0"
              :done="row.status === 'DONE'"
            />
          </template>
          <template #cell-assigneeName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '未指派' }}</span>
          </template>
          <template #cell-planEndAt="{ value }">
            <span class="cfg-mono">{{ formatDate(value) }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <button
                class="cfg-link"
                type="button"
                @click="openDetail(row as unknown as WorkOrderTask)"
              >详情</button>
              <button
                v-if="(row as unknown as WorkOrderTask).canDispatch"
                class="cfg-link"
                type="button"
                @click="openDispatch(row as unknown as WorkOrderTask, 'dispatch')"
              >派工</button>
              <button
                v-if="hasEvent(row as unknown as WorkOrderTask, 'REASSIGN') && (row as unknown as WorkOrderTask).assigneeId"
                class="cfg-link"
                type="button"
                @click="openDispatch(row as unknown as WorkOrderTask, 'reassign')"
              >改派</button>
              <button
                v-if="hasEvent(row as unknown as WorkOrderTask, 'CLAIM')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as WorkOrderTask, () => taskApi.claim(Number(row.id)), '已领取')"
              >领取</button>
              <button
                v-if="(row as unknown as WorkOrderTask).canStart"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as WorkOrderTask, () => taskApi.start(Number(row.id)), '已开工')"
              >开工</button>
              <button
                v-if="(row as unknown as WorkOrderTask).canFinish"
                class="cfg-link"
                type="button"
                @click="openFinish(row as unknown as WorkOrderTask)"
              >完工</button>
              <button
                v-if="hasEvent(row as unknown as WorkOrderTask, 'SKIP')"
                class="cfg-link"
                type="button"
                @click="openSkip(row as unknown as WorkOrderTask)"
              >跳过</button>
              <button
                v-if="hasEvent(row as unknown as WorkOrderTask, 'REOPEN')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as WorkOrderTask, () => taskApi.reopen(Number(row.id)), '已重开')"
              >重开</button>
              <button
                v-if="hasEvent(row as unknown as WorkOrderTask, 'RESET')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as WorkOrderTask, () => taskApi.reset(Number(row.id)), '已重置')"
              >重置</button>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="list.data.value.total"
          @change="list.reload()"
        />
      </div>
    </div>
  </CfgLayout>

  <WoDispatchDrawer
    :open="dispatchOpen"
    :task="currentTask"
    :mode="dispatchMode"
    @close="dispatchOpen = false"
    @done="reloadAll"
  />

  <AppModal
    :open="finishOpen"
    title="完成工序任务"
    :width="480"
    :loading="acting === (currentTask?.id ?? 0)"
    confirm-text="确认完工"
    @close="finishOpen = false"
    @confirm="submitFinish"
  >
    <div class="cfg-stack">
      <div class="cfg-muted">
        {{ currentTask?.processName ?? '工序' }} · 计划 {{ formatQty(currentTask?.planQty) }}
        · 未完成 {{ formatQty(currentTask?.remainingQty) }}
      </div>
      <CfgField label="合格数量">
        <input v-model="finishForm.goodQty" class="cfg-input" type="number" min="0" step="1" />
      </CfgField>
      <CfgField label="不良数量">
        <input v-model="finishForm.defectQty" class="cfg-input" type="number" min="0" step="1" />
      </CfgField>
      <CfgField label="备注">
        <input v-model="finishForm.remark" class="cfg-input" placeholder="选填" />
      </CfgField>
    </div>
  </AppModal>

  <AppModal
    :open="skipOpen"
    title="跳过工序"
    :width="480"
    :loading="acting === (currentTask?.id ?? 0)"
    confirm-text="确认跳过"
    confirm-variant="danger"
    @close="skipOpen = false"
    @confirm="submitSkip"
  >
    <CfgField label="跳过原因" hint="写入派工记录，便于追溯">
      <input v-model="skipReason" class="cfg-input" placeholder="例如：本批无此工序" />
    </CfgField>
  </AppModal>

  <!-- 任务详情 -->
  <AppDrawer :open="detailOpen" title="工序任务详情" :width="640" @close="detailOpen = false">
    <div v-if="detailLoading" class="cfg-empty">加载中…</div>
    <div v-else-if="detailData" class="cfg-stack">
      <div class="cfg-kv">
        <span class="cfg-kv__label">工单</span>
        <span class="cfg-kv__value">
          <span class="cfg-mono">{{ detailData.workOrder?.woNo ?? detailData.woNo ?? '-' }}</span>
          <span class="cfg-muted"> · {{ detailData.workOrder?.productName ?? detailData.productName ?? '-' }}</span>
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">工序 / 序号</span>
        <span class="cfg-kv__value">
          {{ detailData.processName ?? '-' }}
          <span class="cfg-muted"> · 第 {{ detailData.seq ?? '-' }} 道</span>
          <AppTag v-if="detailData.isKey" tone="warning" size="sm">关键</AppTag>
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">状态</span>
        <span class="cfg-kv__value">
          <AppTag :tone="taskStatusTone(detailData.status)" size="sm">
            {{ detailData.statusLabel || taskStatusLabel(detailData.status) }}
          </AppTag>
          <span v-if="detailData.outsourceStatus" class="cfg-muted">
            · 委外 {{ detailData.outsourceStatus }}
          </span>
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">负责人 / 类型</span>
        <span class="cfg-kv__value">
          {{ detailData.assigneeName ?? '未指派' }}
          <span class="cfg-muted"> · {{ detailData.taskTypeLabel ?? '普通' }}</span>
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">计划 / 已派 / 已完</span>
        <span class="cfg-kv__value cfg-mono">
          {{ formatQty(detailData.planQty) }} / {{ formatQty(detailData.dispatchedQty) }} /
          {{ formatQty(detailData.goodQty) }}
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">未完成</span>
        <span class="cfg-kv__value cfg-mono">
          {{ formatQty(detailData.remainingQty) }}
        </span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">计划完成</span>
        <span class="cfg-kv__value">
          {{ formatDate(detailData.planEndAt) }}
          <span class="cfg-muted"> · 实际完成 {{ formatDate(detailData.actualEndAt) }}</span>
        </span>
      </div>
      <WoProgress
        :percent="toNumber(detailData.planQty) ? (toNumber(detailData.goodQty) / toNumber(detailData.planQty)) * 100 : 0"
        :done="detailData.status === 'DONE'"
      />
      <div class="cfg-panel">
        <div class="cfg-panel__head">派工记录</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div v-if="!detailData.dispatchRecords?.length" class="cfg-empty">暂无派工记录</div>
          <div
            v-for="record in detailData.dispatchRecords"
            :key="record.id"
            class="cfg-list__item"
          >
            <span class="cfg-list__item-main">
              {{ record.actionLabel ?? record.action ?? '派工' }}
              <span v-if="record.toName" class="cfg-muted"> → {{ record.toName }}</span>
              <span class="cfg-muted"> · 数量 {{ formatQty(record.qty) }}</span>
              <span class="cfg-list__item-sub">
                {{ formatDateTime(record.createdAt) }}
                <span v-if="record.reason"> · {{ record.reason }}</span>
              </span>
            </span>
          </div>
        </div>
      </div>
    </div>
  </AppDrawer>
</template>
