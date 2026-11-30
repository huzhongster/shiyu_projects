/**
 * 统一 HTTP 客户端（长城 `utils/request.ts` 的同形实现）。
 *
 * 长城那份基于 axios，华翔的依赖表里没有 axios（整套前端刻意做到零三方
 * 请求库），因此这里用原生 `fetch` 实现**同样的对外契约**：
 *
 *   service.get<T, D>(url, { params, responseType })  →  Promise<D>
 *   service.post / put / delete(…)                    →  Promise<D>
 *
 * 两点行为必须与 axios 版严格一致，否则照抄来的页面会静默空白：
 *
 * 1. **响应只做一层解包**：返回 `response.data` 本身，不包 `{ data, status }`。
 *    照抄的页面写的是 `const body = await service.get(...)`，再交给
 *    `unwrapData/unwrapList` 取业务壳；多包一层就会变成 `undefined`。
 * 2. **失败一律 reject 一个带 `msg` 的对象**：页面 `catch (e) { ElMessage.error(e.msg) }`。
 *    axios 的 `AxiosError` 没有 `msg`，长城在拦截器里补上了，这里同样补。
 *
 * 后端有 4 种互不兼容的错误体，都在 `extractDetail` 里收敛：
 *   1. `{"detail": "字符串"}`                       —— usage / ai-efficiency
 *   2. `{"detail": [{"msg": "..."}]}`               —— FastAPI 422
 *   3. `{"error": "...", "message": "..."}`         —— ts / quality / chat
 *   4. `{"code":40001,"error":{…},"message":"…"}`   —— 华翔信封
 */
import { i18n } from '@/i18n'
import { API_BASE } from '@/config/env'

/** 归一化后的后端错误。字段名与长城一致（`msg` 是展示文案）。 */
export interface ApiError extends Error {
  status?: number
  /** 后端错误码或 HTTP 状态文案。 */
  code?: string | number
  /** 已翻译好、可直接展示给用户的文案。 */
  msg: string
  url?: string
  /** 原始响应体，便于页面按业务字段做二次判断。 */
  body?: any
}

/** 单次请求的可选项，只保留照抄代码真正用到的字段。 */
export interface RequestConfig {
  params?: Record<string, any>
  headers?: Record<string, string>
  /** `blob` 时不解析 JSON，直接回 Blob（下载通道用）。 */
  responseType?: 'json' | 'blob' | 'text'
  timeout?: number
}

/** 后端没给 message 时的兜底文案：`t()` 缺词会原样返回 key，故显式给中文。 */
const tr = (key: string, fallback: string, params?: Record<string, unknown>) => {
  try {
    const text = i18n.global.t(key, params || {})
    return text && text !== key ? text : fallback
  } catch {
    return fallback
  }
}

const extractDetail = (body: any): string => {
  if (!body) return ''

  if (typeof body === 'object' && !Array.isArray(body)) {
    // 华翔信封：error 是对象时，真正的文案在 error.message
    const nested = body.error
    if (nested && typeof nested === 'object') {
      if (typeof nested.message === 'string' && nested.message.trim()) return nested.message
    }
    if (typeof body.message === 'string' && body.message.trim()) return body.message
    if (typeof nested === 'string' && nested.trim()) return nested
  }

  const detail = body?.detail
  if (Array.isArray(detail)) {
    return detail
      .map((item: any) => (typeof item === 'string' ? item : item?.msg))
      .filter(Boolean)
      .join('；')
  }
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    return detail.message || detail.error || JSON.stringify(detail)
  }
  return ''
}

const statusMessage = (status?: number, url = ''): string => {
  switch (status) {
    case 400:
      return tr('error.request_params', '请求参数有误')
    case 403:
      return tr('error.forbidden', '没有访问权限')
    case 404:
      return tr('error.request_url', `接口不存在：${url}`, { url })
    case 422:
      return tr('error.request_params', '请求参数有误')
    case 500:
    case 502:
    case 503:
    case 504:
      return tr('error.server_error', '服务端异常，请稍后重试')
    default:
      return tr('error.unknown', '请求失败')
  }
}

