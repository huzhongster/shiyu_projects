import { onScopeDispose } from 'vue'
import type { ActionSchema } from '@/types/schema'
import type { PageQuery } from '@/types/ui'
import { useToast } from './useToast'

export interface ActionContext {
  pageId: string
  action: ActionSchema
  row?: Record<string, unknown>
  selectedRows: Record<string, unknown>[]
  query: PageQuery
  /** 表单区（`schema.sections`）当前值，键为 schema 字段 key。 */
  values: Record<string, unknown>
  /** 筛选区当前草稿值（未点“查询”前）。 */
  filters: Record<string, unknown>
  refresh: () => Promise<void>
  clearSelection: () => void
}

export type ActionHandler = (context: ActionContext) => void | Promise<void>

const handlers = new Map<string, ActionHandler>()

function handlerKey(pageId: string, actionId: string): string {
  return `${pageId}:${actionId}`
}

export function registerActionHandler(pageId: string, actionId: string, handler: ActionHandler): () => void {
  const key = handlerKey(pageId, actionId)
  handlers.set(key, handler)
  return () => {
    if (handlers.get(key) === handler) handlers.delete(key)
  }
}

/**
 * 注册「页面无关」的兜底动作，键就是裸 `actionId`。
 *
 * `execute()` 的第二级查找正是裸 id，所以 88 个由 `schemaFactory` 生成的
 * 页面共用同一套动作实现，无需为每个页面重复注册。
 * 页面级特化仍可用 `registerActionHandler(pageId, actionId, …)` 覆盖。
 */
export function registerFallbackActionHandler(actionId: string, handler: ActionHandler): () => void {
  handlers.set(actionId, handler)
  return () => {
    if (handlers.get(actionId) === handler) handlers.delete(actionId)
  }
}

export function useActionBus() {
  const toast = useToast()
  const disposers: Array<() => void> = []

  function register(pageId: string, actionId: string, handler: ActionHandler): void {
    disposers.push(registerActionHandler(pageId, actionId, handler))
  }

  async function execute(context: ActionContext): Promise<void> {
    const handler = handlers.get(handlerKey(context.pageId, context.action.id)) ?? handlers.get(context.action.id)
    if (!handler) {
      toast.warning(`操作「${context.action.label}」尚未注册`)
      return
    }
    try {
      await handler(context)
    } catch (error) {
      const message = error instanceof Error ? error.message : '服务暂时不可用，请稍后重试'
      toast.error(`${context.action.label}失败：${message}`)
    }
  }

  onScopeDispose(() => {
    disposers.forEach((dispose) => dispose())
  })

  return { register, execute }
}
