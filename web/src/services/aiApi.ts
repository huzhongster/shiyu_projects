/**
 * AI 原生能力 API：今日生产简报（P0）、图表拐点标注（P2）、待办台账（P3）。
 *
 * 设计原则见后端 `app/services/ai_briefing_service.py`：**大模型不做算术**。
 * 所有数字来自后端确定性聚合，前端只负责排版，不参与任何计算。
 *
 * 简报接口**不做 mock 兜底**：`degraded=true` 时后端已经用规则模板写好了
 * 一份可直接展示的文案，前端再塞假数据只会掩盖真实状态。真正需要兜底的
 * 只有「后端完全不可达」，此时由页面统一走 `offlineMode` 角标。
 */

import { http } from './http'

const AI_BASE = '/ai'
const HOME_BASE = '/reports/home'

/** 简报可能真的等一次大模型推理（后端无快照时 5~20s），不能用默认 8s。 */
const BRIEFING_TIMEOUT_MS = 60_000

export type AiLevel = 'high' | 'medium' | 'low'

export interface AiBriefingRisk {
  key: string
  label: string
  value: number | string | null
  unit?: string
  level: AiLevel
  reason: string
  /** 事实包自带深链；空串表示该风险没有对应页面。 */
  link: string
}

export interface AiBriefingAction {
  text: string
  /** 关联的事实包 key；空串表示「纯建议」，不可点。 */
  key: string
  link: string
}

export interface AiBriefingFact {
  key: string
  label: string
  value: number | string | null
  unit?: string
  level: AiLevel
  reason?: string
  link?: string
}

export interface AiBriefingStats {
  high: number
  medium: number
  low: number
  todoKinds: number
  todoTotal: number
  woRunning: number
}

export interface AiBriefing {
  date: string
  generatedAt: string
  headline: string
  narrative: string
  risks: AiBriefingRisk[]
  actions: AiBriefingAction[]
  stable: Array<Pick<AiBriefingFact, 'key' | 'label' | 'value' | 'unit' | 'link'>>
  stats: AiBriefingStats
  facts: AiBriefingFact[]
  /** true = 大模型不可用或输出不可用，内容来自规则模板。 */
  degraded: boolean
  degradeReason: string
  model: string
  elapsedMs: number
  factHash: string
  /** true = 事实未变化，直接复用当日快照。 */
  cached: boolean
}

export interface AiAvailability {
  available: boolean
  allowed: boolean
  model: string
  provider: string
  reasons: string[]
}

export type AnnotationKind = 'drop' | 'peak' | 'bounce'

export interface AnnotationAttribution {
  date: string
  topWorkOrders: Array<{
    woNo: string
    productName: string
    processName: string
    qty: number
    reports: number
  }>
}

export interface AnnotationPoint {
  index: number
  label: string
  value: number
  kind: AnnotationKind
  z: number
  pct: number
  /** 0~1 的醒目程度（不是概率），用于打点大小与配色。 */
  severity: number
  reason: string
  attribution?: AnnotationAttribution | null
}

export interface AnnotationResult {
  metric: string
  days?: number
  mean?: number
  points: AnnotationPoint[]
  note: string
}

export type TodoActionKey = 'ACK' | 'DISPATCH' | 'DONE' | 'IGNORE'

export interface TodoActionLog {
  id: number
  todoKey: string
  todoRef?: string | null
  action: TodoActionKey
  operatorId?: number | null
  operatorName?: string | null
  note?: string | null
  createdAt?: string | null
}

export const aiApi = {
  /** 今日简报。`refresh=1` 忽略快照强制重算（会真的调一次大模型）。 */
  briefing: (options: { refresh?: boolean } = {}): Promise<AiBriefing> =>
    http.get<AiBriefing>(`${AI_BASE}/briefing`, {
      query: { refresh: options.refresh ? 1 : undefined },
      // 大模型首答要 5~20 秒，默认 8 秒会直接 abort（页面只会看到「请求超时」）：
      // 生成结果会落快照，所以超时后重试基本是秒回，但首屏不能因此空白。
      timeoutMs: BRIEFING_TIMEOUT_MS,
    }),

  /** 强制重算（POST，语义上区别于带 refresh 参数的 GET）。 */
  refreshBriefing: (): Promise<AiBriefing> =>
    http.post<AiBriefing>(`${AI_BASE}/briefing/refresh`, undefined, {
      timeoutMs: BRIEFING_TIMEOUT_MS,
    }),

  /** 首屏探一次，决定文案走「AI 解读」还是「规则摘要」。 */
  availability: (): Promise<AiAvailability> =>
    http.get<AiAvailability>(`${AI_BASE}/briefing/availability`),

  /**
   * 图表拐点标注。前端已有数据时传 `categories` + `series`，避免重复查库；
   * 都不传则后端按 `OUTPUT_STATS` 口径自己取 30 天良品序列。
   */
  annotate: (payload: {
    metric?: string
    days?: number
    categories?: string[]
    series?: Array<{ name: string; data: number[] }>
  } = {}): Promise<AnnotationResult> =>
    http.post<AnnotationResult>(`${AI_BASE}/annotations`, payload),

  /** 待办处置台账（P3 待办中心「台账」页签）。列表键是 `items`。 */
  todoLogs: (options: { todoKey?: string; limit?: number } = {}): Promise<{
    items: TodoActionLog[]
    total: number
  }> =>
    http.get(`${HOME_BASE}/todo-logs`, {
      query: { todoKey: options.todoKey, limit: options.limit },
    }),

  /** 记一次待办处置（已阅 / 派单 / 办结 / 忽略）。返回体只有 id + 回显。 */
  recordTodoAction: (payload: {
    todoKey: string
    action: TodoActionKey
    todoRef?: string
    note?: string
  }): Promise<{ id: number; todoKey: string; action: TodoActionKey }> =>
    http.post(`${HOME_BASE}/todo-actions`, payload),
}

export default aiApi
