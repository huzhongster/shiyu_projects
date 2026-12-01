<script setup lang="ts">
/**
 * MF-03 异常安灯：上报 → 响应 → 处理 → 解决 → 闭环。
 * 每个可执行动作都由后端 `allowedEvents` 给出，前端不再自己维护状态机，
 * 避免「按钮能点但一定报 40013」的坑。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/qualityApi'
import {
  andonApi,
  type AndonAction,
  type AndonBoard,
  type AndonCall,
  type AndonMeta,
  type AndonSlaRule,
  type AndonStats,
} from '@/services/mfgApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../mf.css'

const store = useAppStore()

/** 事件 → 中文按钮文案。与后端 EVENT_ACTIONS 保持一致。 */
const EVENT_LABELS: Record<string, string> = {
  ACK: '响应',
  HANDLE: '开始处理',
  TRANSFER: '转派',
  RESOLVE: '解决',
  CLOSE: '闭环',
  CANCEL: '取消',
  REOPEN: '重新打开',
  ESCALATE: '升级',
}

const meta = ref<AndonMeta | null>(null)
const stats = ref<AndonStats | null>(null)
const board = ref<AndonBoard | null>(null)
const calls = ref<AndonCall[]>([])
const slaRules = ref<AndonSlaRule[]>([])
const loading = ref(false)
const busy = ref(false)

const filters = reactive({ status: '', type: '', level: '', overdue: false })
const page = reactive({ page: 1, pageSize: 20, total: 0 })

const statusOptions = computed(() => Object.entries(meta.value?.status ?? {}))
const typeOptions = computed(() => Object.entries(meta.value?.type ?? {}))
const levelOptions = computed(() => Object.entries(meta.value?.level ?? {}))
const statusDict = computed(() => meta.value?.status ?? {})
const statusTones = computed(() => meta.value?.statusTones ?? {})

const kpis = computed(() => {
  const data = stats.value
  return [
    { label: '异常总数', value: data?.total ?? 0, tone: 'brand' as const },
    { label: '未闭环', value: data?.open ?? 0, tone: 'warn' as const },
    { label: '平均响应(分)', value: data?.avgResponseMinutes ?? 0, tone: 'default' as const },
    { label: '平均解决(分)', value: data?.avgResolveMinutes ?? 0, tone: 'default' as const },
    { label: '停机(分)', value: data?.downtimeMinutes ?? 0, tone: 'danger' as const },
  ]
})

const typeChart = computed(() => {
  const rows = stats.value?.byType ?? []
  const max = Math.max(1, ...rows.map((item) => item.value))
  return rows.map((item) => ({ ...item, percent: Math.round((item.value / max) * 100) }))
})

const deptChart = computed(() => {
  const rows = board.value?.byDept ?? []
  const max = Math.max(1, ...rows.map((item) => item.total))
  return rows.map((item) => ({ ...item, percent: Math.round((item.total / max) * 100) }))
})

async function reload(): Promise<void> {
  loading.value = true
  try {
    const [pageData, statData, boardData] = await Promise.all([
      andonApi.page({
        page: page.page,
        pageSize: page.pageSize,
        status: filters.status || undefined,
        type: filters.type || undefined,
        level: filters.level || undefined,
        overdue: filters.overdue ? 1 : undefined,
      }),
      andonApi.stats(),
      andonApi.board(),
    ])
    calls.value = pageData.list ?? []
    page.total = pageData.total ?? 0
    stats.value = statData
    board.value = boardData
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    loading.value = false
  }
}

