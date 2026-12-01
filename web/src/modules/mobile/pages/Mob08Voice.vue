<script setup lang="ts">
/**
 * MOB-08 语音报工 / 报异常（AI-011~023）。
 *
 * 这页只做一件事：**把一句方言话变成一张已经填好的单子**。
 *
 * 关键约定：
 * - 「返工 2 个」vs「不良 2 个」由后端大模型判定，本页**只展示判定结果**，
 *   不提供「请选择返工还是不良」的人工二选一 —— 让工人做语义判断题比让他重新说更慢；
 * - 识别不了（`degraded`）就退化到手输，任何情况都不阻断报工；
 * - 确认卡上的数量可以改，改完直接落库（后端 `confirm` 接受覆盖值）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import VoiceCapture from '../components/VoiceCapture.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { mobileApi } from '@/services/mobileApi'
import {
  voiceApi,
  type VoiceAnomalyParseResult,
  type VoiceMeta,
  type VoiceMode,
  type VoiceParseResult,
} from '@/services/voiceApi'

const route = useRoute()
const router = useRouter()

/* ------------------------------------------------------------------ 状态 */
const meta = ref<VoiceMeta | null>(null)
const mode = ref<VoiceMode>('REPORT')
const text = ref('')
const reporterId = ref<number | null>(null)
const reporterName = ref('')

const parsing = ref(false)
const confirm = ref(false)
const error = ref('')
const notice = ref('')

const reportResult = ref<VoiceParseResult | null>(null)
const anomalyResult = ref<VoiceAnomalyParseResult | null>(null)

/** 确认卡上可改的数量（默认取模型判定值）。 */
const goodQty = ref(0)
const defectQty = ref(0)
const defectItemId = ref<number | null>(null)
const force = ref(false)

const anomalyCategory = ref('')
const anomalySymptom = ref('')
const anomalyLevel = ref('L1')
const anomalyLineStop = ref(false)

const done = ref<{ kind: 'REPORT' | 'ANOMALY'; title: string; detail: string } | null>(null)

const CATEGORY_OPTIONS = [
  { value: 'MAN', label: '人' },
  { value: 'MACHINE', label: '机' },
  { value: 'MATERIAL', label: '料' },
  { value: 'METHOD', label: '法' },
  { value: 'MEASUREMENT', label: '测' },
  { value: 'ENVIRONMENT', label: '环' },
]

const modes = computed<Array<{ value: VoiceMode; label: string }>>(() => {
  const labels = meta.value?.modeLabels ?? {}
  const list: VoiceMode[] = (meta.value?.modes ?? ['REPORT', 'ANOMALY']) as VoiceMode[]
  return list
    .filter((item) => item === 'REPORT' || (item === 'ANOMALY' && meta.value?.anomalyEnabled !== false))
    .map((item) => ({ value: item, label: labels[item] ?? (item === 'REPORT' ? '语音报工' : '语音报异常') }))
})

const examples = computed(() =>
  mode.value === 'ANOMALY'
    ? meta.value?.anomalyExamples ?? ['三号机主轴异响，整条线停了', '精加工出来的件尺寸偏大']
    : meta.value?.examples ?? ['三号工序完成三十件，返工两个'],
)

/** 语义判定来源徽标：让管理层看得出这句话是「模型读懂的」还是「正则猜的」。 */
const intentBadge = computed(() => {
  const source = reportResult.value?.intentSource ?? anomalyResult.value?.intentSource ?? ''
  if (source === 'LLM') return { key: 'LLM', label: '大模型判定' }
  if (source === 'RULE') return { key: 'RULE', label: '规则兜底' }
  return null
})

