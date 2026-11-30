import { nextTick, onUnmounted, reactive, ref } from 'vue'
import { bus } from '@/utils/bus'

export type RequestStatus = 'idle' | 'loading' | 'streaming'
// 对话角色： 用户 | AI机器人
export type ChatRole = 'user' | 'assistant'

// 已上传附件，file_id 随消息发送；其余字段用于气泡 / chip 回显与下载。
// 后端 `cc_chat_attachment` 的解析摘要（parseStatus/format/rows/chars/summaryLine）
// 一并带上：重开会话时不用再请求一次就能显示「Excel 工作簿 · 3 张表 · 200 行」。
export interface ChatAttachment {
  file_id: string
  name: string
  ext: string
  size: number
  /** 'image' | 'document'，决定气泡里显示缩略图还是文件图标 */
  kind?: 'image' | 'document'
  mime?: string
  /** 相对项目根的存储路径，下载时用它（url 里的 host 可能不可达） */
  path?: string
  /** 同源 `/download?filename=...&inline=1`，图片气泡直接用 */
  previewUrl?: string
  parseStatus?: string
  format?: string
  rows?: number
  chars?: number
  summaryLine?: string
  error?: string
}

export interface ChatMessage {
  role: ChatRole
  content: string
  otherQue?: {
    attachments?: ChatAttachment[]
  }
  otherContent?: any
}

export interface HistoryData {
  conversation_id?: string
  items?: ChatMessage[]
}

export interface AskHistoryListItem {
  conversation_id: string
  first_user_query?: string
  user_id?: string | number
}

export interface AskQaBoxExpose {
  send: (input: string, attachments?: ChatAttachment[]) => Promise<boolean>
  cancelStream: (silent?: boolean) => void
  reset: () => void
  restoreHistory: (data: HistoryData) => void
}

// 注：原 `InterruptPayload` / `InterruptEvent` / `InterruptDecision` 三个类型
// 服务于 HITL 人工确认流程（`/api/approve`）。长城后端工具集不含 interrupt 型
// 工具，SSE 也不会下发 `type: "interrupt"`，因此这三个类型已删除。

// 文件大小格式化。
export const formatSize = (size: number) => {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

// ask 页面通用编排：欢迎页/对话区的切换、历史恢复、推荐问题发起，以及 new-ask / restore-ask 事件监听。
// 独立路由文件各自调用一次，路由切换即重挂载，无需再监听菜单变化重置。
export const useAskPage = () => {
  const state = reactive({ newAsk: true })
  const qaBoxRef = ref<AskQaBoxExpose>()

  const resetPage = (showIntro: boolean) => {
    state.newAsk = showIntro
  }

  const onNewAsk = () => {
    resetPage(true)
    qaBoxRef.value?.reset()
  }

  const restoreAskHistory = async (data: HistoryData) => {
    resetPage(false)
    await nextTick()
    qaBoxRef.value?.restoreHistory(data)
  }

  const handlePromptSelect = async (prompt: string) => {
    resetPage(false)
    await nextTick()
    qaBoxRef.value?.reset()
    await qaBoxRef.value?.send(prompt)
  }

  bus.on('new-ask', onNewAsk)
  bus.on('restore-ask', restoreAskHistory)

  onUnmounted(() => {
    bus.off('new-ask', onNewAsk)
    bus.off('restore-ask', restoreAskHistory)
  })

  return { state, qaBoxRef, handlePromptSelect }
}
