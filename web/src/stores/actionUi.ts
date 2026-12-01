import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

/**
 * 全局动作 UI 总线。
 *
 * services 层的动作处理器不持有任何组件，只能"请求"界面：
 * `useActionUiStore().open('columns', { pageId })`，
 * 由挂在 `App.vue` 的 `<ActionHost />` 统一渲染浮层 / 抽屉 / 弹窗。
 */

export type ActionPanelKind =
  | 'columns'
  | 'filterSchemes'
  | 'batchMenu'
  | 'batchResult'
  | 'importWizard'
  | 'exportDialog'
  | 'printTemplate'
  | 'scan'
  | 'record'
  | 'preview'

export interface BatchFailureRow {
  id: string
  code: string
  message: string
}

export interface ActionPanelPayload {
  pageId?: string
  title?: string
  resource?: string
  label?: string
  row?: Record<string, unknown>
  rows?: Record<string, unknown>[]
  columns?: Array<{ key: string; title: string }>
  mode?: 'create' | 'edit' | 'view'
  total?: number
  successCount?: number
  failures?: BatchFailureRow[]
  values?: Record<string, unknown>
  onSave?: (values: Record<string, string>) => Promise<void> | void
  [key: string]: unknown
}

export const useActionUiStore = defineStore('actionUi', () => {
  const kind = ref<ActionPanelKind | null>(null)
  const payload = ref<ActionPanelPayload>({})

  const open = computed(() => kind.value !== null)

  function show(next: ActionPanelKind, data: ActionPanelPayload = {}): void {
    payload.value = data
    kind.value = next
  }

  function close(): void {
    kind.value = null
    payload.value = {}
  }

  return { kind, payload, open, show, close }
})
