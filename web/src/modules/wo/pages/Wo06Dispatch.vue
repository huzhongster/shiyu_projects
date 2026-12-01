<script setup lang="ts">
/**
 * WO-06 派工与改派（派工工作台）。
 *
 * 与 WO-05「任务列表」的分工：WO-05 是任务总览，这里专注「把活派下去」——
 * 待派工池勾选、批量指派给员工/班组、单人改派、派工轨迹留痕。
 *
 * 按钮显隐完全由后端 `allowedEvents`（DISPATCH / REASSIGN）驱动，前端不重复
 * 实现状态机；批量派工按任务逐条下发（`POST /tasks/{id}/dispatch`），因为
 * `/tasks/batch-dispatch` 对所有任务下发同一个 `qty`，无法按每条任务的剩余可派量
 * 下单，容易在多工序共用一张工单时误报「派工数量不能超过剩余可派工数量」。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { employeeApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import { formatDateTime, teamsApi } from '@/services/sysApi'
import { formatDate, formatQty, taskApi, toNumber, workOrderApi } from '@/services/workOrderApi'
import type { DispatchRecord, WorkOrderTask } from '@/services/workOrderApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoDispatchDrawer from '../components/WoDispatchDrawer.vue'
import WoKpi from '../components/WoKpi.vue'
import { taskStatusLabel, taskStatusTone } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const router = useRouter()
const store = useAppStore()

const page = ref(1)
const pageSize = ref(20)

const filters = reactive({
  keyword: '',
  woNo: '',
  woId: 0,
  status: 'PENDING,READY,DISPATCHED',
  assigneeType: '',
  pendingOnly: false,
})

function query(): Record<string, unknown> {
  const status = filters.pendingOnly
    ? 'PENDING,READY'
    : (filters.status || undefined)
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status,
    woId: filters.woId || undefined,
    assigneeType: filters.assigneeType || undefined,
  }
}

const list = useAsyncData(
  () => taskApi.list(query()),
  { list: [] as WorkOrderTask[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(async () => {
  const codes = ['PENDING', 'READY', 'DISPATCHED', 'RUNNING'] as const
  const pages = await Promise.all(codes.map((status) => taskApi.list({ status, pageSize: 1 })))
  return codes.reduce<Record<string, number>>((acc, code, index) => {
    acc[code] = pages[index]?.total ?? 0
    return acc
  }, {} as Record<string, number>)
}, {} as Record<string, number>)

const rows = computed(() => list.data.value.list)

const columns: TableColumn[] = [
  { key: 'woNo', title: '工单 / 工序', minWidth: 200 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'qty', title: '计划 / 已派 / 待派', width: 200 },
  { key: 'assignee', title: '当前负责人', width: 120 },
  { key: 'planEndAt', title: '计划完成', width: 112 },
  { key: 'ops', title: '操作', width: 216, fixed: 'right' },
]

const pendingCount = computed(
  () => (counts.data.value.PENDING ?? 0) + (counts.data.value.READY ?? 0),
)
/** 本页还能派出去多少：只统计「可以派工」的行 */
const pageDispatchable = computed(() =>
  rows.value.reduce(
    (sum, row) => sum + (canDispatch(row) ? toNumber(row.dispatchableQty ?? 0) : 0),
    0,
  ),
)

function hasEvent(row: WorkOrderTask, code: string): boolean {
  return (row.allowedEvents ?? []).includes(code)
}

function canDispatch(row: WorkOrderTask): boolean {
  return hasEvent(row, 'DISPATCH') && toNumber(row.dispatchableQty ?? 0) > 0
}

