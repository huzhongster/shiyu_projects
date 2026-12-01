/**
 * AI 语音报工/报异常 API 客户端（AI-011~023）。
 *
 * 解析结果 `slots` 使用数值字段（后端 Decimal 已转 float），确认后返回真实
 * 报工单 `report`（工单报工域 `WorkReportService.create` 的详情）。
 *
 * 两条硬约束：
 * 1) 音频**默认不上传留痕**（`keepAudio` 默认关闭），前端也不读回音频地址；
 * 2) ASR 任何可降级失败都返回 `degraded=true` + `fallback`，前端切手输，
 *    「返工 N 个 / 不良 N 个」这类歧义由后端大模型判定，前端只展示结果。
 */

import { API_BASE, ApiError, getAccessToken, http, type ApiEnvelope } from './http'

/** 语音模式：报工 / 报异常。 */
export type VoiceMode = 'REPORT' | 'ANOMALY'

export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface Option {
  value: string
  label: string
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

/* ------------------------------------------------------------------ 类型 */
export interface VoiceMeta {
  enabled: boolean
  asrProvider: string
  asrConfigured?: boolean
  /** 可用 ASR 通道（后端下发，配置页下拉直接用它，避免手写错名字）。 */
  asrProviders?: Array<{ value: string; label: string }>
  confirmRequired: boolean
  maxRounds: number
  degradeAfterFailures: number
  overQtyRatio: number
  modes?: string[]
  modeLabels?: Record<string, string>
  anomalyEnabled?: boolean
  llmIntentEnabled?: boolean
  /** 音频留痕开关，默认 false（隐私优先：录音只用于当次识别）。 */
  keepAudio?: boolean
  statusLabels: Record<string, string>
  statusTones: Record<string, string>
  examples: string[]
  anomalyExamples?: string[]
  slots: Array<{ key: string; label: string; required: boolean }>
}

/** 语义理解层（大模型 / 正则兜底）产出的意图。 */
export interface VoiceIntent {
  mode?: string
  woNo?: string | null
  processName?: string | null
  goodQty?: number | null
  defectQty?: number | null
  /** 「返工 2 个」的返工数量，**不计入**本次报工合格数。 */
  reworkQty?: number | null
  defectItems?: Array<{ defectItemId?: number; name?: string | null; qty?: number | null }>
  anomaly?: {
    category5m1e?: string | null
    symptom?: string | null
    keywords?: string[]
    level?: string | null
    isLineStop?: boolean | null
    affectsQty?: number | null
  }
  location?: Record<string, unknown>
  confidence?: number | null
  unknowns?: string[]
  [key: string]: unknown
}

/** ASR 识别结果（识别失败也走正常返回，只是 `degraded=true`）。 */
export interface VoiceTranscribeResult {
  mode: string
  text: string
  rawText: string
  provider: string
  degraded: boolean
  reason: string | null
  code: string | null
  fallback: string | null
  confidence: number | null
  durationMs: number | null
  /** 仅在「显式开启留痕 + 识别成功」时非空。 */
  audioKey: string | null
}

/** 语音报异常的判定结果（5M1E 归类由模型给，前端只展示）。 */
export interface VoiceAnomalyView {
  category5m1e: string
  categoryLabel?: string
  callType?: string
  callTypeLabel?: string
  symptom?: string | null
  keywords?: string[]
  level?: string | null
  isLineStop?: boolean | null
  affectsQty?: number | null
  [key: string]: unknown
}

export interface VoiceKnowledgeItem {
  id: number
  title?: string | null
  category?: string | null
  symptom?: string | null
  cause?: string | null
  solution?: string | null
  keywords?: string | null
  hitCount?: number
  [key: string]: unknown
}

export interface VoiceAssignee {
  userId?: number | null
  name?: string | null
  source?: string
  role?: string | null
  reason?: string
  [key: string]: unknown
}

export interface VoiceAnomalyParseResult {
  logId: number
  mode: string
  modeLabel: string
  intent: VoiceIntent
  intentSource: string
  rawText: string
  normalizedText?: string
  status: string
  statusLabel?: string
  statusTone?: string
  confidence: number
  degraded: boolean
  warnings: string[]
  questions: VoiceQuestion[]
  anomaly: VoiceAnomalyView
  knowledge: VoiceKnowledgeItem[]
  assignee: VoiceAssignee
  sop: Record<string, unknown> | null
  location: Record<string, unknown>
  fallback: string | null
  reporter: Record<string, unknown>
  confirmRequired: boolean
}

export interface VoiceAnomalyConfirmResult {
  logId: number
  status: string
  andonId: number | null
  andonNo?: string | null
  category5m1e: string
  assignee: { userId?: number | null; name?: string | null }
  andon: Record<string, unknown>
}

export interface VoiceKnowledgeResult {
  keywords: string[]
  category5m1e: string | null
  categoryLabel?: string
  items: VoiceKnowledgeItem[]
}

export interface VoiceSlot {
  woNo?: string
  taskId?: number
  woId?: number
  processName?: string
  seq?: number
  goodQty?: number | string
  defectQty?: number | string
  defectItems?: Array<Record<string, unknown>>
  scanCode?: string
  [key: string]: unknown
}

export interface VoiceQuestion {
  field: string
  question: string
  options: Array<Record<string, unknown> & { label?: string; value?: unknown }>
}

export interface VoiceTaskView {
  taskId: number
  woId: number
  woNo?: string
  processName?: string | null
  seq?: number | null
  status?: string
  remainingQty?: number | null
  [key: string]: unknown
}

export interface VoiceWoView {
  id: number
  woNo: string
  status: string
  productId?: number | null
  productName?: string | null
  planQty?: number
}

export interface VoiceParseResult {
  logId: number
  mode?: string
  modeLabel?: string
  intent?: VoiceIntent
  /** `LLM` = 大模型判定；`RULE` = 正则兜底（属正常兜底，不是通道降级）；`NONE`。 */
  intentSource?: string
  /** 返工判定视图：`qty` 为返工件数，不从合格数里扣。 */
  rework?: { qty: number; judged: boolean; orders: Array<Record<string, unknown>> } | null
  slots: VoiceSlot
  rawText: string
  normalizedText?: string
  status: string
  statusLabel?: string
  statusTone?: string
  confidence: number
  degraded: boolean
  filled: string[]
  warnings: string[]
  questions: VoiceQuestion[]
  wo: VoiceWoView | null
  task: VoiceTaskView | null
  woCandidates: Array<Record<string, unknown> & { id?: number; woNo?: string }>
  taskCandidates: Array<Record<string, unknown> & { taskId?: number }>
  fallback: string | null
  reporter: { id?: number; name?: string; proxy?: boolean; [key: string]: unknown }
  confirmRequired: boolean
}

export interface VoiceReport {
  id: number
  reportNo: string
  goodQty?: string | number
  defectQty?: string | number
  [key: string]: unknown
}

export interface VoiceConfirmResult {
  logId: number
  status: string
  reportId: number | null
  report: VoiceReport
  proxy: boolean
}

export interface VoiceLog {
  id: number
  rawText?: string | null
  normalizedText?: string | null
  status: string
  statusLabel?: string
  statusTone?: string
  confidence?: number | null
  degraded?: boolean
  proxyFlag?: boolean
  matchedWoId?: number | null
  matchedTaskId?: number | null
  reportId?: number | null
  reporterId?: number | null
  reporterName?: string | null
  source?: string | null
  durationMs?: number | null
  parseResult?: VoiceParseResult | null
  note?: string | null
  createdAt?: string | null
  [key: string]: unknown
}

export interface VoiceStats {
  from: string
  to: string
  total: number
  confirmed: number
  needInfo: number
  failed: number
  degraded: number
  confirmRate: number
  degradeRate: number
  avgConfidence: number | null
  reportCount: number
  byStatus: Record<string, number>
  byDay: Array<{ date: string; count: number }>
}

export interface VoiceConfig {
  enabled: boolean
  asrProvider: string
  asrEndpoint?: string
  confirmRequired: boolean
  maxRounds: number
  degradeAfterFailures: number
  overQtyRatio: number
  aliases: Record<string, string>
  note: string | null
}

/* ------------------------------------------------------------------ 接口 */

/**
 * 录音上传（multipart）。走裸 `fetch` 是因为 `http` 只发 JSON。
 * 后端单次录音上限 8MB，失败统一抛 `ApiError`（`code === -1` 视为连通性问题）。
 */
async function uploadAudio(file: Blob, fields: Record<string, string>): Promise<VoiceTranscribeResult> {
  const form = new FormData()
  const name = file instanceof File && file.name ? file.name : `voice-${Date.now()}.webm`
  form.append('file', file, name)
  Object.entries(fields).forEach(([key, value]) => {
    if (value) form.append(key, value)
  })
  const token = getAccessToken()
  const response = await fetch(`${API_BASE}/voice/transcribe`, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
  })
  const raw = await response.text()
  let envelope: ApiEnvelope<VoiceTranscribeResult> | null = null
  try {
    envelope = raw ? (JSON.parse(raw) as ApiEnvelope<VoiceTranscribeResult>) : null
  } catch {
    envelope = null
  }
  if (!envelope) {
    throw new ApiError(-1, `语音识别失败（HTTP ${response.status}）`, null, response.status >= 500)
  }
  if (envelope.code !== 0) {
    throw new ApiError(envelope.code, envelope.message || '语音识别失败', null)
  }
  return envelope.data as VoiceTranscribeResult
}

