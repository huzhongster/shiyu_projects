import type { PageQuery } from '@/types/ui'

/**
 * 前端可变数据层（mock 阶段）。
 *
 * 所有写动作最终都落到这里，因此「删除后行消失」「开始后状态变更」
 * 「导入后行数 +N」都是真实数据效果，而不是 toast 假象。
 *
 * 切换真实后端时，只需把 `services/api.ts` 的 mock 实现替换为 `services/http.ts`，
 * 本文件即可整体删除——调用签名保持一致（见 backend/docs/07_前端适配层设计.md）。
 */

export interface DbRow extends Record<string, unknown> {
  id: string
  code: string
  name: string
  category: string
  owner: string
  status: string
  quantity: number
  amount: number
  createdAt: string
  updatedAt: string
  version: number
  isDeleted: boolean
}

export type RowValues = Record<string, unknown>

export const STATUS_POOL = ['草稿', '待处理', '执行中', '已完成', '已关闭'] as const
export const CATEGORY_POOL = ['生产', '库存', '质量', '配置', '人事'] as const
export const OWNER_POOL = ['张伟', '李娜', '王强', '刘敏', '陈静', '赵磊'] as const

/** 已锁定状态：不允许编辑/删除 */
export const LOCKED_STATUSES = ['已完成', '已结束', '已取消', '已关闭']

const collections = new Map<string, DbRow[]>()
let sequence = 0

/**
 * 会话级持久化：让「导入 / 删除 / 批量操作」在页面刷新后依然生效。
 * 只写 sessionStorage，不碰后端，也不会污染演示基线（关标签页即恢复）。
 */
const STORAGE_KEY = 'mock.db.v1'

function persist(): void {
  try {
    const dump: Record<string, DbRow[]> = {}
    collections.forEach((rows, resource) => {
      dump[resource] = rows
    })
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(dump))
  } catch {
    /* 隐私模式 / 容量不足时静默降级为纯内存 */
  }
}

function restore(): void {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const dump = JSON.parse(raw) as Record<string, DbRow[]>
    Object.entries(dump).forEach(([resource, rows]) => {
      if (!Array.isArray(rows)) return
      collections.set(resource, rows)
      rows.forEach((row) => {
        const tail = Number(String(row.id ?? '').split('-').pop())
        if (Number.isFinite(tail) && tail > sequence) sequence = tail
      })
    })
  } catch {
    /* 解析失败按空库处理 */
  }
}

restore()

function hash(text: string): number {
  let value = 0
  for (let index = 0; index < text.length; index += 1) {
    value = (value * 31 + text.charCodeAt(index)) % 100003
  }
  return value
}

export function nextId(resource: string): string {
  sequence += 1
  return `${resource.slice(0, 3).toLowerCase()}-${String(sequence).padStart(6, '0')}`
}

function seedRow(resource: string, label: string, index: number): DbRow {
  const seed = hash(resource)
  const day = String(1 + ((seed + index * 3) % 28)).padStart(2, '0')
  const tail = String(index + 1).padStart(4, '0')
  const status = STATUS_POOL[(seed + index) % STATUS_POOL.length] ?? '草稿'
  return {
    id: `${resource.slice(0, 3).toLowerCase()}-${String(seed % 900 + index).padStart(4, '0')}`,
    code: `${label.toUpperCase().replace(/[^A-Z]/g, '').slice(0, 2) || 'GEN'}${seed % 1000}${tail}`,
    name: `${label}${tail}`,
    category: CATEGORY_POOL[(seed + index) % CATEGORY_POOL.length] ?? '生产',
    owner: OWNER_POOL[(seed + index * 2) % OWNER_POOL.length] ?? '张伟',
    status,
    quantity: 10 + ((seed + index * 17) % 480),
    amount: 320 + ((seed + index * 91) % 42000),
    createdAt: `2026-10-${day} 09:${String((seed + index) % 60).padStart(2, '0')}`,
    updatedAt: `2026-10-${day} 17:${String((seed + index * 7) % 60).padStart(2, '0')}`,
    version: 1,
    isDeleted: false,
  }
}

/** 集合首次访问时播种；固定 24 行，保证分页、排序、筛选都有内容可看 */
export function collectionOf(resource: string, label = resource): DbRow[] {
  const existing = collections.get(resource)
  if (existing) return existing
  const rows = Array.from({ length: 24 }, (_, index) => seedRow(resource, label, index))
  collections.set(resource, rows)
  return rows
}

export function setCollection(resource: string, rows: DbRow[]): void {
  collections.set(resource, rows)
  persist()
}

