<script setup lang="ts">
/**
 * MOB-03 扫码报工（工人端主战场）。
 *
 * 设计原则：工人的手是脏的、网是断的、耐心是零的。
 * 所以整页只做一条直线：**扫码 → 改数量 → 提交**，
 * 工资在改数量时就实时试算出来（后端 `report-form` 预览，不落库），
 * 提交用 `clientUuid` 幂等，弱网重复点也不会记两笔。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import { mobileApi, type MobileTask, type ReportForm } from '@/services/mobileApi'
import { defectItemApi } from '@/services/masterDataApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { useQrScanner } from '../composables/useQrScanner'

const route = useRoute()
const router = useRouter()
const store = useAppStore()
const {
  active: scanning,
  reason: scanReason,
  videoRef,
  start: startCamera,
  stop: stopCamera,
} = useQrScanner()

const code = ref('')
const resolving = ref(false)
const form = ref<ReportForm | null>(null)
const taskId = ref<number | null>(null)
const candidates = ref<MobileTask[]>([])
const error = ref('')

const goodQty = ref(0)
const defectQty = ref(0)
const defectOpen = ref(false)
const defectItems = ref<{ id: number; name: string; qty: number }[]>([])

const previewing = ref(false)
const previewWage = ref<number | null>(null)
const previewError = ref('')
const needsReporter = ref(false)
const reporterId = ref<number | null>(null)

const submitting = ref(false)
const done = ref<{ qty: number; wage: number; reportNo: string } | null>(null)

const task = computed(() => form.value?.task ?? null)
const remaining = computed(() => {
  const value = form.value?.preview?.remainingQty
  return value === undefined || value === null ? null : Number(value)
})
const canSubmit = computed(() => {
  if (!taskId.value || submitting.value) return false
  if (goodQty.value <= 0 && defectQty.value <= 0) return false
  if (remaining.value !== null && remaining.value <= 0) return false
  return true
})
const money = computed(() => (previewWage.value ?? 0).toFixed(2))

/** 幂等键：一次进入页面 + 一张任务，只允许落一单。 */
function makeUuid(): string {
  const rand = Math.random().toString(36).slice(2, 10)
  return `mob-${taskId.value ?? 0}-${Date.now()}-${rand}`
}
let clientUuid = ''

async function loadForm(id: number): Promise<void> {
  resolving.value = true
  error.value = ''
  try {
    const data = await mobileApi.reportForm(id, {})
    form.value = data
    taskId.value = id
    needsReporter.value = data.needsReporter === true
    clientUuid = makeUuid()
    const rest = Number(data.preview?.remainingQty ?? 0)
    goodQty.value = rest > 0 ? Math.min(rest, 1) : 0
    defectQty.value = 0
    defectOpen.value = false
    previewWage.value = Number(data.preview?.wageAmount ?? 0)
    if (needsReporter.value) {
      const status = await mobileApi.bindStatus()
      reporterId.value = status.employee?.id ?? null
      if (!reporterId.value) {
        store.notify('还没绑定工牌，先绑定再报工', 'error')
        void router.push('/mobile/MOB-01')
      }
    }
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    resolving.value = false
  }
}

async function resolveCode(raw: string): Promise<void> {
  const text = raw.trim()
  if (!text) return
  resolving.value = true
  error.value = ''
  candidates.value = []
  try {
    const result = (await mobileApi.scan(text)) as {
      type?: string
      tasks?: MobileTask[]
      workOrder?: { woNo?: string }
      employee?: { id: number; name?: string }
    }
    if (result.type === 'WORK_ORDER') {
      const tasks = (result.tasks ?? []).filter((item) =>
        ['READY', 'DISPATCHED', 'RUNNING'].includes(item.status),
      )
      if (!tasks.length) {
        error.value = '这张工单没有可报工的工序'
        return
      }
      if (tasks.length === 1) {
        const [only] = tasks
        if (only) await loadForm(only.id)
      } else {
        candidates.value = tasks
      }
      return
    }
    if (result.type === 'EMPLOYEE') {
      error.value = '扫到的是工牌，请到「工牌绑定」里使用'
      return
    }
    error.value = '无法识别的二维码'
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    resolving.value = false
  }
}

