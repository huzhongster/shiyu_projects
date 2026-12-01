<script setup lang="ts">
/**
 * WO-09 委外单管理。
 *
 * 生命周期：DRAFT（待发出）→ SENT（已发出）→ PARTIAL（部分回厂）→ RETURNED（已回厂）
 * → CLOSED（已关闭）；DRAFT 可直接取消/删除。
 * 动作可见性由后端 `allowedEvents` 决定；回厂数量上限 = 委外数量 - 已回厂 - 不良，
 * 由后端二次校验（超出返回 QTY_RULE）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { supplierApi, warehouseApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import {
  formatDate,
  formatMoney,
  formatQty,
  outsourceApi,
  taskApi,
  toNumber,
} from '@/services/workOrderApi'
import type { OutsourceOrder, WorkOrderTask } from '@/services/workOrderApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '../components/WoKpi.vue'
import WoProgress from '../components/WoProgress.vue'
import { osStatusLabel, osStatusTone } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const store = useAppStore()

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)

const filters = reactive({ keyword: '', status: '', supplierId: 0, expectFrom: '', expectTo: '' })

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    supplierId: filters.supplierId || undefined,
    expectReturnAtStart: filters.expectFrom || undefined,
    expectReturnAtEnd: filters.expectTo || undefined,
    sort: '-createdAt',
  }
}

const list = useAsyncData(
  () => outsourceApi.list(query()),
  { list: [] as OutsourceOrder[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(async () => {
  const codes = ['DRAFT', 'SENT', 'PARTIAL', 'RETURNED'] as const
  const pages = await Promise.all(codes.map((status) => outsourceApi.list({ status, pageSize: 1 })))
  return codes.reduce<Record<string, number>>((acc, code, index) => {
    acc[code] = pages[index]?.total ?? 0
    return acc
  }, {})
}, {} as Record<string, number>)

const rows = computed(() => list.data.value.list)
const pageAmount = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.amount), 0))
const overdueCount = computed(() => rows.value.filter((row) => row.isOverdue).length)

const columns: TableColumn[] = [
  { key: 'osNo', title: '委外单号', width: 156 },
  { key: 'supplierName', title: '供应商', minWidth: 150 },
  { key: 'item', title: '产品 / 工序', minWidth: 180 },
  { key: 'qtyInfo', title: '委外 / 已回 / 不良', width: 168 },
  { key: 'percent', title: '回厂进度', width: 140 },
  { key: 'status', title: '状态', width: 104 },
  { key: 'expectReturnAt', title: '期望回厂', width: 118 },
  { key: 'amount', title: '金额', width: 110, align: 'right' },
  { key: 'ops', title: '操作', width: 210, fixed: 'right' },
]

const statusOptions: Record<string, string> = {
  DRAFT: '待发出',
  SENT: '已发出',
  PARTIAL: '部分回厂',
  RETURNED: '已回厂',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}

function hasEvent(row: OutsourceOrder, code: string): boolean {
  return (row.allowedEvents ?? []).includes(code)
}

function reloadAll(): void {
  void list.reload()
  void counts.reload()
}

function search(): void {
  page.value = 1
  void list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.supplierId = 0
  filters.expectFrom = ''
  filters.expectTo = ''
  search()
}

async function act(row: OutsourceOrder, run: () => Promise<unknown>, message: string): Promise<void> {
  acting.value = row.id
  try {
    await run()
    store.notify(`${row.osNo} ${message}`, 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

/* ------------------------------------------------- 二次确认（取消 / 删除） */
const confirmTarget = ref<OutsourceOrder | null>(null)
const confirmMode = ref<'cancel' | 'delete'>('delete')

const confirmTitle = computed(() =>
  confirmMode.value === 'delete' ? '删除委外单' : '取消委外单',
)
const confirmMessage = computed(() =>
  confirmMode.value === 'delete'
    ? '删除后单号不复用，任务上的委外占用会一并释放。'
    : '取消后单据保留在列表中，但不再计入在制委外，也不会回写任务。',
)

function askAction(row: OutsourceOrder, mode: 'cancel' | 'delete'): void {
  confirmTarget.value = row
  confirmMode.value = mode
}

