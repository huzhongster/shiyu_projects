<script setup lang="ts">
import { nextTick, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Download, Picture, Document } from '@element-plus/icons-vue'
import AiContent from './AIContent.vue'
import AskInput from './AskInput.vue'
import type { ChatAttachment, ChatMessage, HistoryData, RequestStatus } from '../ai'
import { downloadReport, getChatFile } from '@/api/ai'
import { filenameFromUrl, saveBlob } from '@/utils/download'
import { generateUuid } from '@/utils/common'
import { appStore } from '@/store'
import { toI18nLocale } from '@/i18n'
import { bus } from '@/utils/bus'
import { apiUrl } from '@/config/env'

withDefaults(
  defineProps<{
    showMessages?: boolean
    showUpload?: boolean
  }>(),
  {
    showMessages: true,
    showUpload: false,
  },
)

const emit = defineEmits<{
  'message-start': []
}>()

const { t } = useI18n()
// 后端无鉴权，也不需要 VITE_PROXY_PREFIX：直连 `/chat/stream`。
const chatStreamUrl = apiUrl('/chat/stream')
const status = ref<RequestStatus>('idle')
const list = ref<ChatMessage[]>([])
const question = ref('')
const bottomAnchor = ref<HTMLElement>()
const conversationId = ref(generateUuid())

let controller: AbortController | null = null
// 当前仍然有效的请求编号，用来屏蔽已重置、切换或卸载的旧流式响应。
let activeRequestId = 0

// 滚动到底部节流，间隔不足时不滚动。
let lastScrollTime = 0
const scrollToBottom = () => {
  const now = Date.now()
  // 流式输出期间步骤会持续追加，节流窗口太长会让画面明显落后于内容。
  if (now - lastScrollTime < 200) return
  lastScrollTime = now
  nextTick(() => {
    bottomAnchor.value?.scrollIntoView({
      behavior: 'smooth',
      block: 'end',
    })
  })
}
// 给答案实时追加内容。
const setAnswer = (content: string, requestId: number) => {
  // 异步流返回时先校验请求编号，防止旧请求继续写入当前对话。
  if (requestId !== activeRequestId) return
  const currentAnswer = list.value[list.value.length - 1]
  if (!currentAnswer || currentAnswer.role !== 'assistant') return
  currentAnswer.content += content
  scrollToBottom()
}

// ── 运行过程（run trace） ──
// 后端 SSE 会推送 status / llm_start / llm_end / tool_start / tool_end /
// subagent_thinking / subagent_end / log 等多类事件。这里把它们沉淀成一条条
// 带时间戳的步骤，既能在流式过程中实时追加，也能在结束后展开回看，
// 解决原来「只显示最后一行、结束/报错后整块消失」的问题。
type TraceKind = 'init' | 'llm' | 'tool' | 'subagent' | 'attach' | 'answer' | 'done' | 'warn' | 'error'

interface TraceStep {
  id: number
  time: string
  kind: TraceKind
  text: string
  detail?: string
}

// 单次提问最多保留的步骤条数，防止长任务把 DOM 撑爆。
const MAX_TRACE_STEPS = 120
let stepSeq = 0
// 本轮提问内的 LLM 调用序号，llm_start 自身不带序号，只能前端计数。
let llmCallSeq = 0

const nowLabel = () => new Date().toLocaleTimeString('zh-CN', { hour12: false })

// 步骤详情（如子 Agent 的思考内容）只保留开头一段。
const shortenDetail = (text: string, limit = 320) => {
  const compact = text.trim()
  return compact.length > limit ? `${compact.slice(0, limit)}…（共 ${compact.length} 字）` : compact
}

// 面板内部自动滚到底部，只有正在运行的那一条需要。
const traceListRefs = new Map<number, HTMLElement>()
const setTraceListRef = (el: any, index: number) => {
  if (el) traceListRefs.set(index, el as HTMLElement)
  else traceListRefs.delete(index)
}
const scrollTrace = () => {
  const el = traceListRefs.get(list.value.length - 1)
  if (!el) return
  nextTick(() => {
    el.scrollTop = el.scrollHeight
  })
}