async function scanCamera(): Promise<void> {
  const ok = await startCamera((value) => {
    code.value = value
    void resolveCode(value)
  })
  if (!ok) store.notify(scanReason.value, 'error')
}

let previewTimer: number | undefined
async function refreshPreview(): Promise<void> {
  const id = taskId.value
  if (!id) return
  if (goodQty.value <= 0) {
    previewWage.value = 0
    return
  }
  previewing.value = true
  try {
    const data = await mobileApi.reportForm(id, { goodQty: goodQty.value })
    previewWage.value = Number(data.preview?.wageAmount ?? 0)
    previewError.value = data.preview?.priceMissing ? '该工序还没配计价方案' : ''
  } catch (err) {
    previewError.value = errorMessage(err)
  } finally {
    previewing.value = false
  }
}

watch([goodQty, defectQty], () => {
  if (previewTimer) window.clearTimeout(previewTimer)
  previewTimer = window.setTimeout(() => void refreshPreview(), 350)
})

function step(delta: number): void {
  const next = Math.max(0, Number(goodQty.value) + delta)
  goodQty.value = remaining.value !== null ? Math.min(next, Math.max(remaining.value, 0)) : next
}

function fillAll(): void {
  goodQty.value = Math.max(0, remaining.value ?? 0)
}

async function loadDefectItems(): Promise<void> {
  if (defectItems.value.length) return
  try {
    const rows = await defectItemApi.options('', 50)
    defectItems.value = rows.map((row) => ({ id: row.id, name: row.label, qty: 0 }))
  } catch {
    /* 不良项取不到时，工人仍可以用「有不良」标记数量 */
  }
}

function toggleDefect(): void {
  defectOpen.value = !defectOpen.value
  if (defectOpen.value) void loadDefectItems()
}

async function submit(): Promise<void> {
  if (!canSubmit.value || !taskId.value) return
  submitting.value = true
  error.value = ''
  try {
    const picked = defectItems.value.filter((item) => item.qty > 0)
    const result = await mobileApi.createReport({
      taskId: taskId.value,
      goodQty: goodQty.value,
      defectQty: defectQty.value + picked.reduce((sum, item) => sum + item.qty, 0),
      defectItems: picked.map((item) => ({ defectItemId: item.id, qty: item.qty })),
      reporterId: reporterId.value,
      clientUuid,
    })
    done.value = {
      qty: goodQty.value,
      wage: Number(result?.wageAmount ?? previewWage.value ?? 0),
      reportNo: String(result?.reportNo ?? ''),
    }
    store.notify('报工成功', 'success')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    submitting.value = false
  }
}

function again(): void {
  done.value = null
  code.value = ''
  form.value = null
  taskId.value = null
  candidates.value = []
  goodQty.value = 0
  defectQty.value = 0
  previewWage.value = null
}

onMounted(() => {
  const preset = Number(route.query.taskId ?? 0)
  if (preset) {
    void loadForm(preset)
    return
  }
  const raw = typeof route.query.code === 'string' ? route.query.code : ''
  if (raw) {
    code.value = raw
    void resolveCode(raw)
  }
})
</script>