export const voiceApi = {
  meta: () => http.get<VoiceMeta>('/voice/meta'),

  /**
   * AI-011：录音 → 文字。识别不可用时不抛错，返回 `degraded=true` + `reason`，
   * 调用方切手输即可（语音是增强，不是唯一入口）。
   */
  transcribe: (
    file: Blob,
    options: {
      mode?: VoiceMode
      /** 浏览器 MediaRecorder 的容器格式，如 `webm` / `ogg` / `mp4`。 */
      format?: string
      sampleRate?: number
      durationMs?: number
      source?: string
    } = {},
  ) =>
    uploadAudio(file, {
      mode: options.mode ?? 'REPORT',
      format: options.format ?? '',
      sampleRate: String(options.sampleRate ?? 16000),
      durationMs: options.durationMs ? String(options.durationMs) : '',
      source: options.source ?? 'MOBILE',
    }),

  /** AI-011：语音/文本 → 报工草稿。`taskId`/`scanCode` 用于澄清轮次回填。 */
  parse: (body: {
    text?: string
    mode?: VoiceMode
    reporterId?: number
    taskId?: number
    woId?: number
    scanCode?: string
    audioKey?: string
    durationMs?: number
    source?: string
    roundNo?: number
  }) => http.post<VoiceParseResult>('/voice/parse', body),

  /** AI-021~023：语音/文本 → 报异常草稿（含 5M1E、责任人、知识推荐）。 */
  parseAnomaly: (body: {
    text: string
    mode?: VoiceMode
    reporterId?: number
    taskId?: number
    woId?: number
    processId?: number
    deviceId?: number
    teamId?: number
    scanCode?: string
    audioKey?: string
    durationMs?: number
    source?: string
    roundNo?: number
  }) => http.post<VoiceAnomalyParseResult>('/voice/parse', { mode: 'ANOMALY', ...body }),

  /** AI-016：确认落库为真实报工。超耗需 `force`；有不良需 `defectItemId`。 */
  confirm: (
    logId: number,
    body: {
      sopAcknowledged?: boolean
      taskId?: number
      force?: boolean
      defectItemId?: number
      goodQty?: number
      defectQty?: number
      note?: string
    } = {},
  ) => http.post<VoiceConfirmResult>(`/voice/logs/${logId}/confirm`, body),

  cancel: (logId: number, body: { note?: string } = {}) =>
    http.post<VoiceLog>(`/voice/logs/${logId}/cancel`, body),

  /** AI-023：确认语音报异常，落成正式安灯单（责任人按规则匹配）。 */
  anomalyConfirm: (
    logId: number,
    body: {
      category5m1e?: string
      type?: string
      symptom?: string
      level?: string
      title?: string
      isLineStop?: boolean
      affectQty?: number
      woId?: number
      taskId?: number
      processId?: number
      deviceId?: number
      teamId?: number
      workstation?: string
      assigneeId?: number
      assigneeName?: string
      note?: string
    } = {},
  ) => http.post<VoiceAnomalyConfirmResult>(`/voice/logs/${logId}/anomaly-confirm`, body),

  /** 报异常时边说话边出「历史上这毛病怎么修的」。 */
  knowledgeSuggest: (query: { keywords?: string; q?: string; category5m1e?: string; limit?: number } = {}) =>
    http.get<VoiceKnowledgeResult>('/voice/knowledge/suggest', { query: clean(query) }),

  logs: (query: PageQuery = {}) =>
    http.get<PageData<VoiceLog>>('/voice/logs', { query: clean(query) }),

  log: (logId: number) => http.get<VoiceLog>(`/voice/logs/${logId}`),

  stats: (query: PageQuery = {}) =>
    http.get<VoiceStats>('/voice/stats', { query: clean(query) }),

  config: () => http.get<VoiceConfig>('/voice/config'),

  saveConfig: (body: Partial<VoiceConfig>) => http.put<VoiceConfig>('/voice/config', body),
}
