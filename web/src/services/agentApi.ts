/**
 * Agent 市场（`/api/v1/agents/*`）。
 *
 * 分两类接口：
 *
 * 1. **普通 JSON**：卡片、运行记录、预警、建议、技能矩阵 —— 走 `http.ts`，
 *    自动带 `Authorization`，401 会自动重登重试。
 * 2. **SSE**：`POST /agents/{code}/run` —— 一次运行可能跑几十秒，中间要能看到
 *    「正在查哪些数据」。`EventSource` 发不了 POST、带不上 Authorization，
 *    所以和 `aiAskApi.ts` 一样用 `fetch` + `ReadableStream` 自己解帧。
 *
 * 服务端每帧形如：
 * ```
 * event: tool_end
 * data: {"name":"list_overdue_work_orders","ok":true,"elapsedMs":12}
 * ```
 * 一帧以空行结束，因此按 `\n\n` 切分。
 */

import { API_BASE, ApiError, getAccessToken, http } from './http'

/* ------------------------------------------------------------------ 类型 */

/** 单个 Agent 的卡片（`catalog_payload` + 运行统计）。 */
export interface AgentCard {
  code: string
  pageId: string
  name: string
  seq: number
  category: string
  categoryLabel: string
  scene: string
  capability: string
  value: string
  priority: string
  reuse: string
  icon: string
  permission: string
  /** `findings` / `briefing` / `chat` / `suggestions` / `rca` / `markdown` */
  renderer: string
  patrol: boolean
  chat: boolean
  skills: string[]
  config: Record<string, unknown>
  /** 页面路由，例如 `/agent/AGENT-02` */
  path: string
  enabled: boolean
  runCount: number
  lastRunAt: string | null
  openFindings: number
  pendingSuggestions: number
  lastRun: AgentRun | null
}

/** `GET /agents/status`：可用性 + 今日用量。 */
export interface AgentStatus {
  available: boolean
  runtime: string
  version: string
  model: string
  provider: string
  reasons: string[]
  enabled: boolean
  patrolEnabled: boolean
  dailyLimit: number
  todayRuns: number
  todayTokens?: number
  [key: string]: unknown
}

/** `GET /agents/meta`：静态元信息（不含库里的统计）。 */
export interface AgentMeta {
  code: string
  pageId: string
  name: string
  category: string
  categoryLabel: string
  scene: string
  capability: string
  value: string
  priority: string
  reuse: string
  permission: string
  icon: string
  renderer: string
  patrol: boolean
  chat: boolean
}

/** 运行状态：`RUNNING` / `SUCCESS` / `FAILED` / `CANCELLED` / `WAITING` / `DEGRADED` */
export type AgentRunStatus =
  | 'RUNNING'
  | 'SUCCESS'
  | 'FAILED'
  | 'CANCELLED'
  | 'WAITING'
  | 'DEGRADED'

export interface AgentRun {
  id: number
  agentCode: string
  threadId: string
  /** `USER` / `API` / `PATROL` / `SCHEDULE` */
  trigger: string
  status: AgentRunStatus | string
  input: Record<string, unknown> | null
  output: Record<string, unknown> | null
  summary: string | null
  model: string | null
  tokenIn: number
  tokenOut: number
  steps: number
  elapsedMs: number
  errorCode: number | null
  errorMessage: string | null
  operatorName: string | null
  finishedAt: string | null
  createdAt: string | null
}

export interface AgentMessage {
  id: number
  seq: number
  role: string
  content: string | null
  toolName: string | null
  payload: Record<string, unknown> | null
  createdAt?: string | null
}

export interface AgentRunDetail extends AgentRun {
  messages: AgentMessage[]
}

/** 一条主动预警。 */
export interface AgentFinding {
  id: number
  agentCode: string
  runId: number | null
  briefDate: string | null
  findingKey: string
  /** `HIGH` / `MEDIUM` / `LOW` */
  level: string
  category: string
  title: string
  detail: string | null
  entityType: string | null
  entityId: number | null
  entityNo: string | null
  metrics: Record<string, unknown> | null
  evidence: unknown
  /** `OPEN` / `ACK` / `CLOSED` / `IGNORED` */
  status: string
  handledBy: number | null
  handledName: string | null
  handledAt: string | null
  handledNote: string | null
  createdAt: string | null
}

/** 派工 / 根因 / 异常处置建议。 */
export interface AgentSuggestion {
  id: number
  agentCode: string
  runId: number | null
  /** `DISPATCH` / `RCA` / `EXCEPTION` */
  kind: string
  /** `PENDING` / `ACCEPTED` / `REJECTED` / `EXPIRED` */
  status: string
  title: string
  summary: string | null
  payload: Record<string, unknown> | null
  confidence: number | null
  refType: string | null
  refId: number | null
  refNo: string | null
  decidedBy: number | null
  decidedName: string | null
  decidedAt: string | null
  decidedNote: string | null
  createdAt: string | null
}

/** `POST /suggestions/{id}/apply` 的返回：在建议上加了落实结果。 */
export interface AgentApplyResult extends AgentSuggestion {
  applied?: unknown[]
  skipped?: unknown[]
  note?: string
}

