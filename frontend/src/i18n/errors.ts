/**
 * API 错误 → 可读文案。
 *
 * 中文界面：403/404/409/422 优先显示后端返回的中文 message（业务细节更有价值）。
 * 英文界面：显示本地化通用文案，后端中文 message 作为补充附在后面；
 *         后端支持按 `Accept-Language` 返回后，可去掉补充部分。
 */
import type { TFunction } from 'i18next'
import { currentLocale, tGlobal } from './index'

interface ErrorLike {
  status?: number
  message?: string
}

const KEY_BY_STATUS: Record<number, string> = {
  0: 'errors.network',
  401: 'errors.unauthorized',
  403: 'errors.forbidden',
  404: 'errors.notFound',
  409: 'errors.conflict',
  422: 'errors.validation',
  429: 'errors.tooMany',
}

const DETAIL_STATUS = new Set([403, 404, 409, 422])
const CJK_RE = /[\u3400-\u9fff\uf900-\ufaff]/

function hasCJK(text: string): boolean {
  return CJK_RE.test(text)
}

export function errorKey(status: number): string {
  if (KEY_BY_STATUS[status]) return KEY_BY_STATUS[status]
  if (status >= 500) return 'errors.server'
  return 'errors.unknown'
}

/**
 * 组件外用（`ApiError.friendly` getter、toast 回调等）。
 * 组件内优先 `translateApiError(t, err)`，可随语言切换重渲染。
 */
export function apiErrorMessage(err: unknown, fallbackKey = 'errors.unknown'): string {
  const e = (err ?? {}) as ErrorLike
  const message = typeof e.message === 'string' ? e.message.trim() : ''
  const en = currentLocale() === 'en'
  if (typeof e.status !== 'number') {
    // 非 ApiError：业务代码 throw 的普通 Error；英文态绝不回显中文原文
    if (en && hasCJK(message)) return tGlobal(fallbackKey)
    return message || tGlobal(fallbackKey)
  }
  const status = e.status
  const generic = tGlobal(errorKey(status))
  if (!message) return generic
  if (!en) return DETAIL_STATUS.has(status) ? message : generic
  // 英文态：后端已按语言返回，可展示本地化详情；残留中文则回退通用英文
  if (DETAIL_STATUS.has(status) && !hasCJK(message)) return message
  return generic
}

function tr(t: TFunction, key: string): string {
  return (t as unknown as (k: string) => string)(key)
}

/** 组件内用：`t` 来自 `useTranslation()`，语言切换会重算。 */
export function translateApiError(t: TFunction, err: unknown, fallbackKey = 'errors.unknown'): string {
  const e = (err ?? {}) as ErrorLike
  const message = typeof e.message === 'string' ? e.message.trim() : ''
  const en = currentLocale() === 'en'
  if (typeof e.status !== 'number') {
    if (en && hasCJK(message)) return tr(t, fallbackKey)
    return message || tr(t, fallbackKey)
  }
  const status = e.status
  const generic = tr(t, errorKey(status))
  if (!message) return generic
  if (!en) return DETAIL_STATUS.has(status) ? message : generic
  if (DETAIL_STATUS.has(status) && !hasCJK(message)) return message
  return generic
}
