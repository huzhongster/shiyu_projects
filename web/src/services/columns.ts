import { reactive } from 'vue'
import type { TableColumn } from '@/types/ui'
import { termText } from '@/composables/useTerm'

/**
 * 列配置 / 行高（对应 ui-spec A05、A23、A39 与 backend/docs/02 的
 * `GET|PUT /config/views/{listKey}`）。
 *
 * 关键点：`schemaFactory` 把 `schema.table.columns` 指向本模块返回的
 * **响应式数组**，列配置面板只需原地 splice，`SchemaPage` 无需任何改动
 * 即可重新渲染表头与单元格。
 */

export type RowDensity = 'compact' | 'standard' | 'loose'

export const DENSITY_OPTIONS: Array<{ label: string; value: RowDensity; height: number }> = [
  { label: '紧凑', value: 'compact', height: 40 },
  { label: '标准', value: 'standard', height: 52 },
  { label: '宽松', value: 'loose', height: 64 },
]

const DENSITY_VAR: Record<RowDensity, string> = {
  compact: 'var(--row-h-sm)',
  standard: 'var(--row-h)',
  loose: 'var(--row-h-lg)',
}

export interface ColumnOption {
  key: string
  title: string
  /** 序号 / 操作列固定展示，不可取消 */
  locked: boolean
  visible: boolean
}

interface ColumnState {
  master: TableColumn[]
  live: TableColumn[]
  hidden: Set<string>
}

const states = new Map<string, ColumnState>()

function storageKey(pageId: string): string {
  return `ui.columns.${pageId}`
}

function readHidden(pageId: string): string[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(storageKey(pageId))
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.filter((key): key is string => typeof key === 'string') : []
  } catch {
    return []
  }
}

function persistHidden(pageId: string, hidden: Set<string>): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(storageKey(pageId), JSON.stringify([...hidden]))
}

function isLocked(column: TableColumn): boolean {
  return column.type === 'actions'
}

function sync(state: ColumnState): void {
  const visible = state.master.filter((column) => isLocked(column) || !state.hidden.has(column.key))
  state.live.splice(0, state.live.length, ...visible)
}

/**
 * 把术语别名注入列标题。用 getter 而不是一次性求值，因为字典是异步拉取的。
 */
function withTermTitle(column: TableColumn, termKeys?: Record<string, string>): TableColumn {
  const copy: TableColumn = { ...column }
  const dictKey = termKeys?.[column.key]
  if (!dictKey) return copy
  const fallback = column.title
  Object.defineProperty(copy, 'title', {
    enumerable: true,
    configurable: true,
    get: () => termText(dictKey, fallback),
  })
  return copy
}

/**
 * 取得（并注册）页面的列数组。返回的数组**引用稳定**，
 * `schemaFactory` 直接把它挂到 `schema.table.columns` 上。
 *
 * `termKeys` 把列 key 映射到术语字典键（`"work_order.code"`），命中后
 * `title` 变成 **响应式 getter**：字典未到达时回落默认中文，到达后表头自动重渲染。
 * 未传 `termKeys` 的页面（大多数）完全不翻译，保证零回归。
 */
export function registerColumns(
  pageId: string,
  defaults: TableColumn[],
  termKeys?: Record<string, string>,
): TableColumn[] {
  let state = states.get(pageId)
  if (!state) {
    state = {
      master: defaults.map((column) => withTermTitle(column, termKeys)),
      live: reactive<TableColumn[]>([]),
      hidden: new Set(readHidden(pageId)),
    }
    states.set(pageId, state)
  }
  sync(state)
  return state.live
}

export function columnOptionsOf(pageId: string): ColumnOption[] {
  const state = states.get(pageId)
  if (!state) return []
  return state.master.map((column) => ({
    key: column.key,
    title: column.title,
    locked: isLocked(column),
    visible: isLocked(column) || !state.hidden.has(column.key),
  }))
}

export function applyColumnVisibility(pageId: string, hiddenKeys: string[]): void {
  const state = states.get(pageId)
  if (!state) return
  const next = new Set(hiddenKeys.filter((key) => !state.master.some((column) => column.key === key && isLocked(column))))
  state.hidden = next
  persistHidden(pageId, next)
  sync(state)
}

export function hiddenColumnsOf(pageId: string): string[] {
  const state = states.get(pageId)
  return state ? [...state.hidden] : readHidden(pageId)
}

export function allColumnsOf(pageId: string): TableColumn[] {
  return states.get(pageId)?.master ?? []
}

export function visibleColumnsOf(pageId: string): TableColumn[] {
  return states.get(pageId)?.live ?? []
}

/* ------------------------------- 行高 -------------------------------- */

const DENSITY_KEY = 'ui.table.density'

export function currentDensity(): RowDensity {
  if (typeof window === 'undefined') return 'standard'
  const stored = window.localStorage.getItem(DENSITY_KEY)
  return stored === 'compact' || stored === 'loose' || stored === 'standard' ? stored : 'standard'
}

export function setDensity(density: RowDensity): void {
  if (typeof document !== 'undefined') {
    document.documentElement.style.setProperty('--row-h', DENSITY_VAR[density])
    document.documentElement.dataset.density = density
  }
  if (typeof window !== 'undefined') window.localStorage.setItem(DENSITY_KEY, density)
}

export function initDensity(): void {
  setDensity(currentDensity())
}
