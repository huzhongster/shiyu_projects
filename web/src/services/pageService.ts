import type { PageQuery, PageResult } from '@/types/ui'
import { mockPage } from './mockClient'
import { requirePageMeta } from './pageMeta'
import { adapterOf } from './resourceAdapters'
import type { PageDataService } from './registry'

/**
 * 为任意页面生成数据服务：`source: { key: 'page:WO-05' }`
 * 服务层统一叠加 `mockClient.mockPage`，因此 `DevMockControls` 的
 * 正常/空数据/异常三种场景对 88 页全部生效。
 */
export function createPageService(pageId: string): PageDataService {
  const meta = requirePageMeta(pageId)
  return async (query: PageQuery): Promise<PageResult<Record<string, unknown>>> => {
    const adapter = adapterOf(meta.resource, meta.label)
    const { rows } = await adapter.search(query)
    return mockPage(rows, query)
  }
}
