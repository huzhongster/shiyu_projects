<script setup lang="ts">
/**
 * MF-02 产能日历：日历主档 + 例外（节假日/加班/停机/检修）。
 * 日历本身只有「工作日 + 日工时」两个真正影响排产的字段，其余都是归类与备注，
 * 所以列表只展示这两项，细节放抽屉。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  emptyPage,
  scheduleApi,
  type Calendar,
  type CapacityException,
  type ScheduleMeta,
} from '@/services/mfgApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import type { ActionSchema } from '@/types/schema'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../mf.css'

const store = useAppStore()

const WEEKDAYS = [
  { value: 1, label: '周一' },
  { value: 2, label: '周二' },
  { value: 3, label: '周三' },
  { value: 4, label: '周四' },
  { value: 5, label: '周五' },
  { value: 6, label: '周六' },
  { value: 7, label: '周日' },
]

const meta = ref<ScheduleMeta | null>(null)
const calendars = ref<Calendar[]>([])
const exceptions = ref<CapacityException[]>([])
const loading = ref(false)
const busy = ref(false)
const keyword = ref('')

const calendarPage = reactive({ page: 1, pageSize: 50, total: 0 })
const exceptionPage = reactive({ page: 1, pageSize: 50, total: 0 })

const scopeOptions = computed(() => Object.entries(meta.value?.scopeType ?? {}))
const kindOptions = computed(() => Object.entries(meta.value?.exceptionKind ?? {}))

const filteredCalendars = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return calendars.value
  return calendars.value.filter(
    (item) =>
      item.code.toLowerCase().includes(text) ||
      item.name.toLowerCase().includes(text) ||
      (item.scopeName ?? '').toLowerCase().includes(text),
  )
})

const kpis = computed(() => [
  { label: '日历数量', value: calendars.value.length, tone: 'brand' as const },
  { label: '启用中', value: calendars.value.filter((item) => item.enabled).length, tone: 'default' as const },
  {
    label: '例外记录',
    value: calendars.value.reduce((sum, item) => sum + (item.exceptionCount ?? 0), 0),
    tone: 'warn' as const,
  },
  { label: '默认日历', value: calendars.value.find((item) => item.isDefault)?.name ?? '未设置', tone: 'default' as const },
])

async function reload(): Promise<void> {
  loading.value = true
  try {
    const [calendarData, exceptionData] = await Promise.all([
      scheduleApi.calendars({ page: calendarPage.page, pageSize: calendarPage.pageSize }),
      scheduleApi.exceptions({ page: exceptionPage.page, pageSize: exceptionPage.pageSize }),
    ])
    calendars.value = calendarData.list ?? []
    calendarPage.total = calendarData.total ?? 0
    exceptions.value = exceptionData.list ?? []
    exceptionPage.total = exceptionData.total ?? 0
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    calendars.value = emptyPage<Calendar>().list
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  try {
    meta.value = await scheduleApi.meta()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
  await reload()
})

/* ---------------------------------------------------------------- 日历表单 */
interface CalendarForm {
  id: number | null
  code: string
  name: string
  scopeType: string
  scopeId: string
  scopeName: string
  dailyHours: string
  isDefault: boolean
  enabled: boolean
  workdays: number[]
  note: string
}

function emptyForm(): CalendarForm {
  return {
    id: null,
    code: '',
    name: '',
    scopeType: 'FACTORY',
    scopeId: '',
    scopeName: '',
    dailyHours: '8',
    isDefault: false,
    enabled: true,
    workdays: [1, 2, 3, 4, 5, 6],
    note: '',
  }
}

const form = reactive<CalendarForm>(emptyForm())
const formOpen = ref(false)

function openCreate(): void {
  Object.assign(form, emptyForm())
  formOpen.value = true
}

function openEdit(row: Calendar): void {
  const workdays = Array.isArray(row.workdays) ? (row.workdays as number[]) : [1, 2, 3, 4, 5, 6]
  Object.assign(form, {
    id: row.id,
    code: row.code,
    name: row.name,
    scopeType: row.scopeType,
    scopeId: row.scopeId ? String(row.scopeId) : '',
    scopeName: row.scopeName ?? '',
    dailyHours: String(row.dailyHours ?? 8),
    isDefault: row.isDefault,
    enabled: row.enabled,
    workdays: [...workdays],
    note: row.remark ?? '',
  })
  formOpen.value = true
}

function toggleWorkday(day: number): void {
  const index = form.workdays.indexOf(day)
  if (index >= 0) form.workdays.splice(index, 1)
  else form.workdays.push(day)
}

