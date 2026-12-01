<script setup lang="ts">
/**
 * Agent 工作台（单轮型 Agent 共用骨架）。
 *
 * 设计要点：
 *
 * 1. **过程可见**：Agent 跑一次可能调十几次工具，中间空白等待 30 秒是最糟的
 *    体验。这里把 `status / tool_start / tool_end` 帧实时渲染成时间线，用户在
 *    等待时就知道「它在查逾期工单」而不是「它卡了」。
 * 2. **结论可复制**：`result` 帧的结构化载荷用极简 Markdown 渲染，能直接投屏
 *    或贴到群里。
 * 3. **责任边界**：Agent 只产出结论和建议；写操作（派工下发）必须走右侧建议
 *    列表里的人工确认按钮，避免「AI 自己改了我的排产」。
 * 4. **可中断**：SSE 用 `AbortController`，点「停止」立即断开，服务端读到
 *    断开就不再继续烧 token。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import {
  applySuggestion,
  decideSuggestion,
  fetchAgentRun,
  fetchAgentRuns,
  fetchAgentStatus,
  fetchFindings,
  fetchSuggestions,
  handleFinding,
  runAgentStream,
  type AgentDonePayload,
  type AgentFinding,
  type AgentRun,
  type AgentRunDetail,
  type AgentStatus,
  type AgentSuggestion,
} from '@/services/agentApi'

import AgentFindingList from './AgentFindingList.vue'
import AgentProse from './AgentProse.vue'
import AgentRunList from './AgentRunList.vue'
import AgentSuggestionList from './AgentSuggestionList.vue'
import { readableAnswer } from '../prose'

const props = withDefaults(
  defineProps<{
    code: string
    pageId: string
    title: string
    desc?: string
    placeholder?: string
    presets?: string[]
    /** 是否显示右侧预警面板 */
    findings?: boolean
    /** 是否显示右侧建议面板 */
    suggestions?: boolean
    answerLabel?: string
  }>(),
  {
    desc: '',
    placeholder: '描述你想让它查什么，例如：帮我看一下今天有哪些工单会逾期',
    presets: () => [],
    findings: false,
    suggestions: false,
    answerLabel: 'Agent 结论',
  },
)

interface Step {
  key: number
  text: string
  ok: boolean
  seconds: string
}

const status = ref<AgentStatus | null>(null)
const runs = ref<AgentRun[]>([])
const activeRun = ref<AgentRunDetail | null>(null)
const findingItems = ref<AgentFinding[]>([])
const suggestionItems = ref<AgentSuggestion[]>([])

const text = ref('')
const running = ref(false)
const steps = ref<Step[]>([])
const answer = ref('')
/** 运行期错误（只影响本次回答，不该把整页顶掉） */
const error = ref('')
/** 首屏加载错误（状态 / 目录拉不到时才整页报错） */
const loadError = ref('')
const done = ref<AgentDonePayload | null>(null)
const sideLoading = ref(false)

const controller = ref<AbortController | null>(null)
let stepSeed = 0

const available = computed(() => status.value?.available ?? false)
const reasons = computed(() => status.value?.reasons ?? [])
const todayRuns = computed(() => status.value?.todayRuns ?? 0)
const dailyLimit = computed(() => status.value?.dailyLimit ?? 0)
const shownAnswer = computed(() => answer.value || activeRun.value?.summary || '')
const activeRunSteps = computed(() => activeRun.value?.steps ?? 0)

function pushStep(message: string, ok = true, seconds = ''): void {
  stepSeed += 1
  steps.value.push({ key: stepSeed, text: message, ok, seconds })
}

async function loadStatus(): Promise<void> {
  try {
    status.value = await fetchAgentStatus()
  } catch (err) {
    loadError.value = errorMessage(err)
  }
}

async function loadRuns(): Promise<void> {
  try {
    runs.value = await fetchAgentRuns(props.code, 15)
  } catch {
    /* 历史失败不影响主流程 */
  }
}

async function loadSide(): Promise<void> {
  sideLoading.value = true
  try {
    if (props.findings) {
      findingItems.value = await fetchFindings({ code: props.code, status: 'OPEN', limit: 20 })
    }
    if (props.suggestions) {
      suggestionItems.value = await fetchSuggestions({ code: props.code, status: 'PENDING' })
    }
  } catch {
    /* 侧栏失败静默：主面板仍可运行 */
  } finally {
    sideLoading.value = false
  }
}

