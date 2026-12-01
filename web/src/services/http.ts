/**
 * 轻量 HTTP 客户端：统一信封解析 + Bearer 认证 + 超时 + 401 自动重登。
 *
 * 后端所有 `/api/v1` 接口都返回 `{ code, message, data, traceId }`，
 * `code === 0` 表示成功，其余为业务错误（`message` 已是可直接展示的中文文案，
 * 明细在 `data.detail`）。
 */

import { markExpired } from '@/stores/account'

const DEFAULT_BASE = '/api/v1'

function resolveBase(): string {
  const raw = import.meta.env.VITE_API_BASE
  const value = typeof raw === 'string' && raw.trim() ? raw.trim() : DEFAULT_BASE
  return value.replace(/\/+$/, '')
}

export const API_BASE = resolveBase()

const TOKEN_KEY = 'cfg.auth.token'

export interface ApiEnvelope<T> {
  code: number
  message?: string
  data?: T
  traceId?: string
}

/** 统一的接口异常：`code` 为后端业务码，`-1` 表示网络/超时。 */
export class ApiError extends Error {
  readonly code: number
  readonly detail: unknown
  /** 响应没有标准信封（网关/代理报错、后端进程不在），视为连通性问题。 */
  readonly transport: boolean

  constructor(code: number, message: string, detail: unknown = null, transport = false) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.detail = detail
    this.transport = transport
  }
}

/** 网络不可达 / 超时 / 网关 5xx（可用于触发离线降级）。 */
export function isConnectivityError(error: unknown): boolean {
  return error instanceof ApiError && (error.code === -1 || error.transport)
}

let cachedToken: string | null = null
let tokenLoaded = false

function readToken(): void {
  if (tokenLoaded) return
  tokenLoaded = true
  try {
    cachedToken = window.sessionStorage.getItem(TOKEN_KEY)
  } catch {
    cachedToken = null
  }
}

export function getAccessToken(): string | null {
  readToken()
  return cachedToken
}

export function setAccessToken(token: string | null): void {
  tokenLoaded = true
  cachedToken = token
  try {
    if (token) window.sessionStorage.setItem(TOKEN_KEY, token)
    else window.sessionStorage.removeItem(TOKEN_KEY)
  } catch {
    /* 隐私模式下 sessionStorage 不可用，忽略 */
  }
}

type ReauthHook = () => Promise<boolean>

let reauthHook: ReauthHook | null = null
/** 由 `services/auth.ts` 注入，避免 http ↔ auth 循环依赖。 */
export function setReauthHook(hook: ReauthHook | null): void {
  reauthHook = hook
}

type BootstrapHook = () => Promise<void>

let bootstrapHook: BootstrapHook | null = null

/** 首次请求前自动登录（同样由 `services/auth.ts` 注入）。 */
export function setAuthBootstrap(hook: BootstrapHook | null): void {
  bootstrapHook = hook
}

/* ------------------------------------------------------------------ *
 * 登录就绪订阅
 *
 * 有些**启动即预热**的全局数据（术语字典）会在拿到令牌之前发起请求，
 * 拿到 401 后如果不重试，整个会话里别名都会静默失效。
 * 这里在「首次自动登录成功」与「重新登录成功」之后统一广播一次，
 * 订阅方自行决定要不要补拉。
 * ------------------------------------------------------------------ */
const authReadyHooks = new Set<() => void>()

/** 订阅登录就绪事件，返回取消订阅函数。 */
export function onAuthReady(hook: () => void): () => void {
  authReadyHooks.add(hook)
  return () => authReadyHooks.delete(hook)
}

function emitAuthReady(): void {
  for (const hook of [...authReadyHooks]) {
    try {
      hook()
    } catch {
      /* 订阅方异常不得影响主流程 */
    }
  }
}

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'DELETE'

export interface RequestOptions {
  query?: Record<string, unknown>
  body?: unknown
  timeoutMs?: number
  /** 内部使用：重登后重试时置 false，避免死循环 */
  retryOnAuth?: boolean
}

const AUTH_CODES = new Set([40101, 40102, 40103])

/** 账号有效期已过（后端 ``40201``）：不是鉴权失效，不重登，只广播横幅。 */
export const ACCOUNT_EXPIRED_CODE = 40201

function buildQuery(query?: Record<string, unknown>): string {
  if (!query) return ''
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    params.append(key, String(value))
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

async function send(url: string, method: HttpMethod, options: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options.body !== undefined) headers['Content-Type'] = 'application/json'
  const token = getAccessToken()
  if (token) headers.Authorization = `Bearer ${token}`

  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), options.timeoutMs ?? 8000)
  try {
    return await fetch(url, {
      method,
      headers,
      signal: controller.signal,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    })
  } catch (error) {
    const aborted = error instanceof DOMException && error.name === 'AbortError'
    throw new ApiError(-1, aborted ? '接口请求超时，请稍后重试' : '无法连接后端服务', null)
  } finally {
    window.clearTimeout(timer)
  }
}

export async function request<T>(method: HttpMethod, path: string, options: RequestOptions = {}): Promise<T> {
  // 首次业务请求前确保拿到令牌（登录请求本身 retryOnAuth=false，不会递归）
  if (options.retryOnAuth !== false && !getAccessToken() && bootstrapHook) {
    try {
      await bootstrapHook()
      emitAuthReady()
    } catch {
      /* 登录失败时不阻断，交给接口本身报 401 / 走离线兜底 */
    }
  }
  const url = `${API_BASE}${path}${buildQuery(options.query)}`
  const response = await send(url, method, options)

  const text = await response.text()
  let envelope: ApiEnvelope<T> | null = null
  if (text) {
    try {
      envelope = JSON.parse(text) as ApiEnvelope<T>
    } catch {
      throw new ApiError(response.status, `响应格式错误（HTTP ${response.status}）`,
        text.slice(0, 200), true)
    }
  }

  const code = typeof envelope?.code === 'number' ? envelope.code : response.status
  const authFailed = response.status === 401 || AUTH_CODES.has(code)
  if (authFailed && options.retryOnAuth !== false && reauthHook) {
    setAccessToken(null)
    const ok = await reauthHook()
    if (ok) {
      emitAuthReady()
      return request<T>(method, path, { ...options, retryOnAuth: false })
    }
  }

  if (code !== 0) {
    // 账号到期：业务接口被拦下，但令牌仍然有效（可进续费中心），
    // 因此不能当 401 处理，只把状态广播给外壳横幅。
    if (code === ACCOUNT_EXPIRED_CODE) markExpired(envelope?.data)
    // 没有信封 + 5xx：网关/代理层报错（后端进程不在），允许降级到演示数据
    const transport = envelope === null && response.status >= 500
    throw new ApiError(code, envelope?.message || `请求失败（${code}）`,
      envelope?.data ?? null, transport)
  }
  return (envelope?.data ?? null) as T
}

export const http = {
  get: <T>(path: string, options?: Omit<RequestOptions, 'body'>) => request<T>('GET', path, options),
  post: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'body'>) => request<T>('POST', path, { ...options, body }),
  put: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'body'>) => request<T>('PUT', path, { ...options, body }),
  delete: <T>(path: string, options?: Omit<RequestOptions, 'body'>) => request<T>('DELETE', path, options),
}
