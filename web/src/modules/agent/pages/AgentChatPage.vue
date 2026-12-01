<script setup lang="ts">
/**
 * AGENT-04 工单对话 Agent：围绕**一张工单**连续追问。
 *
 * 与其它 Agent 的区别：这里没有「一次问答」的概念，多轮之间要共享上下文。
 * 上下文由服务端 `thread` 承载（deepagents 的 checkpointer 按 thread 存状态），
 * 前端只负责生成并保持 `thread` 不变 —— 换会话就是换 `thread`。
 *
 * 另一个差异是**不渲染结构化结论**：对话的回答是自然语言，用户要的是「接着说」，
 * 而不是一份报表。工具调用只以标签形式展示，让用户知道答案是从哪来的。
 */
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import {
  fetchAgentRun,
  fetchAgentRuns,
  fetchAgentStatus,
  runAgentStream,
  type AgentRun,
  type AgentRunDetail,
  type AgentStatus,
} from '@/services/agentApi'

import AgentRunList from '../components/AgentRunList.vue'
import { readableAnswer } from '../prose'

interface Bubble {
  key: number
  role: 'me' | 'agent'
  text: string
  tools: string[]
  note: string
  failed: boolean
}

const PRESETS = [
  '这张单现在到哪道工序了？',
  '还缺什么料？',
  '历史上出过什么不良？',
  '预计什么时候能完工？',
]

const status = ref<AgentStatus | null>(null)
const runs = ref<AgentRun[]>([])
const bubbles = ref<Bubble[]>([])
const draft = ref('')
const thread = ref('')
const running = ref(false)
const error = ref('')
const activeRun = ref<AgentRunDetail | null>(null)

const chatBox = ref<HTMLElement | null>(null)
const controller = ref<AbortController | null>(null)
let seed = 0