function canReassign(row: WorkOrderTask): boolean {
  return hasEvent(row, 'REASSIGN')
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
  filters.woNo = ''
  filters.woId = 0
  filters.status = 'PENDING,READY,DISPATCHED'
  filters.assigneeType = ''
  filters.pendingOnly = false
  selectedKeys.value = []
  await search()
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

/* ------------------------------------------------------------------ 勾选 */
const selectedKeys = ref<Array<string | number>>([])

const selectedTasks = computed(() => {
  const wanted = new Set(selectedKeys.value.map(Number))
  return rows.value.filter((row) => wanted.has(row.id))
})
const selectedDispatchable = computed(() => selectedTasks.value.filter(canDispatch))

const allDispatchableSelected = computed(() => {
  const targets = rows.value.filter(canDispatch)
  return targets.length > 0 && targets.every((row) => selectedKeys.value.includes(row.id))
})

function selectAllDispatchable(): void {
  selectedKeys.value = rows.value.filter(canDispatch).map((row) => row.id)
}

function clearSelection(): void {
  selectedKeys.value = []
}

/* ------------------------------------------------------------------ 批量派工 */
const batchOpen = ref(false)
const batchSaving = ref(false)
const batchKeyword = ref('')
const batchOptions = ref<MasterOption[]>([])
const batchForm = reactive({
  assigneeType: 'EMPLOYEE',
  assigneeId: 0,
  qtyMode: 'AUTO' as 'AUTO' | 'CUSTOM',
  qty: '',
})
const batchFailed = ref<Array<{ id: number; label: string; message: string }>>([])
const batchDone = ref(0)

async function loadBatchOptions(): Promise<void> {
  const keyword = batchKeyword.value.trim() || undefined
  batchOptions.value = []
  try {
    if (batchForm.assigneeType === 'EMPLOYEE') {
      batchOptions.value = await employeeApi.options(keyword)
    } else {
      const result = await teamsApi.list({ keyword, pageSize: 100 })
      batchOptions.value = result.list.map((team) => ({
        id: team.id,
        label: team.name,
        code: team.code ?? null,
      }))
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function openBatch(): void {
  if (!selectedDispatchable.value.length) {
    store.notify('请先勾选待派工的任务', 'warning')
    return
  }
  batchForm.assigneeType = 'EMPLOYEE'
  batchForm.assigneeId = 0
  batchForm.qtyMode = 'AUTO'
  batchForm.qty = ''
  batchKeyword.value = ''
  batchFailed.value = []
  batchDone.value = 0
  batchOpen.value = true
  void loadBatchOptions()
}

function switchAssigneeType(type: string): void {
  if (batchForm.assigneeType === type) return
  batchForm.assigneeType = type
  batchForm.assigneeId = 0
  batchKeyword.value = ''
  void loadBatchOptions()
}

async function submitBatch(): Promise<void> {
  if (!batchForm.assigneeId) {
    store.notify('请选择指派对象', 'warning')
    return
  }
  const customQty = toNumber(batchForm.qty)
  if (batchForm.qtyMode === 'CUSTOM' && (!customQty || customQty <= 0)) {
    store.notify('请输入大于 0 的派工数量', 'warning')
    return
  }
  batchSaving.value = true
  batchFailed.value = []
  batchDone.value = 0
  const targets = selectedDispatchable.value
  try {
    for (const task of targets) {
      const qty = batchForm.qtyMode === 'CUSTOM'
        ? customQty
        : toNumber(task.dispatchableQty ?? task.planQty)
      try {
        await taskApi.dispatch(task.id, {
          assigneeType: batchForm.assigneeType,
          assigneeId: batchForm.assigneeId,
          qty,
        })
        batchDone.value += 1
      } catch (err) {
        batchFailed.value.push({
          id: task.id,
          label: `${task.woNo ?? `工单 #${task.woId}`} · ${task.processName ?? '工序'}`,
          message: errorMessage(err),
        })
      }
    }
    if (batchDone.value) {
      store.notify(`已派工 ${batchDone.value} 条任务`, 'success')
    }
    if (!batchFailed.value.length) {
      batchOpen.value = false
      clearSelection()
    } else {
      store.notify(`${batchFailed.value.length} 条任务派工失败，请查看失败清单`, 'warning')
    }
    await reloadAll()
  } finally {
    batchSaving.value = false
  }
}

/* ------------------------------------------------------------------ 单条派工 / 改派 */
const drawerOpen = ref(false)
const drawerMode = ref<'dispatch' | 'reassign'>('dispatch')
const currentTask = ref<WorkOrderTask | null>(null)

function openDrawer(row: WorkOrderTask, mode: 'dispatch' | 'reassign'): void {
  currentTask.value = row
  drawerMode.value = mode
  drawerOpen.value = true
}

async function onDrawerDone(): Promise<void> {
  await reloadAll()
}

/* ------------------------------------------------------------------ 派工记录 */
const recordsOpen = ref(false)
const recordsLoading = ref(false)
const recordsTitle = ref('')
const records = ref<DispatchRecord[]>([])

async function openRecords(row: WorkOrderTask): Promise<void> {
  recordsTitle.value = `${row.woNo ?? `工单 #${row.woId}`} · ${row.processName ?? '工序'}`
  records.value = []
  recordsOpen.value = true
  recordsLoading.value = true
  try {
    records.value = await taskApi.dispatchRecords(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    recordsOpen.value = false
  } finally {
    recordsLoading.value = false
  }
}

/** 点行进工单详情（`AppTable` 的 `row-click` 回调传的是通用行） */
function openWorkOrder(row: Record<string, unknown>): void {
  const woId = Number(row.woId ?? 0)
  if (!woId) return
  void router.push({ path: '/wo/WO-04', query: { id: woId } })
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="WO-06"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <WoKpi label="待派工任务" :value="pendingCount" tone="warn" />
      <WoKpi label="已派工" :value="counts.data.value.DISPATCHED ?? 0" tone="brand" />
      <WoKpi label="本页可派数量" :value="formatQty(pageDispatchable)" />
      <WoKpi label="已勾选" :value="selectedDispatchable.length" tone="done" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton
        variant="soft"
        icon="check"
        :disabled="!rows.length"
        @click="allDispatchableSelected ? clearSelection() : selectAllDispatchable()"
      >
        {{ allDispatchableSelected ? '取消全选' : '全选可派工' }}
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="user"
        :disabled="!selectedDispatchable.length"
        @click="openBatch"
      >
        批量派工{{ selectedDispatchable.length ? `（${selectedDispatchable.length}）` : '' }}
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="工序名称 / 负责人">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="回车查询"
                @keyup.enter="search"
              />
            </CfgField>
            <CfgField label="工单号">
              <input
                v-model="filters.woNo"
                class="cfg-input"
                placeholder="如 WO-DEMO-001"
                @keyup.enter="search"
              />
            </CfgField>
            <CfgField label="工序状态">
              <select v-model="filters.status" class="cfg-select" :disabled="filters.pendingOnly" @change="search">
                <option value="">全部状态</option>
                <option value="PENDING,READY">待派工（待开始 + 可开工）</option>
                <option value="PENDING">待开始</option>
                <option value="READY">可开工</option>
                <option value="DISPATCHED">已派工</option>
                <option value="RUNNING">进行中</option>
                <option value="DONE">已完成</option>
              </select>
            </CfgField>
            <CfgField label="指派类型">
              <select v-model="filters.assigneeType" class="cfg-select" @change="search">
                <option value="">不限</option>
                <option value="EMPLOYEE">员工</option>
                <option value="TEAM">班组</option>
                <option value="DEVICE">设备</option>
              </select>
            </CfgField>
            <label class="wo-check">
              <input v-model="filters.pendingOnly" type="checkbox" @change="search" />
              只看待派工
            </label>
            <div class="cfg-inline">
              <CfgButton variant="soft" icon="filter" @click="search">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">派工提示</div>
        <div class="cfg-panel__body">
          <ul class="wo-tips">
            <li>派工数量默认等于该工序的剩余可派量，可手动下调做分批派工。</li>
            <li>改派会清空领取人并写入派工记录，原因必填。</li>
            <li>工单下全部工序派完后，工单状态自动流转为「已派工」。</li>
          </ul>
        </div>
      </div>
    </template>

    <div class="wo-toolbar">
      <div class="wo-toolbar__info">
        共 <b>{{ list.data.value.total }}</b> 条任务
        <span v-if="selectedKeys.length" class="wo-toolbar__sel">
          · 已勾选 {{ selectedKeys.length }} 条（可派 {{ selectedDispatchable.length }} 条）
          <button type="button" class="wo-link" @click="clearSelection">清空</button>
        </span>
      </div>
      <CfgButton variant="ghost" icon="factory" @click="router.push('/wo/WO-01')">工单列表</CfgButton>
    </div>

    <AppTable
      :rows="rows"
      :columns="columns"
      row-key="id"
      selectable
      v-model:selected-keys="selectedKeys"
      :loading="list.loading.value"
      :empty="{ type: 'default', title: '没有匹配的工序任务', description: '换个筛选条件，或先在工单里排产' }"
      @row-click="openWorkOrder"
    >
      <template #cell-woNo="{ row }">
        <div class="wo-cell-main">{{ row.woNo ?? `工单 #${row.woId}` }}</div>
        <div class="wo-cell-sub">
          {{ row.processName ?? '工序' }}
          <span v-if="row.isKey" class="wo-mini-tag">关键</span>
          <span v-if="row.isLast" class="wo-mini-tag">末道</span>
        </div>
      </template>

      <template #cell-status="{ row }">
        <AppTag :tone="taskStatusTone(row.status)">{{ row.statusLabel ?? taskStatusLabel(row.status) }}</AppTag>
      </template>

      <template #cell-qty="{ row }">
        <div class="wo-qty-line">
          <span>{{ formatQty(row.planQty) }}</span>
          <span class="wo-muted">/</span>
          <span>{{ formatQty(row.dispatchedQty) }}</span>
          <span class="wo-muted">/</span>
          <span :class="{ 'wo-shortage': toNumber(row.dispatchableQty ?? 0) > 0 }">
            {{ formatQty(row.dispatchableQty ?? 0) }}
          </span>
          <span class="wo-muted">{{ row.unitName ?? '' }}</span>
        </div>
      </template>

      <template #cell-assignee="{ row }">
        <span v-if="row.assigneeName">{{ row.assigneeName }}</span>
        <span v-else class="wo-muted">未指派</span>
      </template>

      <template #cell-planEndAt="{ row }">
        {{ row.planEndAt ? formatDate(row.planEndAt) : '—' }}
      </template>

      <template #cell-ops="{ row }">
        <div class="wo-ops">
          <CfgButton
            v-if="canDispatch(row)"
            size="sm"
            variant="primary"
            icon="user"
            @click.stop="openDrawer(row, 'dispatch')"
          >
            派工
          </CfgButton>
          <CfgButton
            v-if="canReassign(row)"
            size="sm"
            variant="soft"
            icon="refresh"
            @click.stop="openDrawer(row, 'reassign')"
          >
            改派
          </CfgButton>
          <CfgButton size="sm" variant="ghost" icon="clipboard" @click.stop="openRecords(row)">
            记录
          </CfgButton>
        </div>
      </template>
    </AppTable>

    <div class="wo-pager">
      <AppPagination
        :page="page"
        :page-size="pageSize"
        :total="list.data.value.total"
        @update:page="changePage"
        @update:page-size="changePageSize"
      />
    </div>

    <!-- 批量派工 -->
    <AppModal
      :open="batchOpen"
      title="批量派工"
      :width="560"
      :loading="batchSaving"
      confirm-text="确认派工"
      @close="batchOpen = false"
      @confirm="submitBatch"
    >
      <div class="cfg-stack">
        <div class="wo-batch-brief">
          已选择 <b>{{ selectedDispatchable.length }}</b> 条任务
          <span class="wo-muted">（不可派工的行已自动排除）</span>
        </div>

        <CfgField label="指派对象类型">
          <div class="wo-seg">
            <button
              type="button"
              class="wo-seg__item"
              :class="{ 'is-active': batchForm.assigneeType === 'EMPLOYEE' }"
              @click="switchAssigneeType('EMPLOYEE')"
            >
              员工
            </button>
            <button
              type="button"
              class="wo-seg__item"
              :class="{ 'is-active': batchForm.assigneeType === 'TEAM' }"
              @click="switchAssigneeType('TEAM')"
            >
              班组
            </button>
          </div>
        </CfgField>

        <CfgField
          label="搜索"
          :hint="batchForm.assigneeType === 'EMPLOYEE' ? '按姓名/工号过滤' : '按班组名称过滤'"
        >
          <input
            v-model="batchKeyword"
            class="cfg-input"
            type="search"
            placeholder="输入关键字后回车"
            @keyup.enter="loadBatchOptions"
          />
        </CfgField>

        <CfgField :label="batchForm.assigneeType === 'EMPLOYEE' ? '员工' : '班组'">
          <select v-model.number="batchForm.assigneeId" class="cfg-select">
            <option :value="0" disabled>请选择</option>
            <option v-for="option in batchOptions" :key="option.id" :value="option.id">
              {{ option.label }}{{ option.code ? ` (${option.code})` : '' }}
            </option>
          </select>
        </CfgField>

        <CfgField label="派工数量">
          <div class="cfg-stack">
            <label class="wo-radio">
              <input v-model="batchForm.qtyMode" type="radio" value="AUTO" />
              按各任务剩余可派量（推荐）
            </label>
            <label class="wo-radio">
              <input v-model="batchForm.qtyMode" type="radio" value="CUSTOM" />
              统一指定数量
            </label>
            <input
              v-if="batchForm.qtyMode === 'CUSTOM'"
              v-model="batchForm.qty"
              class="cfg-input"
              type="number"
              min="0"
              step="1"
              placeholder="每条任务派工数量"
            />
          </div>
        </CfgField>

        <div v-if="batchFailed.length" class="wo-batch-fail">
          <div class="wo-batch-fail__head">
            已成功 {{ batchDone }} 条，失败 {{ batchFailed.length }} 条：
          </div>
          <ul>
            <li v-for="item in batchFailed" :key="item.id">
              <b>{{ item.label }}</b>：{{ item.message }}
            </li>
          </ul>
        </div>
      </div>
    </AppModal>

    <!-- 派工记录 -->
    <AppModal
      :open="recordsOpen"
      :title="`派工记录 · ${recordsTitle}`"
      :width="720"
      :show-footer="false"
      @close="recordsOpen = false"
    >
      <div v-if="recordsLoading" class="cfg-muted">加载中…</div>
      <div v-else-if="!records.length" class="cfg-empty">暂无派工记录</div>
      <table v-else class="wo-records">
        <thead>
          <tr>
            <th>时间</th>
            <th>动作</th>
            <th>数量</th>
            <th>原指派</th>
            <th>新指派</th>
            <th>原因</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="record in records" :key="record.id">
            <td>{{ formatDateTime(record.createdAt) }}</td>
            <td>{{ record.actionLabel ?? record.action ?? '派工' }}</td>
            <td>{{ formatQty(record.qty ?? 0) }}</td>
            <td>{{ record.fromName ?? '—' }}</td>
            <td>{{ record.toName ?? record.assigneeName ?? '—' }}</td>
            <td>{{ record.reason ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
    </AppModal>

    <WoDispatchDrawer
      :open="drawerOpen"
      :task="currentTask"
      :mode="drawerMode"
      @close="drawerOpen = false"
      @done="onDrawerDone"
    />
  </CfgLayout>
</template>

<style scoped>
.wo-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  margin-bottom: var(--sp-2);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
}
.wo-toolbar__info { font-size: var(--fs-13); color: var(--text-2); }
.wo-toolbar__sel { margin-left: var(--sp-2); color: var(--brand-ink); }
.wo-link {
  margin-left: var(--sp-2);
  background: none;
  border: none;
  padding: 0;
  color: var(--brand-600);
  cursor: pointer;
  font-size: var(--fs-12);
  text-decoration: underline;
}
.wo-cell-main { font-weight: 600; }
.wo-cell-sub { font-size: var(--fs-12); color: var(--text-3); }
.wo-mini-tag {
  display: inline-block;
  margin-left: var(--sp-1);
  padding: 0 4px;
  font-size: var(--fs-10);
  color: var(--brand-600);
  background: var(--brand-50);
  border-radius: var(--r-xs);
}
.wo-qty-line { display: flex; gap: var(--sp-1); font-variant-numeric: tabular-nums; }
.wo-ops { display: flex; gap: var(--sp-1); flex-wrap: nowrap; }
.wo-pager { display: flex; justify-content: flex-end; padding: var(--sp-3) 0; }
.wo-check,
.wo-radio {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--fs-13);
  color: var(--text-2);
  cursor: pointer;
}
.wo-tips {
  margin: 0;
  padding-left: 1.1em;
  font-size: var(--fs-12);
  line-height: 1.7;
  color: var(--text-3);
}
.wo-batch-brief { font-size: var(--fs-13); }
.wo-seg {
  display: inline-flex;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  overflow: hidden;
}
.wo-seg__item {
  padding: 0 var(--sp-3);
  height: var(--ctl-h);
  background: var(--surface);
  border: none;
  cursor: pointer;
  font-size: var(--fs-13);
  color: var(--text-2);
}
.wo-seg__item + .wo-seg__item { border-left: 1px solid var(--line); }
.wo-seg__item.is-active { background: var(--brand-50); color: var(--brand-ink); font-weight: 600; }
.wo-batch-fail {
  padding: var(--sp-3);
  border: 1px solid var(--danger);
  border-radius: var(--r-sm);
  background: color-mix(in srgb, var(--danger) 6%, var(--surface));
  font-size: var(--fs-12);
}
.wo-batch-fail__head { font-weight: 600; color: var(--danger); margin-bottom: var(--sp-1); }
.wo-batch-fail ul { margin: 0; padding-left: 1.1em; line-height: 1.6; color: var(--text-2); }
.wo-records {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-13);
}
.wo-records th,
.wo-records td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--line);
  text-align: left;
}
.wo-records th { color: var(--text-3); font-weight: 600; background: var(--fill-2); }
</style>