async function bootstrap(): Promise<void> {
  loadError.value = ''
  await Promise.all([loadStatus(), loadRuns()])
  await loadSide()
}

function run(): void {
  if (running.value || !text.value.trim()) return
  steps.value = []
  answer.value = ''
  error.value = ''
  done.value = null
  activeRun.value = null
  running.value = true
  controller.value = new AbortController()

  pushStep('正在建立连接…')

  void runAgentStream(
    props.code,
    { text: text.value.trim() },
    {
      onStatus: (message) => {
        if (message) pushStep(message)
      },
      onToolStart: (name) => pushStep(`调用工具 ${name}`),
      onToolEnd: (name, ok, elapsedMs, preview) => {
        pushStep(
          `${ok ? '完成' : '失败'} ${name}${preview ? ` · ${preview.slice(0, 60)}` : ''}`,
          ok,
          elapsedMs ? `${(elapsedMs / 1000).toFixed(1)}s` : '',
        )
      },
      onThinking: (message) => {
        if (message) pushStep(message)
      },
      onToken: (chunk) => {
        answer.value += chunk
      },
      onInterrupt: (items) => {
        pushStep(`等待人工确认 ${items.length} 项`, false)
      },
      onResult: (payload, textAnswer) => {
        // 结构化 Agent（简报 / 根因）有时只回 payload、没有成段的 answer，
        // 这时从 payload 里挑一段可读文本，避免只显示「运行结束」。
        const text = readableAnswer(textAnswer, payload)
        if (text) answer.value = text
      },
      onDone: (payload) => {
        done.value = payload
        answer.value = answer.value || `运行结束（${payload.status}）`
      },
      onError: (err) => {
        error.value = `${err.message}（${err.code}）`
        pushStep(err.message, false)
      },
    },
    controller.value.signal,
  )
    .catch((err: unknown) => {
      error.value = errorMessage(err)
    })
    .finally(() => {
      running.value = false
      controller.value = null
      void loadRuns()
      void loadSide()
    })
}

function stop(): void {
  controller.value?.abort()
  controller.value = null
  running.value = false
  pushStep('已停止', false)
}

function usePreset(preset: string): void {
  text.value = preset
}

async function selectRun(run: AgentRun): Promise<void> {
  try {
    activeRun.value = await fetchAgentRun(run.id)
    answer.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  }
}

async function onHandleFinding(
  finding: AgentFinding,
  next: 'ACK' | 'CLOSED' | 'IGNORED',
): Promise<void> {
  try {
    await handleFinding(finding.id, next)
    await loadSide()
  } catch (err) {
    error.value = errorMessage(err)
  }
}

async function onDecide(item: AgentSuggestion, accept: boolean): Promise<void> {
  try {
    await decideSuggestion(item.id, accept)
    await loadSide()
  } catch (err) {
    error.value = errorMessage(err)
  }
}

async function onApply(item: AgentSuggestion): Promise<void> {
  try {
    const result = await applySuggestion(item.id)
    const applied = result.applied?.length ?? 0
    const skipped = result.skipped?.length ?? 0
    pushStep(`已下发 ${applied} 条任务${skipped ? `，跳过 ${skipped} 条` : ''}`, true)
    await loadSide()
  } catch (err) {
    error.value = errorMessage(err)
  }
}

function focusFinding(finding: AgentFinding): void {
  if (finding.entityType === 'work_order' && finding.entityId) {
    text.value = `帮我分析工单 ${finding.entityNo || finding.entityId}：当前的进度、物料齐套、历史不良和预计完工时间`
  }
}

onMounted(bootstrap)
onBeforeUnmount(() => controller.value?.abort())
</script>

