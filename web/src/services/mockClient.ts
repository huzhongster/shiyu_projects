import { useAppStore } from '@/app/store'
import type { PageQuery, PageResult } from '@/types/ui'

export function wait(delay: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, delay))
}

export async function mockPage<Row>(source: Row[], query: PageQuery): Promise<PageResult<Row>> {
  const store = useAppStore()
  if (store.mockDelay > 0) await wait(store.mockDelay)
  if (store.mockScenario === 'error') throw new Error('服务暂时不可用，请稍后重试')
  if (store.mockScenario === 'empty') return { rows: [], total: 0 }
  const start = (query.page - 1) * query.pageSize
  return {
    rows: source.slice(start, start + query.pageSize),
    total: source.length,
  }
}
