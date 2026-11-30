import axios, { type AxiosInstance, type AxiosResponse } from 'axios'
import { i18n } from '@/i18n'
import { API_BASE } from '@/config/env'

/**
 * 统一 HTTP 客户端。
 *
 * 长城后端**没有鉴权**（64 个 operation 里不存在 `/auth/*`、`/api/menus`、
 * `/api/users`），因此这里不注入 `Authorization`、不做 token 续期、没有 401 跳登录。
 *
 * ⚠️ 后端 CORS 配置为 `allow_origins="*"` + `allow_credentials=True`，这是浏览器的
 * 非法组合（带凭证的通配符源会被直接拒绝）。所以必须 `withCredentials: false`，
 * 且不能带任何 Cookie / Authorization 头。
 */
export const service: AxiosInstance = axios.create({
  baseURL: API_BASE,
  timeout: 30000,
  withCredentials: false,
})

const t = (key: string, params?: Record<string, unknown>) => i18n.global.t(key, params || {})

/** 归一化后的后端错误。 */
export interface ApiError extends Error {
  status?: number
  /** 后端返回的错误码（`{error: "..."}` 风格）或 HTTP 状态文案。 */
  code?: string
  /** 已翻译好、可直接展示给用户的文案。 */
  msg: string
  url?: string
  /** 原始响应体，便于页面按业务字段做二次判断。 */
  body?: any
}

/**
 * 从后端错误响应体中提取可读文案。
 *
 * 后端有 4 种互不兼容的错误体，全部在这里收敛：
 *   1. `{"detail": "字符串"}`          —— usage / ai-efficiency / conversations / portal
 *   2. `{"detail": [{"msg": "..."}]}`  —— FastAPI 422 参数校验
 *   3. `{"error": "...", "message": "..."}` —— ts / quality / chat 500
 *   4. `{"success": false, "error": "...", "detail": "...", "path": "..."}` —— 全局兜底
 */
const extractDetail = (body: any): string => {
  if (!body) return ''

  // 形态 4 / 形态 3：优先取 message，其次 error
  if (typeof body === 'object' && !Array.isArray(body)) {
    if (typeof body.message === 'string' && body.message.trim()) return body.message
    if (typeof body.error === 'string' && body.error.trim()) return body.error
  }

  const detail = body?.detail

  // 形态 2：FastAPI 校验错误数组
  if (Array.isArray(detail)) {
    return detail
      .map((item: any) => (typeof item === 'string' ? item : item?.msg))
      .filter(Boolean)
      .join('；')
  }

  // 形态 1：裸字符串 detail
  if (typeof detail === 'string' && detail.trim()) return detail

  // 兜底：detail 是对象
  if (detail && typeof detail === 'object') {
    return detail.message || detail.error || JSON.stringify(detail)
  }

  return ''
}

const statusMessage = (status?: number, url?: string): string => {
  switch (status) {
    case 400:
      return t('error.request_params')
    case 403:
      return t('error.forbidden')
    case 404:
      return t('error.request_url', { url })
    case 422:
      return t('error.request_params')
    case 500:
    case 502:
    case 503:
    case 504:
      return t('error.server_error')
    default:
      return t('error.unknown')
  }
}

// 响应统一返回 data（单层解包），业务壳由 `utils/payload.ts` 处理。
service.interceptors.response.use(
  (response: AxiosResponse) => response.data,
  (error) => {
    const status: number | undefined = error.response?.status
    const url: string = error.config?.url || ''
    const body = error.response?.data

    const detail = extractDetail(body)
    const fallback = statusMessage(status, url)
    const message = detail || fallback

    const apiError = error as ApiError
    apiError.status = status
    apiError.code = typeof body?.error === 'string' ? body.error : undefined
    apiError.msg = message
    apiError.url = url
    apiError.body = body

    // 不弹全局 toast：各页面自行决定用 ElMessage 还是内联错误块展示。
    console.error(`[api] ${status ?? 'NETWORK'} ${url} — ${message}`)

    return Promise.reject(apiError)
  },
)

export default service