export interface SkillProcess {
  id: number
  code: string
  name: string
  [key: string]: unknown
}

export interface EmployeeSkill {
  processId: number
  level: number
  efficiency: number
  certNo: string | null
  certDate: string | null
  expireDate: string | null
  remark: string | null
  expired: boolean
  processName?: string
  processCode?: string
}

export interface SkillEmployee {
  id: number
  empNo?: string
  name?: string
  deptName?: string | null
  skills: EmployeeSkill[]
  [key: string]: unknown
}

/* -------------------------------------------------------------- 非流式接口 */

export function fetchAgentStatus(): Promise<AgentStatus> {
  return http.get<AgentStatus>('/agents/status')
}

export function fetchAgentCatalog(): Promise<AgentCard[]> {
  return http.get<AgentCard[]>('/agents/catalog')
}

export function fetchAgentMeta(): Promise<AgentMeta[]> {
  return http.get<AgentMeta[]>('/agents/meta')
}

export function saveAgentConfig(
  code: string,
  patch: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return http.put<Record<string, unknown>>(`/agents/catalog/${code}/config`, patch)
}

export interface RunAgentOptions {
  text?: string
  params?: Record<string, unknown>
  thread?: string
}

/** 非流式运行（流式失败时的兜底，也方便在移动端用）。 */
export function runAgentSync(
  code: string,
  options: RunAgentOptions = {},
): Promise<{ event: string; data: Record<string, unknown> }> {
  return http.post<{ event: string; data: Record<string, unknown> }>(
    `/agents/${code}/run/sync`,
    options,
  )
}

export function fetchAgentRuns(
  code?: string,
  limit = 20,
): Promise<AgentRun[]> {
  const query = new URLSearchParams({ limit: String(limit) })
  if (code) query.set('code', code)
  return http.get<AgentRun[]>(`/agents/runs?${query.toString()}`)
}

export function fetchAgentRun(runId: number): Promise<AgentRunDetail> {
  return http.get<AgentRunDetail>(`/agents/runs/${runId}`)
}

export function fetchFindings(
  options: { code?: string; level?: string; status?: string; limit?: number } = {},
): Promise<AgentFinding[]> {
  const query = new URLSearchParams({
    status: options.status ?? 'OPEN',
    limit: String(options.limit ?? 50),
  })
  if (options.code) query.set('code', options.code)
  if (options.level) query.set('level', options.level)
  return http.get<AgentFinding[]>(`/agents/findings?${query.toString()}`)
}

export function handleFinding(
  findingId: number,
  status: 'ACK' | 'CLOSED' | 'IGNORED',
  note?: string,
): Promise<AgentFinding> {
  return http.post<AgentFinding>(`/agents/findings/${findingId}/handle`, {
    status,
    note,
  })
}

export function fetchSuggestions(
  options: { code?: string; status?: string; limit?: number } = {},
): Promise<AgentSuggestion[]> {
  const query = new URLSearchParams({
    status: options.status ?? 'PENDING',
    limit: String(options.limit ?? 50),
  })
  if (options.code) query.set('code', options.code)
  return http.get<AgentSuggestion[]>(`/agents/suggestions?${query.toString()}`)
}

export function decideSuggestion(
  suggestionId: number,
  accept: boolean,
  note?: string,
): Promise<AgentSuggestion> {
  return http.post<AgentSuggestion>(`/agents/suggestions/${suggestionId}/decide`, {
    accept,
    note,
  })
}

/** 采纳并**真正下发**（需要 `agent:dispatch`）。 */
export function applySuggestion(
  suggestionId: number,
  note?: string,
): Promise<AgentApplyResult> {
  return http.post<AgentApplyResult>(`/agents/suggestions/${suggestionId}/apply`, {
    note,
  })
}

/* ------------------------------------------------------------ 技能矩阵 */

export function fetchSkillProcesses(): Promise<SkillProcess[]> {
  return http.get<SkillProcess[]>('/agents/skills/processes')
}

export function fetchSkillEmployees(keyword = ''): Promise<SkillEmployee[]> {
  const query = new URLSearchParams({ limit: '100' })
  if (keyword.trim()) query.set('keyword', keyword.trim())
  return http.get<SkillEmployee[]>(`/agents/skills/employees?${query.toString()}`)
}

export function fetchEmployeeSkills(employeeId: number): Promise<SkillEmployee> {
  return http.get<SkillEmployee>(`/agents/skills/employees/${employeeId}`)
}

export interface SkillInput {
  processId: number
  level: number
  efficiency?: number
  certNo?: string | null
  certDate?: string | null
  expireDate?: string | null
  remark?: string | null
}

export function saveEmployeeSkills(
  employeeId: number,
  skills: SkillInput[],
): Promise<SkillEmployee> {
  return http.put<SkillEmployee>(`/agents/skills/employees/${employeeId}`, {
    skills,
  })
}

/* ---------------------------------------------------------------- 流式运行 */