const slots = computed(() => reportResult.value?.slots ?? {})
/** 工序名优先取已解析的任务（后端 `task.processName`），再退到槽位，最后提示未识别。 */
const processLabel = computed(() => {
  const task = reportResult.value?.task
  const name = task?.processName ?? slots.value.processName
  if (name) return name
  return task?.taskId ? `任务 #${task.taskId}` : '未识别工序'
})
const reworkQty = computed(() => Number(reportResult.value?.rework?.qty ?? 0))
const knowledge = computed(() => anomalyResult.value?.knowledge ?? [])
const assignee = computed(() => anomalyResult.value?.assignee ?? null)
const questions = computed(() => reportResult.value?.questions ?? [])
const defectOptions = computed(() => {
  const found = questions.value.find((item) => item.field === 'defectItems')
  return (found?.options ?? []) as Array<{ defectItemId?: number; name?: string }>
})
const warnings = computed(() => [
  ...(reportResult.value?.warnings ?? []),
  ...(anomalyResult.value?.warnings ?? []),
])
const canConfirm = computed(() => {
  if (confirm.value) return false
  if (mode.value === 'ANOMALY') return Boolean(anomalyResult.value?.logId)
  if (!reportResult.value?.logId) return false
  return goodQty.value > 0 || defectQty.value > 0
})

/* ------------------------------------------------------------------ 装载 */
async function loadMeta(): Promise<void> {
  try {
    meta.value = await voiceApi.meta()
  } catch (err) {
    notice.value = `语音字典读取失败：${errorMessage(err)}（仍可手输）`
  }
}

async function loadReporter(): Promise<void> {
  try {
    const status = await mobileApi.bindStatus()
    if (status.bound && status.employee) {
      reporterId.value = status.employee.id
      reporterName.value = status.employee.name
    }
  } catch {
    /* 未绑定不算错误：解析时会引导去绑定 */
  }
}

onMounted(async () => {
  const initial = String(route.query.mode ?? '').toUpperCase()
  if (initial === 'ANOMALY') mode.value = 'ANOMALY'
  const seed = String(route.query.text ?? '')
  if (seed) text.value = seed
  await Promise.all([loadMeta(), loadReporter()])
})

/* ------------------------------------------------------------------ 解析 */
function switchMode(next: VoiceMode): void {
  if (mode.value === next) return
  mode.value = next
  resetResults()
}

function onText(value: string): void {
  text.value = value
}

function resetResults(): void {
  reportResult.value = null
  anomalyResult.value = null
  done.value = null
  error.value = ''
  defectItemId.value = null
  force.value = false
  goodQty.value = 0
  defectQty.value = 0
}

/** 识别成功就立刻解析：工人只想看到「单子填好了没有」。 */
function onTranscribed(value: string): void {
  text.value = value
  void parseNow()
}

async function parseNow(): Promise<void> {
  const value = text.value.trim()
  if (!value) {
    error.value = '先说一句或打一句话'
    return
  }
  resetResults()
  parsing.value = true
  try {
    if (mode.value === 'ANOMALY') {
      const result = await voiceApi.parseAnomaly({
        text: value,
        reporterId: reporterId.value ?? undefined,
        source: 'MOBILE',
      })
      anomalyResult.value = result
      anomalyCategory.value = result.anomaly?.category5m1e ?? ''
      anomalySymptom.value = result.anomaly?.symptom ?? value
      anomalyLevel.value = String(result.anomaly?.level ?? 'L1')
      anomalyLineStop.value = result.anomaly?.isLineStop === true
    } else {
      const result = await voiceApi.parse({
        text: value,
        mode: 'REPORT',
        reporterId: reporterId.value ?? undefined,
        source: 'MOBILE',
      })
      reportResult.value = result
      goodQty.value = Number(result.slots?.goodQty ?? 0) || 0
      defectQty.value = Number(result.slots?.defectQty ?? 0) || 0
      const first = result.slots?.defectItems?.[0] as { defectItemId?: number } | undefined
      defectItemId.value = first?.defectItemId ?? (result.slots?.defectItemId as number | undefined) ?? null
    }
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    parsing.value = false
  }
}

/* ------------------------------------------------------------------ 确认 */
async function confirmReport(): Promise<void> {
  const result = reportResult.value
  if (!result?.logId) return
  error.value = ''
  confirm.value = true
  try {
    const payload: {
      goodQty: number
      defectQty: number
      force?: boolean
      defectItemId?: number
    } = { goodQty: goodQty.value, defectQty: defectQty.value }
    if (defectQty.value > 0 && defectItemId.value) payload.defectItemId = defectItemId.value
    if (force.value) payload.force = true
    const out = await voiceApi.confirm(result.logId, payload)
    done.value = {
      kind: 'REPORT',
      title: '报工成功',
      detail: `${out.report?.reportNo ?? '已提交'} · 合格 ${goodQty.value} · 不良 ${defectQty.value}`,
    }
    reportResult.value = null
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    confirm.value = false
  }
}