async function submitConfirm(): Promise<void> {
  const row = confirmTarget.value
  if (!row) return
  const remove = confirmMode.value === 'delete'
  await act(
    row,
    () => (remove ? outsourceApi.remove(Number(row.id)) : outsourceApi.cancel(Number(row.id))),
    remove ? '已删除' : '已取消',
  )
  confirmTarget.value = null
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const saving = ref(false)
const suppliers = ref<MasterOption[]>([])
const tasks = ref<WorkOrderTask[]>([])
const taskLoading = ref(false)
const supplierKeyword = ref('')

const createForm = reactive({
  taskId: 0,
  supplierId: 0,
  qty: '0',
  unitPrice: '0',
  expectReturnAt: '',
  note: '',
})

async function loadSuppliers(): Promise<void> {
  try {
    suppliers.value = await supplierApi.options(supplierKeyword.value.trim() || undefined)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function loadTasks(): Promise<void> {
  taskLoading.value = true
  try {
    const page1 = await taskApi.list({ pageSize: 200, status: 'PENDING,READY,DISPATCHED,RUNNING' })
    tasks.value = page1.list.filter((task) => !task.outsourceOrderId)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    taskLoading.value = false
  }
}

function openCreate(): void {
  createForm.taskId = 0
  createForm.supplierId = 0
  createForm.qty = '0'
  createForm.unitPrice = '0'
  createForm.expectReturnAt = ''
  createForm.note = ''
  createOpen.value = true
  void loadSuppliers()
  void loadTasks()
}

const selectedTask = computed(() => tasks.value.find((task) => task.id === createForm.taskId) ?? null)

function onTaskChange(): void {
  const task = selectedTask.value
  createForm.qty = task ? String(task.remainingQty ?? toNumber(task.planQty) - toNumber(task.goodQty)) : '0'
}

async function submitCreate(): Promise<void> {
  if (!createForm.taskId) {
    store.notify('请选择要委外的工序任务', 'warning')
    return
  }
  if (!createForm.supplierId) {
    store.notify('请选择供应商', 'warning')
    return
  }
  if (toNumber(createForm.qty) <= 0) {
    store.notify('委外数量必须大于 0', 'warning')
    return
  }
  saving.value = true
  try {
    await outsourceApi.create({
      taskId: createForm.taskId,
      supplierId: createForm.supplierId,
      qty: toNumber(createForm.qty),
      unitPrice: toNumber(createForm.unitPrice),
      expectReturnAt: createForm.expectReturnAt || undefined,
      note: createForm.note || undefined,
    })
    createOpen.value = false
    store.notify('委外单已创建', 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 回厂 */
const receiveOpen = ref(false)
const current = ref<OutsourceOrder | null>(null)
const warehouses = ref<MasterOption[]>([])
const receiveForm = reactive({ qty: '0', defectQty: '0', note: '', postStock: false, warehouseId: 0 })

const receiveRemaining = computed(() => {
  const row = current.value
  if (!row) return 0
  return Math.max(0, toNumber(row.qty) - toNumber(row.returnedQty) - toNumber(row.defectQty))
})

function openReceive(row: OutsourceOrder): void {
  current.value = row
  receiveForm.qty = String(receiveRemaining.value)
  receiveForm.defectQty = '0'
  receiveForm.note = ''
  receiveForm.postStock = false
  receiveForm.warehouseId = 0
  receiveOpen.value = true
  void loadWarehouses()
}

async function loadWarehouses(): Promise<void> {
  if (warehouses.value.length) return
  try {
    const page1 = await warehouseApi.list({ pageSize: 100 })
    warehouses.value = page1.list.map((row) => ({ id: row.id, label: row.name, code: row.code ?? null }))
  } catch {
    warehouses.value = []
  }
}

async function submitReceive(): Promise<void> {
  const row = current.value
  if (!row) return
  saving.value = true
  try {
    await outsourceApi.receive(row.id, {
      qty: toNumber(receiveForm.qty),
      defectQty: toNumber(receiveForm.defectQty),
      note: receiveForm.note || undefined,
      postStock: receiveForm.postStock && receiveForm.warehouseId > 0,
      warehouseId: receiveForm.warehouseId || undefined,
    })
    receiveOpen.value = false
    store.notify('回厂已登记', 'success')
    reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="WO-09"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <WoKpi label="待发出" :value="counts.data.value.DRAFT ?? 0" tone="warn" />
      <WoKpi label="在制委外" :value="(counts.data.value.SENT ?? 0) + (counts.data.value.PARTIAL ?? 0)" tone="brand" />
      <WoKpi label="已回厂" :value="counts.data.value.RETURNED ?? 0" tone="done" />
      <WoKpi label="本页逾期" :value="overdueCount" tone="danger" />
      <WoKpi label="本页委外金额" :value="formatMoney(pageAmount)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建委外单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="委外单号 / 供应商">
              <input v-model="filters.keyword" class="cfg-input" type="search" placeholder="回车查询" @keyup.enter="search" />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="search">
                <option value="">全部状态</option>
                <option v-for="(label, code) in statusOptions" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <CfgField label="期望回厂">
              <div class="cfg-stack">
                <input v-model="filters.expectFrom" class="cfg-input" type="date" @change="search" />
                <input v-model="filters.expectTo" class="cfg-input" type="date" @change="search" />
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
        <div class="cfg-panel__head">委外说明</div>
        <div class="cfg-panel__body">
          <p class="wo-toolbar-note">
            新建委外单后需「发出」才计入在制；「回厂」可分批登记，登记后工序任务的可派工数量随之增加。
            勾选「回厂同时入库」会生成一张委外入库单，库存立即增加。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        委外单
        <span class="cfg-muted">共 {{ list.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows as unknown as Record<string, unknown>[]"
          :columns="columns"
          row-key="id"
          :loading="list.loading.value"
          :show-index="false"
          testid="wo-09-table"
          empty="暂无委外单"
        >
          <template #cell-osNo="{ row }">
            <span class="cfg-mono">{{ row.osNo }}</span>
            <div class="cfg-muted">{{ row.woNo ?? '—' }}</div>
          </template>
          <template #cell-supplierName="{ row }">
            <div>{{ row.supplierName ?? '—' }}</div>
            <div class="cfg-muted">{{ row.supplierContact ?? '' }} {{ row.supplierPhone ?? '' }}</div>
          </template>
          <template #cell-item="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">{{ row.processName ?? '—' }} · 工序#{{ row.taskSeq ?? '-' }}</div>
          </template>
          <template #cell-qtyInfo="{ row }">
            <span class="num">{{ formatQty(row.qty) }}</span>
            <span class="cfg-muted"> / </span>
            <span class="num wo-ok">{{ formatQty(row.returnedQty) }}</span>
            <span class="cfg-muted"> / </span>
            <span class="num" :class="toNumber(row.defectQty) > 0 ? 'wo-shortage' : 'cfg-muted'">{{ formatQty(row.defectQty) }}</span>
          </template>
          <template #cell-percent="{ row }">
            <WoProgress :percent="toNumber(row.percent)" :done="row.status === 'RETURNED' || row.status === 'CLOSED'" :warn="Boolean(row.isOverdue)" />
            <div class="cfg-muted">待回 {{ formatQty(row.remainingQty) }}</div>
          </template>
          <template #cell-status="{ row }">
            <AppTag :tone="osStatusTone(row.status)" size="sm">{{ row.statusLabel || osStatusLabel(row.status) }}</AppTag>
          </template>
          <template #cell-expectReturnAt="{ row }">
            <span class="cfg-mono">{{ formatDate(row.expectReturnAt) }}</span>
            <div v-if="row.isOverdue" class="wo-shortage" style="font-size: var(--fs-12)">已逾期</div>
          </template>
          <template #cell-amount="{ row }">
            <span class="num">{{ formatMoney(row.amount) }}</span>
            <div class="cfg-muted">单价 {{ formatMoney(row.unitPrice) }}</div>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <button
                v-if="hasEvent(row as unknown as OutsourceOrder, 'SEND')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as OutsourceOrder, () => outsourceApi.send(Number(row.id)), '已发出')"
              >发出</button>
              <button
                v-if="hasEvent(row as unknown as OutsourceOrder, 'RECEIVE')"
                class="cfg-link"
                type="button"
                @click="openReceive(row as unknown as OutsourceOrder)"
              >回厂</button>
              <button
                v-if="hasEvent(row as unknown as OutsourceOrder, 'CLOSE')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="act(row as unknown as OutsourceOrder, () => outsourceApi.close(Number(row.id)), '已关闭')"
              >关闭</button>
              <button
                v-if="hasEvent(row as unknown as OutsourceOrder, 'CANCEL')"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="askAction(row as unknown as OutsourceOrder, 'cancel')"
              >取消</button>
              <button
                v-if="row.status === 'DRAFT'"
                class="cfg-link cfg-link--danger"
                type="button"
                :disabled="acting === Number(row.id)"
                @click="askAction(row as unknown as OutsourceOrder, 'delete')"
              >删除</button>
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

  <!-- 新建 -->
  <AppModal
    :open="createOpen"
    title="新建委外单"
    :width="720"
    :loading="saving"
    confirm-text="创建"
    @close="createOpen = false"
    @confirm="submitCreate"
  >
    <div class="cfg-stack">
      <CfgField label="委外工序任务" :hint="taskLoading ? '加载中…' : '仅列出未委外的在制工序'">
        <select v-model.number="createForm.taskId" class="cfg-select" @change="onTaskChange">
          <option :value="0" disabled>请选择工序任务</option>
          <option v-for="task in tasks" :key="task.id" :value="task.id">
            {{ task.woNo ?? `#${task.woId}` }} · {{ task.processName ?? '工序' }} ·
            未完成 {{ formatQty(task.remainingQty) }}
          </option>
        </select>
      </CfgField>
      <div class="cfg-inline">
        <CfgField label="供应商">
          <select v-model.number="createForm.supplierId" class="cfg-select">
            <option :value="0" disabled>请选择供应商</option>
            <option v-for="option in suppliers" :key="option.id" :value="option.id">
              {{ option.label }}{{ option.code ? ` (${option.code})` : '' }}
            </option>
          </select>
        </CfgField>
        <CfgField label="委外数量">
          <input v-model="createForm.qty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
      </div>
      <div class="cfg-inline">
        <CfgField label="委外单价">
          <input v-model="createForm.unitPrice" class="cfg-input" type="number" min="0" step="0.01" />
        </CfgField>
        <CfgField label="期望回厂">
          <input v-model="createForm.expectReturnAt" class="cfg-input" type="date" />
        </CfgField>
      </div>
      <CfgField label="备注">
        <input v-model="createForm.note" class="cfg-input" placeholder="选填" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 回厂 -->
  <AppModal
    :open="receiveOpen"
    title="登记回厂"
    :width="560"
    :loading="saving"
    confirm-text="确认回厂"
    @close="receiveOpen = false"
    @confirm="submitReceive"
  >
    <div class="cfg-stack">
      <div class="cfg-muted">
        {{ current?.osNo }} · {{ current?.productName ?? '' }} · 待回 {{ formatQty(receiveRemaining) }}
      </div>
      <div class="cfg-inline">
        <CfgField label="合格数量">
          <input v-model="receiveForm.qty" class="cfg-input" type="number" min="0" :max="receiveRemaining" step="1" />
        </CfgField>
        <CfgField label="不良数量">
          <input v-model="receiveForm.defectQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
      </div>
      <label class="cfg-inline">
        <input v-model="receiveForm.postStock" type="checkbox" />
        <span>回厂同时入库</span>
      </label>
      <CfgField v-if="receiveForm.postStock" label="入库仓库">
        <select v-model.number="receiveForm.warehouseId" class="cfg-select">
          <option :value="0" disabled>请选择仓库</option>
          <option v-for="option in warehouses" :key="option.id" :value="option.id">{{ option.label }}</option>
        </select>
      </CfgField>
      <CfgField label="备注">
        <input v-model="receiveForm.note" class="cfg-input" placeholder="选填" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 取消 / 删除二次确认 -->
  <AppModal
    :open="!!confirmTarget"
    :title="confirmTitle"
    :width="480"
    :loading="acting === Number(confirmTarget?.id ?? 0)"
    :confirm-variant="confirmMode === 'delete' ? 'danger' : 'primary'"
    confirm-text="确定"
    @close="confirmTarget = null"
    @confirm="submitConfirm"
  >
    <div class="cfg-stack">
      <div class="cfg-text">
        {{ confirmTarget?.osNo }} · {{ confirmTarget?.productName ?? '' }} · 委外
        {{ formatQty(confirmTarget?.qty) }}
      </div>
      <p class="cfg-muted">{{ confirmMessage }}</p>
    </div>
  </AppModal>
</template>