function newThread(): string {
  const random =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.floor(Math.random() * 1e6)}`
  return `web-${random.slice(0, 18)}`
}

function key(): number {
  seed += 1
  return seed
}

function push(bubble: Omit<Bubble, 'key'>): Bubble {
  const item: Bubble = { key: key(), ...bubble }
  bubbles.value.push(item)
  void scrollToEnd()
  return item
}

async function scrollToEnd(): Promise<void> {
  await nextTick()
  const node = chatBox.value
  if (node) node.scrollTop = node.scrollHeight
}

async function loadRuns(): Promise<void> {
  try {
    runs.value = await fetchAgentRuns('wo_chat', 15)
  } catch {
    /* 忽略 */
  }
}

function send(): void {
  const text = draft.value.trim()
  if (!text || running.value) return
  if (!thread.value) thread.value = newThread()
  draft.value = ''
  error.value = ''
  running.value = true

  push({ role: 'me', text, tools: [], note: '', failed: false })
  const reply = push({ role: 'agent', text: '', tools: [], note: '思考中…', failed: false })

  controller.value = new AbortController()
  void runAgentStream(
    'wo_chat',
    { text, thread: thread.value },
    {
      onStatus: (message) => {
        if (message) reply.note = message
      },
      onToolStart: (name) => {
        reply.note = `正在调用 ${name}`
      },
      onToolEnd: (name, ok) => {
        reply.tools.push(ok ? name : `${name} ✗`)
        reply.note = ''
      },
      onToken: (chunk) => {
        reply.text += chunk
        void scrollToEnd()
      },
      onResult: (payload, answer) => {
        const text = readableAnswer(answer, payload)
        if (text) reply.text = text
      },
      onDone: (payload) => {
        reply.note = payload.status === 'SUCCESS' ? '' : `结束状态：${payload.status}`
        reply.failed = payload.status === 'FAILED'
      },
      onError: (err) => {
        reply.failed = true
        reply.note = ''
        reply.text = reply.text || err.message
        error.value = `${err.message}（${err.code}）`
      },
    },
    controller.value.signal,
  )
    .catch((err: unknown) => {
      reply.failed = true
      reply.text = reply.text || errorMessage(err)
      error.value = errorMessage(err)
    })
    .finally(() => {
      running.value = false
      controller.value = null
      void loadRuns()
    })
}

function stop(): void {
  controller.value?.abort()
  controller.value = null
  running.value = false
}

function reset(): void {
  stop()
  thread.value = ''
  bubbles.value = []
  activeRun.value = null
  error.value = ''
}

function usePreset(preset: string): void {
  draft.value = preset
}

async function openRun(run: AgentRun): Promise<void> {
  try {
    activeRun.value = await fetchAgentRun(run.id)
    thread.value = run.threadId || ''
    bubbles.value = (activeRun.value.messages || []).map((message) => ({
      key: key(),
      role: message.role === 'user' ? 'me' : 'agent',
      text: message.content || '',
      tools: message.toolName ? [message.toolName] : [],
      note: '',
      failed: false,
    }))
    await scrollToEnd()
  } catch (err) {
    error.value = errorMessage(err)
  }
}

async function bootstrap(): Promise<void> {
  try {
    status.value = await fetchAgentStatus()
  } catch (err) {
    error.value = errorMessage(err)
  }
  await loadRuns()
}

onMounted(bootstrap)
onBeforeUnmount(() => controller.value?.abort())
</script>

<template>
  <CfgLayout page-id="AGENT-04" :error="error" @retry="bootstrap">
    <div class="ag-sections">
      <section class="ag-hero">
        <div>
          <div class="ag-hero__title">
            <CfgIcon name="inbox" :size="20" />
            工单对话 Agent
          </div>
          <p class="ag-hero__desc">
            针对<b>单张工单</b>连续追问：进度、物料齐套、历史不良、预计完工时间。
            同一会话内它记得你之前问过什么；点「新会话」才重新开始。
          </p>
        </div>
        <div class="ag-hero__chips">
          <span class="ag-chip">
            <i class="ag-dot" :class="status?.available ? 'ag-dot--ok' : 'ag-dot--bad'" />
            {{ status?.available ? '就绪' : '需要配置' }}
          </span>
          <span class="ag-chip ag-mono">{{ thread ? thread.slice(0, 14) + '…' : '新会话' }}</span>
          <CfgButton size="sm" icon="reset" @click="reset">新会话</CfgButton>
        </div>
      </section>

      <div class="ag-work">
        <section class="ag-panel">
          <div class="ag-panel__head">
            对话
            <span class="ag-chip">{{ bubbles.length }} 条</span>
          </div>
          <div ref="chatBox" class="ag-chat">
            <div v-if="!bubbles.length" class="ag-empty">
              先告诉我工单号，例如「WO-20260101-001 现在什么情况？」
            </div>
            <div
              v-for="bubble in bubbles"
              :key="bubble.key"
              class="ag-bubble"
              :class="{ 'ag-bubble--me': bubble.role === 'me' }"
            >
              <span class="ag-bubble__who">{{ bubble.role === 'me' ? '我' : 'Agent' }}</span>
              <div
                class="ag-bubble__body"
                :class="{ 'ag-caret': running && bubble === bubbles[bubbles.length - 1] && !bubble.text }"
                :style="bubble.failed ? { color: 'var(--danger)' } : undefined"
              >
                {{ bubble.text || bubble.note || '…' }}
              </div>
              <div v-if="bubble.tools.length" class="ag-bubble__tools">
                <span v-for="(tool, index) in bubble.tools" :key="index" class="ag-tag">
                  {{ tool }}
                </span>
              </div>
            </div>
          </div>
          <div class="ag-panel__body ag-ask">
            <textarea
              v-model="draft"
              class="ag-ask__box"
              placeholder="继续追问，例如：那这批料什么时候能到？"
              :disabled="running"
              @keydown.ctrl.enter="send"
            />
            <div class="ag-ask__row">
              <div class="ag-hints">
                <button
                  v-for="preset in PRESETS"
                  :key="preset"
                  type="button"
                  class="ag-hint"
                  @click="usePreset(preset)"
                >
                  {{ preset }}
                </button>
              </div>
              <div class="ag-row">
                <CfgButton v-if="running" variant="secondary" icon="close" @click="stop">
                  停止
                </CfgButton>
                <CfgButton
                  icon="power"
                  :loading="running"
                  :disabled="!draft.trim()"
                  @click="send"
                >
                  发送
                </CfgButton>
              </div>
            </div>
          </div>
        </section>

        <section class="ag-panel">
          <div class="ag-panel__head">
            历史会话
            <span class="ag-chip">点一条接着聊</span>
          </div>
          <div class="ag-panel__body ag-panel__body--flush">
            <AgentRunList
              :runs="runs"
              :active-id="activeRun?.id ?? null"
              @select="openRun"
            />
          </div>
        </section>
      </div>
    </div>
  </CfgLayout>
</template>
