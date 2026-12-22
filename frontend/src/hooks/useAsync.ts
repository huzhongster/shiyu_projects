import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { translateApiError } from '../i18n/errors'

interface AsyncState<T> {
  data: T | null
  loading: boolean
  error: string | null
  reload: () => void
}

/** Minimal data-fetching hook: runs `fn` on mount / when `deps` change. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = []): AsyncState<T> {
  const { t, i18n } = useTranslation()
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  // 存原始异常而不是成品文案：语言切换时错误提示也能跟着变
  const [rawError, setRawError] = useState<unknown>(null)
  const [nonce, setNonce] = useState(0)
  const alive = useRef(true)
  const fnRef = useRef(fn)
  fnRef.current = fn

  const error = useMemo(
    () => (rawError ? translateApiError(t, rawError, 'errors.loadFailed') : null),
    [rawError, t, i18n.language],
  )

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setRawError(null)
    fnRef
      .current()
      .then((res) => {
        if (!cancelled && alive.current) setData(res)
      })
      .catch((e: unknown) => {
        if (cancelled || !alive.current) return
        setRawError(e)
      })
      .finally(() => {
        if (!cancelled && alive.current) setLoading(false)
      })
    return () => {
      cancelled = true
    }
    // 语言变化时重新请求：后端按 X-Locale / Accept-Language 返回本地化数据
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce, i18n.language])

  const reload = useCallback(() => setNonce((n) => n + 1), [])
  return { data, loading, error, reload }
}

/** Debounces a rapidly-changing value (used for search inputs). */
export function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms)
    return () => window.clearTimeout(t)
  }, [value, ms])
  return v
}
