<script setup lang="ts">
/**
 * AS-05 语音报工：语音/文本 → 槽位解析 → 多义澄清 → 确认落库。
 *
 * 四槽位（工单/工序/合格数/不良数）由后端正则抽取并补齐缺省值，页面负责把
 * 「识别不到」的情况引导到扫码或手动选择，并在确认前暴露防误报告警（AI-022）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { ApiError } from '@/services/http'
import { employeeApi } from '@/services/masterDataApi'
import {
  voiceApi,
  type VoiceAnomalyParseResult,
  type VoiceConfig,
  type VoiceLog,
  type VoiceMeta,
  type VoiceMode,
  type VoiceParseResult,
  type VoiceQuestion,
  type VoiceStats,
} from '@/services/voiceApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import VoiceRecorder from '@/modules/as/components/VoiceRecorder.vue'
import type { Tone } from '@/services/qualityTypes'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../as.css'

const store = useAppStore()

type Row = Record<string, unknown>

function isoDate(offsetDays: number): string {
  const date = new Date()
  date.setDate(date.getDate() + offsetDays)
  return date.toISOString().slice(0, 10)
}

const meta = ref<VoiceMeta | null>(null)
const stats = ref<VoiceStats | null>(null)
const config = ref<VoiceConfig | null>(null)
const configDenied = ref(false)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const range = reactive({ from: isoDate(-29), to: isoDate(0) })

const result = ref<VoiceParseResult | null>(null)
/** 语音模式：报工 / 报异常。返工与不良的语义歧义由后端大模型判定，页面不提供二选一。 */
const mode = ref<VoiceMode>('REPORT')
const anomalyResult = ref<VoiceAnomalyParseResult | null>(null)
const anomalyConfirmed = ref<{ andonNo: string; assignee: string } | null>(null)
const anomalyForm = reactive({
  category5m1e: '',
  symptom: '',
  level: 'L1',
  isLineStop: false,
})

const CATEGORY_OPTIONS = [
  { value: 'MAN', label: '人' },
  { value: 'MACHINE', label: '机' },
  { value: 'MATERIAL', label: '料' },
  { value: 'METHOD', label: '法' },
  { value: 'MEASUREMENT', label: '测' },
  { value: 'ENVIRONMENT', label: '环' },
]
const lastText = ref('')
const reporters = ref<Array<{ id: number; label: string; code?: string | null }>>([])
const reporterId = ref('')
const confirmedReport = ref<{ reportNo: string; proxy: boolean } | null>(null)
const recorder = ref<InstanceType<typeof VoiceRecorder> | null>(null)

const statusLabels = computed(() => meta.value?.statusLabels ?? {})
const statusTones = computed(() => (meta.value?.statusTones ?? {}) as Record<string, Tone>)

const slotDefs = computed(() => meta.value?.slots ?? [])
const slotValues = computed<Record<string, unknown>>(() => (result.value?.slots ?? {}) as Record<string, unknown>)

