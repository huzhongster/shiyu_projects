import type { TsPoint } from '@/api/diecast'
import type { DiecastDeviceMeta } from '@/config/diecast'

/**
 * 数据底座页面的局部类型与工具。
 *
 * 这里只做「后端字段 → 页面展示」的整形，不引入任何新的业务口径：
 * 点位可用性一律来自后端 `guard`，中文含义一律来自 `propertyName`
 * （字典里的 `meaning` 全为 null），单位一律来自 `unitCandidate` 并带星标。
 */

/** 一台设备在网格视图里的展示切片。 */
export interface DeviceSection {
  meta: DiecastDeviceMeta
  deviceId: string
  /** 展示名：优先后端 `deviceName`，回退静态 `meta.name`。 */
  deviceName: string
  /** 该设备点位数。 */
  pointCount: number
  /** 该设备采集行数（由各点位 `stats.count` 求和，不额外发请求）。 */
  rowCount: number
  /** 可统计点位数（`guard.skip === false`）。 */
  analyzable: number
  points: TsPoint[]
  /** 该设备取数失败时的中文原因；此时 `points` 为空，且不影响其它设备。 */
  error: string
}

/** 趋势视图当前选中的「设备 + 点位」。 */
export interface PointSelection {
  device: DeviceSection
  point: TsPoint
}

/** 把 axios 错误整理成一句中文，不吞掉后端 `detail.error` / `detail.message`。 */
export const describeError = (reason: unknown): string => {
  const err = reason as any
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (detail && typeof detail === 'object') {
    const code = detail.error ? String(detail.error) : ''
    const message = detail.message ? String(detail.message) : ''
    const text = [code, message].filter(Boolean).join('：')
    if (text) return text
  }
  const fallback = err?.response?.data?.message || err?.message
  return fallback ? String(fallback) : '请求失败'
}

/** 数字展示：`null/undefined/NaN` 一律 `—`，绝不渲染成 0。 */
export const formatNumber = (value: unknown, digits = 0): string => {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  if (!Number.isFinite(num)) return '—'
  if (digits <= 0) return num.toLocaleString('en-US', { maximumFractionDigits: 0 })
  return num.toLocaleString('en-US', { maximumFractionDigits: digits })
}

/** 观测区间 `min ~ max`；缺一侧就只显示一侧，都没有显示 `—`。 */
export const observedRangeText = (point: TsPoint): string => {
  const stats = (point.stats || {}) as Record<string, any>
  const min = stats.min
  const max = stats.max
  const hasMin = min !== null && min !== undefined && Number.isFinite(Number(min))
  const hasMax = max !== null && max !== undefined && Number.isFinite(Number(max))
  if (!hasMin && !hasMax) return '—'
  if (hasMin && hasMax) return `${formatNumber(min, 4)} ~ ${formatNumber(max, 4)}`
  return hasMin ? `≥ ${formatNumber(min, 4)}` : `≤ ${formatNumber(max, 4)}`
}

/** 取点位统计里的数值字段（`stats` 是后端透传的 dict）。 */
export const statsNumber = (point: TsPoint, key: string): number | null => {
  const stats = (point.stats || {}) as Record<string, any>
  const value = stats[key]
  if (value === null || value === undefined || value === '') return null
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}