export interface AgentStreamHandlers {
  onStatus?: (text: string) => void
  onToolStart?: (name: string, input: unknown) => void
  onToolEnd?: (name: string, ok: boolean, elapsedMs: number, preview: string) => void
  onThinking?: (text: string) => void
  onToken?: (text: string) => void
  onInterrupt?: (items: unknown[]) => void
  onResult?: (payload: unknown, answer: string) => void
  onDone?: (data: AgentDonePayload) => void
  onError?: (error: AgentStreamError) => void
}

export interface AgentDonePayload {
  runId: number | null
  status: AgentRunStatus | string
  elapsedMs: number
  steps: number
  tokenIn: number
  tokenOut: number
}

export interface AgentStreamError {
  code: number
  message: string
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object'
    ? (value as Record<string, unknown>)
    : {}
}

function asText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function previewOf(value: unknown): string {
  if (typeof value === 'string') return value.slice(0, 400)
  try {
    return JSON.stringify(value).slice(0, 400)
  } catch {
    return String(value).slice(0, 400)
  }
}

/** 分发一帧；返回 `true` 表示已到终态（`done` / `error`）。 */
function dispatchFrame(frame: string, handlers: AgentStreamHandlers): boolean {
  let event = 'message'
  const data: string[] = []
  for (const line of frame.split('\n')) {
    if (!line || line.startsWith(':')) continue // 心跳
    const sep = line.indexOf(':')
    const field = sep === -1 ? line : line.slice(0, sep)
    let value = sep === -1 ? '' : line.slice(sep + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  if (data.length === 0) return false

  let parsed: unknown
  try {
    parsed = JSON.parse(data.join('\n'))
  } catch {
    return false
  }
  const payload = asRecord(parsed)
  // 后端 `to_sse` 把 data 对象**直接**序列化进 `data:` 行，并没有再包一层
  // {"data": …}；这里两者都兼容，否则 body 恒为 {}，时间线与统计全空。
  const body = 'data' in payload ? asRecord(payload.data) : payload

  switch (event) {
    case 'status':
      handlers.onStatus?.(asText(body.text))
      return false
    case 'tool_start':
      handlers.onToolStart?.(asText(body.name), body.input)
      return false
    case 'tool_end':
      handlers.onToolEnd?.(
        asText(body.name),
        body.ok !== false,
        Number(body.elapsedMs ?? 0),
        previewOf(body.preview),
      )
      return false
    case 'thinking':
      handlers.onThinking?.(asText(body.text))
      return false
    case 'token':
      handlers.onToken?.(asText(body.text))
      return false
    case 'interrupt':
      handlers.onInterrupt?.(
        Array.isArray(body.items) ? (body.items as unknown[]) : [],
      )
      return false
    case 'result':
      handlers.onResult?.(body.payload, asText(body.answer))
      return false
    case 'done':
      handlers.onDone?.({
        runId: (body.runId as number | null) ?? null,
        status: asText(body.status) || 'SUCCESS',
        elapsedMs: Number(body.elapsedMs ?? 0),
        steps: Number(body.steps ?? 0),
        tokenIn: Number(body.tokenIn ?? 0),
        tokenOut: Number(body.tokenOut ?? 0),
      })
      return true
    case 'error':
      handlers.onError?.({
        code: Number(body.code ?? -1),
        message: asText(body.message) || 'Agent 运行失败',
      })
      return true
    default:
      return false
  }
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

/**
 * 流式运行一个 Agent。
 *
 * - 正常结束：`onDone` 调用一次，Promise resolve；
 * - 后端业务错误：`onError` 调用一次，Promise **仍然** resolve（错误是业务结果）；
 * - 鉴权 / 网关失败（流还没开始）：抛 `ApiError`；
 * - 用户中断：静默返回。
 */
export async function runAgentStream(
  code: string,
  options: RunAgentOptions,
  handlers: AgentStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  }
  const token = getAccessToken()
  if (token) headers.Authorization = `Bearer ${token}`

  const body: Record<string, unknown> = {}
  if (options.text) body.text = options.text
  if (options.params) body.params = options.params
  if (options.thread) body.thread = options.thread

  let response: Response
  try {
    response = await fetch(`${API_BASE}/agents/${code}/run`, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if (isAbort(error)) return
    throw new ApiError(-1, '无法连接 Agent 服务，请检查网络后重试', null, true)
  }

  if (!response.ok || !response.body) {
    // 权限 / 限流 / 未配置这类错误会在流开始前返回整包信封
    const text = await response.text().catch(() => '')
    let errCode = response.status
    let message = `Agent 运行失败（HTTP ${response.status}）`
    try {
      const envelope = JSON.parse(text) as { code?: number; message?: string }
      if (typeof envelope.code === 'number') errCode = envelope.code
      if (envelope.message) message = envelope.message
    } catch {
      /* 非 JSON：保留 HTTP 文案 */
    }
    throw new ApiError(errCode, message, text.slice(0, 200))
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
    throw new ApiError(-1, 'Agent 流式连接中断，可重试或改用同步运行', null, true)
  } finally {
    reader.releaseLock()
  }
}