async function confirmAnomaly(): Promise<void> {
  const result = anomalyResult.value
  if (!result?.logId) return
  error.value = ''
  confirm.value = true
  try {
    const out = await voiceApi.anomalyConfirm(result.logId, {
      category5m1e: anomalyCategory.value || undefined,
      symptom: anomalySymptom.value || undefined,
      level: anomalyLevel.value,
      isLineStop: anomalyLineStop.value,
    })
    done.value = {
      kind: 'ANOMALY',
      title: '异常已上报',
      detail: `${out.andonNo ?? '安灯单已生成'}${out.assignee?.name ? ` · 责任人 ${out.assignee.name}` : ''}`,
    }
    anomalyResult.value = null
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    confirm.value = false
  }
}

function restart(): void {
  text.value = ''
  resetResults()
  notice.value = ''
}
</script>

<template>
  <div class="mob-voice-page" data-testid="mob-voice-page">
    <!-- 模式切换：报工 / 报异常 -->
    <nav class="mob-voice-page__modes" role="tablist">
      <button
        v-for="item in modes"
        :key="item.value"
        type="button"
        role="tab"
        class="mob-voice-page__mode"
        :class="{ 'is-active': mode === item.value }"
        :aria-selected="mode === item.value"
        :data-testid="`mob-voice-mode-${item.value}`"
        @click="switchMode(item.value)"
      >
        {{ item.label }}
      </button>
    </nav>

    <!-- 成功卡：先给结果，再给下一步 -->
    <section v-if="done" class="mob-voice-done" data-testid="mob-voice-done">
      <strong>{{ done.title }}</strong>
      <p>{{ done.detail }}</p>
      <div class="mob-voice-done__ops">
        <button type="button" class="mob-btn mob-btn--primary" @click="restart">再来一条</button>
        <button
          v-if="done.kind === 'ANOMALY'"
          type="button"
          class="mob-btn mob-btn--ghost"
          @click="router.push('/mf/MF-03')"
        >
          去看安灯
        </button>
        <button v-else type="button" class="mob-btn mob-btn--ghost" @click="router.push('/mobile/MOB-04')">
          我的任务
        </button>
      </div>
    </section>

    <!-- 输入区 -->
    <template v-else>
      <VoiceCapture
        :mode="mode"
        :placeholder="
          mode === 'ANOMALY'
            ? '说一句话，例如：三号机主轴异响，整条线停了'
            : '说一句话，例如：三号工序完成三十件，返工两个'
        "
        @update:text="onText"
        @transcribed="onTranscribed"
      >
        <template #examples="{ pick }">
          <div class="mob-voice-page__chips">
            <button
              v-for="item in examples"
              :key="item"
              type="button"
              class="mob-voice-page__chip"
              @click="pick(item)"
            >
              {{ item }}
            </button>
          </div>
        </template>
      </VoiceCapture>

      <p v-if="notice" class="mob-voice-page__notice">{{ notice }}</p>
      <p v-if="error" class="mob-voice-page__error" data-testid="mob-voice-error">{{ error }}</p>

      <button
        type="button"
        class="mob-btn mob-btn--primary mob-btn--block"
        :disabled="parsing || !text.trim()"
        data-testid="mob-voice-parse"
        @click="parseNow"
      >
        {{ parsing ? '正在理解这句话…' : mode === 'ANOMALY' ? '识别并上报' : '识别并报工' }}
      </button>

      <!-- 报工确认卡：只展示判定结果，不要求人工二选一 -->
      <section v-if="reportResult" class="mob-voice-card" data-testid="mob-voice-report-card">
        <header class="mob-voice-card__head">
          <div>
            <strong>{{ reportResult.wo?.woNo ?? slots.woNo ?? '未匹配工单' }}</strong>
            <small>{{ processLabel }}</small>
          </div>
          <span v-if="intentBadge" class="mob-voice-card__badge" :data-source="intentBadge.key">
            {{ intentBadge.label }}
          </span>
        </header>

        <div class="mob-voice-qty">
          <label>
            <span>合格</span>
            <input v-model.number="goodQty" type="number" inputmode="numeric" min="0" data-testid="mob-voice-good" />
          </label>
          <label>
            <span>不良</span>
            <input v-model.number="defectQty" type="number" inputmode="numeric" min="0" data-testid="mob-voice-defect" />
          </label>
        </div>

        <!-- 返工：模型判定的结论，明确告知「不算合格数」 -->
        <p v-if="reworkQty > 0" class="mob-voice-card__rework" data-testid="mob-voice-rework">
          判定为返工 <b>{{ reworkQty }}</b> 件，不计入本次合格数
        </p>

        <div v-if="defectQty > 0 && defectOptions.length" class="mob-voice-defect">
          <span>不良原因</span>
          <div class="mob-voice-defect__list">
            <button
              v-for="item in defectOptions"
              :key="item.defectItemId"
              type="button"
              class="mob-voice-defect__item"
              :class="{ 'is-active': defectItemId === item.defectItemId }"
              @click="defectItemId = item.defectItemId ?? null"
            >
              {{ item.name }}
            </button>
          </div>
        </div>

        <ul v-if="warnings.length" class="mob-voice-card__warn">
          <li v-for="item in warnings" :key="item">{{ item }}</li>
        </ul>

        <label class="mob-voice-card__force">
          <input v-model="force" type="checkbox" />
          <span>数量我已核对，强制提交</span>
        </label>

        <div class="mob-voice-card__ops">
          <button
            type="button"
            class="mob-btn mob-btn--primary"
            :disabled="!canConfirm"
            data-testid="mob-voice-confirm"
            @click="confirmReport"
          >
            {{ confirm ? '提交中…' : '确认报工' }}
          </button>
          <button type="button" class="mob-btn mob-btn--ghost" @click="restart">重新说</button>
        </div>
      </section>

      <!-- 报异常确认卡：5M1E + 责任人 + 历史解法 -->
      <section v-if="anomalyResult" class="mob-voice-card" data-testid="mob-voice-anomaly-card">
        <header class="mob-voice-card__head">
          <div>
            <strong>{{ anomalyResult.anomaly?.callTypeLabel ?? '异常' }}</strong>
            <small>{{ anomalySymptom }}</small>
          </div>
          <span v-if="intentBadge" class="mob-voice-card__badge" :data-source="intentBadge.key">
            {{ intentBadge.label }}
          </span>
        </header>

        <div class="mob-voice-cat">
          <span>归类（5M1E）</span>
          <div class="mob-voice-cat__list">
            <button
              v-for="item in CATEGORY_OPTIONS"
              :key="item.value"
              type="button"
              class="mob-voice-cat__item"
              :class="{ 'is-active': anomalyCategory === item.value }"
              @click="anomalyCategory = item.value"
            >
              {{ item.label }}
            </button>
          </div>
        </div>

        <label class="mob-voice-card__line">
          <input v-model="anomalyLineStop" type="checkbox" />
          <span>停线 / 停机</span>
        </label>

        <p class="mob-voice-card__assignee">
          报给
          <template v-if="assignee?.name">
            {{ assignee.name }}
            <small>{{ assignee.reason }}</small>
          </template>
          <template v-else>待指派（会自动升级通知）</template>
        </p>

        <div v-if="knowledge.length" class="mob-voice-know" data-testid="mob-voice-knowledge">
          <strong>以前这么修的</strong>
          <article v-for="item in knowledge" :key="item.id">
            <p>{{ item.title ?? item.symptom }}</p>
            <small v-if="item.solution">{{ item.solution }}</small>
          </article>
        </div>

        <ul v-if="warnings.length" class="mob-voice-card__warn">
          <li v-for="item in warnings" :key="item">{{ item }}</li>
        </ul>

        <div class="mob-voice-card__ops">
          <button
            type="button"
            class="mob-btn mob-btn--primary"
            :disabled="!canConfirm"
            data-testid="mob-voice-anomaly-confirm"
            @click="confirmAnomaly"
          >
            {{ confirm ? '上报中…' : '确认上报' }}
          </button>
          <button type="button" class="mob-btn mob-btn--ghost" @click="restart">重新说</button>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.mob-voice-page {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap, 12px);
}

