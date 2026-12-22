/**
 * 类型化 API 客户端。
 * - Base URL 来自环境变量，绝不要硬编码
 * - 内存中持有 access token（不落 localStorage），刷新令牌由服务端保管
 * - 401 自动静默刷新并重试一次；4xx 不重试，5xx 最多退避重试 3 次
 * - 后端错误统一映射为当前界面语言的可读文案
 */
import { apiErrorMessage } from '../i18n/errors'
import { currentLocale, tGlobal } from '../i18n'

export interface ApiErrorBody {
  code: string
  message: string
  details?: unknown
}

export class ApiError extends Error {
  status: number
  code: string
  details?: unknown

  constructor(status: number, body: ApiErrorBody) {
    super(body.message || tGlobal('errors.unknown'))
    this.status = status
    this.code = body.code || `HTTP_${status}`
    this.details = body.details
  }

  /** 供 UI 直接展示的友好文案（按当前界面语言实时计算）。 */
  get friendly(): string {
    return apiErrorMessage(this)
  }
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')

// ---- 令牌持有（仅内存） ----
let accessToken: string | null = null
let refreshToken: string | null = null
let onUnauthorized: (() => void) | null = null

export function setTokens(access: string | null, refresh: string | null): void {
  accessToken = access
  refreshToken = refresh
}

export function getAccessToken(): string | null {
  return accessToken
}

export function getRefreshToken(): string | null {
  return refreshToken
}

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn
}

// ---- 刷新并发去重：同一时刻只发起一次刷新 ----
let refreshPromise: Promise<boolean> | null = null

async function performRefresh(): Promise<boolean> {
  if (!refreshToken) return false
  if (refreshPromise) return refreshPromise

  refreshPromise = (async () => {
    try {
      const res = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept-Language': currentLocale() === 'en' ? 'en' : 'zh-CN',
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
      })
      if (!res.ok) return false
      const data = await res.json()
      accessToken = data.access_token
      refreshToken = data.refresh_token
      return true
    } catch {
      return false
    } finally {
      refreshPromise = null
    }
  })()

  return refreshPromise
}

interface RequestOptions {
  method?: string
  body?: unknown
  /** 跳过自动刷新（登录/刷新接口自身使用） */
  skipAuthRetry?: boolean
  signal?: AbortSignal
  /** 表单上传时直接传 FormData */
  formData?: FormData
}

const RETRYABLE_STATUS = new Set([500, 502, 503, 504])
const MAX_RETRIES = 3

function delay(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms))
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal, formData } = options

  let attempt = 0
  // 401 静默刷新后仅重试一次，避免刷新失败时形成重试风暴
  let skipAuthRetry = options.skipAuthRetry ?? false
  // eslint-disable-next-line no-constant-condition
  while (true) {
    const headers: Record<string, string> = {}
    if (!formData && body !== undefined) headers['Content-Type'] = 'application/json'
    if (accessToken) headers['Authorization'] = `Bearer ${accessToken}`
    // 后端当前忽略这两个头；先带上，后端支持本地化文案后即可零改动生效
    headers['Accept-Language'] = currentLocale() === 'en' ? 'en' : 'zh-CN'
    headers['X-Locale'] = currentLocale()

    let res: Response
    try {
      res = await fetch(`${API_BASE}${path}`, {
        method,
        headers,
        body: formData ?? (body !== undefined ? JSON.stringify(body) : undefined),
        signal,
      })
    } catch (err) {
      // 网络层失败：非取消请求则提示离线
      if ((err as Error)?.name === 'AbortError') throw err
      throw new ApiError(0, { code: 'NETWORK_ERROR', message: tGlobal('errors.network') })
    }

    // ---- 401：静默刷新后重试一次 ----
    if (res.status === 401 && !skipAuthRetry) {
      const refreshed = await performRefresh()
      if (refreshed) {
        skipAuthRetry = true
        continue
      }
      onUnauthorized?.()
      throw new ApiError(401, await readError(res))
    }

    // ---- 5xx：指数退避重试 ----
    if (RETRYABLE_STATUS.has(res.status) && attempt < MAX_RETRIES && method === 'GET') {
      attempt += 1
      await delay(300 * 2 ** (attempt - 1))
      continue
    }

    if (!res.ok) {
      throw new ApiError(res.status, await readError(res))
    }

    if (res.status === 204) return undefined as T
    const text = await res.text()
    return (text ? JSON.parse(text) : undefined) as T
  }
}

async function readError(res: Response): Promise<ApiErrorBody> {
  try {
    const data = await res.json()
    if (data?.error) return data.error as ApiErrorBody
    if (data?.detail) {
      // FastAPI 422 的 detail 是对象数组，直接 String() 会变成 "[object Object]"
      const detail = data.detail
      const message = Array.isArray(detail)
        ? detail
            .map((item) =>
              typeof item === 'string'
                ? item
                : String((item as { msg?: string; loc?: unknown[] })?.msg ?? JSON.stringify(item)),
            )
            .join('; ')
        : typeof detail === 'string'
          ? detail
          : JSON.stringify(detail)
      return { code: `HTTP_${res.status}`, message }
    }
    return { code: `HTTP_${res.status}`, message: res.statusText || tGlobal('errors.unknown') }
  } catch {
    return { code: `HTTP_${res.status}`, message: res.statusText || tGlobal('errors.unknown') }
  }
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: 'POST', body }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PATCH', body }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, formData: FormData) =>
    request<T>(path, { method: 'POST', formData }),
}
