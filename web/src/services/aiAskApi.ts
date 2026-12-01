/**
 * AI 智能问数（`/api/v1/ai/*`）。
 *
 * 后端每次回答分两步：先用一次**非流式**调用让大模型挑报表/口径，再由报表引擎
 * 算出真实数据，最后把数据交给大模型写成一段话并**流式**吐回。所以前端拿到的
 * 是一串 SSE 帧：`meta → meta → plan → rows → token × N → done`。
 *
 * 为什么不能用 `EventSource`：它只支持带 Cookie 的 GET，既发不了 POST body，
 * 也带不上 `Authorization` 头。这里用 `fetch` + `ReadableStream` 自己解帧，
 * 因此**不能**走 `http.ts`（那个封装会 `await response.text()` 整包缓冲）。
 *
 * 另外 `http.ts` 会在 401 时自动重登并重试，流式请求做不到中途重放，所以
 * 这里只做「失败即报错」，由调用方提示用户重试。
 */

import { API_BASE, ApiError, getAccessToken, http } from './http'

/* ------------------------------------------------------------------ 类型 */

/** 报表列元数据（与后端 `Column.to_dict()` 一致）。 */
export interface AiColumn {
  key: string
  label: string
  type: string
  unit: string | null
  width: number | null
  align: string
  summable: boolean
  fixed: boolean
  tag: string | null
}

/** 一行数据；键是列 `key`，值已被后端格式化成 JSON 安全类型。 */
export type AiRow = Record<string, unknown>

/** 大模型给出的查询计划。`why` 是一句给用户看的解释。 */
export interface AiPlan {
  tool: string
  code?: string
  params?: Record<string, unknown>
  sql?: string
  chartHint?: string
  why?: string
  [key: string]: unknown
}

/** `OK` / `NO_DATA` / `UNSUPPORTED` / `ERROR` */
export type AiAnswerStatus = 'OK' | 'NO_DATA' | 'UNSUPPORTED' | 'ERROR'

export interface AiMetaPayload {
  queryId: string
  cardVersion: string
  scopeKey: string
  tables?: string[]
  model?: string
}

export interface AiRowsPayload {
  columns: AiColumn[]
  rows: AiRow[]
  rowCount: number
  truncated: boolean
  totals: Record<string, unknown>
  summary: unknown
  status: AiAnswerStatus
}

export interface AiDonePayload {
  queryId: string
  status: AiAnswerStatus
  elapsedMs: number
  tokenIn: number
  tokenOut: number
}

export interface AiStreamError {
  queryId?: string
  code: number
  message: string
  hint?: string
}

/** `GET /ai/status`：能不能用、为什么不能用。 */
export interface AiAskStatus {
  available: boolean
  allowed: boolean
  cardVersion: string
  tableCount: number
  model: string
  provider: string
  reasons: string[]
}

/** `POST /ai/ask/sync` 的返回（与后端 `AskOutcome.to_dict()` 一致）。 */
export interface AiAnswer {
  queryId: string
  question: string
  status: AiAnswerStatus
  plan: AiPlan | null
  columns: AiColumn[]
  rows: AiRow[]
  list: AiRow[]
  rowCount: number
  truncated: boolean
  totals: Record<string, unknown>
  summary: unknown
  narrative: string
  cardVersion: string
  scopeKey: string
  tables: string[]
  model: string
  elapsedMs: number
  tokenIn: number
  tokenOut: number
  hint: string
}

export interface AiSchemaField {
  name: string
  label: string
  type: string
  semantic?: string
  unit?: string | null
  aliases?: string[]
  enum?: Record<string, string> | string[] | null
  custom?: boolean
  layer?: string
  aggregatable?: boolean
  filterable?: boolean
}

export interface AiSchemaTable {
  name: string
  label: string
  desc?: string
  kind?: string
  entity?: string
  aliases?: string[]
  feature?: string | null
  fieldCount: number
  customFieldCount?: number
  fields: AiSchemaField[]
}

export interface AiSchemaReport {
  code: string
  name: string
  when?: string
  params?: string
  [key: string]: unknown
}

export interface AiSchema {
  version: string
  fingerprint: string
  scopeKey: string
  tenantId: number
  tableCount: number
  tables: AiSchemaTable[]
  metrics: unknown[]
  conventions: unknown
  reports: AiSchemaReport[]
  suggestions: string[]
}

/* -------------------------------------------------------------- 非流式接口 */

export function fetchAiStatus(): Promise<AiAskStatus> {
  return http.get<AiAskStatus>('/ai/status')
}

export function fetchAiSuggestions(): Promise<string[]> {
  return http.get<string[]>('/ai/suggestions')
}

export function fetchAiSchema(): Promise<AiSchema> {
  return http.get<AiSchema>('/ai/schema')
}