function matchKeyword(row: DbRow, keyword: string): boolean {
  if (!keyword) return true
  const value = keyword.trim().toLowerCase()
  return [row.code, row.name, row.category, row.owner, row.status]
    .some((field) => String(field ?? '').toLowerCase().includes(value))
}

function inDateRange(row: DbRow, filters: Record<string, unknown>): boolean {
  const start = filters.createdAtStart ?? filters.date
  const end = filters.createdAtEnd
  const day = row.createdAt.slice(0, 10)
  if (typeof start === 'string' && start && day < start) return false
  if (typeof end === 'string' && end && day > end) return false
  return true
}

/** 纯内存检索：筛选 → 排序，不切片也不加延时（由 mockClient.mockPage 统一处理） */
export function queryRows(resource: string, query: PageQuery, label?: string): DbRow[] {
  const rows = collectionOf(resource, label)
  const keyword = String(query.filters.keyword ?? query.filters.code ?? '')
  const name = String(query.filters.name ?? query.filters.productName ?? '')
  const status = String(query.filters.status ?? '')
  const category = String(query.filters.category ?? '')
  const owner = String(query.filters.owner ?? '')
  const filtered = rows.filter((row) => {
    if (row.isDeleted) return false
    if (!matchKeyword(row, keyword)) return false
    if (name && !row.name.toLowerCase().includes(name.trim().toLowerCase())) return false
    if (status && row.status !== status) return false
    if (category && row.category !== category) return false
    if (owner && row.owner !== owner) return false
    return inDateRange(row, query.filters)
  })
  if (query.sort) {
    const { key, order } = query.sort
    const direction = order === 'asc' ? 1 : -1
    filtered.sort((left, right) => String(left[key] ?? '').localeCompare(String(right[key] ?? '')) * direction)
  }
  return filtered
}

export function findRow(resource: string, id: string): DbRow | undefined {
  return collectionOf(resource).find((row) => row.id === id && !row.isDeleted)
}

export interface WriteOptions {
  /** 乐观锁版本号；不一致时抛 409 语义错误 */
  expectedVersion?: number
}

function conflict(): never {
  // 与 backend/docs/00_架构与工程规范.md 的 40902 文案一致
  throw new Error('该记录已被他人修改，请刷新')
}

export function createRow(resource: string, values: RowValues, label?: string): DbRow {
  const rows = collectionOf(resource, label)
  const now = new Date()
  const stamp = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
  const base = seedRow(resource, label ?? resource, rows.length)
  const row: DbRow = {
    ...base,
    ...values,
    id: typeof values.id === 'string' && values.id ? values.id : nextId(resource),
    code: String(values.code ?? base.code),
    name: String(values.name ?? base.name),
    status: String(values.status ?? '草稿'),
    quantity: Number(values.quantity ?? base.quantity),
    amount: Number(values.amount ?? base.amount),
    createdAt: String(values.createdAt ?? stamp),
    updatedAt: stamp,
    version: 1,
    isDeleted: false,
  }
  rows.unshift(row)
  persist()
  return row
}

export function updateRow(resource: string, id: string, values: RowValues, options: WriteOptions = {}): DbRow {
  const row = findRow(resource, id)
  if (!row) throw new Error('该记录不存在或已被删除')
  if (options.expectedVersion !== undefined && row.version !== options.expectedVersion) conflict()
  Object.assign(row, values, { updatedAt: new Date().toISOString().slice(0, 16).replace('T', ' ') })
  row.version += 1
  persist()
  return row
}

/** 软删除：保留审计痕迹，列表查询自动过滤 */
export function removeRow(resource: string, id: string, options: WriteOptions = {}): void {
  const row = findRow(resource, id)
  if (!row) throw new Error('该记录不存在或已被删除')
  if (options.expectedVersion !== undefined && row.version !== options.expectedVersion) conflict()
  row.isDeleted = true
  row.version += 1
  persist()
}

export function removeRows(resource: string, ids: string[]): { success: string[]; failed: Array<{ id: string; message: string }> } {
  const success: string[] = []
  const failed: Array<{ id: string; message: string }> = []
  ids.forEach((id) => {
    try {
      removeRow(resource, id)
      success.push(id)
    } catch (error) {
      failed.push({ id, message: error instanceof Error ? error.message : '未知错误' })
    }
  })
  return { success, failed }
}

export function isLocked(row: Record<string, unknown>): boolean {
  return LOCKED_STATUSES.includes(String(row.status ?? ''))
}
