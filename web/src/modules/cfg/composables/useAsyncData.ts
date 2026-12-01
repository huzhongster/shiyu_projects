/**
 * 通用异步数据加载：竞态保护 + loading / error 状态。
 *
 * 页面刷新（切实体、改筛选、保存成功）统一调用 `reload()`。
 */
import { ref } from 'vue'
import type { Ref } from 'vue'

import { ApiError } from '@/services/http'

export interface AsyncData<T> {
  data: Ref<T>
  loading: Ref<boolean>
  error: Ref<string>
  reload: () => Promise<void>
}

export function useAsyncData<T>(loader: () => Promise<T>, initial: T): AsyncData<T> {
  const data = ref(initial) as Ref<T>
  const loading = ref(false)
  const error = ref('')
  let seq = 0

  async function reload(): Promise<void> {
    const current = ++seq
    loading.value = true
    error.value = ''
    try {
      const value = await loader()
      if (current !== seq) return
      data.value = value
    } catch (err) {
      if (current !== seq) return
      error.value = errorMessage(err)
    } finally {
      if (current === seq) loading.value = false
    }
  }

  return { data, loading, error, reload }
}

/** 把任意异常转成可展示的中文文案。 */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message
  if (err instanceof Error) return err.message
  return '操作失败，请稍后重试'
}