function slotText(key: string): string {
  const value = slotValues.value[key]
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

const questions = computed<VoiceQuestion[]>(() => result.value?.questions ?? [])
const taskQuestion = computed(() => questions.value.find((item) => item.field === 'taskId') ?? null)
const woQuestion = computed(() => questions.value.find((item) => item.field === 'woId') ?? null)
const defectQuestion = computed(() => questions.value.find((item) => item.field === 'defectItems') ?? null)
const needsQtyOnly = computed(
  () => questions.value.some((item) => item.field === 'goodQty') && !taskQuestion.value && !woQuestion.value,
)

const confirmForm = reactive({
  goodQty: '',
  defectQty: '0',
  defectItemId: '',
  sopAcknowledged: false,
  force: false,
})

function syncConfirmForm(data: VoiceParseResult): void {
  const slots = data.slots ?? {}
  confirmForm.goodQty = slots.goodQty === undefined || slots.goodQty === null ? '' : String(slots.goodQty)
  confirmForm.defectQty = slots.defectQty === undefined || slots.defectQty === null ? '0' : String(slots.defectQty)
  const defectId = slots.defectItemId ?? data.questions.find((item) => item.field === 'defectItems')?.options?.[0]?.defectItemId
  confirmForm.defectItemId = defectId === undefined || defectId === null ? '' : String(defectId)
  confirmForm.force = false
  confirmForm.sopAcknowledged = true
}

async function parseText(text: string, extra: { taskId?: number; woId?: number } = {}): Promise<void> {
  if (!reporterId.value) {
    store.notify('请先选择报工员工', 'error')
    return
  }
  busy.value = true
  confirmedReport.value = null
  try {
    lastText.value = text
    const data = await voiceApi.parse({ text, reporterId: Number(reporterId.value), ...extra })
    result.value = data
    syncConfirmForm(data)
    await loadLogs()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/** 语音/文本 → 报异常草稿（5M1E 归类、责任人、历史解法都由后端给出）。 */
async function parseAnomalyText(text: string): Promise<void> {
  if (!reporterId.value) {
    store.notify('请先选择报工员工', 'error')
    return
  }
  busy.value = true
  anomalyConfirmed.value = null
  try {
    lastText.value = text
    const data = await voiceApi.parseAnomaly({ text, reporterId: Number(reporterId.value) })
    anomalyResult.value = data
    anomalyForm.category5m1e = data.anomaly?.category5m1e ?? ''
    anomalyForm.symptom = data.anomaly?.symptom ?? text
    anomalyForm.level = String(data.anomaly?.level ?? 'L1')
    anomalyForm.isLineStop = data.anomaly?.isLineStop === true
    await loadLogs()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

function onRecordSubmit(text: string): void {
  if (mode.value === 'ANOMALY') void parseAnomalyText(text)
  else void parseText(text)
}

function switchMode(next: VoiceMode): void {
  if (mode.value === next) return
  mode.value = next
  result.value = null
  anomalyResult.value = null
  confirmedReport.value = null
  anomalyConfirmed.value = null
  recorder.value?.reset()
}

async function confirmAnomaly(): Promise<void> {
  const data = anomalyResult.value
  if (!data?.logId) return
  busy.value = true
  try {
    const out = await voiceApi.anomalyConfirm(data.logId, {
      category5m1e: anomalyForm.category5m1e || undefined,
      symptom: anomalyForm.symptom || undefined,
      level: anomalyForm.level,
      isLineStop: anomalyForm.isLineStop,
    })
    anomalyConfirmed.value = {
      andonNo: out.andonNo ?? `#${out.andonId ?? ''}`,
      assignee: out.assignee?.name ?? '待指派',
    }
    anomalyResult.value = null
    await loadLogs()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

function optionLabel(option: Record<string, unknown>): string {
  if (option.label) return String(option.label)
  if (option.processName !== undefined) {
    const seq = option.seq === undefined ? '' : `#${String(option.seq)} `
    const plan = option.planQty === undefined ? '' : ` · 计划${String(option.planQty)}`
    return `${seq}${String(option.processName ?? '工序')}${plan}`
  }
  if (option.woNo) {
    const product = option.productName ? ` · ${String(option.productName)}` : ''
    return `${String(option.woNo)}${product}`
  }
  if (option.name) return String(option.name)
  return `#${String(option.id ?? option.taskId ?? '')}`
}

function pickOption(question: VoiceQuestion, option: Record<string, unknown>): void {
  if (question.field === 'taskId') {
    const taskId = option.taskId ?? option.id
    if (taskId !== undefined) void parseText(lastText.value, { taskId: Number(taskId) })
    return
  }
  if (question.field === 'woId') {
    const woId = option.id ?? option.woId
    if (woId !== undefined) void parseText(lastText.value, { woId: Number(woId) })
    return
  }
  if (question.field === 'defectItems') {
    const defectId = option.defectItemId ?? option.id
    if (defectId !== undefined) confirmForm.defectItemId = String(defectId)
  }
}

async function confirmReport(): Promise<void> {
  const data = result.value
  if (!data) return
  if (!confirmForm.goodQty && !confirmForm.defectQty) {
    store.notify('请填写合格数或不良数', 'error')
    return
  }
  busy.value = true
  try {
    const body: Record<string, unknown> = {
      goodQty: confirmForm.goodQty === '' ? 0 : Number(confirmForm.goodQty),
      defectQty: confirmForm.defectQty === '' ? 0 : Number(confirmForm.defectQty),
      sopAcknowledged: confirmForm.sopAcknowledged,
      force: confirmForm.force,
    }
    if (confirmForm.defectItemId) body.defectItemId = Number(confirmForm.defectItemId)
    if (data.task?.taskId) body.taskId = data.task.taskId
    const confirmed = await voiceApi.confirm(data.logId, body)
    confirmedReport.value = {
      reportNo: confirmed.report?.reportNo ?? String(confirmed.reportId ?? ''),
      proxy: Boolean(confirmed.proxy),
    }
    store.notify(`已确认报工 ${confirmedReport.value.reportNo}`, 'success')
    result.value = null
    await Promise.all([loadLogs(), loadStats()])
  } catch (err) {
    if (err instanceof ApiError && err.code === 40014) {
      store.notify(`${err.message}；确认无误可勾选「强制提交」再试`, 'error')
      confirmForm.force = true
    } else {
      store.notify(errorMessage(err), 'error')
    }
  } finally {
    busy.value = false
  }
}

async function cancelLog(): Promise<void> {
  const data = result.value
  if (!data) return
  busy.value = true
  try {
    await voiceApi.cancel(data.logId, { note: '页面取消' })
    store.notify('已取消该语音记录', 'success')
    result.value = null
    await Promise.all([loadLogs(), loadStats()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ---------------------------------------------------------------- 日志 */
const logs = ref<VoiceLog[]>([])
const logTotal = ref(0)
const logLoading = ref(false)
const logFilters = reactive({ keyword: '', status: '' })

async function loadLogs(): Promise<void> {
  logLoading.value = true
  try {
    const data = await voiceApi.logs({
      page: 1,
      pageSize: 20,
      keyword: logFilters.keyword || undefined,
      status: logFilters.status || undefined,
    })
    logs.value = data.list ?? []
    logTotal.value = data.total ?? 0
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    logLoading.value = false
  }
}

async function loadStats(): Promise<void> {
  loading.value = true
  try {
    stats.value = await voiceApi.stats({ from: range.from, to: range.to })
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

const kpis = computed(() => {
  const data = stats.value
  return [
    { label: '语音记录', value: data?.total ?? 0, tone: 'brand' as const },
    { label: '已确认报工', value: data?.confirmed ?? 0, tone: 'default' as const },
    { label: '待补充信息', value: data?.needInfo ?? 0, tone: 'warn' as const },
    { label: '识别失败', value: data?.failed ?? 0, tone: 'danger' as const },
    { label: '降级录入', value: data?.degraded ?? 0, tone: 'default' as const },
    { label: '确认率', value: `${Math.round((data?.confirmRate ?? 0) * 100)}%`, tone: 'default' as const },
    { label: '平均置信度', value: data?.avgConfidence ?? '—', tone: 'default' as const },
    { label: '生成报工单', value: data?.reportCount ?? 0, tone: 'default' as const },
  ]
})

const logColumns: TableColumn[] = [
  {
    key: 'createdAt',
    title: '时间',
    width: 150,
    format: (v) => String(v ?? '').replace('T', ' ').slice(0, 16) || '—',
  },
  { key: 'rawText', title: '识别文本', minWidth: 220, emptyValue: '（无输入）' },
  { key: 'status', title: '状态', width: 108, format: (v) => statusLabels.value[String(v ?? '')] ?? String(v ?? '—') },
  {
    key: 'confidence',
    title: '置信度',
    width: 90,
    align: 'right',
    format: (v) => (v === null || v === undefined ? '—' : String(v)),
  },
  { key: 'reporterName', title: '报工人', width: 110, emptyValue: '—' },
  { key: 'source', title: '来源', width: 84, emptyValue: '—' },
  {
    key: 'tags',
    title: '标记',
    width: 110,
    format: (_v, row) => [row.degraded ? '降级' : '', row.proxyFlag ? '代报' : ''].filter(Boolean).join('/') || '—',
  },
  {
    key: 'reportId',
    title: '报工单',
    width: 100,
    format: (v) => (v === null || v === undefined ? '—' : `#${v}`),
  },
]

const logOpen = ref(false)
const logDetail = ref<VoiceLog | null>(null)

async function openLog(raw: Row): Promise<void> {
  const row = raw as unknown as VoiceLog
  try {
    logDetail.value = await voiceApi.log(row.id)
    logOpen.value = true
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* ---------------------------------------------------------------- 配置 */
/** 后端下发的可用通道，避免手写通道名（写错会被 40007 拒绝）。 */
const asrProviders = computed(() => meta.value?.asrProviders ?? [])
const configOpen = ref(false)
const configForm = reactive({
  enabled: true,
  asrProvider: '',
  asrEndpoint: '',
  confirmRequired: true,
  maxRounds: '3',
  degradeAfterFailures: '3',
  overQtyRatio: '1.5',
  note: '',
})

async function loadConfig(): Promise<void> {
  try {
    const data = await voiceApi.config()
    config.value = data
    configDenied.value = false
  } catch (err) {
    configDenied.value = err instanceof ApiError && err.code === 40302
  }
}

function openConfig(): void {
  const data = config.value
  Object.assign(configForm, {
    enabled: data?.enabled ?? true,
    asrProvider: data?.asrProvider ?? '',
    asrEndpoint: data?.asrEndpoint ?? '',
    confirmRequired: data?.confirmRequired ?? true,
    maxRounds: String(data?.maxRounds ?? 3),
    degradeAfterFailures: String(data?.degradeAfterFailures ?? 3),
    overQtyRatio: String(data?.overQtyRatio ?? 1.5),
    note: data?.note ?? '',
  })
  configOpen.value = true
}

async function saveConfig(): Promise<void> {
  busy.value = true
  try {
    config.value = await voiceApi.saveConfig({
      enabled: configForm.enabled,
      asrProvider: configForm.asrProvider,
      asrEndpoint: configForm.asrEndpoint,
      confirmRequired: configForm.confirmRequired,
      maxRounds: Number(configForm.maxRounds),
      degradeAfterFailures: Number(configForm.degradeAfterFailures),
      overQtyRatio: Number(configForm.overQtyRatio),
      note: configForm.note || null,
    })
    store.notify('语音配置已保存', 'success')
    configOpen.value = false
    meta.value = await voiceApi.meta()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  try {
    meta.value = await voiceApi.meta()
  } catch (err) {
    error.value = errorMessage(err)
  }
  try {
    reporters.value = await employeeApi.options('', 200)
    if (!reporterId.value && reporters.value.length) reporterId.value = String(reporters.value[0]?.id ?? '')
  } catch {
    reporters.value = []
  }
  await Promise.all([loadStats(), loadLogs(), loadConfig()])
})
</script>

<template>
  <CfgLayout page-id="AS-05" :loading="loading" :error="error" @retry="loadStats">
    <template #head>
      <div class="as-toolbar">
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">开始日期</span>
          <input v-model="range.from" class="cfg-input" type="date" @change="loadStats" />
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">结束日期</span>
          <input v-model="range.to" class="cfg-input" type="date" @change="loadStats" />
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">日志状态</span>
          <select v-model="logFilters.status" class="cfg-select" @change="loadLogs">
            <option value="">全部</option>
            <option v-for="[value, label] in Object.entries(statusLabels)" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">关键词</span>
          <input v-model="logFilters.keyword" class="cfg-input" placeholder="识别文本 / 报工人" @keyup.enter="loadLogs" />
        </label>
      </div>
    </template>
    <template #head-actions>
      <div class="cfg-ops">
        <CfgButton variant="secondary" :loading="logLoading" @click="loadLogs">刷新日志</CfgButton>
        <CfgButton v-if="!configDenied" variant="soft" @click="openConfig">语音配置</CfgButton>
        <span v-else class="cfg-muted">当前角色不可维护语音配置</span>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="as-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <div class="cfg-body cfg-body--two">
        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">语音录入</span>
            <span class="cfg-muted">
              {{ meta?.enabled === false ? '语音报工已停用，可改用文本录入' : `ASR：${meta?.asrProvider || '未配置（文本录入）'}` }}
            </span>
          </header>
          <div class="cfg-panel__body">
            <div class="as-voice__modes" role="tablist">
              <button
                type="button"
                role="tab"
                class="as-voice__mode"
                :class="{ 'is-active': mode === 'REPORT' }"
                :aria-selected="mode === 'REPORT'"
                data-testid="voice-mode-REPORT"
                @click="switchMode('REPORT')"
              >
                语音报工
              </button>
              <button
                type="button"
                role="tab"
                class="as-voice__mode"
                :class="{ 'is-active': mode === 'ANOMALY' }"
                :aria-selected="mode === 'ANOMALY'"
                :disabled="meta?.anomalyEnabled === false"
                data-testid="voice-mode-ANOMALY"
                @click="switchMode('ANOMALY')"
              >
                语音报异常
              </button>
            </div>
            <CfgField label="报工员工" required hint="代报时选择实际操作人，确认后按该员工计件">
              <select v-model="reporterId" class="cfg-select" data-testid="voice-reporter">
                <option value="">请选择报工员工</option>
                <option v-for="item in reporters" :key="item.id" :value="String(item.id)">
                  {{ item.label }}{{ item.code ? `（${item.code}）` : '' }}
                </option>
              </select>
            </CfgField>
            <VoiceRecorder
              ref="recorder"
              :disabled="!reporterId"
              :examples="mode === 'ANOMALY' ? (meta?.anomalyExamples ?? []) : (meta?.examples ?? [])"
              :placeholder="
                mode === 'ANOMALY'
                  ? '例如：三号机主轴异响，整条线停了'
                  : '例如：三号工序完成三十件，返工两个'
              "
              @submit="onRecordSubmit"
            />
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">解析结果</span>
            <QcStatusTag
              v-if="result"
              :code="result.status"
              :dict="statusLabels"
              :tones="statusTones"
              dot
            />
          </header>
          <div class="cfg-panel__body">
            <div v-if="!result && !confirmedReport && !anomalyResult && !anomalyConfirmed" class="cfg-muted">
              录入一句话后点击「解析报工内容」，系统会抽取工单、工序、合格数与不良数；
              切到「语音报异常」则会归类到人机料法测环并自动派给责任人。
            </div>

            <div v-if="confirmedReport" class="as-hint" data-testid="voice-confirmed">
              已确认报工单 <span class="cfg-strong">{{ confirmedReport.reportNo }}</span>
              <template v-if="confirmedReport.proxy">（代报：与当前登录员工不一致）</template>
            </div>

            <div v-if="result" class="cfg-stack">
              <div class="as-voice__slots">
                <div v-for="slot in slotDefs" :key="slot.key" class="as-voice__slot">
                  <div class="as-voice__slot-label">{{ slot.label }}<template v-if="slot.required"> *</template></div>
                  <div class="as-voice__slot-value" :class="{ 'is-empty': slotText(slot.key) === '—' }">
                    {{ slotText(slot.key) }}
                  </div>
                </div>
                <div class="as-voice__slot">
                  <div class="as-voice__slot-label">置信度</div>
                  <div class="as-voice__slot-value">{{ result.confidence }}</div>
                </div>
              </div>

              <div v-if="result.wo || result.task" class="cfg-stack">
                <div v-if="result.wo" class="cfg-muted">
                  命中工单：{{ result.wo.woNo }} · {{ result.wo.productName ?? '—' }} · 状态 {{ result.wo.status }}
                </div>
                <div v-if="result.task" class="cfg-muted">
                  命中工序：{{ result.task.processName ?? '—' }}（剩余 {{ result.task.remainingQty ?? '—' }}）
                </div>
              </div>

              <div v-if="result.degraded" class="as-hint" data-testid="voice-degraded">
                语音识别不可用，已降级为扫码/手动录入（{{ result.fallback ?? 'SCAN' }}）。
              </div>

              <div v-for="(warning, index) in result.warnings" :key="index" class="as-hint" data-testid="voice-warning">
                ⚠ {{ warning }}
              </div>

              <div v-if="result.filled.length" class="cfg-muted">
                系统补全：{{ result.filled.join('、') }}
              </div>

              <div v-for="question in questions" :key="question.field" class="as-voice__question">
                <div>{{ question.question }}</div>
                <div v-if="question.options.length" class="cfg-ops" style="margin-top: 6px">
                  <button
                    v-for="(option, index) in question.options"
                    :key="index"
                    type="button"
                    class="as-voice__logbtn"
                    @click="pickOption(question, option)"
                  >
                    {{ optionLabel(option) }}
                  </button>
                </div>
              </div>

              <div v-if="!taskQuestion && !woQuestion" class="as-form">
                <CfgField label="合格数" :required="!confirmForm.defectQty || confirmForm.defectQty === '0'">
                  <input v-model="confirmForm.goodQty" class="cfg-input" type="number" min="0" step="1" data-testid="voice-good-qty" />
                </CfgField>
                <CfgField label="不良数">
                  <input v-model="confirmForm.defectQty" class="cfg-input" type="number" min="0" step="1" data-testid="voice-defect-qty" />
                </CfgField>
                <CfgField v-if="defectQuestion" label="不良原因" required>
                  <select v-model="confirmForm.defectItemId" class="cfg-select" data-testid="voice-defect-item">
                    <option value="">请选择</option>
                    <option
                      v-for="option in defectQuestion.options"
                      :key="String(option.defectItemId ?? option.id)"
                      :value="String(option.defectItemId ?? option.id)"
                    >
                      {{ option.label ?? option.name ?? '不良项' }}
                    </option>
                  </select>
                </CfgField>
              </div>

              <label class="cfg-inline">
                <input v-model="confirmForm.sopAcknowledged" type="checkbox" />
                已按 SOP 作业
              </label>
              <label class="cfg-inline">
                <input v-model="confirmForm.force" type="checkbox" />
                强制提交（超出剩余数量时需勾选）
              </label>

              <div class="cfg-ops">
                <CfgButton
                  variant="primary"
                  :disabled="busy || Boolean(taskQuestion || woQuestion) || needsQtyOnly"
                  :loading="busy"
                  data-testid="voice-confirm"
                  @click="confirmReport"
                >
                  确认报工
                </CfgButton>
                <CfgButton variant="secondary" :disabled="busy" @click="cancelLog">取消该记录</CfgButton>
              </div>
              <div v-if="taskQuestion || woQuestion" class="cfg-muted">
                请先选择工单/工序，解析出可报工任务后才能确认。
              </div>
            </div>

            <!-- 报异常确认：5M1E 与责任人由模型/规则给出，这里只做确认 -->
            <div v-if="anomalyConfirmed" class="as-hint" data-testid="voice-anomaly-confirmed">
              已生成安灯单 <span class="cfg-strong">{{ anomalyConfirmed.andonNo }}</span>
              · 责任人 {{ anomalyConfirmed.assignee }}
            </div>

            <div v-if="anomalyResult" class="cfg-stack" data-testid="voice-anomaly-result">
              <div class="as-voice__slots">
                <div class="as-voice__slot">
                  <div class="as-voice__slot-label">异常类别</div>
                  <div class="as-voice__slot-value">
                    {{ anomalyResult.anomaly?.categoryLabel ?? '—' }}
                    <span class="cfg-muted">/ {{ anomalyResult.anomaly?.callTypeLabel ?? '—' }}</span>
                  </div>
                </div>
                <div class="as-voice__slot">
                  <div class="as-voice__slot-label">等级</div>
                  <div class="as-voice__slot-value">{{ anomalyResult.anomaly?.level ?? 'L1' }}</div>
                </div>
                <div class="as-voice__slot">
                  <div class="as-voice__slot-label">判定来源</div>
                  <div class="as-voice__slot-value">
                    {{ anomalyResult.intentSource === 'LLM' ? '大模型' : '规则兜底' }}
                  </div>
                </div>
                <div class="as-voice__slot">
                  <div class="as-voice__slot-label">停线</div>
                  <div class="as-voice__slot-value">{{ anomalyForm.isLineStop ? '是' : '否' }}</div>
                </div>
              </div>

              <CfgField label="异常现象" required>
                <textarea v-model="anomalyForm.symptom" class="cfg-textarea" rows="2" data-testid="voice-anomaly-symptom" />
              </CfgField>

              <CfgField label="归类（5M1E）" required hint="模型判定结果可直接改，改完再上报">
                <select v-model="anomalyForm.category5m1e" class="cfg-select" data-testid="voice-anomaly-category">
                  <option value="">请选择</option>
                  <option v-for="item in CATEGORY_OPTIONS" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </CfgField>

              <label class="cfg-inline">
                <input v-model="anomalyForm.isLineStop" type="checkbox" />
                影响停线 / 停机
              </label>

              <div class="cfg-muted">
                报给：{{ anomalyResult.assignee?.name ?? '待指派（按规则自动升级通知）' }}
                <template v-if="anomalyResult.assignee?.reason">· {{ anomalyResult.assignee.reason }}</template>
              </div>

              <div v-if="anomalyResult.knowledge?.length" class="as-voice__question" data-testid="voice-anomaly-knowledge">
                <div class="cfg-strong">历史解法（自动召回）</div>
                <div v-for="item in anomalyResult.knowledge" :key="item.id" class="cfg-muted">
                  · {{ item.title ?? item.symptom }}
                  <template v-if="item.solution">：{{ item.solution }}</template>
                </div>
              </div>

              <div v-for="(warning, index) in anomalyResult.warnings" :key="`w-${index}`" class="as-hint">
                ⚠ {{ warning }}
              </div>

              <div class="cfg-ops">
                <CfgButton
                  variant="primary"
                  :loading="busy"
                  data-testid="voice-anomaly-confirm"
                  @click="confirmAnomaly"
                >
                  确认上报
                </CfgButton>
              </div>
            </div>
          </div>
        </section>
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">语音报工日志</span>
          <span class="cfg-muted">共 {{ logTotal }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="logs"
            :columns="logColumns"
            row-key="id"
            :loading="logLoading"
            empty="暂无语音记录"
            testid="voice-log-table"
            @row-click="openLog"
          />
        </div>
      </section>
    </div>

    <AppModal
      :open="logOpen"
      :title="logDetail ? `语音记录 #${logDetail.id}` : '语音记录'"
      :width="720"
      :show-footer="true"
      @close="logOpen = false"
      @confirm="logOpen = false"
    >
      <div v-if="logDetail" class="cfg-stack">
        <div class="as-detail-grid">
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">状态</div>
            <div class="as-detail-grid__value">{{ logDetail.statusLabel ?? logDetail.status }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">报工人</div>
            <div class="as-detail-grid__value">{{ logDetail.reporterName ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">置信度</div>
            <div class="as-detail-grid__value">{{ logDetail.confidence ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">报工单</div>
            <div class="as-detail-grid__value">{{ logDetail.reportId ? `#${logDetail.reportId}` : '—' }}</div>
          </div>
        </div>
        <div class="as-hint">{{ logDetail.rawText || '（无输入文本）' }}</div>
        <div v-if="logDetail.parseResult" class="cfg-muted">
          归一化文本：{{ logDetail.parseResult.normalizedText || '—' }}
        </div>
      </div>
    </AppModal>

    <AppModal
      :open="configOpen"
      title="语音报工配置"
      :width="720"
      :loading="busy"
      :show-footer="true"
      @close="configOpen = false"
      @confirm="saveConfig"
    >
      <div class="cfg-stack">
        <div class="as-form">
          <CfgField label="启用语音报工">
            <label class="cfg-inline">
              <input v-model="configForm.enabled" type="checkbox" />
              启用
            </label>
          </CfgField>
          <CfgField label="ASR 服务商" hint="留空表示仅支持文本录入">
            <select v-model="configForm.asrProvider" class="cfg-input">
              <option value="">未配置（仅文本/扫码录入）</option>
              <option
                v-for="item in asrProviders"
                :key="item.value"
                :value="item.value"
              >
                {{ item.label }}
              </option>
            </select>
          </CfgField>
          <CfgField label="ASR 接口地址">
            <input v-model="configForm.asrEndpoint" class="cfg-input" />
          </CfgField>
          <CfgField label="确认后落库">
            <label class="cfg-inline">
              <input v-model="configForm.confirmRequired" type="checkbox" />
              必须二次确认
            </label>
          </CfgField>
          <CfgField label="最大澄清轮次">
            <input v-model="configForm.maxRounds" class="cfg-input" type="number" min="1" />
          </CfgField>
          <CfgField label="失败降级次数">
            <input v-model="configForm.degradeAfterFailures" class="cfg-input" type="number" min="0" />
          </CfgField>
          <CfgField label="超量告警倍数">
            <input v-model="configForm.overQtyRatio" class="cfg-input" type="number" min="0" step="0.1" />
          </CfgField>
        </div>
        <CfgField label="备注">
          <input v-model="configForm.note" class="cfg-input" />
        </CfgField>
      </div>
    </AppModal>
  </CfgLayout>
</template>