/* 模式切换 */
.mob-voice-page__modes {
  display: grid;
  grid-auto-flow: column;
  gap: 6px;
  padding: 4px;
  border-radius: 12px;
  background: var(--fill-1);
}

.mob-voice-page__mode {
  min-height: 40px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--text-2);
  font-size: var(--mob-t, 15px);
  font-weight: 600;
}

.mob-voice-page__mode.is-active {
  background: var(--surface);
  color: var(--text-1);
  box-shadow: var(--shadow-1);
}

/* 例句 */
.mob-voice-page__chips {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 2px;
}

.mob-voice-page__chip {
  flex: 0 0 auto;
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-full);
  background: var(--surface);
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
  white-space: nowrap;
}

.mob-voice-page__notice {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--fill-1);
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-page__error {
  margin: 0;
  color: var(--danger);
  font-size: var(--mob-t-xs, 12px);
}

/* 按钮 */
.mob-btn {
  min-height: var(--mob-btn-h, 48px);
  padding: 0 16px;
  border-radius: 10px;
  font-size: var(--mob-t-l, 17px);
  font-weight: 600;
}

.mob-btn--block {
  width: 100%;
}

.mob-btn--primary {
  border: 0;
  background: var(--brand-500);
  color: #fff;
}

.mob-btn--primary:disabled {
  opacity: 0.45;
}

