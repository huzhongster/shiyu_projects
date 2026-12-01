/**
 * SYS-13 开放平台接口（IF-21 / IF-22）。
 *
 * 三块能力：
 * 1. **应用管理**：appKey + 密钥（HMAC 签名）/ 换令牌（Bearer），密钥密文永不回传，
 *    明文只在「创建」与「轮换」时返回一次，前端必须提示用户立即保存；
 * 2. **Webhook 订阅**：六类业务事件（订单确认 / 工单完工 / 质检不合格 / 库存预警 /
 *    交期延误 / 投诉受理），至少一次投递 + 指数退避 + 死信；
 * 3. **投递运维**：投递记录查询、人工重放、死信重排、手动触发一次扫描。
 *
 * 所有路径挂在 `/system/open-api` 下，要求站内登录 + `open_api:*` 权限。
 */
import { http } from './http'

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

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

/** 权限范围：`*` 表示全量。 */
export interface OpenScope {
  code: string
  name: string
}

/** 可订阅事件。 */
export interface OpenEvent {
  code: string
  name: string
}

export interface OpenSignatureHeader {
  [name: string]: string
}

export interface OpenMeta {
  enabled: boolean
  scopes: OpenScope[]
  events: OpenEvent[]
  tokenTtlSeconds: number
  clockSkewSeconds: number
  defaultRateLimitPerHour: number
  signature: string
  headers: OpenSignatureHeader
  webhook?: WebhookMeta
}

export interface WebhookRetry {
  max: number
  backoffSeconds: number[]
  timeoutSeconds: number
}

export interface WebhookMeta {
  events: OpenEvent[]
  signature: string
  headers: OpenSignatureHeader
  retry: WebhookRetry
  enabled: boolean
}

export interface OpenAppRow {
  id: number
  appKey: string
  appName: string
  /** 逗号分隔的权限范围原始串 */
  scopes?: string | null
  /** 解析后的范围数组（详情接口返回） */
  scopeList?: string[]
  status: string
  rateLimitPerHour?: number | null
  ipWhitelist?: string | null
  contact?: string | null
  note?: string | null
  secretHint?: string | null
  hasSecret?: boolean
  secretVersion?: number
  callCount?: number
  lastUsedAt?: string | null
  createdAt?: string | null
  /** 仅创建 / 轮换密钥时返回一次 */
  appSecret?: string
}

export interface OpenAppInput {
  appName?: string
  appKey?: string
  scopes?: string[]
  status?: string
  rateLimitPerHour?: number
  ipWhitelist?: string
  contact?: string
  note?: string
  rotateSecret?: boolean
}

export interface WebhookRow {
  id: number
  code: string
  name: string
  url: string
  events?: string[] | null
  headers?: Record<string, string> | null
  enabled?: number | boolean
  status?: string
  failStreak?: number
  secretHint?: string | null
  hasSecret?: boolean
  lastSuccessAt?: string | null
  lastFailureAt?: string | null
  note?: string | null
  createdAt?: string | null
}

export interface WebhookInput {
  code?: string
  name?: string
  url?: string
  secret?: string
  events?: string[]
  headers?: Record<string, string>
  enabled?: boolean
  note?: string
}

export interface DeliveryRow {
  id: number
  eventId: string
  endpointId?: number | null
  endpointUrl?: string | null
  eventType: string
  entity?: string | null
  entityId?: number | null
  status: string
  attempts: number
  lastStatusCode?: number | null
  lastError?: string | null
  durationMs?: number | null
  nextRetryAt?: string | null
  deliveredAt?: string | null
  replayOfId?: number | null
  payload?: Record<string, unknown> | null
  createdAt?: string | null
}

export interface WebhookStats {
  PENDING: number
  SUCCESS: number
  FAILED: number
  DEAD: number
  pending: number
  success: number
  failed: number
  dead: number
  total: number
  enabled: boolean
  events: OpenEvent[]
}

export interface TestSendResult {
  ok: boolean
  statusCode?: number | null
  error?: string | null
  durationMs?: number | null
  deliveryId?: number | null
  message?: string
}

export interface DispatchResult {
  dispatched?: number
  succeeded?: number
  failed?: number
  pending?: number
  [key: string]: unknown
}

export interface RetryDeadResult {
  requeued: number
}

const BASE = '/system/open-api'

export const openPlatformApi = {
  /** 能力声明：范围字典、事件字典、签名算法、请求头说明 */
  meta: () => http.get<OpenMeta>(`${BASE}/meta`),

  /** 投递统计（大写 + 小写键都返回，直接索引即可） */
  stats: () => http.get<WebhookStats>(`${BASE}/stats`),

  /* ------------------------------------------------------------ 应用 */
  apps: (query: PageQuery = {}) =>
    http.get<PageData<OpenAppRow>>(`${BASE}/apps`, { query: clean(query) }),
  app: (id: number) => http.get<OpenAppRow>(`${BASE}/apps/${id}`),
  createApp: (body: OpenAppInput) => http.post<OpenAppRow>(`${BASE}/apps`, body),
  updateApp: (id: number, body: OpenAppInput) =>
    http.put<OpenAppRow>(`${BASE}/apps/${id}`, body),
  deleteApp: (id: number) => http.delete<null>(`${BASE}/apps/${id}`),
  rotateSecret: (id: number) =>
    http.post<OpenAppRow>(`${BASE}/apps/${id}/rotate-secret`, {}),

  /* -------------------------------------------------------- Webhook */
  webhooks: (query: PageQuery = {}) =>
    http.get<PageData<WebhookRow>>(`${BASE}/webhooks`, { query: clean(query) }),
  webhook: (id: number) => http.get<WebhookRow>(`${BASE}/webhooks/${id}`),
  createWebhook: (body: WebhookInput) =>
    http.post<WebhookRow>(`${BASE}/webhooks`, body),
  updateWebhook: (id: number, body: WebhookInput) =>
    http.put<WebhookRow>(`${BASE}/webhooks/${id}`, body),
  deleteWebhook: (id: number) => http.delete<null>(`${BASE}/webhooks/${id}`),
  testWebhook: (id: number) =>
    http.post<TestSendResult>(`${BASE}/webhooks/${id}/test`, {}),

  /* ------------------------------------------------------- 投递记录 */
  deliveries: (query: PageQuery = {}) =>
    http.get<PageData<DeliveryRow>>(`${BASE}/deliveries`, {
      query: clean(query),
    }),
  replayDelivery: (id: number) =>
    http.post<DeliveryRow>(`${BASE}/deliveries/${id}/replay`, {}),
  retryDead: () => http.post<RetryDeadResult>(`${BASE}/deliveries/retry-dead`, {}),
  dispatch: (limit = 50) =>
    http.post<DispatchResult>(`${BASE}/deliveries/dispatch`, { limit }),
}

export default openPlatformApi