// 追加一条运行步骤，内容完全相同的连续步骤只保留一条。
const pushStep = (target: ChatMessage, kind: TraceKind, text: string, detail?: string) => {
  const label = text.trim()
  if (!label) return
  const holder = (target.otherContent ??= {})
  const steps: TraceStep[] = (holder.steps ??= [])
  const last = steps[steps.length - 1]
  if (last && last.kind === kind && last.text === label && !detail) return
  steps.push({ id: ++stepSeq, time: nowLabel(), kind, text: label, detail })
  if (steps.length > MAX_TRACE_STEPS) steps.splice(0, steps.length - MAX_TRACE_STEPS)
  scrollTrace()
}

// 该条消息是否仍在流式输出中。
const isRunning = (index: number) => status.value !== 'idle' && index === list.value.length - 1

// ── 历史回答清理 ──
// 旧版本可能在回答末尾写入来源声明/免责声明标记块。后端已改为返回清理后的正文；
// 这里对历史会话再做一次兜底裁剪，保证界面不出现任何旧提示。
const KNOWLEDGE_BLOCK_RE = /<!--\s*KNOWN_BASE_START\s*-->[\s\S]*?<!--\s*KNOWN_BASE_END\s*-->/g
const KNOWLEDGE_HEADING_RE = /(?:^|\n)[ \t>#*_~•·⚠️:：0-9.、)-]*以下内容来自模型自身通用知识[\s\S]*$/m
const stripLegacyKnowledge = (text: string) => (
  String(text || '')
    .replace(KNOWLEDGE_BLOCK_RE, '')
    .replace(KNOWLEDGE_HEADING_RE, '')
    .replace(/^[ \t]*【(?:结论状态|数据不足原因|可补充主题)[：:][^】]*】[ \t]*$/gm, '')
    .replace(/\[模型内部知识\]/g, '')
    .replace(/\[行业通用经验值，非本产线实测\]/g, '')
    .replace(/\s+$/, '')
)

// 有步骤或正在运行，都展示运行过程面板。
const hasTrace = (col: ChatMessage, index: number) => (
  (col.otherContent?.steps?.length ?? 0) > 0 || isRunning(index)
)

// 运行中默认展开；结束后默认收起，用户点击后按其选择显示。
const isTraceOpen = (col: ChatMessage, index: number) => (
  col.otherContent?.traceOpen ?? isRunning(index)
)

const toggleTrace = (col: ChatMessage, index: number) => {
  const holder = (col.otherContent ??= {})
  holder.traceOpen = !isTraceOpen(col, index)
}

const traceTitle = (col: ChatMessage, index: number) => (
  col.otherContent?.error
    ? t('ask.stream.error_title')
    : (isRunning(index) ? t('ask.stream.trace_running') : t('ask.stream.trace_title'))
)

// 底部实时行的文案：与最后一条步骤重复时不显示，避免视觉重复。
const liveLine = (col: ChatMessage) => {
  const steps: TraceStep[] = col.otherContent?.steps || []
  const lastText = steps.length ? steps[steps.length - 1].text : ''
  const live = String(col.otherContent?.live || '')
  if (live && live !== lastText) return live
  return String(col.otherContent?.tip || '')
}

// 停止当前流式请求。
const cancelStream = (silent = false) => {
  // 静默取消用于重置、恢复历史、组件卸载；递增编号后旧请求不会再追加提示文本。
  if (silent) activeRequestId += 1
  controller?.abort()
  status.value = 'idle'
  if (silent) controller = null
}

// 重置整个问答组件状态。
const reset = () => {
  cancelStream(true)
  conversationId.value = generateUuid()
  list.value = []
  status.value = 'idle'
  question.value = ''
}

// 回显历史记录。
const restoreHistory = (data: HistoryData) => {
  reset()
  conversationId.value = data.conversation_id || generateUuid()
  list.value = (data.items || []).map((item) => ({
    ...item,
    content: item.role === 'assistant'
      ? stripLegacyKnowledge(String(item.content || ''))
      : item.content,
  }))
  scrollToBottom()
}

// 获取当前对话的近 5 轮历史问题。
const getRequestHistory = () =>
    list.value
        .filter((item) => item.role === 'user' && item.content.trim())
        .slice(-5)
        .map((item) => ({
          user: item.content,
          ...(item.otherQue?.attachments?.length ? { attachments: item.otherQue.attachments.map((item) => item.file_id)} : {})
        }))

const getRequestLanguage = () => toI18nLocale(appStore.language)

// ── 用户附件回取 ──
// 附件上传只是把文件存进 `data/uploads/{thread_id}/`，用户有时需要把原件再拿回去，
// 所以气泡里的文件名本身就是下载入口。
// 路径优先用后端返回的 `path`（相对项目根）；老数据只有 `url` 时从 filename 参数捦。
const attachmentBusy = ref('')
const attachmentPath = (file: any) => {
  const direct = String(file?.path || '').trim().replace(/^\/+/, '')
  return direct || filenameFromUrl(file?.url)
}
const downloadAttachment = async (file: any) => {
  let path = attachmentPath(file)
  if (!path) {
    ElMessage.warning(t('ask.attachment.missing'))
    return
  }
  if (attachmentBusy.value) return
  attachmentBusy.value = path
  try {
    // 附件随消息发送后，后端会把文件从 `data/uploads/tmp/` 移入会话目录，
    // 上传响应里的 `path` 就过期了（下载 404）。所以带 file_id 时先取一次最新 DTO。
    if (file?.file_id) {
      try {
        const fresh = await getChatFile(String(file.file_id))
        const latest = String(fresh?.path || '').trim().replace(/^\/+/, '')
        if (latest) path = latest
      } catch { /* 取不到就退回本地 path */ }
    }
    const blob = await downloadReport(path)
    saveBlob(blob, String(file?.name || path.split('/').pop() || 'download'))
  } catch (error: any) {
    ElMessage.error(error?.msg || t('ask.artifact.download_failed'))
  } finally {
    attachmentBusy.value = ''
  }
}

// 共享 SSE 流读取器：校验响应 → 设置 streaming 状态 → 解析 SSE 行 → 分派 → 取消 reader。
const readSSEStream = async (resp: Response, requestId: number) => {
  if (requestId !== activeRequestId) return
  status.value = 'streaming'
  if (!resp.ok) {
    setAnswer(`\n\n${t('ask.stream.service_busy')}`, requestId)
    return
  }
  if (!resp.body) {
    setAnswer(`\n\n${t('ask.stream.no_readable_content')}`, requestId)
    return
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder('utf-8')
  // 收到 done/error 后停止继续读取。
  let streamDone = false
  // SSE 数据可能被网络分片截断，缓存未完整的一行等待下一段继续解析。
  let lineBuffer = ''

  // 持续读取服务端推送的数据块，并按 SSE 行协议拆分。
  while (!streamDone) {
    const { done, value } = await reader.read()
    if (done) break
    if (requestId !== activeRequestId) return

    // 解码并拼接历史残留缓存。
    const chunk = decoder.decode(value, { stream: true })
    lineBuffer += chunk
    // 按换行分割所有行。
    const lines = lineBuffer.split('\n')
    lineBuffer = lines.pop() || ''

    // 遍历所有完整行。
    for (const line of lines) {
      const trimLine = line.trim()
      // 过滤空行。
      if (!trimLine) continue
      // 移除行首 data: 前缀，兼容空格和多空格。
      const jsonRaw = trimLine.replace(/^data:\s*/, '')
      // 解析 JSON。
      let obj: any
      try {
        obj = JSON.parse(jsonRaw)
      } catch {
        // 解析失败静默跳过，不中断流。
        continue
      }
      // 内容渲染。
      setTypeContent(obj, requestId)

      // done 事件：终止流。
      if (obj.type === 'done') {
        streamDone = true
        break
      }
    }
  }
  await reader.cancel()
}

// 后端 status 事件的 phase → 运行步骤类型，用于给不同阶段上色。
const PHASE_KIND: Record<string, TraceKind> = {
  init: 'init',
  thinking: 'llm',
  generating: 'answer',
  tooling: 'tool',
  tooling_done: 'tool',
  subagent: 'subagent',
  subagent_thinking: 'subagent',
  subagent_done: 'subagent',
  done: 'done',
}
// 根据流的不同类型，展示不同内容。
const setTypeContent = (obj: any, requestId: number) => {
  if (requestId !== activeRequestId) return
  const currentAnswer = list.value[list.value.length - 1]
  if (!currentAnswer || currentAnswer.role !== 'assistant') return
  const holder = (currentAnswer.otherContent ??= {})
  const subagentName = obj.subagent_name ? String(obj.subagent_name) : ''

  // 正文增量：拼接内容，同时清掉「正在运行」的临时文案。
  if (obj.type === 'token' && obj.content) {
    holder.log = ''
    holder.status = ''
    holder.tip = ''
    holder.live = ''
    setAnswer(obj.content, requestId)
    return
  }
  // 模型推理过程（DeepSeek reasoning，本项目默认关闭，保留兼容）。
  if (obj.type === 'reasoning' && obj.content) {
    holder.live = t('ask.stream.reasoning')
    return
  }
  // 后端运行日志只留最后一条做次要说明，避免与步骤流重复。
  if (obj.type === 'log' && obj.message) {
    holder.log = obj.message
    return
  }
  // 状态机：既是当前活动行，也沉淀成一条步骤。
  if (obj.type === 'status' && obj.status) {
    const text = String(obj.status)
    holder.status = text
    holder.live = text
    pushStep(currentAnswer, PHASE_KIND[obj.phase] || 'tool', text)
    return
  }
  // LLM 开始推理：等待首字期间没有 token，靠这条维持「还在跑」的观感。
  if (obj.type === 'llm_start') {
    llmCallSeq += 1
    holder.live = subagentName
      ? t('ask.stream.subagent_thinking', { name: subagentName })
      : t('ask.stream.llm_start', { n: llmCallSeq })
    return
  }
  if (obj.type === 'llm_end') {
    pushStep(currentAnswer, 'llm', t('ask.stream.llm_end', {
      n: llmCallSeq,
      seconds: (Number(obj.elapsed_ms || 0) / 1000).toFixed(1),
    }))
    return
  }
  if (obj.type === 'tool_start' && obj.tool_name) {
    holder.tip = t('ask.stream.tool_calling', { tool: obj.tool_name })
    return
  }
  if (obj.type === 'tool_end' && obj.tool_name) {
    holder.tip = ''
    return
  }
  // 子 Agent 的完整响应：只作为步骤详情展示，不混进正文。
  if (obj.type === 'subagent_thinking') {
    pushStep(
      currentAnswer,
      'subagent',
      t('ask.stream.subagent_thinking', { name: subagentName }),
      shortenDetail(String(obj.content || '')),
    )
    return
  }
  if (obj.type === 'subagent_end') {
    pushStep(currentAnswer, 'subagent', t('ask.stream.subagent_end', {
      name: subagentName,
      n: obj.output_length ?? 0,
    }))
    return
  }
  // 附件解析结果：后端在本轮 status 之后、LLM 之前推送，让用户先看到「读到了什么」。
  // 解析失败不影响问答（后端会把失败原因写进 Prompt），所以只做警示样式。
  if (obj.type === 'attachment_parse') {
    const detail = obj.parse_status === 'ready'
      ? [obj.format || '', obj.rows ? `${obj.rows} 行` : '', obj.chars ? `${obj.chars} 字符` : '']
        .filter(Boolean).join(' · ')
      : String(obj.message || '')
    pushStep(
      currentAnswer,
      'attach',
      String(obj.message || t('ask.stream.attach_parsed', { name: obj.name || '' })),
      detail,
    )
    holder.live = String(obj.message || '')
    return
  }
  // 后端在 done 之前下发 type=full_text，用一次性完整文本覆盖增量拼接结果，
  // 避免分片边界导致的重复或截断；同时清理旧版来源声明/标记块。
  if (obj.type === 'full_text' && typeof obj.text === 'string') {
    currentAnswer.content = stripLegacyKnowledge(obj.text)
    holder.log = ''
    holder.status = ''
    holder.live = ''
    return
  }
  // 流内异常：后端 type=error 只有 error 字段。错误信息必须留存到流结束之后，
  // 否则 status 复位成 idle 时整块提示会被 v-if 撤掉，界面只剩空气泡。
  if (obj.type === 'error' && obj.error) {
    holder.status = ''
    holder.live = ''
    holder.tip = ''
    holder.error = String(obj.error)
    holder.traceOpen = true
    pushStep(currentAnswer, 'error', String(obj.error))
    return
  }
  // 报告产物赋值。
  if (obj.type === 'done') {
    holder.done = true
    holder.live = ''
    holder.status = ''
    holder.tip = ''
    // 正常结束后自动收起运行过程，保持对话清爽；用户可点标题再展开回看。
    holder.traceOpen = false
    if (obj?.artifacts?.length) holder.artifacts = obj.artifacts
  }
}

// 发送问题。
const send = async (input: string, attachments: ChatAttachment[] = []) => {
  const query = input.trim()
  if (status.value !== 'idle') return false
  if (!query) return false

  emit('message-start')
  const requestController = new AbortController()
  // 每次发送生成一个本地快照，后续流式片段只允许写入同一次请求。
  const requestId = ++activeRequestId
  controller = requestController

  status.value = 'loading'
  // 新的提问重新计数本轮推理次数。
  llmCallSeq = 0
  const payload = {
    query,
    history: getRequestHistory(),
    conversation_id: conversationId.value,
    language: getRequestLanguage(),
    ...(attachments.length ? { attachments: attachments.map((item) => item.file_id) } : {}),
  }
  list.value.push(
    {
      role: 'user',
      content: query,
      otherQue: {
        attachments,
      },
    },
    {
      role: 'assistant',
      content: '',
      // 先占位一条「正在连接」，让用户提问后立刻看到反馈，而不是一个空气泡。
      otherContent: {
        steps: [],
        traceOpen: true,
        live: t('ask.stream.connecting'),
      },
    },
  )
  scrollToBottom()

  try {
    const resp = await fetch(chatStreamUrl, {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
      },
      // 后端 CORS 为 `allow_origins="*"`，带 credentials 会被浏览器拒绝。
      credentials: 'omit',
      signal: requestController.signal,
      body: JSON.stringify(payload),
    })
    await readSSEStream(resp, requestId)
  } catch (error) {
    if (requestId !== activeRequestId) return false

    const currentAnswer = list.value[list.value.length - 1]
    // 主动暂停会触发 AbortController，中断提示只写回当前仍有效的请求。
    if (requestController.signal.aborted) {
      setAnswer(`\n\n${t('ask.stream.paused')}`, requestId)
      if (currentAnswer?.role === 'assistant') {
        pushStep(currentAnswer, 'done', t('ask.stream.paused'))
      }
    } else {
      // 这里是未知错误。
      setAnswer(`\n\n${t('ask.stream.service_exception')}`, requestId)
      if (currentAnswer?.role === 'assistant') {
        const holder = (currentAnswer.otherContent ??= {})
        holder.error = String((error as Error)?.message || error)
        holder.traceOpen = true
        pushStep(currentAnswer, 'error', t('ask.stream.service_exception'))
      }
    }
    return true
  } finally {
    if (requestId === activeRequestId) {
      status.value = 'idle'
      if (controller === requestController) controller = null
      scrollToBottom()
      if (list.value.length === 2) {
        const data = {
          conversation_id: conversationId.value,
          first_user_query: list.value[0]?.content || '',
        }
        bus.emit('finally-ask', data)
      }
    }
  }
}

const handleInputSend = async (attachments: ChatAttachment[] = []) => {
  // 只传了附件、没写问题，也算一次有效提问：默认让 AI 先做一份附件分析。
  const typed = question.value.trim()
  const query = typed || (attachments.length ? t('ask.upload.default_query') : '')
  if (!query) {
    question.value = ''
    return
  }

  if (status.value !== 'idle') return
  question.value = ''
  await send(query, attachments)
}

onUnmounted(() => {
  cancelStream(true)
})

defineExpose({
  send,
  cancelStream,
  reset,
  restoreHistory,
})
</script>

<template>
  <div class="ask-qa-page">
    <div class="ask-wrap">
      <slot v-if="!showMessages" name="intro" />

      <div v-show="showMessages" class="qa-box">
        <div
          v-for="(col, i) in list"
          :key="i"
          class="qa-item"
          :class="{ 'text-right': col.role === 'user' }"
        >
          <span class="dot-flashing"></span>
          <div v-if="col.role === 'user'" class="que-box">
            <div v-if="col.otherQue?.attachments?.length" class="que-files">
              <button
                  v-for="file in col.otherQue.attachments"
                  :key="file.file_id"
                  class="que-file-name"
                  :class="{ 'is-img': file.kind === 'image' }"
                  type="button"
                  :title="file.summaryLine || t('ask.attachment.download')"
                  :disabled="!!attachmentBusy"
                  @click="downloadAttachment(file)"
              >
                <img
                  v-if="file.kind === 'image' && file.previewUrl"
                  class="que-file-thumb"
                  :src="file.previewUrl"
                  :alt="file.name"
                  loading="lazy"
                />
                <el-icon v-else class="que-file-ico">
                  <Picture v-if="file.kind === 'image'" />
                  <Document v-else />
                </el-icon>
                <span class="que-file-label">{{ file.name }}</span>
                <el-icon class="que-file-icon"><Download /></el-icon>
              </button>
            </div>
            <p class="que-content">{{ col.content }}</p>
          </div>
          <div v-else class="assistant-box">
            <AiContent :content="col.content" :otherContent="col.otherContent" />

            <!-- 运行异常：保留到流结束之后，避免报错信息随 status 复位一起消失 -->
            <div v-if="col.otherContent?.error" class="run-error">
              <span class="run-error__label">{{ t('ask.stream.error_title') }}</span>
              <span class="run-error__text">{{ col.otherContent.error }}</span>
            </div>

            <!-- 运行过程：流式期间实时追加，结束后折叠回看 -->
            <div v-if="hasTrace(col, i)" class="run-trace" :class="{ 'is-running': isRunning(i) }">
              <button class="run-trace__head" type="button" @click="toggleTrace(col, i)">
                <span v-if="isRunning(i)" class="run-trace__pulse"></span>
                <span class="run-trace__title">{{ traceTitle(col, i) }}</span>
                <span class="run-trace__count">
                  {{ t('ask.stream.trace_steps', { n: col.otherContent?.steps?.length || 0 }) }}
                </span>
                <span class="run-trace__action">
                  {{ isTraceOpen(col, i) ? t('ask.stream.trace_collapse') : t('ask.stream.trace_expand') }}
                </span>
              </button>

              <ol
                v-show="isTraceOpen(col, i)"
                :ref="(el: any) => setTraceListRef(el, i)"
                class="run-trace__list"
              >
                <li
                  v-for="(step, si) in col.otherContent?.steps || []"
                  :key="step.id"
                  class="run-trace__item"
                  :class="[
                    `is-${step.kind}`,
                    { 'is-current': isRunning(i) && si === (col.otherContent?.steps?.length || 0) - 1 },
                  ]"
                >
                  <span class="run-trace__time">{{ step.time }}</span>
                  <div class="run-trace__body">
                    <span class="run-trace__text">{{ step.text }}</span>
                    <pre v-if="step.detail" class="run-trace__detail">{{ step.detail }}</pre>
                  </div>
                </li>
                <li
                  v-if="isRunning(i) && !(col.otherContent?.steps?.length)"
                  class="run-trace__item is-current"
                >
                  <span class="run-trace__time"></span>
                  <div class="run-trace__body">
                    <span class="run-trace__text">{{ col.otherContent?.live || t('ask.stream.connecting') }}</span>
                  </div>
                </li>
              </ol>

              <div v-if="isRunning(i) && liveLine(col)" class="run-trace__foot">
                <span class="run-trace__pulse"></span>
                <span class="run-trace__foot-text">{{ liveLine(col) }}</span>
              </div>

              <div v-if="isRunning(i) && col.otherContent?.log" class="run-trace__log">
                {{ col.otherContent.log }}
              </div>
            </div>
          </div>
        </div>
        <div ref="bottomAnchor"></div>
      </div>
    </div>

    <AskInput v-model="question" :status="status" :show-upload="showUpload"
              :thread-id="conversationId" @send="handleInputSend" @cancel="cancelStream" />
  </div>