<template>
  <div class="mob-report" data-testid="mob-scan-report">
    <!-- 成功态：一眼看到「报了几件、挣了多少」 -->
    <section v-if="done" class="mob-done" data-testid="mob-report-done">
      <span class="mob-done__check" aria-hidden="true">✓</span>
      <strong>报工成功</strong>
      <p class="mob-done__num">+¥{{ done.wage.toFixed(2) }}</p>
      <p class="mob-done__meta">
        {{ done.qty }} 件<template v-if="done.reportNo"> · {{ done.reportNo }}</template>
      </p>
      <div class="mob-done__actions">
        <button type="button" class="mob-btn mob-btn--ghost" @click="again">继续扫码</button>
        <button type="button" class="mob-btn mob-btn--primary" @click="router.push('/mobile/MOB-04')">
          看我的任务
        </button>
      </div>
    </section>

    <template v-else>
      <!-- 扫码区 -->
      <section class="mob-scan-box">
        <div class="mob-scan-box__cam">
          <video v-show="scanning" ref="videoRef" class="mob-scan-box__video" muted playsinline />
          <button
            v-if="!scanning"
            type="button"
            class="mob-btn mob-btn--primary mob-btn--block"
            @click="scanCamera"
          >
            打开摄像头扫码
          </button>
          <button v-else type="button" class="mob-btn mob-btn--ghost mob-btn--block" @click="stopCamera()">
            停止扫码
          </button>
          <p class="mob-scan-box__hint">{{ scanReason || '对准工单码 / 工序码即可自动识别' }}</p>
        </div>

        <form class="mob-scan-box__manual" @submit.prevent="resolveCode(code)">
          <input
            v-model="code"
            type="text"
            inputmode="text"
            autocomplete="off"
            placeholder="或直接扫枪/手输工单号"
            data-testid="mob-scan-input"
          />
          <button type="submit" :disabled="resolving || !code.trim()">识别</button>
        </form>
      </section>

      <p v-if="error" class="mob-alert" data-testid="mob-report-error">{{ error }}</p>

      <!-- 一张工单多个工序：先选工序 -->
      <section v-if="candidates.length" class="mob-picker">
        <header>选择要报工的工序</header>
        <ul>
          <li v-for="item in candidates" :key="item.id">
            <button type="button" @click="loadForm(item.id)">
              <span class="mob-picker__name">
                {{ item.processNameSnapshot || item.processName || `工序 ${item.seq}` }}
              </span>
              <span class="mob-picker__qty">计划 {{ item.planQty }}</span>
            </button>
          </li>
        </ul>
      </section>

      <p v-if="resolving && !form" class="mob-hint">识别中…</p>

      <!-- 报工卡 -->
      <template v-if="form && task">
        <section class="mob-card">
          <header class="mob-card__head">
            <div>
              <strong>{{ task.processNameSnapshot || task.processName || '本工序' }}</strong>
              <small>{{ task.woNo || task.workOrder?.woNo }} · {{ task.workOrder?.productName }}</small>
            </div>
            <span class="mob-card__remain">剩余 {{ remaining ?? '—' }}</span>
          </header>

          <div class="mob-qty">
            <button type="button" aria-label="减一" @click="step(-1)">−</button>
            <input
              v-model.number="goodQty"
              type="number"
              inputmode="numeric"
              min="0"
              data-testid="mob-good-qty"
            />
            <button type="button" aria-label="加一" @click="step(1)">＋</button>
            <button type="button" class="mob-qty__all" @click="fillAll">全部</button>
          </div>

          <div class="mob-preset">
            <button v-for="n in [10, 20, 50]" :key="n" type="button" @click="step(n)">+{{ n }}</button>
          </div>

          <button type="button" class="mob-defect-toggle" @click="toggleDefect">
            {{ defectOpen ? '收起不良' : '有不良品？' }}
          </button>

          <div v-if="defectOpen" class="mob-defect">
            <label class="mob-defect__row">
              <span>不良数量</span>
              <input v-model.number="defectQty" type="number" inputmode="numeric" min="0" />
            </label>
            <label v-for="item in defectItems" :key="item.id" class="mob-defect__row">
              <span>{{ item.name }}</span>
              <input v-model.number="item.qty" type="number" inputmode="numeric" min="0" />
            </label>
          </div>

          <div class="mob-wage-now" data-testid="mob-preview-wage">
            <span>本次工资</span>
            <strong>¥{{ money }}</strong>
            <small v-if="previewing">计算中…</small>
            <small v-else-if="previewError">{{ previewError }}</small>
          </div>
        </section>

        <div class="mob-actions">
          <button
            type="button"
            class="mob-btn mob-btn--primary mob-btn--block"
            :disabled="!canSubmit"
            data-testid="mob-submit-report"
            @click="submit"
          >
            {{ submitting ? '提交中…' : `确认报工 ${goodQty} 件` }}
          </button>
        </div>
      </template>

      <p v-else-if="!resolving && !candidates.length" class="mob-hint">
        扫工单码开工，或到
        <button type="button" class="mob-link" @click="router.push('/mobile/MOB-04')">我的任务</button>
        里选一项开始。
      </p>
    </template>
  </div>
