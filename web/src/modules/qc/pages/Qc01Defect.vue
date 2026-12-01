<script setup lang="ts">
/**
 * QC-01 不良品记录
 *
 * 数据源：`GET /quality/defects`（分页，支持 keyword/status/handling/productId/
 * occurredAtStart/occurredAtEnd）、`GET /quality/defects/stats`（不良项帕累托）。
 * 写操作：登记、修改（仅责任归属/备注）、处置（返工自动建返工单）、作废（必填原因）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions, formatDateTime, formatQty, qualityApi } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import {
  DEFECT_HANDLING,
  DEFECT_RESPONSIBILITY,
  DEFECT_SOURCE,
  DEFECT_STATUS,
  DEFECT_STATUS_TONE,
  toOptions,
} from '@/services/qualityTypes'
import type { DefectRecord } from '@/services/qualityTypes'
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

const STATUS_OPTIONS = toOptions(DEFECT_STATUS)
const HANDLING_OPTIONS = toOptions(DEFECT_HANDLING)
const RESPONSIBILITY_OPTIONS = toOptions(DEFECT_RESPONSIBILITY)

const filters = reactive({
  keyword: '',
  status: '',
  handling: '',
  productId: '' as string | number,
  occurredAtStart: '',
  occurredAtEnd: '',
})
const page = ref(1)
const pageSize = ref(20)

const products = ref<ApiOption[]>([])
const processes = ref<ApiOption[]>([])
const defectItems = ref<ApiOption[]>([])
const employees = ref<ApiOption[]>([])

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    handling: filters.handling || undefined,
    productId: filters.productId || undefined,
    occurredAtStart: filters.occurredAtStart ? `${filters.occurredAtStart} 00:00:00` : undefined,
    occurredAtEnd: filters.occurredAtEnd ? `${filters.occurredAtEnd} 00:00:00` : undefined,
  }
}

const defects = useAsyncData(() => qualityApi.defects(query()), {
  list: [] as DefectRecord[],
  total: 0,
  page: 1,
  pageSize: 20,
  totalPages: 1,
})

const counts = useAsyncData(
  async () => {
    const [open, handling, closed, total] = await Promise.all([
      qualityApi.defects({ page: 1, pageSize: 1, status: 'OPEN' }),
      qualityApi.defects({ page: 1, pageSize: 1, status: 'HANDLING' }),
      qualityApi.defects({ page: 1, pageSize: 1, status: 'CLOSED' }),
      qualityApi.defects({ page: 1, pageSize: 1 }),
    ])
    return { open: open.total, handling: handling.total, closed: closed.total, total: total.total }
  },
  { open: 0, handling: 0, closed: 0, total: 0 },
)

const stats = useAsyncData(() => qualityApi.defectStats(), { total: 0, list: [] as Array<{ name: string; qty: number }> })

function reloadAll(): void {
  defects.reload()
  counts.reload()
  stats.reload()
}

const topDefect = computed(() => stats.data.value.list[0] ?? null)

/* ------------------------------------------------------------------ 表格 */
const columns: TableColumn[] = [
  { key: 'woNo', title: '工单号', minWidth: 140, type: 'text' },
  { key: 'productName', title: '产品', minWidth: 120 },
  { key: 'processName', title: '工序', width: 90 },
  { key: 'defectItemName', title: '不良项', minWidth: 110 },
  { key: 'qty', title: '数量', width: 76, align: 'right', type: 'number' },
  { key: 'responsibility', title: '责任归属', width: 110 },
  { key: 'source', title: '来源', width: 100 },
  { key: 'finderName', title: '发现人', width: 90 },
  { key: 'occurredAt', title: '发现时间', width: 140 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'handling', title: '处置', width: 96 },
  { key: 'ops', title: '操作', width: 200, fixed: 'right' },
]

function rows(): Record<string, unknown>[] {
  return defects.data.value.list as unknown as Record<string, unknown>[]
}