async function saveForm(): Promise<void> {
  busy.value = true
  const payload = {
    code: form.code,
    name: form.name,
    scopeType: form.scopeType,
    scopeId: form.scopeId ? Number(form.scopeId) : null,
    scopeName: form.scopeName || null,
    dailyHours: Number(form.dailyHours) || 8,
    isDefault: form.isDefault,
    enabled: form.enabled,
    workdays: form.workdays.slice().sort((a, b) => a - b),
    note: form.note || null,
  }
  try {
    if (form.id) await scheduleApi.updateCalendar(form.id, payload)
    else await scheduleApi.createCalendar(payload)
    store.notify('已保存', 'success')
    formOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeCalendar(row: Calendar): Promise<void> {
  busy.value = true
  try {
    await scheduleApi.deleteCalendar(row.id)
    store.notify('已删除', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ---------------------------------------------------------------- 例外表单 */
interface ExceptionForm {
  id: number | null
  calendarId: string
  scopeType: string
  startDate: string
  endDate: string
  kind: string
  hours: string
  deviceId: string
  reason: string
}

function today(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function emptyException(): ExceptionForm {
  return {
    id: null,
    calendarId: calendars.value[0] ? String(calendars.value[0].id) : '',
    scopeType: 'FACTORY',
    startDate: today(),
    endDate: today(),
    kind: 'HOLIDAY',
    hours: '',
    deviceId: '',
    reason: '',
  }
}

const exceptionForm = reactive<ExceptionForm>(emptyException())
const exceptionOpen = ref(false)

function openException(row?: CapacityException): void {
  if (row) {
    Object.assign(exceptionForm, {
      id: row.id,
      calendarId: String(row.calendarId),
      scopeType: row.scopeType,
      startDate: row.startDate,
      endDate: row.endDate,
      kind: row.kind,
      hours: row.hours ? String(row.hours) : '',
      deviceId: row.deviceId ? String(row.deviceId) : '',
      reason: row.reason ?? '',
    })
  } else {
    Object.assign(exceptionForm, emptyException())
  }
  exceptionOpen.value = true
}

async function saveException(): Promise<void> {
  busy.value = true
  const payload = {
    calendarId: exceptionForm.calendarId ? Number(exceptionForm.calendarId) : null,
    scopeType: exceptionForm.scopeType,
    startDate: exceptionForm.startDate,
    endDate: exceptionForm.endDate || exceptionForm.startDate,
    kind: exceptionForm.kind,
    hours: exceptionForm.kind === 'OVERTIME' ? Number(exceptionForm.hours) || 0 : 0,
    deviceId: exceptionForm.deviceId ? Number(exceptionForm.deviceId) : null,
    reason: exceptionForm.reason || null,
  }
  try {
    if (exceptionForm.id) await scheduleApi.updateException(exceptionForm.id, payload)
    else await scheduleApi.createException(payload)
    store.notify('已保存', 'success')
    exceptionOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeException(row: CapacityException): Promise<void> {
  busy.value = true
  try {
    await scheduleApi.deleteException(row.id)
    store.notify('已删除', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ---------------------------------------------------------------- 抽屉 */
const detail = ref<Calendar | null>(null)
const detailOpen = ref(false)
const detailExceptions = ref<CapacityException[]>([])

async function openDetail(row: Calendar): Promise<void> {
  detail.value = row
  detailOpen.value = true
  detailExceptions.value = row.exceptions ?? []
  try {
    const full = await scheduleApi.calendar(row.id)
    detail.value = full
    detailExceptions.value = full.exceptions ?? []
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function workdayText(value: unknown): string {
  if (!Array.isArray(value) || !value.length) return '每天都排'
  return value
    .map((day) => WEEKDAYS.find((item) => item.value === Number(day))?.label ?? String(day))
    .join('、')
}

/* ---------------------------------------------------------------- 列 */
const calendarColumns: TableColumn[] = [
  { key: 'code', title: '编码', width: 130 },
  { key: 'name', title: '名称', minWidth: 150 },
  { key: 'scopeTypeLabel', title: '适用范围', width: 110 },
  { key: 'scopeName', title: '范围对象', minWidth: 130, emptyValue: '—' },
  { key: 'dailyHours', title: '日工时', width: 90, align: 'right' },
  { key: 'workdays', title: '工作日', minWidth: 190, format: (v) => workdayText(v) },
  {
    key: 'isDefault',
    title: '默认',
    width: 74,
    align: 'center',
    format: (v) => (v ? '是' : '—'),
  },
  {
    key: 'enabled',
    title: '状态',
    width: 84,
    align: 'center',
    format: (v) => (v ? '启用' : '停用'),
  },
]

const exceptionColumns: TableColumn[] = [
  { key: 'calendarId', title: '日历', width: 90, align: 'right' },
  { key: 'kindLabel', title: '类型', width: 100 },
  { key: 'scopeTypeLabel', title: '范围', width: 100 },
  { key: 'startDate', title: '开始', width: 120 },
  { key: 'endDate', title: '结束', width: 120 },
  { key: 'hours', title: '加班工时', width: 100, align: 'right', format: (v) => (v ? String(v) : '—') },
  { key: 'reason', title: '原因', minWidth: 160, emptyValue: '—' },
  { key: 'ops', title: '操作', type: 'actions', width: 140 },
]

const calendarColumnsWithOps: TableColumn[] = [
  ...calendarColumns,
  { key: 'ops', title: '操作', type: 'actions', width: 140 },
]

const calendarActions: ActionSchema[] = [
  { id: 'edit', label: '编辑', scope: 'row' },
  { id: 'delete', label: '删除', scope: 'row' },
]

const exceptionActions: ActionSchema[] = [
  { id: 'edit', label: '编辑', scope: 'row' },
  { id: 'delete', label: '删除', scope: 'row' },
]

function onCalendarAction(action: ActionSchema, row: unknown): void {
  const item = row as Calendar
  if (action.id === 'edit') openEdit(item)
  else if (action.id === 'delete') void removeCalendar(item)
}

function onExceptionAction(action: ActionSchema, row: unknown): void {
  const item = row as CapacityException
  if (action.id === 'edit') openException(item)
  else if (action.id === 'delete') void removeException(item)
}
</script>

<template>
  <CfgLayout page-id="MF-02">
    <template #head>
      <div class="mf-toolbar">
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">关键字</span>
          <input v-model="keyword" class="cfg-input" placeholder="编码 / 名称 / 范围" data-testid="mf-calendar-keyword" />
        </label>
        <div class="cfg-ops">
          <CfgButton variant="secondary" :loading="loading" @click="reload">刷新</CfgButton>
          <CfgButton variant="primary" @click="openCreate">新建日历</CfgButton>
          <CfgButton variant="soft" @click="openException()">新增例外</CfgButton>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="mf-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">产能日历</span>
          <span class="cfg-muted">共 {{ calendarPage.total }} 套</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="filteredCalendars"
            :columns="calendarColumnsWithOps"
            row-key="id"
            :loading="loading"
            empty="还没有产能日历"
            testid="mf-calendars"
            :row-actions="calendarActions"
            @row-click="(row) => openDetail(row as unknown as Calendar)"
            @row-action="onCalendarAction"
          >
            <template #cell-name="{ row }">
              <span class="cfg-link">{{ (row as Calendar).name }}</span>
            </template>
            <template #cell-isDefault="{ row }">
              <span v-if="(row as Calendar).isDefault" class="cfg-chip">默认</span>
              <span v-else class="cfg-muted">—</span>
            </template>
          </AppTable>
        </div>
      </section>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">产能例外</span>
          <span class="cfg-muted">共 {{ exceptionPage.total }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="exceptions"
            :columns="exceptionColumns"
            row-key="id"
            :loading="loading"
            empty="没有例外记录"
            testid="mf-exceptions"
            :row-actions="exceptionActions"
            @row-action="onExceptionAction"
          >
            <template #cell-kindLabel="{ row }">
              <span class="cfg-chip">{{ (row as CapacityException).kindLabel ?? (row as CapacityException).kind }}</span>
            </template>
          </AppTable>
        </div>
      </section>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="detailOpen"
    :title="detail ? `${detail.name}（${detail.code}）` : '日历详情'"
    :width="880"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-kv"><span class="cfg-kv__label">编码</span><span class="cfg-kv__value cfg-mono">{{ detail.code }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">名称</span><span class="cfg-kv__value">{{ detail.name }}</span></div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">适用范围</span>
        <span class="cfg-kv__value">{{ detail.scopeTypeLabel ?? detail.scopeType }} · {{ detail.scopeName ?? '全厂' }}</span>
      </div>
      <div class="cfg-kv"><span class="cfg-kv__label">日工时</span><span class="cfg-kv__value">{{ detail.dailyHours }} h</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">工作日</span><span class="cfg-kv__value">{{ workdayText(detail.workdays) }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">状态</span><span class="cfg-kv__value">{{ detail.enabled ? '启用' : '停用' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">备注</span><span class="cfg-kv__value">{{ detail.remark ?? '—' }}</span></div>

      <div class="qc-section-title">该日历的例外（{{ detailExceptions.length }}）</div>
      <AppTable
        :rows="detailExceptions"
        :columns="exceptionColumns.filter((col) => col.key !== 'calendarId' && col.key !== 'ops')"
        row-key="id"
        empty="没有例外记录"
        :show-index="false"
        testid="mf-calendar-exceptions"
      />
    </div>
  </AppDrawer>

  <AppModal :open="formOpen" :title="form.id ? '编辑产能日历' : '新建产能日历'" :width="720" :loading="busy" @close="formOpen = false">
    <div class="cfg-stack">
      <CfgField label="日历编码" required>
        <input v-model="form.code" class="cfg-input" placeholder="如 CAL-STAMPING" data-testid="mf-calendar-code" />
      </CfgField>
      <CfgField label="日历名称" required>
        <input v-model="form.name" class="cfg-input" data-testid="mf-calendar-name" />
      </CfgField>
      <div class="cfg-row">
        <CfgField label="适用范围">
          <select v-model="form.scopeType" class="cfg-select" data-testid="mf-calendar-scope">
            <option v-for="[value, label] in scopeOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </CfgField>
        <CfgField label="范围对象 ID">
          <input v-model="form.scopeId" class="cfg-input" placeholder="留空表示全厂" />
        </CfgField>
      </div>
      <CfgField label="范围对象名称">
        <input v-model="form.scopeName" class="cfg-input" placeholder="便于识别的名称" />
      </CfgField>
      <div class="cfg-row">
        <CfgField label="日标准工时">
          <input v-model="form.dailyHours" class="cfg-input" type="number" step="0.5" data-testid="mf-calendar-hours" />
        </CfgField>
        <CfgField label="默认日历">
          <label class="cfg-inline">
            <input v-model="form.isDefault" type="checkbox" /> 设为默认
          </label>
        </CfgField>
        <CfgField label="启用">
          <label class="cfg-inline">
            <input v-model="form.enabled" type="checkbox" /> 启用
          </label>
        </CfgField>
      </div>
      <CfgField label="工作日">
        <div class="cfg-inline">
          <label v-for="day in WEEKDAYS" :key="day.value" class="cfg-inline">
            <input
              type="checkbox"
              :checked="form.workdays.includes(day.value)"
              @change="toggleWorkday(day.value)"
            />
            {{ day.label }}
          </label>
        </div>
      </CfgField>
      <CfgField label="备注">
        <input v-model="form.note" class="cfg-input" />
      </CfgField>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="formOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" @click="saveForm">保存</CfgButton>
    </template>
  </AppModal>

  <AppModal
    :open="exceptionOpen"
    :title="exceptionForm.id ? '编辑产能例外' : '新增产能例外'"
    :width="720"
    :loading="busy"
    @close="exceptionOpen = false"
  >
    <div class="cfg-stack">
      <CfgField label="所属日历">
        <select v-model="exceptionForm.calendarId" class="cfg-select" data-testid="mf-exception-calendar">
          <option v-for="item in calendars" :key="item.id" :value="String(item.id)">
            {{ item.name }}（{{ item.code }}）
          </option>
        </select>
      </CfgField>
      <CfgField label="例外类型" required>
        <select v-model="exceptionForm.kind" class="cfg-select" data-testid="mf-exception-kind">
          <option v-for="[value, label] in kindOptions" :key="value" :value="value">{{ label }}</option>
        </select>
      </CfgField>
      <div class="cfg-row">
        <CfgField label="开始日期" required>
          <input v-model="exceptionForm.startDate" class="cfg-input" type="date" data-testid="mf-exception-start" />
        </CfgField>
        <CfgField label="结束日期">
          <input v-model="exceptionForm.endDate" class="cfg-input" type="date" data-testid="mf-exception-end" />
        </CfgField>
      </div>
      <div class="cfg-row">
        <CfgField v-if="exceptionForm.kind === 'OVERTIME'" label="加班工时">
          <input v-model="exceptionForm.hours" class="cfg-input" type="number" step="0.5" />
        </CfgField>
        <CfgField label="设备 ID">
          <input v-model="exceptionForm.deviceId" class="cfg-input" placeholder="仅设备级例外填写" />
        </CfgField>
      </div>
      <CfgField label="原因">
        <input v-model="exceptionForm.reason" class="cfg-input" placeholder="如 国庆放假 / 设备大修" />
      </CfgField>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="exceptionOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" @click="saveException">保存</CfgButton>
    </template>
  </AppModal>
</template>
