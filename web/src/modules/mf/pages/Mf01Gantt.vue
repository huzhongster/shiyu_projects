<script setup lang="ts">
/**
 * MF-01 排产甘特：手工绘制的日历泳道图（不引第三方甘特库）。
 * - 泳道 = 设备/产线/班组/工序，由后端 laneBy 决定，前端只负责画。
 * - 拖动只做「整日吸附」：pointerup 后按天差调用 /schedule/tasks/{id}/drag，
 *   后端重算产能与交期，前端拿到结果后整表刷新，避免本地状态与后端打架。
 */
import { computed, onMounted, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/qualityApi'
import {
  scheduleApi,
  toNumber,
  type AiSuggestResult,
  type GanttBar,
  type GanttData,
  type LoadData,
  type ScheduleMeta,
  type ScheduleRun,
} from '@/services/mfgApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../mf.css'

const store = useAppStore()

const DAY_MS = 86_400_000
/** 与 .mf-gantt 的 --mf-day-w 保持一致，只用于把指针位移换算成天数。 */
const DAY_WIDTH = 96

function isoDay(offset = 0): string {
  const d = new Date(Date.now() + offset * DAY_MS)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function toLocalIso(value: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}T${pad(value.getHours())}:${pad(value.getMinutes())}`
}

const from = ref(isoDay(0))
const to = ref(isoDay(6))
const laneBy = ref('DEVICE')

const meta = ref<ScheduleMeta | null>(null)
const gantt = ref<GanttData | null>(null)
const load = ref<LoadData | null>(null)
const runs = ref<ScheduleRun[]>([])
const loading = ref(false)
const busy = ref(false)

const laneOptions = computed(() => Object.entries(meta.value?.laneBy ?? {}))
const ruleOptions = computed(() => Object.entries(meta.value?.rule ?? {}))

const days = computed(() => gantt.value?.days ?? [])
const lanes = computed(() => gantt.value?.lanes ?? [])
const bars = computed(() => gantt.value?.bars ?? [])
const unscheduled = computed(() => gantt.value?.unscheduled ?? [])
const overload = computed(() => gantt.value?.overload ?? [])
const totals = computed(
  () => gantt.value?.totals ?? { bars: 0, hours: 0, unscheduled: 0, days: 0 },
)
const todayKey = isoDay(0)

function barsOfLane(key: string): GanttBar[] {
  return bars.value.filter((bar) => bar.laneKey === key)
}

/** 位置用 calc(var(--mf-day-w) * N) 表达，换宽度只改变量。 */
function barStyle(bar: GanttBar): Record<string, string> {
  if (!bar.startAt || !bar.endAt || !days.value.length) return { display: 'none' }
  const origin = new Date(`${days.value[0]}T00:00:00`).getTime()
  const start = new Date(bar.startAt).getTime()
  const end = new Date(bar.endAt).getTime()
  const left = Math.max(0, (start - origin) / DAY_MS)
  const width = Math.max(0.08, (end - Math.max(start, origin)) / DAY_MS)
  return {
    left: `calc(var(--mf-day-w) * ${left.toFixed(4)})`,
    width: `calc(var(--mf-day-w) * ${width.toFixed(4)})`,
  }
}

function barClass(bar: GanttBar): Record<string, boolean> {
  return {
    'is-delayed': bar.delayed,
    'is-running': bar.status === 'RUNNING',
    'is-done': bar.status === 'DONE',
  }
}

async function reload(): Promise<void> {
  loading.value = true
  try {
    const [ganttData, loadData, runPage] = await Promise.all([
      scheduleApi.gantt({ from: from.value, to: to.value, laneBy: laneBy.value }),
      scheduleApi.load({ from: from.value, to: to.value, laneBy: laneBy.value }),
      scheduleApi.runs({ pageSize: 5 }),
    ])
    gantt.value = ganttData
    load.value = loadData
    runs.value = runPage.list ?? []
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  try {
    meta.value = await scheduleApi.meta()
    const keys = Object.keys(meta.value.laneBy ?? {})
    if (!keys.includes(laneBy.value)) laneBy.value = keys[0] ?? 'DEVICE'
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
  await reload()
})

/* ---------------------------------------------------------------- 拖动改期 */
interface DragState {
  taskId: number
  startX: number
  durationMs: number
  moved: boolean
}

const drag = ref<DragState | null>(null)
const dragDayDelta = ref(0)

function onBarPointerDown(event: PointerEvent, bar: GanttBar): void {
  if (!bar.startAt || !bar.endAt) return
  drag.value = {
    taskId: bar.taskId,
    startX: event.clientX,
    durationMs: new Date(bar.endAt).getTime() - new Date(bar.startAt).getTime(),
    moved: false,
  }
  dragDayDelta.value = 0
  ;(event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId)
}

function onBarPointerMove(event: PointerEvent): void {
  const state = drag.value
  if (!state) return
  const delta = Math.round((event.clientX - state.startX) / DAY_WIDTH)
  if (delta !== dragDayDelta.value) {
    dragDayDelta.value = delta
    state.moved = true
  }
}

async function onBarPointerUp(bar: GanttBar): Promise<void> {
  const state = drag.value
  const delta = dragDayDelta.value
  drag.value = null
  dragDayDelta.value = 0
  if (!state || !state.moved || delta === 0 || !bar.startAt) return
  const start = new Date(new Date(bar.startAt).getTime() + delta * DAY_MS)
  const end = new Date(start.getTime() + state.durationMs)
  busy.value = true
  try {
    await scheduleApi.drag(bar.taskId, {
      planStartAt: toLocalIso(start),
      planEndAt: toLocalIso(end),
      deviceId: bar.deviceId ?? null,
    })
    store.notify('排产已调整', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

function ghostTransform(taskId: number): string {
  if (!drag.value || drag.value.taskId !== taskId || dragDayDelta.value === 0) return ''
  return `translateX(calc(var(--mf-day-w) * ${dragDayDelta.value}))`
}

/* ---------------------------------------------------------------- 任务抽屉 */
const detail = ref<GanttBar | null>(null)
const detailOpen = ref(false)
const editStart = ref('')
const editEnd = ref('')
const editDevice = ref('')

function openDetail(bar: GanttBar): void {
  if (drag.value) return
  detail.value = bar
  detailOpen.value = true
  editStart.value = bar.startAt ? toLocalIso(new Date(bar.startAt)) : ''
  editEnd.value = bar.endAt ? toLocalIso(new Date(bar.endAt)) : ''
  editDevice.value = bar.deviceId ? String(bar.deviceId) : ''
}

async function saveDetail(): Promise<void> {
  const bar = detail.value
  if (!bar) return
  busy.value = true
  try {
    await scheduleApi.drag(bar.taskId, {
      planStartAt: editStart.value,
      planEndAt: editEnd.value,
      deviceId: editDevice.value ? Number(editDevice.value) : null,
    })
    store.notify('已保存', 'success')
    detailOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ---------------------------------------------------------------- 规则排序 */
const orderOpen = ref(false)
const orderRule = ref('EDD')
const orderPreview = ref<Record<string, unknown> | null>(null)

async function previewOrder(): Promise<void> {
  busy.value = true
  try {
    orderPreview.value = await scheduleApi.autoOrder({ rule: orderRule.value, from: from.value })
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function applyOrder(): Promise<void> {
  const assignments = (orderPreview.value?.assignments ?? []) as unknown[]
  if (!assignments.length) {
    store.notify('没有可排产的任务', 'error')
    return
  }
  busy.value = true
  try {
    await scheduleApi.apply({
      assignments,
      rule: orderRule.value,
      aiConfirmed: false,
      note: '规则排序应用',
    })
    store.notify('排产结果已应用', 'success')
    orderOpen.value = false
    orderPreview.value = null
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const orderRows = computed(
  () => ((orderPreview.value?.assignments ?? []) as Array<Record<string, unknown>>).slice(0, 60),
)
const orderColumns: TableColumn[] = [
  { key: 'woNo', title: '工单号', minWidth: 130 },
  { key: 'processName', title: '工序', minWidth: 110 },
  { key: 'planStartAt', title: '计划开始', minWidth: 160 },
  { key: 'planEndAt', title: '计划完成', minWidth: 160 },
  { key: 'reason', title: '依据', minWidth: 170 },
]
const orderOverflow = computed(() => (orderPreview.value?.overflow as unknown[] | undefined)?.length ?? 0)

/* ------------------------------------------------------------------ AI 建议 */
const aiOpen = ref(false)
const aiResult = ref<AiSuggestResult | null>(null)

async function openAi(): Promise<void> {
  aiOpen.value = true
  aiResult.value = null
  busy.value = true
  try {
    aiResult.value = await scheduleApi.aiSuggest({ from: from.value })
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function applyAi(): Promise<void> {
  const result = aiResult.value
  if (!result) return
  busy.value = true
  try {
    const raw = result as unknown as Record<string, unknown>
    await scheduleApi.apply({
      assignments: raw.assignments ?? [],
      aiConfirmed: true,
      note: 'AI 建议应用',
    })
    store.notify('AI 排产已应用', 'success')
    aiOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ---------------------------------------------------------------- 紧急插单 */
const insertOpen = ref(false)
const insertWoId = ref('')
const insertResult = ref<Record<string, unknown> | null>(null)

async function submitInsert(): Promise<void> {
  busy.value = true
  try {
    insertResult.value = await scheduleApi.insert({
      woId: Number(insertWoId.value),
      apply: true,
    })
    store.notify('插单已处理', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const insertConflicts = computed(
  () => (insertResult.value?.conflicts as Array<Record<string, unknown>> | undefined) ?? [],
)

/* ------------------------------------------------------------------ 附表 */
const runColumns: TableColumn[] = [
  { key: 'runNo', title: '批次号', minWidth: 150 },
  { key: 'mode', title: '模式', width: 96 },
  { key: 'rule', title: '规则', width: 96 },
  { key: 'affectedCount', title: '影响任务', width: 100, align: 'right' },
  {
    key: 'createdAt',
    title: '时间',
    minWidth: 150,
    format: (v) => formatDateTime(String(v ?? '')) || '—',
  },
]

const unscheduledColumns: TableColumn[] = [
  { key: 'woNo', title: '工单', minWidth: 120 },
  { key: 'processName', title: '工序', minWidth: 100 },
  { key: 'hours', title: '工时', width: 80, align: 'right', format: (v) => String(toNumber(v)) },
]

const conflictColumns: TableColumn[] = [
  { key: 'woNo', title: '被顺延工单', minWidth: 130 },
  { key: 'processName', title: '工序', minWidth: 110 },
  { key: 'minutes', title: '顺延(分)', width: 100, align: 'right' },
]

const loadChart = computed(() => {
  const list = load.value?.days ?? []
  const max = Math.max(1, ...list.map((item) => toNumber(item.used)))
  return list.map((item) => ({
    label: item.date.slice(5),
    used: toNumber(item.used),
    overload: Boolean(item.overload),
    percent: Math.round((toNumber(item.used) / max) * 100),
  }))
})

const kpis = computed(() => [
  { label: '已排任务', value: totals.value.bars, tone: 'brand' as const },
  { label: '占用工时', value: totals.value.hours, tone: 'default' as const },
  { label: '待排任务', value: totals.value.unscheduled, tone: 'warn' as const },
  { label: '负荷超限', value: overload.value.length, tone: 'danger' as const },
])
</script>

<template>
  <CfgLayout page-id="MF-01">
    <template #head>
      <div class="mf-toolbar">
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">开始日期</span>
          <input v-model="from" class="cfg-input" type="date" data-testid="mf-gantt-from" @change="reload" />
        </label>
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">结束日期</span>
          <input v-model="to" class="cfg-input" type="date" data-testid="mf-gantt-to" @change="reload" />
        </label>
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">泳道维度</span>
          <select v-model="laneBy" class="cfg-select" data-testid="mf-gantt-laneby" @change="reload">
            <option v-for="[value, label] in laneOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <div class="cfg-ops">
          <CfgButton variant="secondary" :loading="loading" @click="reload">刷新</CfgButton>
          <CfgButton variant="soft" @click="orderOpen = true">规则排序</CfgButton>
          <CfgButton variant="soft" @click="openAi">AI 建议</CfgButton>
          <CfgButton variant="secondary" @click="insertOpen = true">紧急插单</CfgButton>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="mf-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">排产甘特</span>
          <span class="cfg-muted">拖动色块整日改期 · 当前维度 {{ laneBy }}</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="mf-gantt" data-testid="mf-gantt">
            <div class="mf-gantt__head">
              <div class="mf-gantt__lane">
                <span class="mf-gantt__lane-title">泳道</span>
                <span class="mf-gantt__lane-meta">任务 / 工时</span>
              </div>
              <div
                v-for="day in days"
                :key="day"
                class="mf-gantt__day"
                :class="{ 'is-today': day === todayKey }"
              >
                {{ day.slice(5) }}
                <span>{{ day === todayKey ? '今天' : '' }}</span>
              </div>
            </div>

            <div v-for="lane in lanes" :key="lane.key" class="mf-gantt__row">
              <div class="mf-gantt__lane" :class="{ 'is-overloaded': lane.overloaded }">
                <span class="mf-gantt__lane-title">{{ lane.label }}</span>
                <span class="mf-gantt__lane-meta">{{ lane.bars }} 项 · {{ lane.hours }} h</span>
              </div>
              <div class="mf-gantt__track">
                <div
                  v-for="(day, index) in days"
                  :key="day"
                  class="mf-gantt__cell"
                  :class="{ 'is-today': day === todayKey, 'is-over': lane.capacity[index]?.overload }"
                  :style="{ left: `calc(var(--mf-day-w) * ${index})` }"
                />
                <div
                  v-for="bar in barsOfLane(lane.key)"
                  :key="bar.taskId"
                  class="mf-gantt__bar"
                  :class="barClass(bar)"
                  :style="{ ...barStyle(bar), transform: ghostTransform(bar.taskId) }"
                  :title="`${bar.woNo} · ${bar.processName ?? ''}`"
                  @pointerdown.prevent="onBarPointerDown($event, bar)"
                  @pointermove="onBarPointerMove"
                  @pointerup="onBarPointerUp(bar)"
                  @click="openDetail(bar)"
                >
                  <div class="mf-gantt__bar-title">{{ bar.woNo }}</div>
                  <div class="mf-gantt__bar-meta">{{ bar.processName ?? '—' }} · {{ bar.planQty }}</div>
                </div>
              </div>
            </div>

            <div v-if="!lanes.length" class="cfg-alert">
              <span class="cfg-alert__text">当前时间范围内没有可显示的任务（可先「规则排序」生成排产）。</span>
            </div>
          </div>
        </div>
      </section>

      <section class="cfg-panel">
        <header class="cfg-panel__head"><span class="qc-section-title">最近排产批次</span></header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="runs"
            :columns="runColumns"
            row-key="id"
            :loading="loading"
            empty="暂无排产记录"
            testid="mf-gantt-runs"
          />
        </div>
      </section>
    </div>

    <template #right>
      <div class="cfg-stack">
        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">日负荷</span></header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="mf-bar-chart">
              <div v-for="item in loadChart" :key="item.label" class="mf-bar-chart__row">
                <span class="mf-bar-chart__label">{{ item.label }}</span>
                <span class="mf-bar-chart__track">
                  <span class="mf-bar-chart__fill" :style="{ width: `${item.percent}%` }" />
                </span>
                <span class="mf-bar-chart__value" :class="{ 'cfg-danger': item.overload }">{{ item.used }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">负荷超限</span>
            <span class="cfg-muted">{{ overload.length }} 天</span>
          </header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div v-if="!overload.length" class="cfg-muted">暂无超限</div>
            <div v-for="(item, index) in overload.slice(0, 20)" :key="index" class="cfg-kv">
              <span class="cfg-kv__label">{{ item.date }} · {{ item.laneLabel }}</span>
              <span class="cfg-kv__value cfg-danger">{{ item.used }} / {{ item.available }}</span>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">待排任务</span>
            <span class="cfg-muted">{{ unscheduled.length }}</span>
          </header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <AppTable
              :rows="unscheduled"
              :columns="unscheduledColumns"
              row-key="taskId"
              empty="没有待排任务"
              :show-index="false"
              testid="mf-gantt-unscheduled"
            />
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">排产口径</span></header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="cfg-kv">
              <span class="cfg-kv__label">日标准工时</span>
              <span class="cfg-kv__value">{{ meta?.dayHours ?? '—' }} h</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">换型时间</span>
              <span class="cfg-kv__value">{{ meta?.changeoverMinutes ?? '—' }} min</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">产能日历</span>
              <span class="cfg-kv__value">{{ meta?.calendarCount ?? 0 }} 套</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">AI 需确认</span>
              <span class="cfg-kv__value">{{ meta?.aiRequiresConfirm ? '是' : '否' }}</span>
            </div>
          </div>
        </section>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="detailOpen"
    :title="detail ? `${detail.woNo} · ${detail.processName ?? ''}` : '任务详情'"
    :width="640"
    :loading="busy"
    show-footer
    confirm-text="保存排期"
    @close="detailOpen = false"
    @confirm="saveDetail"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-kv"><span class="cfg-kv__label">工单</span><span class="cfg-kv__value">{{ detail.woNo }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">产品</span><span class="cfg-kv__value">{{ detail.productName ?? '—' }}</span></div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">工序</span>
        <span class="cfg-kv__value">{{ detail.processName ?? '—' }} #{{ detail.seq ?? '—' }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">计划数 / 已完成</span>
        <span class="cfg-kv__value">{{ detail.planQty }} / {{ detail.goodQty }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">状态</span>
        <span class="cfg-kv__value">{{ detail.statusLabel ?? detail.status }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">交期</span>
        <span class="cfg-kv__value">{{ formatDateTime(detail.dueAt ?? '') || '—' }}</span>
      </div>

      <CfgField label="计划开始">
        <input v-model="editStart" class="cfg-input" type="datetime-local" data-testid="mf-gantt-edit-start" />
      </CfgField>
      <CfgField label="计划完成">
        <input v-model="editEnd" class="cfg-input" type="datetime-local" data-testid="mf-gantt-edit-end" />
      </CfgField>
      <CfgField label="设备 ID" hint="留空表示不指定设备">
        <input v-model="editDevice" class="cfg-input" data-testid="mf-gantt-edit-device" />
      </CfgField>
    </div>
  </AppDrawer>

  <AppModal :open="orderOpen" title="规则排序" :width="960" :loading="busy" @close="orderOpen = false">
    <div class="cfg-stack">
      <div class="mf-toolbar">
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">排序规则</span>
          <select v-model="orderRule" class="cfg-select" data-testid="mf-order-rule">
            <option v-for="[value, label] in ruleOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <div class="cfg-ops">
          <CfgButton variant="secondary" :loading="busy" @click="previewOrder">生成预演</CfgButton>
        </div>
      </div>
      <div v-if="orderPreview" class="cfg-alert">
        <span class="cfg-alert__text">
          影响 {{ orderPreview.affected ?? 0 }} 个任务，溢出 {{ orderOverflow }} 个。
        </span>
      </div>
      <AppTable
        :rows="orderRows"
        :columns="orderColumns"
        row-key="taskId"
        empty="点击「生成预演」查看排序结果"
        :show-index="false"
        testid="mf-order-preview"
      />
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="orderOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" :disabled="!orderPreview" @click="applyOrder">
        应用排产
      </CfgButton>
    </template>
  </AppModal>

  <AppModal :open="aiOpen" title="AI 排产建议" :width="960" :loading="busy" @close="aiOpen = false">
    <div class="cfg-stack">
      <div v-if="aiResult" class="cfg-alert">
        <span class="cfg-alert__text">{{ aiResult.summary }}</span>
      </div>
      <div v-if="aiResult" class="mf-stats">
        <div class="mf-stats__item">
          <div class="mf-stats__label">影响任务</div>
          <div class="mf-stats__value">{{ aiResult.affected }}</div>
        </div>
        <div class="mf-stats__item">
          <div class="mf-stats__label">需人工确认</div>
          <div class="mf-stats__value">{{ aiResult.requiresConfirm ? '是' : '否' }}</div>
        </div>
      </div>
      <div v-for="item in aiResult?.suggestions ?? []" :key="item.taskId" class="cfg-panel">
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-row">
            <span class="cfg-mono">{{ item.woNo }}</span>
            <span class="cfg-muted">{{ item.processName ?? '—' }}</span>
            <span class="cfg-chip">评分 {{ item.score }}</span>
          </div>
          <div class="cfg-muted">{{ item.reasons.join(' / ') }}</div>
        </div>
      </div>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="aiOpen = false">关闭</CfgButton>
      <CfgButton variant="primary" :loading="busy" :disabled="!aiResult" @click="applyAi">应用建议</CfgButton>
    </template>
  </AppModal>

  <AppModal :open="insertOpen" title="紧急插单" :width="720" :loading="busy" @close="insertOpen = false">
    <div class="cfg-stack">
      <CfgField label="工单 ID" required>
        <input v-model="insertWoId" class="cfg-input" placeholder="输入需要插单的工单 ID" data-testid="mf-insert-wo" />
      </CfgField>
      <div v-if="insertResult" class="cfg-alert">
        <span class="cfg-alert__text">
          {{ insertResult.woNo }} 插单完成，冲突 {{ insertResult.conflictCount ?? 0 }} 项。
        </span>
      </div>
      <AppTable
        v-if="insertResult"
        :rows="insertConflicts"
        :columns="conflictColumns"
        row-key="taskId"
        empty="无冲突"
        :show-index="false"
      />
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="insertOpen = false">关闭</CfgButton>
      <CfgButton variant="primary" :loading="busy" :disabled="!insertWoId" @click="submitInsert">立即插单</CfgButton>
    </template>
  </AppModal>
</template>
