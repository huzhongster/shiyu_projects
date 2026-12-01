import type { PageQuery, PageResult } from '@/types/ui'
import {
  collectionOf,
  createRow,
  findRow,
  queryRows,
  removeRows,
  updateRow,
} from './mockDb'
import type { RowValues } from './mockDb'

/**
 * 资源适配器：把「动作要改写哪个集合」与「集合由谁提供」解耦。
 *
 * 默认实现走 `mockDb`；WO-01 的工单数据有独立的服务与富字段（泳道、延期标记等），
 * 由 `modules/wo/services/workOrderService.ts` 注册自定义适配器接管，
 * 从而保证「开始 / 复制 / 删除」对工单真实生效。
 */
export interface RemoveResult {
  success: string[]
  failed: Array<{ id: string; message: string }>
}

export interface ResourceAdapter {
  resource: string
  label: string
  search(query: PageQuery): Promise<PageResult<Record<string, unknown>>>
  /** 导出等场景需要完整命中集（不分页） */
  list(query: PageQuery): Record<string, unknown>[]
  find(id: string): Record<string, unknown> | undefined
  create(values: RowValues): Record<string, unknown>
  update(id: string, values: RowValues, expectedVersion?: number): Record<string, unknown>
  remove(ids: string[]): RemoveResult
}

const adapters = new Map<string, ResourceAdapter>()

export function registerAdapter(adapter: ResourceAdapter): void {
  adapters.set(adapter.resource, adapter)
}

export function createMockAdapter(resource: string, label: string): ResourceAdapter {
  return {
    resource,
    label,
    async search(query) {
      // 延迟 / 异常 / 空数据场景由页面服务层统一叠加，这里只做纯检索
      const rows = queryRows(resource, query, label) as Record<string, unknown>[]
      return { rows, total: rows.length }
    },
    list(query) {
      return queryRows(resource, query, label) as Record<string, unknown>[]
    },
    find(id) {
      return findRow(resource, id)
    },
    create(values) {
      return createRow(resource, values, label)
    },
    update(id, values, expectedVersion) {
      return updateRow(resource, id, values, expectedVersion === undefined ? {} : { expectedVersion })
    },
    remove(ids) {
      return removeRows(resource, ids)
    },
  }
}

export function adapterOf(resource: string, label?: string): ResourceAdapter {
  const existing = adapters.get(resource)
  if (existing) return existing
  const created = createMockAdapter(resource, label ?? resource)
  adapters.set(resource, created)
  return created
}

/** 仅供测试/重置使用 */
export function resetAdapters(): void {
  adapters.clear()
}

export { collectionOf }
