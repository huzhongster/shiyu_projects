import service from '@/utils/request'

/**
 * DeepAgent 对话 / 会话 / 附件接口。
 *
 * 全部路径对照长城后端 openapi.json 中真实存在的 operation：
 *   GET    /health
 *   POST   /chat                 POST /chat/stream (SSE，见 AskQaBox)
 *   GET    /conversations        GET/DELETE /conversations/{thread_id}
 *   POST   /conversations/batch-delete
 *   GET    /download
 *   POST   /api/chat/upload      DELETE /api/chat/files/{file_id}
 *
 * 已移除（后端不存在）：/recommended_questions。
 * `service` 的 baseURL 已是 API_BASE，因此这里只写路径。
 */

export interface HealthResponse {
  status?: string
  model?: string
  version?: string
  [key: string]: unknown
}

/** 服务健康状态（模型名、版本号）。 */
export const getAIModel = () => service.get<any, HealthResponse>('/health')

/** 同步对话接口（非流式）。 */
export const chat = (data: any) => service.post<any, any>('/chat', data)

/** 历史对话分页列表。 */
export const getConversationList = (params: any = {}) =>
  service.get<any, any>('/conversations', { params })

/** 指定历史对话详情。 */
export const getConversationDetail = (threadId: string, params: any = {}) =>
  service.get<any, any>(`/conversations/${encodeURIComponent(threadId)}`, { params })

/** 删除指定历史对话。 */
export const deleteConversation = (threadId: string) =>
  service.delete<any, any>(`/conversations/${encodeURIComponent(threadId)}`)

/** 批量删除历史对话。 */
export const batchDeleteConversations = (threadIds: string[]) =>
  service.post<any, any>('/conversations/batch-delete', { thread_ids: threadIds })

/**
 * 下载 / 预览会话文件（报告、附件、技能脚本产物都走这一个入口）。
 *
 * @param filename 后端下发的相对路径（`log/output/xxx/报告.pdf`）。前导 `/`
 *                 会被去掉：`/download` 只认相对项目根的路径。
 * @param inline   `true` 时后端用 `Content-Disposition: inline` 返回原文件，
 *                 用于新标签页里直接预览（PDF / 图片 / HTML）。仍然走 axios
 *                 取 blob，不用绝对地址，原因见 `utils/download.ts`。
 *
 * 失败时后端返回的是 JSON，但 `responseType: 'blob'` 会让错误体也变成 Blob，
 * `request.ts` 的 `extractDetail` 读不出文案，所以这里补一次 Blob → 文本解析。
 */
export const downloadReport = async (filename: string, inline = false): Promise<Blob> => {
  const clean = String(filename || '').trim().replace(/^\/+/, '')
  const params: Record<string, any> = { filename: clean }
  if (inline) params.inline = 1
  try {
    return await service.get<any, Blob>('/download', { params, responseType: 'blob' })
  } catch (error: any) {
    const body = error?.body
    if (body instanceof Blob) {
      try {
        const text = await body.text()
        const parsed = JSON.parse(text)
        const detail = parsed?.detail || parsed?.error || parsed?.message
        if (typeof detail === 'string' && detail.trim()) error.msg = detail
      } catch {
        // 不是 JSON（例如 502 的 HTML 错误页），保留 request.ts 生成的兜底文案
      }
    }
    throw error
  }
}

/** 上传对话附件（multipart，字段名 files），返回 { success, files, failures }。 */
export const uploadChatFiles = (
  formData: FormData,
  onProgress?: (percent: number) => void,
): Promise<any> =>
  service.post<any>('/api/chat/upload', formData, {
    timeout: 0,
    onUploadProgress: (e) => {
      if (e.total && onProgress) onProgress(Math.round((e.loaded / e.total) * 100))
    },
  })

/** 移除尚未随消息发送的暂存附件。 */
export const deleteChatFile = (fileId: string) =>
  service.delete<any, any>(`/api/chat/files/${encodeURIComponent(fileId)}`)

/** 单个附件的元信息 + 解析摘要（重开会话、刷新页面时恢复 chip 用）。 */
export const getChatFile = (fileId: string) =>
  service.get<any, any>(`/api/chat/files/${encodeURIComponent(fileId)}`)

/**
 * 门户状态：模型名 / 技能数 / 附件存储现状 / **上传限额**。
 *
 * 限额（maxImages、maxDocs、maxFiles、maxMb、maxImageMb、allowedExts）由后端配置下发，
 * 前端不再硬编码；拿不到时退回到 `utils/attachment.ts` 的 `DEFAULT_LIMITS`。
 */
export const getPortalStatus = () => service.get<any, any>('/api/portal/status')