</template>

<style scoped>
.mob-report {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

/* 扫码区 */
.mob-scan-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-scan-box__cam {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mob-scan-box__video {
  width: 100%;
  height: 190px;
  border-radius: 10px;
  background: var(--fill-1);
  object-fit: cover;
}

.mob-scan-box__hint {
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-scan-box__manual {
  display: flex;
  gap: 8px;
}

.mob-scan-box__manual input {
  flex: 1;
  min-height: var(--mob-input-h);
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-scan-box__manual button {
  min-width: 72px;
  min-height: var(--mob-input-h);
  border: 0;
  border-radius: 8px;
  background: var(--brand-500);
  color: #fff;
  font-size: var(--mob-t);
}

.mob-scan-box__manual button:disabled {
  opacity: 0.5;
}

/* 通用按钮 */
.mob-btn {
  min-height: var(--mob-btn-h);
  padding: 0 16px;
  border-radius: 10px;
  font-size: var(--mob-t-l);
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

.mob-actions {
  position: sticky;
  bottom: 0;
  padding-top: var(--sp-2);
}

/* 报工卡 */
.mob-card {
  padding: var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.mob-card__head strong {
  display: block;
  font-size: var(--mob-t-l);
}

.mob-card__head small {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-card__remain {
  flex: 0 0 auto;
  padding: 2px 8px;
  border-radius: var(--r-full);
  background: var(--fill-1);
  color: var(--text-2);
  font-size: var(--mob-t-xs);
}

.mob-qty {
  display: grid;
  grid-template-columns: 56px 1fr 56px auto;
  align-items: center;
  gap: 8px;
}

.mob-qty button {
  height: 52px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--surface);
  color: var(--text-1);
  font-size: 22px;
}

.mob-qty input {
  height: 52px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: var(--fill-1);
  color: var(--text-1);
  font-size: 24px;
  font-weight: 700;
  text-align: center;
}

.mob-qty__all {
  height: 52px;
  padding: 0 12px;
  border: 0;
  border-radius: 10px;
  background: var(--brand-50);
  color: var(--brand-ink);
  font-size: var(--mob-t-s) !important;
}

.mob-preset {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}

.mob-preset button {
  flex: 1;
  min-height: 38px;
  border: 1px dashed var(--line-strong);
  border-radius: 8px;
  background: transparent;
  color: var(--text-2);
  font-size: var(--mob-t-xs);
}

.mob-defect-toggle {
  margin-top: 12px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
  text-decoration: underline;
}

.mob-defect {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
}

.mob-defect__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 0;
  font-size: var(--mob-t-s);
}

.mob-defect__row input {
  width: 88px;
  height: 38px;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  text-align: center;
  font-size: var(--mob-t);
}

.mob-wage-now {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--line-strong);
  font-size: var(--mob-t-s);
  color: var(--text-2);
}

.mob-wage-now strong {
  color: var(--brand-600);
  font-size: var(--mob-t-num);
  font-weight: 700;
}

.mob-wage-now small {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

/* 工序选择 */
.mob-picker {
  padding: 12px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-picker header {
  margin-bottom: 8px;
  font-size: var(--mob-t-s);
  color: var(--text-2);
}

.mob-picker ul {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mob-picker button {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  min-height: var(--touch-min);
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--fill-1);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-picker__qty {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

/* 成功态 */
.mob-done {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 32px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  text-align: center;
}

.mob-done__check {
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  border-radius: var(--r-full);
  background: var(--brand-50);
  color: var(--brand-600);
  font-size: 28px;
}

.mob-done__num {
  margin: 4px 0 0;
  color: var(--brand-600);
  font-size: var(--mob-t-num-xl);
  font-weight: 700;
}

.mob-done__meta {
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-done__actions {
  display: flex;
  gap: 10px;
  width: 100%;
  margin-top: 16px;
}

.mob-done__actions .mob-btn {
  flex: 1;
}

.mob-alert {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--mob-t-xs);
}

.mob-hint {
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
  line-height: 1.6;
}

.mob-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: inherit;
  text-decoration: underline;
}
</style>