/** 表格插槽的 row 为通用 Record，这里收敛成解陷类型。 */
function asDefect(row: unknown): DefectRecord {
  return row as DefectRecord
}

/* ------------------------------------------------------------------ 登记/编辑 */
const drawerOpen = ref(false)
const saving = ref(false)
const editing = ref<DefectRecord | null>(null)
const formError = ref('')

const form = reactive({
  defectItemId: '' as string | number,
  productId: '' as string | number,
  processId: '' as string | number,
  qty: 1 as number | string,
  responsibility: 'SELF',
  finderId: '' as string | number,
  occurredAt: new Date().toISOString().slice(0, 10),
  remark: '',
})

function resetForm(): void {
  form.defectItemId = ''
  form.productId = ''
  form.processId = ''
  form.qty = 1
  form.responsibility = 'SELF'
  form.finderId = ''
  form.occurredAt = new Date().toISOString().slice(0, 10)
  form.remark = ''
  formError.value = ''
}

function openCreate(): void {
  editing.value = null
  resetForm()
  drawerOpen.value = true
}

function openEdit(row: DefectRecord): void {
  editing.value = row
  resetForm()
  form.responsibility = row.responsibility ?? 'SELF'
  form.remark = row.remark ?? ''
  drawerOpen.value = true
}