async function loadSla(): Promise<void> {
  try {
    const data = await andonApi.slaRules({ pageSize: 100 })
    slaRules.value = data.list ?? []
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

onMounted(async () => {
  try {
    meta.value = await andonApi.meta()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
  await Promise.all([reload(), loadSla()])
})

/* ------------------------------------------------------------------ 上报 */
const reportOpen = ref(false)
const reportForm = reactive({
  type: 'MATERIAL',
  level: 'L1',
  title: '',
  description: '',
  woId: '',
  taskId: '',
  deptName: '',
  deviceId: '',
  isLineStop: false,
  affectQty: '',
  responseMinutes: '',
  note: '',
})

function openReport(): void {
  Object.assign(reportForm, {
    type: 'MATERIAL',
    level: 'L1',
    title: '',
    description: '',
    woId: '',
    taskId: '',
    deptName: '',
    deviceId: '',
    isLineStop: false,
    affectQty: '',
    responseMinutes: '',
    note: '',
  })
  reportOpen.value = true
}

async function submitReport(): Promise<void> {
  busy.value = true
  try {
    await andonApi.create({
      type: reportForm.type,
      level: reportForm.level,
      title: reportForm.title || undefined,
      description: reportForm.description || null,
      woId: reportForm.woId ? Number(reportForm.woId) : null,
      taskId: reportForm.taskId ? Number(reportForm.taskId) : null,
      deptName: reportForm.deptName || null,
      deviceId: reportForm.deviceId ? Number(reportForm.deviceId) : null,
      isLineStop: reportForm.isLineStop,
      affectQty: reportForm.affectQty ? Number(reportForm.affectQty) : null,
      responseMinutes: reportForm.responseMinutes ? Number(reportForm.responseMinutes) : null,
      note: reportForm.note || null,
    })
    store.notify('异常已上报', 'success')
    reportOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* -------------------------------------------------------------- 动作面板 */
const actOpen = ref(false)
const actTarget = ref<AndonCall | null>(null)
const actEvent = ref('ACK')
const actForm = reactive({ handlerName: '', note: '', solution: '', rootCause: '', downtimeMinutes: '' })

function openAction(row: AndonCall, event: string): void {
  if (event === 'ESCALATE') {
    void doEscalate(row)
    return
  }
  actTarget.value = row
  actEvent.value = event
  Object.assign(actForm, {
    handlerName: row.handlerName ?? '',
    note: '',
    solution: row.solution ?? '',
    rootCause: row.rootCause ?? '',
    downtimeMinutes: row.downtimeMinutes ? String(row.downtimeMinutes) : '',
  })
  actOpen.value = true
}

const actTitle = computed(() =>
  actTarget.value
    ? `${EVENT_LABELS[actEvent.value] ?? actEvent.value} · ${actTarget.value.andonNo}`
    : '安灯处理',
)

const needsHandler = computed(() => actEvent.value === 'TRANSFER')
const needsNote = computed(() => ['CANCEL', 'CLOSE', 'HANDLE', 'ACK'].includes(actEvent.value))
const needsSolution = computed(() => actEvent.value === 'RESOLVE')

async function submitAction(): Promise<void> {
  const row = actTarget.value
  if (!row) return
  busy.value = true
  const body: Record<string, unknown> = { note: actForm.note || null }
  if (needsHandler.value) body.handlerName = actForm.handlerName
  if (needsSolution.value) {
    body.solution = actForm.solution
    body.rootCause = actForm.rootCause || null
    body.downtimeMinutes = actForm.downtimeMinutes ? Number(actForm.downtimeMinutes) : null
  }
  if (actEvent.value === 'HANDLE' && actForm.rootCause) body.rootCause = actForm.rootCause
  try {
    await andonApi.act(row.id, actEvent.value, body)
    store.notify('已提交', 'success')
    actOpen.value = false
    await reload()
    if (detailOpen.value && detail.value?.id === row.id) await refreshDetail(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function doEscalate(row: AndonCall): Promise<void> {
  busy.value = true
  try {
    await andonApi.escalate(row.id, { note: '手动升级' })
    store.notify('已升级', 'success')
    await reload()
    if (detailOpen.value && detail.value?.id === row.id) await refreshDetail(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function scanEscalate(): Promise<void> {
  busy.value = true
  try {
    const result = await andonApi.escalateScan()
    store.notify(result.enabled ? `已自动升级 ${result.escalated} 条` : '自动升级未启用', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 详情 */
const detail = ref<AndonCall | null>(null)
const detailOpen = ref(false)

async function refreshDetail(id: number): Promise<void> {
  try {
    detail.value = await andonApi.detail(id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function openDetail(row: AndonCall): Promise<void> {
  detail.value = row
  detailOpen.value = true
  await refreshDetail(row.id)
}

const actionColumns: TableColumn[] = [
  { key: 'actionLabel', title: '动作', width: 110 },
  { key: 'fromStatus', title: '原状态', width: 100 },
  { key: 'toStatus', title: '新状态', width: 100 },
  { key: 'userName', title: '操作人', width: 110 },
  { key: 'note', title: '说明', minWidth: 180, emptyValue: '—' },
  { key: 'createdAt', title: '时间', width: 160, format: (v) => formatDateTime(String(v ?? '')) || '—' },
]

/* ------------------------------------------------------------------ 列表 */
const columns: TableColumn[] = [
  { key: 'andonNo', title: '安灯号', width: 150 },
  { key: 'typeLabel', title: '类型', width: 96 },
  { key: 'levelLabel', title: '级别', width: 82 },
  { key: 'title', title: '标题', minWidth: 170 },
  { key: 'woNo', title: '工单', width: 130, emptyValue: '—' },
  { key: 'processName', title: '工序', width: 110, emptyValue: '—' },
  { key: 'statusLabel', title: '状态', width: 100 },
  { key: 'handlerName', title: '处理人', width: 110, emptyValue: '—' },
  { key: 'reportedAt', title: '上报时间', width: 160, format: (v) => formatDateTime(String(v ?? '')) || '—' },
  { key: 'pendingMinutes', title: '已挂起(分)', width: 110, align: 'right' },
  { key: 'ops', title: '操作', width: 240 },
]

function rowActionsOf(row: AndonCall): Array<{ event: string; label: string }> {
  const events = row.allowedEvents ?? []
  const actions = events
    .filter((event) => event !== 'ESCALATE')
    .map((event) => ({ event, label: EVENT_LABELS[event] ?? event }))
  if (!row.escalated && !['CLOSED', 'CANCELLED'].includes(row.status)) {
    actions.push({ event: 'ESCALATE', label: '升级' })
  }
  return actions
}

const slaColumns: TableColumn[] = [
  { key: 'type', title: '类型', width: 100 },
  { key: 'level', title: '级别', width: 84 },
  { key: 'responseMinutes', title: '响应(分)', width: 100, align: 'right' },
  { key: 'resolveMinutes', title: '解决(分)', width: 100, align: 'right' },
  { key: 'escalateRole', title: '升级至', width: 110, emptyValue: '—' },
  { key: 'enabled', title: '启用', width: 80, align: 'center', format: (v) => (v ? '是' : '否') },
  { key: 'ops', title: '操作', width: 130 },
]

const slaForm = reactive({
  id: null as number | null,
  type: 'MATERIAL',
  level: 'L1',
  responseMinutes: '30',
  resolveMinutes: '120',
  escalateRole: '',
  enabled: true,
  note: '',
})
const slaOpen = ref(false)

function openSla(row?: AndonSlaRule): void {
  Object.assign(slaForm, {
    id: row?.id ?? null,
    type: row?.type ?? 'MATERIAL',
    level: row?.level ?? 'L1',
    responseMinutes: String(row?.responseMinutes ?? 30),
    resolveMinutes: String(row?.resolveMinutes ?? 120),
    escalateRole: row?.escalateRole ?? '',
    enabled: row?.enabled ?? true,
    note: row?.remark ?? '',
  })
  slaOpen.value = true
}

async function saveSla(): Promise<void> {
  busy.value = true
  const payload = {
    type: slaForm.type,
    level: slaForm.level,
    responseMinutes: Number(slaForm.responseMinutes) || 30,
    resolveMinutes: Number(slaForm.resolveMinutes) || 120,
    escalateRole: slaForm.escalateRole || null,
    enabled: slaForm.enabled,
    note: slaForm.note || null,
  }
  try {
    if (slaForm.id) await andonApi.updateSla(slaForm.id, payload)
    else await andonApi.createSla(payload)
    store.notify('已保存', 'success')
    slaOpen.value = false
    await loadSla()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeSla(row: AndonSlaRule): Promise<void> {
  busy.value = true
  try {
    await andonApi.deleteSla(row.id)
    store.notify('已删除', 'success')
    await loadSla()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

function detailActionList(): Array<{ event: string; label: string }> {
  const row = detail.value
  if (!row) return []
  return rowActionsOf(row)
}

const detailActionTrail = computed<AndonAction[]>(() => detail.value?.actions ?? [])
</script>

<template>
  <CfgLayout page-id="MF-03">
    <template #head>
      <div class="mf-toolbar">
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">状态</span>
          <select v-model="filters.status" class="cfg-select" data-testid="mf-andon-status" @change="reload">
            <option value="">全部</option>
            <option v-for="[value, label] in statusOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">类型</span>
          <select v-model="filters.type" class="cfg-select" data-testid="mf-andon-type" @change="reload">
            <option value="">全部</option>
            <option v-for="[value, label] in typeOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">级别</span>
          <select v-model="filters.level" class="cfg-select" @change="reload">
            <option value="">全部</option>
            <option v-for="[value, label] in levelOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="mf-toolbar__field">
          <span class="mf-toolbar__label">超时</span>
          <span class="cfg-inline">
            <input v-model="filters.overdue" type="checkbox" @change="reload" /> 只看超时
          </span>
        </label>
        <div class="cfg-ops">
          <CfgButton variant="secondary" :loading="loading" @click="reload">刷新</CfgButton>
          <CfgButton variant="primary" @click="openReport">上报异常</CfgButton>
          <CfgButton variant="soft" :loading="busy" @click="scanEscalate">SLA 扫描</CfgButton>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="mf-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">安灯列表</span>
          <span class="cfg-muted">共 {{ page.total }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="calls"
            :columns="columns"
            row-key="id"
            :loading="loading"
            empty="暂无安灯异常"
            testid="mf-andon"
            @row-click="(row) => openDetail(row as unknown as AndonCall)"
          >
            <template #cell-statusLabel="{ row }">
              <QcStatusTag
                :code="(row as AndonCall).status"
                :dict="statusDict"
                :tones="statusTones"
              />
            </template>
            <template #cell-ops="{ row }">
              <span class="cfg-ops">
                <CfgButton
                  v-for="item in rowActionsOf(row as AndonCall)"
                  :key="item.event"
                  variant="ghost"
                  size="sm"
                  @click.stop="openAction(row as AndonCall, item.event)"
                >
                  {{ item.label }}
                </CfgButton>
              </span>
            </template>
          </AppTable>
        </div>
      </section>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">SLA 规则</span>
          <span class="cfg-ops">
            <CfgButton variant="soft" size="sm" @click="openSla()">新增规则</CfgButton>
          </span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="slaRules"
            :columns="slaColumns"
            row-key="id"
            empty="使用系统默认 SLA"
            testid="mf-andon-sla"
          >
            <template #cell-ops="{ row }">
              <span class="cfg-ops">
                <CfgButton variant="ghost" size="sm" @click.stop="openSla(row as AndonSlaRule)">编辑</CfgButton>
                <CfgButton variant="ghost" size="sm" @click.stop="removeSla(row as AndonSlaRule)">删除</CfgButton>
              </span>
            </template>
          </AppTable>
        </div>
      </section>
    </div>

    <template #right>
      <div class="cfg-stack">
        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按类型</span></header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="mf-bar-chart">
              <div v-for="item in typeChart" :key="item.key" class="mf-bar-chart__row">
                <span class="mf-bar-chart__label">{{ item.label }}</span>
                <span class="mf-bar-chart__track">
                  <span class="mf-bar-chart__fill" :style="{ width: `${item.percent}%` }" />
                </span>
                <span class="mf-bar-chart__value">{{ item.value }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按部门</span></header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div v-if="!deptChart.length" class="cfg-muted">暂无数据</div>
            <div class="mf-bar-chart">
              <div v-for="item in deptChart" :key="item.deptName" class="mf-bar-chart__row">
                <span class="mf-bar-chart__label">{{ item.deptName }}</span>
                <span class="mf-bar-chart__track">
                  <span class="mf-bar-chart__fill" :style="{ width: `${item.percent}%` }" />
                </span>
                <span class="mf-bar-chart__value">{{ item.total }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">SLA 口径</span></header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div class="cfg-kv">
              <span class="cfg-kv__label">默认响应时限</span>
              <span class="cfg-kv__value">{{ meta?.defaultSlaMinutes ?? '—' }} 分</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">自动升级</span>
              <span class="cfg-kv__value">{{ meta?.autoEscalate ? '开启' : '关闭' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">升级接收角色</span>
              <span class="cfg-kv__value">{{ meta?.escalateRole ?? '—' }}</span>
            </div>
          </div>
        </section>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="detailOpen"
    :title="detail ? `${detail.andonNo} · ${detail.title}` : '安灯详情'"
    :width="1040"
    @close="detailOpen = false"
  >
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-row">
        <QcStatusTag :code="detail.status" :dict="statusDict" :tones="statusTones" />
        <span class="cfg-chip">{{ detail.typeLabel ?? detail.type }}</span>
        <span class="cfg-chip">{{ detail.levelLabel ?? detail.level }}</span>
        <span v-if="detail.isLineStop" class="cfg-chip cfg-danger">停线</span>
        <span v-if="detail.overdue" class="cfg-chip cfg-danger">已超时</span>
        <span v-if="detail.escalated" class="cfg-chip">已升级 · {{ detail.escalateTo }}</span>
      </div>

      <div class="cfg-ops">
        <CfgButton
          v-for="item in detailActionList()"
          :key="item.event"
          variant="soft"
          size="sm"
          @click="openAction(detail, item.event)"
        >
          {{ item.label }}
        </CfgButton>
      </div>

      <div class="cfg-kv"><span class="cfg-kv__label">工单</span><span class="cfg-kv__value">{{ detail.woNo ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">工序</span><span class="cfg-kv__value">{{ detail.processName ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">设备</span><span class="cfg-kv__value">{{ detail.deviceName ?? detail.deviceId ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">部门 / 班组</span><span class="cfg-kv__value">{{ detail.deptName ?? '—' }} / {{ detail.teamName ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">上报人</span><span class="cfg-kv__value">{{ detail.reporterName ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">上报时间</span><span class="cfg-kv__value">{{ formatDateTime(detail.reportedAt) || '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">响应时限</span><span class="cfg-kv__value">{{ formatDateTime(detail.responseDueAt) || '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">解决时限</span><span class="cfg-kv__value">{{ formatDateTime(detail.resolveDueAt) || '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">处理人</span><span class="cfg-kv__value">{{ detail.handlerName ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">停机</span><span class="cfg-kv__value">{{ detail.downtimeMinutes ?? 0 }} 分</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">影响数量</span><span class="cfg-kv__value">{{ detail.affectQty ?? 0 }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">根本原因</span><span class="cfg-kv__value">{{ detail.rootCause ?? '—' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">解决方案</span><span class="cfg-kv__value">{{ detail.solution ?? '—' }}</span></div>
      <div v-if="detail.description" class="cfg-kv">
        <span class="cfg-kv__label">描述</span><span class="cfg-kv__value">{{ detail.description }}</span>
      </div>

      <div class="qc-section-title">处理轨迹</div>
      <AppTable
        :rows="detailActionTrail"
        :columns="actionColumns"
        row-key="id"
        empty="暂无处理记录"
        :show-index="false"
        testid="mf-andon-trail"
      />
    </div>
  </AppDrawer>

  <AppModal :open="reportOpen" title="上报安灯异常" :width="720" :loading="busy" @close="reportOpen = false">
    <div class="cfg-stack">
      <div class="cfg-row">
        <CfgField label="异常类型" required>
          <select v-model="reportForm.type" class="cfg-select" data-testid="mf-report-type">
            <option v-for="[value, label] in typeOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </CfgField>
        <CfgField label="级别" required>
          <select v-model="reportForm.level" class="cfg-select" data-testid="mf-report-level">
            <option v-for="[value, label] in levelOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="标题">
        <input v-model="reportForm.title" class="cfg-input" placeholder="不填则按类型自动生成" data-testid="mf-report-title" />
      </CfgField>
      <CfgField label="详细描述">
        <textarea v-model="reportForm.description" class="cfg-input" rows="3" />
      </CfgField>
      <div class="cfg-row">
        <CfgField label="工单 ID">
          <input v-model="reportForm.woId" class="cfg-input" data-testid="mf-report-wo" />
        </CfgField>
        <CfgField label="任务 ID">
          <input v-model="reportForm.taskId" class="cfg-input" />
        </CfgField>
        <CfgField label="设备 ID">
          <input v-model="reportForm.deviceId" class="cfg-input" />
        </CfgField>
      </div>
      <div class="cfg-row">
        <CfgField label="责任部门">
          <input v-model="reportForm.deptName" class="cfg-input" placeholder="如 注塑车间" />
        </CfgField>
        <CfgField label="影响数量">
          <input v-model="reportForm.affectQty" class="cfg-input" type="number" />
        </CfgField>
        <CfgField label="响应时限(分)">
          <input v-model="reportForm.responseMinutes" class="cfg-input" type="number" placeholder="留空取 SLA" />
        </CfgField>
      </div>
      <CfgField label="停线">
        <label class="cfg-inline">
          <input v-model="reportForm.isLineStop" type="checkbox" /> 该异常导致停线
        </label>
      </CfgField>
      <CfgField label="备注">
        <input v-model="reportForm.note" class="cfg-input" />
      </CfgField>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="reportOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" @click="submitReport">提交上报</CfgButton>
    </template>
  </AppModal>

  <AppModal :open="actOpen" :title="actTitle" :width="720" :loading="busy" @close="actOpen = false">
    <div class="cfg-stack">
      <CfgField v-if="needsHandler" label="接收人" required>
        <input v-model="actForm.handlerName" class="cfg-input" data-testid="mf-act-handler" />
      </CfgField>
      <CfgField v-if="needsSolution" label="解决方案">
        <textarea v-model="actForm.solution" class="cfg-input" rows="3" data-testid="mf-act-solution" />
      </CfgField>
      <CfgField v-if="needsSolution" label="根本原因">
        <input v-model="actForm.rootCause" class="cfg-input" />
      </CfgField>
      <CfgField v-if="needsSolution" label="停机时长(分)" hint="留空按上报时间自动计算">
        <input v-model="actForm.downtimeMinutes" class="cfg-input" type="number" />
      </CfgField>
      <CfgField
        v-if="actEvent === 'HANDLE'"
        label="初步原因"
      >
        <input v-model="actForm.rootCause" class="cfg-input" />
      </CfgField>
      <CfgField v-if="needsNote" label="说明" :required="actEvent === 'CANCEL'">
        <input v-model="actForm.note" class="cfg-input" data-testid="mf-act-note" />
      </CfgField>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="actOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" @click="submitAction">确认</CfgButton>
    </template>
  </AppModal>

  <AppModal :open="slaOpen" :title="slaForm.id ? '编辑 SLA 规则' : '新增 SLA 规则'" :width="720" :loading="busy" @close="slaOpen = false">
    <div class="cfg-stack">
      <div class="cfg-row">
        <CfgField label="异常类型" required>
          <select v-model="slaForm.type" class="cfg-select" data-testid="mf-sla-type">
            <option value="*">全部类型</option>
            <option v-for="[value, label] in typeOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </CfgField>
        <CfgField label="级别" required>
          <select v-model="slaForm.level" class="cfg-select" data-testid="mf-sla-level">
            <option v-for="[value, label] in levelOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </CfgField>
      </div>
      <div class="cfg-row">
        <CfgField label="响应时限(分)" required>
          <input v-model="slaForm.responseMinutes" class="cfg-input" type="number" data-testid="mf-sla-response" />
        </CfgField>
        <CfgField label="解决时限(分)" required>
          <input v-model="slaForm.resolveMinutes" class="cfg-input" type="number" data-testid="mf-sla-resolve" />
        </CfgField>
      </div>
      <CfgField label="升级接收角色">
        <input v-model="slaForm.escalateRole" class="cfg-input" placeholder="如 R5 生产主管" />
      </CfgField>
      <CfgField label="启用">
        <label class="cfg-inline"><input v-model="slaForm.enabled" type="checkbox" /> 启用</label>
      </CfgField>
      <CfgField label="备注">
        <input v-model="slaForm.note" class="cfg-input" />
      </CfgField>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="slaOpen = false">取消</CfgButton>
      <CfgButton variant="primary" :loading="busy" @click="saveSla">保存</CfgButton>
    </template>
  </AppModal>
</template>