</template>

<style scoped lang="scss">
.ask-qa-page {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.ask-wrap {
  width: 100%;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: var(--spac-base) 0;
  overflow-y: auto;
  overflow-x: hidden;
}

.qa-box {
  flex: 1;
  width: var(--ask-width);
  min-height: 0;
  font-size: var(--text-base);
  line-height: 1.7;

  .qa-item {
    margin-bottom: var(--spac-base);

    &.text-right {
      text-align: right;
    }
  }
}

.que-box {
  display: inline-block;
  max-width: 100%;
  padding: var(--spac-xs) var(--spac-base);
  border-radius: var(--rounded-md) 0 var(--rounded-md) var(--rounded-md);
  background-color: #ededed;
  color: var(--text-color);
  text-align: left;
  word-break: break-word;

  .que-content {
    margin: 0;
  }

  .que-files {
    display: flex;
    flex-wrap: wrap;
    gap: var(--spac-2xs);
    margin: var(--spac-2xs) 0;
    background-color: var(--bg-page);
    padding: var(--spac-2xs) var(--spac-xs);
    border-radius: var(--rounded-sm);

    .que-file-name {
      display: inline-flex;
      align-items: center;
      gap: 0.25rem;
      max-width: 100%;
      padding: var(--spac-2xs) var(--spac-sm);
      border: 1px solid var(--border-color);
      border-radius: var(--rounded-sm);
      background: var(--bg-muted);
      font-size: var(--text-xs);
      color: var(--text-secondary);
      cursor: pointer;
      transition: 0.2s;

      // 自己画按钮样式：原生 button 会带浏览器默认字体/内边距
      font-family: inherit;
      line-height: inherit;

      .que-file-label {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      .que-file-thumb {
        width: 1.75rem;
        height: 1.75rem;
        border-radius: 2px;
        object-fit: cover;
        flex: none;
      }

      .que-file-ico {
        flex: none;
        opacity: 0.6;
      }

      .que-file-icon {
        flex: none;
        opacity: 0.55;
      }

      &:hover:not(:disabled) {
        color: var(--primary-color);
        border-color: var(--primary-light);
        background: var(--bg-white);

        .que-file-icon {
          opacity: 1;
        }
      }

      &:disabled {
        cursor: default;
        opacity: 0.6;
      }
    }
  }
}

.assistant-box {
  width: 100%;
  overflow-x: hidden;
}

// ── 运行异常提示 ──
.run-error {
  display: flex;
  gap: var(--spac-xs);
  margin-top: var(--spac-xs);
  padding: var(--spac-2xs) var(--spac-sm);
  border: 1px solid rgba(245, 108, 108, 0.45);
  border-radius: var(--rounded-sm);
  background: rgba(245, 108, 108, 0.08);
  color: #f56c6c;
  font-size: var(--text-xs);
  line-height: 1.6;
  word-break: break-word;

  &__label {
    flex: none;
    font-weight: 600;
  }
}

// ── 运行过程面板 ──
.run-trace {
  margin-top: var(--spac-xs);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);
  background: var(--bg-muted);
  font-size: var(--text-xs);
  overflow: hidden;

  &.is-running {
    border-color: var(--primary-color);
  }

  &__head {
    display: flex;
    align-items: center;
    gap: var(--spac-2xs);
    width: 100%;
    padding: var(--spac-2xs) var(--spac-sm);
    border: 0;
    background: transparent;
    color: var(--text-secondary);
    font-size: var(--text-xs);
    text-align: left;
    cursor: pointer;

    &:hover {
      background: rgba(0, 0, 0, 0.03);
    }
  }

  &__pulse {
    flex: none;
    width: 0.5rem;
    height: 0.5rem;
    border-radius: var(--rounded-full);
    background: var(--primary-color);
    animation: tracePulse 0.9s ease-in-out infinite alternate;
  }

  &__title {
    font-weight: 600;
    color: var(--text-color);
  }

  &__count {
    color: var(--text-secondary);
  }

  &__action {
    margin-left: auto;
    color: var(--primary-color);
  }

  &__list {
    margin: 0;
    padding: 0 var(--spac-sm) var(--spac-2xs);
    list-style: none;
    max-height: 13rem;
    overflow-y: auto;
  }

  &__item {
    display: flex;
    gap: var(--spac-xs);
    padding: 1px 0;
    line-height: 1.6;
    color: var(--text-secondary);

    &.is-current .run-trace__text {
      color: var(--text-color);
      font-weight: 500;
    }

    &.is-error .run-trace__text {
      color: #f56c6c;
    }

    &.is-subagent .run-trace__text {
      color: #b07d2b;
    }

    &.is-llm .run-trace__text {
      color: #3f6fb5;
    }

    &.is-attach .run-trace__text {
      color: #2f9e77;
    }

    &.is-warn .run-trace__text {
      color: #c08a1e;
      font-weight: 600;
    }
  }

  &__time {
    flex: none;
    width: 4.25rem;
    opacity: 0.6;
    font-variant-numeric: tabular-nums;
  }

  &__body {
    flex: 1;
    min-width: 0;
    word-break: break-word;
  }

  &__detail {
    margin: 2px 0 0;
    padding: var(--spac-2xs) var(--spac-xs);
    max-height: 7rem;
    overflow-y: auto;
    border-left: 2px solid var(--border-color);
    border-radius: var(--rounded-sm);
    background: var(--bg-page);
    color: var(--text-secondary);
    font-size: var(--text-xs);
    white-space: pre-wrap;
    word-break: break-word;
  }

  &__foot {
    display: flex;
    align-items: center;
    gap: var(--spac-2xs);
    padding: 0 var(--spac-sm) var(--spac-2xs);
    color: var(--primary-color);
  }

  &__foot-text {
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  &__log {
    padding: 0 var(--spac-sm) var(--spac-2xs);
    color: var(--text-secondary);
    opacity: 0.75;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  @keyframes tracePulse {
    0% { opacity: 0.2; }
    100% { opacity: 1; }
  }
}
</style>