async function save(): Promise<void> {
  formError.value = ''
  if (!editing.value && !form.defectItemId) {
    formError.value = '请选择不良项'
    return
  }
  if (Number(form.qty) <= 0) {
    formError.value = '不良数量必须大于 0'
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      await qualityApi.updateDefect(editing.value.id, {
        responsibility: form.responsibility,
        remark: form.remark || null,
      })
      store.notify('不良品记录已更新', 'success')
    } else {
      await qualityApi.createDefect({
        defectItemId: form.defectItemId ? Number(form.defectItemId) : null,
        productId: form.productId ? Number(form.productId) : null,
        processId: form.processId ? Number(form.processId) : null,
        qty: Number(form.qty),
        responsibility: form.responsibility,
        finderId: form.finderId ? Number(form.finderId) : null,
        occurredAt: form.occurredAt ? `${form.occurredAt} 00:00:00` : null,
        remark: form.remark || null,
      })
      store.notify('不良品记录已登记，可在列表中处置', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 处置 */
const handleOpen = ref(false)
const handleSaving = ref(false)
const handleTarget = ref<DefectRecord | null>(null)
const handleForm = reactive({
  handling: 'REWORK',
  note: '',
  reworkQty: '' as number | string,
  assigneeEmployeeId: '' as string | number,
  planFinishAt: '',
})
const handleError = ref('')

function openHandle(row: DefectRecord): void {
  handleTarget.value = row
  handleForm.handling = 'REWORK'
  handleForm.note = ''
  handleForm.reworkQty = row.qty
  handleForm.assigneeEmployeeId = ''
  handleForm.planFinishAt = ''
  handleError.value = ''
  handleOpen.value = true
}

async function submitHandle(): Promise<void> {
  if (!handleTarget.value) return
  handleError.value = ''
  handleSaving.value = true
  try {
    await qualityApi.handleDefect(handleTarget.value.id, {
      handling: handleForm.handling,
      note: handleForm.note || null,
      reworkQty: handleForm.handling === 'REWORK' ? Number(handleForm.reworkQty || handleTarget.value.qty) : undefined,
      assigneeEmployeeId: handleForm.assigneeEmployeeId ? Number(handleForm.assigneeEmployeeId) : undefined,
      planFinishAt: handleForm.planFinishAt || undefined,
    })
    store.notify(
      handleForm.handling === 'REWORK' ? '已处置为返工，并自动生成返工单' : '不良品已处置',
      'success',
    )
    handleOpen.value = false
    reloadAll()
  } catch (error) {
    handleError.value = errorMessage(error)
  } finally {
    handleSaving.value = false
  }
}

/* ------------------------------------------------------------------ 作废 */
const voidOpen = ref(false)
const voidSaving = ref(false)
const voidTarget = ref<DefectRecord | null>(null)
const voidReason = ref('')
const voidError = ref('')

function openVoid(row: DefectRecord): void {
  voidTarget.value = row
  voidReason.value = ''
  voidError.value = ''
  voidOpen.value = true
}

async function submitVoid(): Promise<void> {
  if (!voidTarget.value) return
  if (!voidReason.value.trim()) {
    voidError.value = '作废必须填写原因'
    return
  }
  voidSaving.value = true
  try {
    await qualityApi.voidDefect(voidTarget.value.id, voidReason.value.trim())
    store.notify('不良品记录已作废', 'success')
    voidOpen.value = false
    reloadAll()
  } catch (error) {
    voidError.value = errorMessage(error)
  } finally {
    voidSaving.value = false
  }
}

/* ------------------------------------------------------------------ 其他 */
function applyFilters(): void {
  page.value = 1
  defects.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.handling = ''
  filters.productId = ''
  filters.occurredAtStart = ''
  filters.occurredAtEnd = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `不良品记录-${new Date().toISOString().slice(0, 10)}`,
    ['工单号', '产品', '工序', '不良项', '数量', '责任归属', '来源', '发现人', '发现时间', '状态', '处置'],
    ['woNo', 'productName', 'processName', 'defectItemName', 'qty', 'responsibility', 'source', 'finderName', 'occurredAt', 'status', 'handling'],
    rows(),
  )
}

function pct(value: number, total: number): string {
  if (!total) return '0%'
  return `${((value / total) * 100).toFixed(1)}%`
}

onMounted(async () => {
  reloadAll()
  const [productList, processList, itemList, employeeList] = await Promise.all([
    fetchOptions('product'),
    fetchOptions('process'),
    fetchOptions('defectItem'),
    fetchOptions('employee'),
  ])
  products.value = productList
  processes.value = processList
  defectItems.value = itemList
  employees.value = employeeList
})
</script>

<template>
  <CfgLayout
    page-id="QC-01"
    :loading="defects.loading.value && !defects.data.value.list.length"
    :error="defects.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="待处理" :value="counts.data.value.open" tone="warn" />
      <QcKpi label="处理中" :value="counts.data.value.handling" tone="brand" />
      <QcKpi label="已关闭" :value="counts.data.value.closed" />
      <QcKpi label="记录总数" :value="counts.data.value.total" />
      <span class="cfg-muted">
        不良品登记 → 处置（返工自动建单）→ 作废需填写原因；记录与报工不良数互相校验。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">登记不良品</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="工单号 / 不良项 / 发现人">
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
            <CfgField label="处置方式">
              <select v-model="filters.handling" class="cfg-select" @change="applyFilters">
                <option value="">全部处置</option>
                <option v-for="item in HANDLING_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="产品">
              <select v-model="filters.productId" class="cfg-select" @change="applyFilters">
                <option value="">全部产品</option>
                <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="发现时间">
              <div class="cfg-stack" style="gap: var(--sp-2)">
                <input v-model="filters.occurredAtStart" class="cfg-input" type="date" @change="applyFilters" />
                <input v-model="filters.occurredAtEnd" class="cfg-input" type="date" @change="applyFilters" />
              </div>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          不良项 TOP5
          <span class="cfg-muted">合计 {{ formatQty(stats.data.value.total) }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!stats.data.value.list.length" class="cfg-muted">暂无统计数据</div>
          <div v-for="item in stats.data.value.list.slice(0, 5)" :key="item.name" class="cfg-stack" style="gap: 4px">
            <div class="cfg-row" style="padding: 0">
              <span>{{ item.name }}</span>
              <span class="cfg-mono">{{ formatQty(item.qty) }}</span>
            </div>
            <div class="qc-meter">
              <div
                class="qc-meter__bar"
                :class="{ 'qc-meter__bar--warn': item.qty === topDefect?.qty }"
                :style="{ width: pct(item.qty, stats.data.value.total) }"
              />
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        不良品记录
        <span class="cfg-muted">共 {{ defects.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="defects.loading.value"
          testid="qc-01-defect-table"
          :empty="{ type: 'default', title: '没有匹配的不良品记录', description: '调整筛选条件，或点击「登记不良品」新增一条' }"
        >
          <template #cell-woNo="{ value }">
            <span :class="value ? 'cfg-mono' : 'cfg-muted'">{{ value ?? '手工登记' }}</span>
          </template>
          <template #cell-productName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-qty="{ value }">
            <span class="cfg-mono">{{ formatQty(value) }}</span>
          </template>
          <template #cell-responsibility="{ value }">
            <span class="cfg-muted">{{ DEFECT_RESPONSIBILITY[String(value)] ?? '—' }}</span>
          </template>
          <template #cell-source="{ value }">
            <span class="cfg-muted">{{ DEFECT_SOURCE[String(value)] ?? '—' }}</span>
          </template>
          <template #cell-occurredAt="{ value }">
            <span class="cfg-muted">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-status="{ value }">
            <QcStatusTag :code="String(value)" :dict="DEFECT_STATUS" :tones="DEFECT_STATUS_TONE" dot />
          </template>
          <template #cell-handling="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ DEFECT_HANDLING[String(value)] ?? '待处置' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction v-if="row.status === 'OPEN'" tone="brand" icon="check" @click.stop="openHandle(asDefect(row))">
                处置
              </CfgAction>
              <CfgAction
                v-if="row.status === 'OPEN' || row.status === 'HANDLING'"
                tone="neutral"
                icon="edit"
                @click.stop="openEdit(asDefect(row))"
              >
                编辑
              </CfgAction>
              <CfgAction
                v-if="row.status !== 'VOID'"
                tone="danger"
                icon="close"
                @click.stop="openVoid(asDefect(row))"
              >
                作废
              </CfgAction>
              <span v-if="row.status === 'VOID'" class="cfg-muted">{{ row.voidReason ?? '已作废' }}</span>
            </div>
          </template>
        </AppTable>
        <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="defects.data.value.total"
            @change="defects.reload()"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">当前口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>记录总数</span>
            <span class="cfg-mono">{{ counts.data.value.total }}</span>
          </div>
          <div class="cfg-row">
            <span>待处理</span>
            <span class="cfg-mono">{{ counts.data.value.open }}</span>
          </div>
          <div class="cfg-row">
            <span>处理中</span>
            <span class="cfg-mono">{{ counts.data.value.handling }}</span>
          </div>
          <div class="cfg-row">
            <span>已关闭</span>
            <span class="cfg-mono">{{ counts.data.value.closed }}</span>
          </div>
          <div class="cfg-row">
            <span>帕累托分析</span>
            <RouterLink class="cfg-link" to="/rs/RS-05">去报表看</RouterLink>
          </div>
          <div class="cfg-row">
            <span>返工跟踪</span>
            <RouterLink class="cfg-link" to="/qc/QC-02">返工单</RouterLink>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">处置规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>返工</span>
            <span class="cfg-muted">自动生成返工单，需交代每件去向</span>
          </div>
          <div class="cfg-row">
            <span>报废 / 退货 / 让步</span>
            <span class="cfg-muted">直接关闭记录</span>
          </div>
          <div class="cfg-row">
            <span>作废</span>
            <span class="cfg-muted">必须填写原因，返工中不可作废</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 登记 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? '编辑不良品记录' : '登记不良品'"
    :width="640"
    :loading="saving"
    :confirm-text="editing ? '保存修改' : '确认登记'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>
      <div v-if="editing" class="cfg-alert">
        <span class="cfg-alert__text">已登记的不良记录只允许修改「责任归属」与「备注」，数量与不良项不可变更。</span>
      </div>

      <div class="qc-section-title">基本信息</div>
      <div class="qc-grid">
        <CfgField label="不良项" required>
          <select v-model="form.defectItemId" class="cfg-select" :disabled="Boolean(editing)">
            <option value="">请选择不良项</option>
            <option v-for="item in defectItems" :key="item.id" :value="item.id">
              {{ item.label }}（{{ item.code }}）
            </option>
          </select>
        </CfgField>
        <CfgField label="不良数量" required hint="必须大于 0">
          <input v-model="form.qty" class="cfg-input" type="number" min="0" step="1" :disabled="Boolean(editing)" />
        </CfgField>
        <CfgField label="产品">
          <select v-model="form.productId" class="cfg-select" :disabled="Boolean(editing)">
            <option value="">不指定</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="工序">
          <select v-model="form.processId" class="cfg-select" :disabled="Boolean(editing)">
            <option value="">不指定</option>
            <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="责任归属">
          <select v-model="form.responsibility" class="cfg-select">
            <option v-for="item in RESPONSIBILITY_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="发现人">
          <select v-model="form.finderId" class="cfg-select" :disabled="Boolean(editing)">
            <option value="">默认为当前登录人</option>
            <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="发现时间">
          <input v-model="form.occurredAt" class="cfg-input" type="date" :disabled="Boolean(editing)" />
        </CfgField>
      </div>

      <div class="qc-section-title">备注</div>
      <CfgField label="备注说明" hint="如：首件检验发现、客户投诉反馈">
        <textarea v-model="form.remark" class="cfg-input" rows="3" placeholder="补充说明（选填）" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 处置 -->
  <AppModal
    :open="handleOpen"
    title="处置不良品"
    :width="560"
    :loading="handleSaving"
    confirm-text="确认处置"
    @close="handleOpen = false"
    @confirm="submitHandle"
  >
    <div class="cfg-stack">
      <div v-if="handleError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ handleError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">不良项</span>
        <span class="cfg-kv__value">{{ handleTarget?.defectItemName }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">不良数量</span>
        <span class="cfg-kv__value cfg-mono">{{ formatQty(handleTarget?.qty) }}</span>
      </div>
      <CfgField label="处置方式" required>
        <select v-model="handleForm.handling" class="cfg-select">
          <option v-for="item in HANDLING_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </CfgField>
      <template v-if="handleForm.handling === 'REWORK'">
        <div class="qc-grid">
          <CfgField label="返工数量" hint="默认等于不良数量">
            <input v-model="handleForm.reworkQty" class="cfg-input" type="number" min="0" step="1" />
          </CfgField>
          <CfgField label="返工责任人">
            <select v-model="handleForm.assigneeEmployeeId" class="cfg-select">
              <option value="">暂不指定</option>
              <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="计划完成日期">
            <input v-model="handleForm.planFinishAt" class="cfg-input" type="date" />
          </CfgField>
        </div>
      </template>
      <CfgField label="处置说明">
        <textarea v-model="handleForm.note" class="cfg-input" rows="3" placeholder="处置依据、沟通结果（选填）" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 作废 -->
  <AppModal
    :open="voidOpen"
    title="作废不良品记录"
    :width="480"
    :loading="voidSaving"
    confirm-text="确认作废"
    confirm-variant="danger"
    @close="voidOpen = false"
    @confirm="submitVoid"
  >
    <div class="cfg-stack">
      <div v-if="voidError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ voidError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">
        作废后该记录不再计入不良统计，且不可恢复；若已关联返工单且未完结，需先处理返工单。
      </p>
      <CfgField label="作废原因" required>
        <textarea v-model="voidReason" class="cfg-input" rows="3" placeholder="如：录入错误，实际未发生不良" />
      </CfgField>
    </div>
  </AppModal>
</template>