/** 把 `{a: 1, b: undefined, c: null}` 拼成查询串；null/undefined 不发。 */
const buildQuery = (params?: Record<string, any>): string => {
  if (!params) return ''
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null) search.append(key, String(item))
      }
    } else {
      search.append(key, String(value))
    }
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

const isPlainBody = (body: any) => (
  body !== null
  && typeof body === 'object'
  && !(body instanceof FormData)
  && !(body instanceof Blob)
  && !(body instanceof URLSearchParams)
)

/** 一次请求的完整执行流程；返回已解包的响应体。 */
const request = async (
  method: string,
  url: string,
  body?: any,
  config: RequestConfig = {},
): Promise<any> => {
  const fullUrl = `${API_BASE}${url}${buildQuery(config.params)}`
  const headers: Record<string, string> = { Accept: 'application/json', ...(config.headers || {}) }

  let payload: BodyInit | undefined
  if (body !== undefined && body !== null) {
    if (isPlainBody(body)) {
      headers['Content-Type'] = headers['Content-Type'] || 'application/json'
      payload = JSON.stringify(body)
    } else {
      payload = body as BodyInit
    }
  }

  // 超时用 AbortController 自己算：fetch 没有 timeout 选项。
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), config.timeout ?? 30000)

  let response: Response
  try {
    response = await fetch(fullUrl, {
      method,
      headers,
      body: payload,
      signal: controller.signal,
      credentials: 'omit',
    })
  } catch (error: any) {
    const aborted = error?.name === 'AbortError'
    const apiError = new Error(
      aborted ? tr('error.timeout', '请求超时') : tr('error.network', '网络异常，请检查后端是否启动'),
    ) as ApiError
    apiError.status = undefined
    apiError.url = url
    apiError.msg = apiError.message
    console.error(`[api] NETWORK ${method} ${url} — ${apiError.message}`)
    throw apiError
  } finally {
    clearTimeout(timer)
  }

  if (!response.ok) {
    let parsed: any = null
    const text = await response.text().catch(() => '')
    if (text) {
      try {
        parsed = JSON.parse(text)
      } catch {
        parsed = text
      }
    }
    const detail = extractDetail(parsed)
    const message = detail || statusMessage(response.status, url)
    const apiError = new Error(message) as ApiError
    apiError.status = response.status
    apiError.code = typeof parsed?.code === 'number' ? parsed.code : undefined
    apiError.msg = message
    apiError.url = url
    apiError.body = parsed
    console.error(`[api] ${response.status} ${method} ${url} — ${message}`)
    throw apiError
  }

  if (config.responseType === 'blob') return response.blob()
  if (config.responseType === 'text') return response.text()

  // 204 / 空体：返回 null，页面用 `?? {}` 兜底，不必区分。
  if (response.status === 204) return null
  const text = await response.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    // 后端偶尔会直接回一段纯文本（例如 `/health` 降级），原样返回。
    return text
  }
}

export const service = {
  get: <T = any, D = any>(url: string, config?: RequestConfig): Promise<D> => (
    request('GET', url, undefined, config) as Promise<D>
  ),
  post: <T = any, D = any>(url: string, body?: any, config?: RequestConfig): Promise<D> => (
    request('POST', url, body, config) as Promise<D>
  ),
  put: <T = any, D = any>(url: string, body?: any, config?: RequestConfig): Promise<D> => (
    request('PUT', url, body, config) as Promise<D>
  ),
  // PATCH 必须有：巡检计划改 cron / 阈值走 `PATCH /api/v1/inspect/plans/{id}`。
  // 少了这个键，调用方 `service.patch(...)` 直接 TypeError —— 请求根本发不出去，
  // 页面只能显示「保存失败」而拿不到后端的原因（2026-11 实际踩过）。
  patch: <T = any, D = any>(url: string, body?: any, config?: RequestConfig): Promise<D> => (
    request('PATCH', url, body, config) as Promise<D>
  ),
  delete: <T = any, D = any>(url: string, config?: RequestConfig): Promise<D> => (
    request('DELETE', url, undefined, config) as Promise<D>
  ),
}

export default service
