<script setup lang="ts">
/**
 * QC-02 返工单
 *
 * 数据源：`GET /quality/reworks`。状态机：PENDING → IN_PROGRESS → COMPLETED
 * （或 SCRAPPED）。完工必须满足「完成数 + 报废数 = 返工数量」（BR-QC-012），
 * 已完工返工单可回填报工（生成 source=REWORK、is_counted=0 的报工单）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions, formatDate, formatQty, qualityApi } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import { REWORK_STATUS, REWORK_STATUS_TONE, toOptions } from '@/services/qualityTypes'
import type { ReworkOrder, ReworkProcess } from '@/services/qualityTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()

const STATUS_OPTIONS = toOptions(REWORK_STATUS)

const filters = reactive({
  keyword: '',
  status: '',
  productId: '' as string | number,
})
const page = ref(1)
const pageSize = ref(20)

const products = ref<ApiOption[]>([])
const processes = ref<ApiOption[]>([])
const employees = ref<ApiOption[]>([])

const reworks = useAsyncData(
  () =>
    qualityApi.reworks({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      productId: filters.productId || undefined,
    }),
  { list: [] as ReworkOrder[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const counts = useAsyncData(
  async () => {
    const [pending, running, completed, scrapped] = await Promise.all([
      qualityApi.reworks({ page: 1, pageSize: 1, status: 'PENDING' }),
      qualityApi.reworks({ page: 1, pageSize: 1, status: 'IN_PROGRESS' }),
      qualityApi.reworks({ page: 1, pageSize: 1, status: 'COMPLETED' }),
      qualityApi.reworks({ page: 1, pageSize: 1, status: 'SCRAPPED' }),
    ])
    return {
      pending: pending.total,
      running: running.total,
      completed: completed.total,
      scrapped: scrapped.total,
    }
  },
  { pending: 0, running: 0, completed: 0, scrapped: 0 },
)

function reloadAll(): void {
  reworks.reload()
  counts.reload()
}

const totalQty = computed(() =>
  reworks.data.value.list.reduce((sum, row) => sum + Number(row.qty ?? 0), 0),
)
const finishedQty = computed(() =>
  reworks.data.value.list.reduce((sum, row) => sum + Number(row.doneQty ?? 0), 0),
)

const columns: TableColumn[] = [
  { key: 'rwNo', title: '返工单号', minWidth: 150, type: 'text' },
  { key: 'woNo', title: '工单号', minWidth: 140 },
  { key: 'productName', title: '产品', minWidth: 120 },
  { key: 'defectItemName', title: '不良项', minWidth: 110 },
  { key: 'qty', title: '返工数', width: 84, align: 'right', type: 'number' },
  { key: 'doneQty', title: '完成', width: 72, align: 'right', type: 'number' },
  { key: 'scrapQty', title: '报废', width: 72, align: 'right', type: 'number' },
  { key: 'assigneeName', title: '责任人', width: 96 },
  { key: 'planFinishAt', title: '计划完成', width: 116 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'backfilled', title: '回填', width: 84 },
  { key: 'ops', title: '操作', width: 240, fixed: 'right' },
]

function rows(): Record<string, unknown>[] {
  return reworks.data.value.list as unknown as Record<string, unknown>[]
}

/** 表格插槽的 row 为通用 Record，这里收敛成返工单类型。 */
function asRework(row: unknown): ReworkOrder {
  return row as ReworkOrder
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
const drawerOpen = ref(false)
const saving = ref(false)
const editing = ref<ReworkOrder | null>(null)
const formError = ref('')

interface ProcessRow {
  processId: string | number
  planQty: number | string
  doneQty: number | string
}

const form = reactive({
  woNo: '',
  productId: '' as string | number,
  processId: '' as string | number,
  qty: 1 as number | string,
  assigneeEmployeeId: '' as string | number,
  planFinishAt: '',
  reason: '',
  processes: [] as ProcessRow[],
})

function resetForm(): void {
  form.woNo = ''
  form.productId = ''
  form.processId = ''
  form.qty = 1
  form.assigneeEmployeeId = ''
  form.planFinishAt = ''
  form.reason = ''
  form.processes = []
  formError.value = ''
}

function openCreate(): void {
  editing.value = null
  resetForm()
  drawerOpen.value = true
}

async function openEdit(row: ReworkOrder): Promise<void> {
  editing.value = row
  resetForm()
  const detail = await qualityApi.reworkDetail(row.id)
  if (!detail) {
    store.notify('未获取到返工单详情', 'error')
    return
  }
  form.woNo = detail.woNo ?? ''
  form.productId = detail.productId ?? ''
  form.processId = detail.processId ?? ''
  form.qty = detail.qty
  form.assigneeEmployeeId = detail.assigneeEmployeeId ?? ''
  form.planFinishAt = detail.planFinishAt ? String(detail.planFinishAt).slice(0, 10) : ''
  form.reason = detail.reason ?? ''
  form.processes = (detail.processes ?? []).map((item: ReworkProcess) => ({
    processId: item.processId ?? '',
    planQty: item.planQty ?? 0,
    doneQty: item.doneQty ?? 0,
  }))
  drawerOpen.value = true
}

function addProcess(): void {
  form.processes.push({ processId: '', planQty: form.qty || 1, doneQty: 0 })
}

function removeProcess(index: number): void {
  form.processes.splice(index, 1)
}

async function save(): Promise<void> {
  formError.value = ''
  if (Number(form.qty) <= 0) {
    formError.value = '返工数量必须大于 0'
    return
  }
  saving.value = true
  try {
    const payload = {
      woNo: form.woNo || null,
      productId: form.productId ? Number(form.productId) : null,
      processId: form.processId ? Number(form.processId) : null,
      qty: Number(form.qty),
      assigneeEmployeeId: form.assigneeEmployeeId ? Number(form.assigneeEmployeeId) : null,
      planFinishAt: form.planFinishAt || null,
      reason: form.reason || null,
      processes: form.processes.map((item, index) => ({
        seq: index + 1,
        processId: item.processId ? Number(item.processId) : null,
        planQty: Number(item.planQty || 0),
        doneQty: Number(item.doneQty || 0),
      })),
    }
    if (editing.value) {
      await qualityApi.updateRework(editing.value.id, payload)
      store.notify('返工单已更新', 'success')
    } else {
      await qualityApi.createRework(payload)
      store.notify('返工单已创建', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 开工 */
const acting = ref(false)

async function startRework(row: ReworkOrder): Promise<void> {
  acting.value = true
  try {
    await qualityApi.startRework(row.id)
    store.notify(`返工单 ${row.rwNo} 已开工`, 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    acting.value = false
  }
}

/* ------------------------------------------------------------------ 完工 */
const finishOpen = ref(false)
const finishSaving = ref(false)
const finishTarget = ref<ReworkOrder | null>(null)
const finishError = ref('')
const finishForm = reactive({
  doneQty: 0 as number | string,
  scrapQty: 0 as number | string,
  hours: 0 as number | string,
  cost: 0 as number | string,
  scrapReason: '',
})

const finishRest = computed(() => {
  const qty = Number(finishTarget.value?.qty ?? 0)
  return qty - Number(finishForm.doneQty || 0) - Number(finishForm.scrapQty || 0)
})

function openFinish(row: ReworkOrder): void {
  finishTarget.value = row
  finishForm.doneQty = row.qty
  finishForm.scrapQty = 0
  finishForm.hours = row.hours ?? 0
  finishForm.cost = row.cost ?? 0
  finishForm.scrapReason = ''
  finishError.value = ''
  finishOpen.value = true
}

async function submitFinish(): Promise<void> {
  if (!finishTarget.value) return
  finishError.value = ''
  if (finishRest.value !== 0) {
    finishError.value = `完成数 + 报废数必须等于返工数（剩余 ${finishRest.value > 0 ? '+' : ''}${finishRest.value}）`
    return
  }
  finishSaving.value = true
  try {
    await qualityApi.finishRework(finishTarget.value.id, {
      doneQty: Number(finishForm.doneQty || 0),
      scrapQty: Number(finishForm.scrapQty || 0),
      hours: Number(finishForm.hours || 0),
      cost: Number(finishForm.cost || 0),
      scrapReason: finishForm.scrapReason || undefined,
    })
    store.notify('返工单已完工，可回填报工', 'success')
    finishOpen.value = false
    reloadAll()
  } catch (error) {
    finishError.value = errorMessage(error)
  } finally {
    finishSaving.value = false
  }
}

/* ------------------------------------------------------------------ 报废 */
const scrapOpen = ref(false)
const scrapSaving = ref(false)
const scrapTarget = ref<ReworkOrder | null>(null)
const scrapError = ref('')
const scrapForm = reactive({ scrapQty: 0 as number | string, scrapReason: '' })

function openScrap(row: ReworkOrder): void {
  scrapTarget.value = row
  scrapForm.scrapQty = row.qty
  scrapForm.scrapReason = ''
  scrapError.value = ''
  scrapOpen.value = true
}

async function submitScrap(): Promise<void> {
  if (!scrapTarget.value) return
  if (!scrapForm.scrapReason.trim()) {
    scrapError.value = '报废必须填写原因'
    return
  }
  scrapSaving.value = true
  try {
    await qualityApi.scrapRework(scrapTarget.value.id, {
      scrapQty: Number(scrapForm.scrapQty || 0),
      scrapReason: scrapForm.scrapReason.trim(),
    })
    store.notify('返工单已报废', 'success')
    scrapOpen.value = false
    reloadAll()
  } catch (error) {
    scrapError.value = errorMessage(error)
  } finally {
    scrapSaving.value = false
  }
}

/* ------------------------------------------------------------------ 回填 */
const backfilling = ref(false)
const backfillOpen = ref(false)
const backfillError = ref('')
const backfillTarget = ref<ReworkOrder | null>(null)
const backfillForm = reactive({ goodQty: 0 as number | string, hours: 0 as number | string })

function openBackfill(row: ReworkOrder): void {
  backfillTarget.value = row
  backfillForm.goodQty = row.doneQty ?? row.qty
  backfillForm.hours = row.hours ?? 0
  backfillError.value = ''
  backfillOpen.value = true
}

async function submitBackfill(): Promise<void> {
  if (!backfillTarget.value) return
  const goodQty = Number(backfillForm.goodQty || 0)
  if (goodQty <= 0) {
    backfillError.value = '回填数量必须大于 0'
    return
  }
  backfilling.value = true
  try {
    const result = await qualityApi.backfillRework(backfillTarget.value.id, {
      goodQty,
      hours: Number(backfillForm.hours || 0),
    })
    store.notify(`已回填报工${result.reportNo ? `：${result.reportNo}` : ''}`, 'success')
    backfillOpen.value = false
    reloadAll()
  } catch (error) {
    backfillError.value = errorMessage(error)
  } finally {
    backfilling.value = false
  }
}

/* ------------------------------------------------------------------ 其他 */
function applyFilters(): void {
  page.value = 1
  reworks.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.productId = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `返工单-${new Date().toISOString().slice(0, 10)}`,
    ['返工单号', '工单号', '产品', '不良项', '返工数', '完成数', '报废数', '责任人', '计划完成', '状态'],
    ['rwNo', 'woNo', 'productName', 'defectItemName', 'qty', 'doneQty', 'scrapQty', 'assigneeName', 'planFinishAt', 'status'],
    rows(),
  )
}

onMounted(async () => {
  reloadAll()
  const [productList, processList, employeeList] = await Promise.all([
    fetchOptions('product'),
    fetchOptions('process'),
    fetchOptions('employee'),
  ])
  products.value = productList
  processes.value = processList
  employees.value = employeeList
})
</script>

<template>
  <CfgLayout
    page-id="QC-02"
    :loading="reworks.loading.value && !reworks.data.value.list.length"
    :error="reworks.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="待开始" :value="counts.data.value.pending" tone="warn" />
      <QcKpi label="返工中" :value="counts.data.value.running" tone="brand" />
      <QcKpi label="已完成" :value="counts.data.value.completed" />
      <QcKpi label="已报废" :value="counts.data.value.scrapped" tone="danger" />
      <span class="cfg-muted">完工必须交代每一件的去向：完成数 + 报废数 = 返工数。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建返工单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="返工单号 / 工单号 / 不良项">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="产品">
              <select v-model="filters.productId" class="cfg-select" @change="applyFilters">
                <option value="">全部产品</option>
                <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">本页汇总</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>返工数量</span>
            <span class="cfg-mono">{{ formatQty(totalQty) }}</span>
          </div>
          <div class="cfg-row">
            <span>已完成</span>
            <span class="cfg-mono">{{ formatQty(finishedQty) }}</span>
          </div>
          <div class="cfg-row">
            <span>完成率</span>
            <span class="cfg-mono">{{ totalQty ? `${((finishedQty / totalQty) * 100).toFixed(1)}%` : '—' }}</span>
          </div>
          <div class="cfg-row">
            <span>不良来源</span>
            <RouterLink class="cfg-link" to="/qc/QC-01">不良品记录</RouterLink>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        返工单列表
        <span class="cfg-muted">共 {{ reworks.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="reworks.loading.value"
          testid="qc-02-rework-table"
          :empty="{ type: 'default', title: '暂无返工单', description: '可由不良品「处置为返工」自动生成，或手工新建' }"
        >
          <template #cell-rwNo="{ value }">
            <span class="cfg-mono" style="font-weight: 600">{{ value }}</span>
          </template>
          <template #cell-woNo="{ value }">
            <span :class="value ? 'cfg-mono' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-defectItemName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '手工返工' }}</span>
          </template>
          <template #cell-qty="{ value }">
            <span class="cfg-mono">{{ formatQty(value) }}</span>
          </template>
          <template #cell-doneQty="{ value }">
            <span class="cfg-mono">{{ formatQty(value) }}</span>
          </template>
          <template #cell-scrapQty="{ value }">
            <span class="cfg-mono" :class="Number(value) > 0 ? 'cfg-danger' : 'cfg-muted'">{{ formatQty(value) }}</span>
          </template>
          <template #cell-assigneeName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '未指派' }}</span>
          </template>
          <template #cell-planFinishAt="{ value }">
            <span class="cfg-muted">{{ formatDate(value) }}</span>
          </template>
          <template #cell-status="{ value }">
            <QcStatusTag :code="String(value)" :dict="REWORK_STATUS" :tones="REWORK_STATUS_TONE" dot />
          </template>
          <template #cell-backfilled="{ value }">
            <AppTag v-if="Number(value)" tone="done" size="sm">已回填</AppTag>
            <span v-else class="cfg-muted">未回填</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="row.status === 'PENDING'"
                tone="brand"
                icon="check"
                @click.stop="startRework(asRework(row))"
              >
                开工
              </CfgAction>
              <CfgAction
                v-if="row.status === 'IN_PROGRESS'"
                tone="brand"
                icon="check"
                @click.stop="openFinish(asRework(row))"
              >
                完工
              </CfgAction>
              <CfgAction
                v-if="row.status === 'COMPLETED' && !Number(row.backfilled)"
                tone="neutral"
                icon="refresh"
                @click.stop="openBackfill(asRework(row))"
              >
                回填报工
              </CfgAction>
              <CfgAction v-if="row.status === 'PENDING'" tone="neutral" icon="edit" @click.stop="openEdit(asRework(row))">
                编辑
              </CfgAction>
              <CfgAction
                v-if="row.status === 'PENDING' || row.status === 'IN_PROGRESS'"
                tone="danger"
                icon="close"
                @click.stop="openScrap(asRework(row))"
              >
                报废
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="reworks.data.value.total"
            @change="reworks.reload()"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态流转</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>待开始</span><span class="cfg-muted">可编辑、可报废</span></div>
          <div class="cfg-row"><span>返工中</span><span class="cfg-muted">完工或报废</span></div>
          <div class="cfg-row"><span>已完成</span><span class="cfg-muted">可回填报工（仅一次）</span></div>
          <div class="cfg-row"><span>已报废</span><span class="cfg-muted">终态，不计入产出</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">返工成本</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>工时</span><span class="cfg-muted">完工时录入，用于成本核算</span></div>
          <div class="cfg-row"><span>报废原因</span><span class="cfg-muted">必填，进入不良分析</span></div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑返工单 · ${editing.rwNo}` : '新建返工单'"
    :width="640"
    :loading="saving"
    :confirm-text="editing ? '保存修改' : '创建返工单'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="qc-section-title">返工信息</div>
      <div class="qc-grid">
        <CfgField label="工单号" hint="可留空，表示无关联工单">
          <input v-model="form.woNo" class="cfg-input" placeholder="如 WO2026103001" />
        </CfgField>
        <CfgField label="返工数量" required hint="必须大于 0">
          <input v-model="form.qty" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField label="产品">
          <select v-model="form.productId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="责任工序">
          <select v-model="form.processId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="返工责任人">
          <select v-model="form.assigneeEmployeeId" class="cfg-select">
            <option value="">暂不指定</option>
            <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="计划完成日期">
          <input v-model="form.planFinishAt" class="cfg-input" type="date" />
        </CfgField>
      </div>
      <CfgField label="返工原因">
        <textarea v-model="form.reason" class="cfg-input" rows="2" placeholder="如：尺寸超差需返修" />
      </CfgField>

      <div class="qc-section-title">
        返工工序
        <span class="qc-section-title__hint">计划数之和应等于返工数量</span>
        <span style="margin-left: auto">
          <CfgButton variant="ghost" icon="plus" size="sm" @click="addProcess">添加工序</CfgButton>
        </span>
      </div>
      <table v-if="form.processes.length" class="qc-subtable">
        <thead>
          <tr>
            <th style="width: 40px">#</th>
            <th>工序</th>
            <th style="width: 96px">计划数</th>
            <th style="width: 96px">完成数</th>
            <th style="width: 60px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in form.processes" :key="index">
            <td>{{ index + 1 }}</td>
            <td>
              <select v-model="item.processId" class="cfg-select">
                <option value="">请选择工序</option>
                <option v-for="proc in processes" :key="proc.id" :value="proc.id">{{ proc.label }}</option>
              </select>
            </td>
            <td><input v-model="item.planQty" class="cfg-input" type="number" min="0" /></td>
            <td><input v-model="item.doneQty" class="cfg-input" type="number" min="0" /></td>
            <td>
              <CfgAction tone="danger" icon="trash" @click="removeProcess(index)">删除</CfgAction>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="cfg-muted">尚未添加返工工序；仅登记返工总量也可保存。</div>
    </div>
  </AppDrawer>

  <!-- 完工 -->
  <AppModal
    :open="finishOpen"
    title="返工完工"
    :width="560"
    :loading="finishSaving"
    confirm-text="确认完工"
    @close="finishOpen = false"
    @confirm="submitFinish"
  >
    <div class="cfg-stack">
      <div v-if="finishError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ finishError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">返工单</span>
        <span class="cfg-kv__value cfg-mono">{{ finishTarget?.rwNo }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">返工数量</span>
        <span class="cfg-kv__value cfg-mono">{{ formatQty(finishTarget?.qty) }}</span>
      </div>
      <div class="qc-grid">
        <CfgField label="完成数（合格）" required>
          <input v-model="finishForm.doneQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="报废数" required>
          <input v-model="finishForm.scrapQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="实际工时(h)">
          <input v-model="finishForm.hours" class="cfg-input" type="number" min="0" step="0.5" />
        </CfgField>
        <CfgField label="返工成本(元)">
          <input v-model="finishForm.cost" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
      </div>
      <div v-if="finishRest !== 0" class="cfg-alert">
        <span class="cfg-alert__text">
          完成 + 报废 = {{ formatQty(Number(finishForm.doneQty || 0) + Number(finishForm.scrapQty || 0)) }}，
          返工数 {{ formatQty(finishTarget?.qty) }}，还差 {{ formatQty(finishRest) }} 件未交代去向
        </span>
      </div>
      <div v-else class="cfg-chip">
        数量已对齐：{{ formatQty(Number(finishForm.doneQty || 0)) }} 合格 +
        {{ formatQty(Number(finishForm.scrapQty || 0)) }} 报废 =
        {{ formatQty(finishTarget?.qty) }}
      </div>
      <CfgField v-if="Number(finishForm.scrapQty) > 0" label="报废原因" required>
        <textarea v-model="finishForm.scrapReason" class="cfg-input" rows="2" placeholder="报废原因必填" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 报废 -->
  <AppModal
    :open="scrapOpen"
    title="整单报废"
    :width="480"
    :loading="scrapSaving"
    confirm-text="确认报废"
    confirm-variant="danger"
    @close="scrapOpen = false"
    @confirm="submitScrap"
  >
    <div class="cfg-stack">
      <div v-if="scrapError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ scrapError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">报废后返工单进入终态，数量不计入工序产出，并关闭关联不良记录。</p>
      <CfgField label="报废数量">
        <input v-model="scrapForm.scrapQty" class="cfg-input" type="number" min="0" step="1" />
      </CfgField>
      <CfgField label="报废原因" required>
        <textarea v-model="scrapForm.scrapReason" class="cfg-input" rows="3" placeholder="如：返修后仍不达标" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 回填报工 -->
  <AppModal
    :open="backfillOpen"
    title="回填报工"
    :width="480"
    :loading="backfilling"
    confirm-text="确认回填"
    @close="backfillOpen = false"
    @confirm="submitBackfill"
  >
    <div class="cfg-stack">
      <div v-if="backfillError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ backfillError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">
        将按返工完成数生成一条来源为「返工」的报工单（不计入工序产出累计，仅用于工时与返工成本统计）。
      </p>
      <div class="cfg-kv">
        <span class="cfg-kv__label">返工单号</span>
        <span class="cfg-kv__value cfg-mono">{{ backfillTarget?.rwNo ?? '—' }}</span>
      </div>
      <CfgField label="回填数量" required>
        <input v-model="backfillForm.goodQty" class="cfg-input" type="number" min="0" step="1" />
      </CfgField>
      <CfgField label="回填工时(小时)">
        <input v-model="backfillForm.hours" class="cfg-input" type="number" min="0" step="0.5" />
      </CfgField>
    </div>
  </AppModal>
</template>