.mob-btn--ghost {
  border: 1px solid var(--line-strong);
  background: var(--surface);
  color: var(--text-1);
}

/* 确认卡 */
.mob-voice-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: var(--mob-pad, 14px);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-voice-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.mob-voice-card__head strong {
  display: block;
  font-size: var(--mob-t-l, 17px);
}

.mob-voice-card__head small {
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-card__badge {
  flex: 0 0 auto;
  padding: 2px 8px;
  border-radius: var(--r-full);
  background: var(--fill-1);
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-card__badge[data-source='LLM'] {
  background: var(--brand-100, var(--fill-2));
  color: var(--brand-700, var(--text-1));
}

.mob-voice-qty {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.mob-voice-qty label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-qty input {
  height: 52px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--fill-1);
  color: var(--text-1);
  font-size: 22px;
  font-weight: 700;
  text-align: center;
}

.mob-voice-card__rework {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--warning-soft, var(--fill-1));
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-defect,
.mob-voice-cat {
  display: flex;
  flex-direction: column;
  gap: 6px;
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-defect__list,
.mob-voice-cat__list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.mob-voice-defect__item,
.mob-voice-cat__item {
  min-width: 56px;
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-full);
  background: var(--surface);
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-defect__item.is-active,
.mob-voice-cat__item.is-active {
  border-color: var(--brand-500);
  background: var(--brand-500);
  color: #fff;
}

.mob-voice-card__line,
.mob-voice-card__force {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-card__assignee {
  margin: 0;
  color: var(--text-2);
  font-size: var(--mob-t-xs, 12px);
}

.mob-voice-card__assignee small {
  margin-left: 6px;
  color: var(--text-3);
}

.mob-voice-card__warn {
  margin: 0;
  padding-left: 16px;
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
  line-height: 1.6;
}

.mob-voice-card__ops {
  display: flex;
  gap: 10px;
}

.mob-voice-card__ops .mob-btn--primary {
  flex: 1;
}

/* 知识推荐 */
.mob-voice-know {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border-radius: 10px;
  background: var(--fill-1);
}

.mob-voice-know strong {
  font-size: var(--mob-t-xs, 12px);
  color: var(--text-3);
}

.mob-voice-know article p {
  margin: 0;
  color: var(--text-1);
  font-size: var(--mob-t, 15px);
}

.mob-voice-know article small {
  color: var(--text-3);
  font-size: var(--mob-t-xs, 12px);
  line-height: 1.5;
}

/* 成功卡 */
.mob-voice-done {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 20px 16px;
  border: 1px solid var(--brand-500);
  border-radius: 14px;
  background: var(--surface);
  text-align: center;
}

.mob-voice-done strong {
  color: var(--brand-600, var(--brand-500));
  font-size: 20px;
}

.mob-voice-done p {
  margin: 0;
  color: var(--text-2);
  font-size: var(--mob-t, 15px);
}

.mob-voice-done__ops {
  display: flex;
  gap: 10px;
  margin-top: 6px;
}

.mob-voice-done__ops .mob-btn {
  flex: 1;
}
</style>
