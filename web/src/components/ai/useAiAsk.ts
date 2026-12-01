/**
 * 智能问数的会话状态机（与 UI 解耦，方便单测/复用）。
 *
 * 一轮问答 = 两条消息：用户提问 + 助手回答。助手消息在流式过程中会被反复
 * 打补丁（`meta` → `plan` → `rows` → 逐字 `token` → `done`），所以这里用
 * 「先 push、再按下标 patch」的写法，避免持有非响应式引用导致视图不更新。
 */

import { computed, ref } from 'vue'
import {
  askStream,
  fetchAiStatus,
  fetchAiSuggestions,
  type AiAskStatus,
  type AiColumn,
  type AiMetaPayload,
  type AiPlan,
  type AiRow,
  type AiStreamError,
} from '@/services/aiAskApi'
import { ApiError } from '@/services/http'

export type AiMessageRole = 'user' | 'assistant'

/**
 * `waiting` 等首个事件；`streaming` 正在出字；`done` 完整回答；
 * `empty` 查询执行了但没有数据；`unsupported` 这类问题当前答不了；`error` 失败。
 */
export type AiMessageState =
  | 'waiting'
  | 'streaming'
  | 'done'
  | 'empty'
  | 'unsupported'
  | 'error'

export interface AiMessage {
  id: number
  role: AiMessageRole
  state: AiMessageState
  question: string
  /** 助手正文（逐字追加） */
  text: string
  /** 失败/中断时的说明，与 `text` 分开存，避免覆盖已收到的半截回答 */
  errorText: string
  hint: string
  code: number | null
  plan: AiPlan | null
  columns: AiColumn[]
  rows: AiRow[]
  rowCount: number
  truncated: boolean
  totals: Record<string, unknown>
  meta: AiMetaPayload | null
  model: string
  elapsedMs: number
}

let sequence = 0

function emptyMessage(role: AiMessageRole, question: string): AiMessage {
  sequence += 1
  return {
    id: sequence,
    role,
    state: role === 'user' ? 'done' : 'waiting',
    question,
    text: '',
    errorText: '',
    hint: '',
    code: null,
    plan: null,
    columns: [],
    rows: [],
    rowCount: 0,
    truncated: false,
    totals: {},
    meta: null,
    model: '',
    elapsedMs: 0,
  }
}

export function useAiAsk() {
  const messages = ref<AiMessage[]>([])
  const busy = ref(false)
  const status = ref<AiAskStatus | null>(null)
  const statusLoading = ref(false)
  const suggestions = ref<string[]>([])

  let controller: AbortController | null = null
  let cancelled = false

  const available = computed(() => status.value?.available === true)
  const allowed = computed(() => status.value?.allowed !== false)
  const unavailableReason = computed(() => {
    if (!status.value) return ''
    if (status.value.available) return ''
    return status.value.reasons.join('、') || '智能问数尚未就绪'
  })

  function patch(index: number, next: Partial<AiMessage>): void {
    const target = messages.value[index]
    if (target) Object.assign(target, next)
  }

  function append(index: number, chunk: string): void {
    const target = messages.value[index]
    if (!target) return
    target.text += chunk
    target.state = 'streaming'
  }

  async function loadStatus(): Promise<void> {
    if (statusLoading.value) return
    statusLoading.value = true
    try {
      status.value = await fetchAiStatus()
    } catch {
      // 接口不可达时按「不展示入口」处理，避免用户点了才发现是空的
      status.value = null
    } finally {
      statusLoading.value = false
    }
  }

  async function loadSuggestions(): Promise<void> {
    if (suggestions.value.length > 0) return
    try {
      const list = await fetchAiSuggestions()
      suggestions.value = Array.isArray(list) ? list.slice(0, 8) : []
    } catch {
      suggestions.value = []
    }
  }

  function abort(): void {
    cancelled = true
    controller?.abort()
  }

  function clear(): void {
    abort()
    messages.value = []
  }

  function describeError(error: unknown): AiStreamError {
    if (error instanceof ApiError) {
      return { code: error.code, message: error.message, hint: '' }
    }
    return { code: -1, message: '智能问数出错了，请稍后重试', hint: '' }
  }

  async function ask(raw: string): Promise<void> {
    const question = raw.trim()
    if (!question || busy.value) return

    messages.value.push(emptyMessage('user', question))
    const assistant = emptyMessage('assistant', question)
    messages.value.push(assistant)
    const index = messages.value.length - 1
    patch(index, { state: 'waiting' })

    busy.value = true
    cancelled = false
    controller = new AbortController()

    try {
      await askStream(
        question,
        {
          onMeta: (meta) => {
            patch(index, { meta, model: meta.model ?? '' })
          },
          onPlan: (plan) => {
            patch(index, { plan })
          },
          onRows: (rows) => {
            patch(index, {
              columns: rows.columns ?? [],
              rows: rows.rows ?? [],
              rowCount: rows.rowCount ?? 0,
              truncated: rows.truncated === true,
              totals: rows.totals ?? {},
              state: 'streaming',
            })
          },
          onToken: (text) => append(index, text),
          onDone: (done) => {
            const state = done.status === 'UNSUPPORTED'
              ? 'unsupported'
              : done.status === 'NO_DATA'
                ? 'empty'
                : 'done'
            patch(index, { state, elapsedMs: done.elapsedMs ?? 0 })
          },
          onError: (error) => {
            patch(index, {
              state: 'error',
              code: error.code ?? null,
              errorText: error.message,
              hint: error.hint ?? '',
            })
          },
        },
        { signal: controller.signal },
      )
    } catch (error) {
      const info = describeError(error)
      patch(index, {
        state: 'error',
        code: info.code,
        errorText: info.message,
        hint: info.hint ?? '',
      })
    } finally {
      busy.value = false
      controller = null
      const target = messages.value[index]
      if (target && (target.state === 'waiting' || target.state === 'streaming')) {
        if (cancelled) {
          patch(index, { state: 'done' })
          if (!target.text) patch(index, { text: '（已取消本次提问）' })
        } else if (target.text) {
          patch(index, { state: 'done' })
        } else {
          patch(index, {
            state: 'error',
            errorText: '没有收到回答',
            hint: '请再试一次',
          })
        }
      }
    }
  }

  /** 重问一次（复用最后一条用户消息的原文）。 */
  async function retry(): Promise<void> {
    const lastUser = [...messages.value].reverse().find((item) => item.role === 'user')
    if (!lastUser) return
    // 先摘掉上一轮的助手消息和它的提问，`ask` 会重新产出这两条
    const tail = messages.value[messages.value.length - 1]
    if (tail && tail.role === 'assistant') messages.value.pop()
    const question = messages.value[messages.value.length - 1]
    if (question && question.role === 'user') messages.value.pop()
    await ask(lastUser.question)
  }

  return {
    messages,
    busy,
    status,
    statusLoading,
    suggestions,
    available,
    allowed,
    unavailableReason,
    loadStatus,
    loadSuggestions,
    ask,
    retry,
    abort,
    clear,
  }
}