<template>
  <CfgLayout :page-id="pageId" :error="loadError" @retry="bootstrap">
    <div class="ag-sections">
      <section class="ag-hero">
        <div>
          <div class="ag-hero__title">
            <CfgIcon name="clipboard" :size="20" />
            {{ title }}
          </div>
          <p v-if="desc" class="ag-hero__desc">{{ desc }}</p>
        </div>
        <div class="ag-hero__chips">
          <span class="ag-chip">
            <i class="ag-dot" :class="available ? 'ag-dot--ok' : 'ag-dot--bad'" />
            {{ available ? '就绪' : '需要配置' }}
          </span>
          <span v-if="status?.model" class="ag-chip">{{ status.model }}</span>
          <span class="ag-chip">今日 {{ todayRuns }} / {{ dailyLimit || '不限' }}</span>
          <CfgButton size="sm" icon="refresh" @click="bootstrap">刷新</CfgButton>
        </div>
      </section>

      <div v-if="reasons.length" class="ag-warnbar">
        <div v-for="reason in reasons" :key="reason">· {{ reason }}</div>
      </div>

      <div class="ag-work">
        <div class="ag-sections">
          <!-- 提问 -->
          <section class="ag-panel">
            <div class="ag-panel__head">
              让它干活
              <span class="ag-chip">{{ code }}</span>
            </div>
            <div class="ag-panel__body ag-ask">
              <textarea
                v-model="text"
                class="ag-ask__box"
                :placeholder="placeholder"
                :disabled="running"
                @keydown.ctrl.enter="run"
              />
              <div class="ag-ask__row">
                <div class="ag-hints">
                  <button
                    v-for="preset in presets"
                    :key="preset"
                    type="button"
                    class="ag-hint"
                    @click="usePreset(preset)"
                  >
                    {{ preset }}
                  </button>
                </div>
                <div class="ag-row">
                  <CfgButton
                    v-if="running"
                    variant="secondary"
                    icon="close"
                    @click="stop"
                  >
                    停止
                  </CfgButton>
                  <CfgButton
                    icon="power"
                    :loading="running"
                    :disabled="!text.trim()"
                    @click="run"
                  >
                    {{ running ? '运行中…' : '运行 Agent' }}
                  </CfgButton>
                </div>
              </div>
              <div class="ag-item__foot">Ctrl + Enter 直接运行</div>
            </div>
          </section>

          <!-- 过程 -->
          <section v-if="steps.length" class="ag-panel">
            <div class="ag-panel__head">
              执行过程
              <span class="ag-chip">{{ steps.length }} 步</span>
            </div>
            <div class="ag-panel__body ag-steps">
              <div
                v-for="step in steps"
                :key="step.key"
                class="ag-step"
                :class="{ 'ag-step--fail': !step.ok }"
              >
                <span class="ag-step__mark">{{ step.ok ? '✓' : '!' }}</span>
                <span class="ag-step__text">
                  {{ step.text }}
                  <span v-if="step.seconds" class="ag-step__time">{{ step.seconds }}</span>
                </span>
              </div>
            </div>
          </section>

          <!-- 结论 -->
          <section class="ag-panel">
            <div class="ag-panel__head">
              {{ activeRun ? '历史结论' : answerLabel }}
              <span v-if="done" class="ag-chip">
                {{ done.status }} · {{ done.steps }} 步 · {{ done.tokenIn + done.tokenOut }} tok
              </span>
              <span v-else-if="activeRun" class="ag-chip">
                {{ activeRun.createdAt }} · {{ activeRunSteps }} 步
              </span>
            </div>
            <div class="ag-panel__body">
              <div v-if="error" class="ag-error">{{ error }}</div>
              <AgentProse v-else-if="shownAnswer" :text="shownAnswer" />
              <div v-else class="ag-empty">
                还没有结论。输入问题后点「运行 Agent」，它会自己决定查哪些数据。
              </div>
            </div>
          </section>
        </div>

        <div class="ag-sections">
          <section v-if="findings" class="ag-panel">
            <div class="ag-panel__head">
              待处理预警
              <span class="ag-chip">{{ findingItems.length }}</span>
            </div>
            <div class="ag-panel__body ag-panel__body--flush">
              <AgentFindingList
                :items="findingItems"
                :loading="sideLoading"
                @handle="onHandleFinding"
                @focus="focusFinding"
              />
            </div>
          </section>

          <section v-if="suggestions" class="ag-panel">
            <div class="ag-panel__head">
              待决策建议
              <span class="ag-chip">{{ suggestionItems.length }}</span>
            </div>
            <div class="ag-panel__body ag-panel__body--flush">
              <AgentSuggestionList
                :items="suggestionItems"
                :loading="sideLoading"
                @decide="onDecide"
                @apply="onApply"
              />
            </div>
          </section>

          <section class="ag-panel">
            <div class="ag-panel__head">
              运行历史
              <span class="ag-chip">最近 15 次</span>
            </div>
            <div class="ag-panel__body ag-panel__body--flush">
              <AgentRunList
                :runs="runs"
                :active-id="activeRun?.id ?? null"
                @select="selectRun"
              />
            </div>
          </section>
        </div>
      </div>
    </div>
  </CfgLayout>
</template>