/**
 * 非流式问数：一次性拿到「结论 + 明细 + 计划」。
 *
 * 流式链路异常时的兜底入口，也方便调试（响应里带完整 `plan`）。
 */
export async function askSync(question: string): Promise<AiAnswer> {
  return http.post<AiAnswer>('/ai/ask/sync', { question })
}

/* ---------------------------------------------------------------- 流式接口 */

export interface AiStreamHandlers {
  onMeta?: (meta: AiMetaPayload) => void
  onPlan?: (plan: AiPlan) => void
  onRows?: (rows: AiRowsPayload) => void
  onToken?: (text: string) => void
  onDone?: (done: AiDonePayload) => void
  /** 后端主动报错（业务错误 + 兜底异常都会走这里） */
  onError?: (error: AiStreamError) => void
}

export interface AiStreamOptions {
  signal?: AbortSignal
}

/** 单帧解析结果：`true` 表示收到了终态帧（`done` / `error`）。 */
function dispatchFrame(frame: string, handlers: AiStreamHandlers): boolean {
  let event = 'message'
  const data: string[] = []
  for (const line of frame.split('\n')) {
    if (!line || line.startsWith(':')) continue // 心跳/注释行
    const sep = line.indexOf(':')
    const field = sep === -1 ? line : line.slice(0, sep)
    let value = sep === -1 ? '' : line.slice(sep + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  if (data.length === 0) return false

  let payload: unknown
  try {
    payload = JSON.parse(data.join('\n'))
  } catch {
    return false
  }
  if (payload === null || typeof payload !== 'object') return false

  switch (event) {
    case 'meta':
      handlers.onMeta?.(payload as AiMetaPayload)
      return false
    case 'plan':
      handlers.onPlan?.(payload as AiPlan)
      return false
    case 'rows':
      handlers.onRows?.(payload as AiRowsPayload)
      return false
    case 'token': {
      const text = (payload as { text?: unknown }).text
      if (typeof text === 'string' && text) handlers.onToken?.(text)
      return false
    }
    case 'done':
      handlers.onDone?.(payload as AiDonePayload)
      return true
    case 'error':
      handlers.onError?.(payload as AiStreamError)
      return true
    default:
      return false
  }
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

/**
 * 流式问数：逐帧回调。
 *
 * - 正常结束：`onDone` 被调用一次，Promise resolve。
 * - 后端报错：`onError` 被调用一次，Promise 仍然 resolve（错误是业务结果，
 *   不是异常），调用方按 `AiStreamError` 渲染即可。
 * - 鉴权/网关层失败（拿不到流）：抛 `ApiError`。
 * - 用户中断（`signal.aborted`）：静默返回，不再回调。
 */
export async function askStream(
  question: string,
  handlers: AiStreamHandlers,
  options: AiStreamOptions = {},
): Promise<void> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  }
  const token = getAccessToken()
  if (token) headers.Authorization = `Bearer ${token}`

  let response: Response
  try {
    response = await fetch(`${API_BASE}/ai/ask`, {
      method: 'POST',
      headers,
      body: JSON.stringify({ question }),
      signal: options.signal,
    })
  } catch (error) {
    if (isAbort(error)) return
    throw new ApiError(-1, '无法连接智能问数服务，请检查网络后重试', null, true)
  }

  if (!response.ok || !response.body) {
    // 参数校验、无权限、未登录这类错误会在流开始前就返回整包信封
    const text = await response.text().catch(() => '')
    let code = response.status
    let message = `智能问数请求失败（HTTP ${response.status}）`
    try {
      const envelope = JSON.parse(text) as { code?: number; message?: string }
      if (typeof envelope.code === 'number') {
        code = envelope.code
        message = envelope.message || message
      }
    } catch {
      /* 非 JSON：保留 HTTP 文案 */
    }
    throw new ApiError(code, message, text.slice(0, 200))
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let terminal = false

  const drain = (): void => {
    buffer = buffer.replace(/\r\n/g, '\n')
    for (;;) {
      const index = buffer.indexOf('\n\n')
      if (index === -1) return
      const frame = buffer.slice(0, index)
      buffer = buffer.slice(index + 2)
      if (dispatchFrame(frame, handlers)) terminal = true
    }
  }

  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      drain()
      if (terminal) break
    }
    if (!terminal) {
      buffer += decoder.decode()
      drain()
    }
  } catch (error) {
    if (isAbort(error)) return
    handlers.onError?.({
      code: -1,
      message: '连接中断，回答可能不完整',
      hint: '请重试一次',
    })
    return
  } finally {
    try {
      await reader.cancel()
    } catch {
      /* 已经读到结尾，取消失败无所谓 */
    }
  }

  if (!terminal) {
    // 流被对端直接关掉（比如后端重启），没收到 done/error
    handlers.onError?.({
      code: -1,
      message: '回答意外中断了',
      hint: '请重试一次；如果需要完整结论，可以在「报表」里看明细',
    })
  }
}
