/**
 * 图表主题：从设计令牌读取配色，保证与表格/标签同源。
 *
 * 只在取色时读 `getComputedStyle`，切换暗色主题后重新取一次即可。
 * `root` 用于指定取色起点：驾驶舱在容器上重映射了深色令牌，
 * 传容器元素就能拿到深色配色，而不影响其它浅色报表页。
 */

export interface ChartPalette {
  series: string[]
  axis: string
  line: string
  text1: string
  text2: string
  text3: string
  danger: string
  warn: string
  info: string
  brand: string
}

function readVar(name: string, fallback: string, root?: Element | null): string {
  if (typeof window === 'undefined') return fallback
  const target = root ?? document.documentElement
  const value = getComputedStyle(target).getPropertyValue(name).trim()
  return value || fallback
}

const FALLBACK_SERIES = ['#F2681F', '#3B82F6', '#FBBF94', '#FF2D2D', '#8B5CF6', '#14B8A6', '#E0A100', '#EC4899']

export function chartPalette(root?: Element | null): ChartPalette {
  const read = (name: string, fallback: string) => readVar(name, fallback, root)
  const series = Array.from({ length: 8 }, (_, index) =>
    read(`--tag-${index + 1}`, FALLBACK_SERIES[index] ?? '#F2681F'),
  )
  return {
    series,
    axis: read('--line', '#E5E7EB'),
    line: read('--line-strong', '#D1D5DB'),
    text1: read('--text-1', '#111827'),
    text2: read('--text-2', '#6B7280'),
    text3: read('--text-3', '#9CA3AF'),
    danger: read('--danger', '#FF2D2D'),
    warn: read('--warn', '#FA8C16'),
    info: read('--info', '#0086FF'),
    brand: read('--brand-500', '#F2681F'),
  }
}

/** 通用坐标轴样式。 */
export function baseGrid(): Record<string, unknown> {
  return { left: 8, right: 12, top: 28, bottom: 4, containLabel: true }
}

export function axisLabelStyle(color: string): Record<string, unknown> {
  return { color, fontSize: 11 }
}

/** 数字缩写（大屏/看板卡片共用）：12000 → 1.2万。 */
export function formatCompact(value: number): string {
  const abs = Math.abs(value)
  if (abs >= 100_000_000) return `${(value / 100_000_000).toFixed(1)}亿`
  if (abs >= 10_000) return `${(value / 10_000).toFixed(1)}万`
  if (abs >= 1_000) return value.toFixed(0)
  return Number.isInteger(value) ? String(value) : value.toFixed(1)
}
