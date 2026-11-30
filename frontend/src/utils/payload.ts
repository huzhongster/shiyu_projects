/**
 * 后端响应体归一化。
 *
 * 长城后端由 8 个独立 Router 拼装，响应外壳**并不统一**，实测有 4 种列表键：
 *
 * | 前缀 | 列表键 |
 * |---|---|
 * | `/api/usage/*`、`/api/ai-efficiency/*`、`/conversations` | `data` |
 * | `/api/quality/specifications`、`/api/quality/spc/history` | `items` |
 * | `/api/ts/devices` | `devices` |
 * | `/api/ts/devices/{id}/points` | `points` |
 * | `/api/ts/devices/{id}/samples` | `samples` |
 * | `/api/chat/files` | `files` |
 * | `/conversations/{id}` | `data`（消息数组） |
 *
 * 分页字段也有两种：`total_pages`（usage / conversations / quality）与
 * `pages`（`/api/ai-efficiency/records`）。本模块把两者收敛成同一个结构。
 */

/** 后端可能出现的列表键，按尝试顺序排列。 */
const LIST_KEYS = [
  'data',
  'items',
  'devices',
  'points',
  'records',
  'files',
  'messages',
  'samples',
  'rows',
  'alarms',
  'snapshots',
  'history',
] as const

/** 统一的分页结构。 */
export interface PageResult<T> {
  items: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

type AnyRecord = Record<string, any>

const isRecord = (value: unknown): value is AnyRecord => (
  typeof value === 'object' && value !== null && !Array.isArray(value)
)

/**
 * 从响应体中取出数组。
 *
 * @param res      axios 已解包一次后的响应体
 * @param prefer   优先尝试的键（已知接口时显式指定，避免歧义）
 * @param fallback 都没命中时返回的值
 */
export function unwrapList<T = AnyRecord>(
  res: unknown,
  prefer?: string,
  fallback: T[] = [],
): T[] {
  if (Array.isArray(res)) return res as T[]
  if (!isRecord(res)) return fallback

  const keys = prefer ? [prefer, ...LIST_KEYS] : [...LIST_KEYS]
  for (const key of keys) {
    const value = res[key]
    if (Array.isArray(value)) return value as T[]
  }

  return fallback
}

/**
 * 从响应体中取出对象。
 *
 * 很多接口把业务数据放在 `data` 里（`{success, data: {...}}`），
 * 也有接口直接平铺在顶层（`{status, devices}`）。这里只在 `data`
 * 确实是对象时下钻一层，数组或标量保持原样。
 */
export function unwrapData<T = AnyRecord>(res: unknown, fallback: T = {} as T): T {
  if (!isRecord(res)) return fallback
  if (isRecord(res.data)) return res.data as T
  return res as T
}

/** 读取分页信息，兼容 `total_pages` 与 `pages`。 */
export function unwrapPage<T = AnyRecord>(res: unknown, prefer?: string): PageResult<T> {
  const items = unwrapList<T>(res, prefer)
  const body = isRecord(res) ? res : {}

  // `/api/ai-efficiency/records` 把分页信息放在 `data` 旁边，同时平铺了 `items` 与 `data`
  const meta = isRecord(body.data) ? body.data : body

  const total = Number(meta.total ?? items.length) || 0
  const pageSize = Number(meta.page_size ?? meta.pageSize ?? meta.size ?? items.length) || items.length
  const page = Number(meta.page ?? 1) || 1
  const explicitPages = Number(meta.total_pages ?? meta.pages ?? 0) || 0

  const totalPages = explicitPages || (pageSize > 0 ? Math.ceil(total / pageSize) : 0)

  return { items, total, page, pageSize, totalPages }
}

/** 判断业务是否成功（部分接口返回 `success: false` 而不是 HTTP 4xx）。 */
export const isSuccess = (res: unknown): boolean => {
  if (!isRecord(res)) return true
  if (res.success === false) return false
  if (res.status === 'error' || res.status === 'failed') return false
  return true
}

/** 读取响应体里的业务提示文案。 */
export function pickMessage(res: unknown): string {
  if (!isRecord(res)) return ''
  const candidates = [res.message, res.msg, res.detail, res.error, res.note]
  for (const value of candidates) {
    if (typeof value === 'string' && value.trim()) return value
  }
  return ''
}
