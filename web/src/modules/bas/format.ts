/**
 * BAS 页面的数值 / 日期展示小工具。
 *
 * 后端 `Decimal` 字段一律序列化成**字符串**（例如 `"2.2000"`），直接丢进
 * `<input type="number">` 会因为 `"2.2000"` 合法但 `"2.2000".trim()` 之类的
 * 反复往返产生脏值，所以统一在这里过一道 `num()`。
 */

/** 把接口返回的 Decimal 字符串 / null / 数字统一成 number（非法值回退 0）。 */
export function num(value: unknown): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : 0
  }
  return 0
}

/** 四舍五入到 4 位小数，与后端 `q4()` 同口径（避免 0.30000000000000004）。 */
export function q4(value: unknown): number {
  return Math.round(num(value) * 10000) / 10000
}

/** 数量展示：数字本身，最多 4 位小数，不补尾随 0。 */
export function qtyText(value: unknown): string {
  return String(q4(value))
}

/** 百分比展示：0.1 → `10%`。 */
export function pctText(value: unknown): string {
  return `${q4(num(value) * 100)}%`
}

/** 日期只显示到天：兼容 `2024-05-01` 与 `2024-05-01T08:00:00+08:00`。 */
export function dateOnly(value: unknown): string {
  const text = typeof value === 'string' ? value : ''
  return text ? text.slice(0, 10) : '—'
}

/** 写进 `<input>` 的数字文本：空值保持空串，其余用 `num()` 归一化。 */
export function inputNum(value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  return String(num(value))
}

/** 表单文本字段去空格，空串转 `null`（后端把 null 当「未填写」）。 */
export function optionalText(value: string): string | null {
  const text = value.trim()
  return text === '' ? null : text
}

/**
 * 按 key 取单元格文本（给「插槽里只特判几列、其余走默认」的场景用）。
 *
 * 行类型是具体接口时不能用 `row[column.key]` 索引，所以在这里统一退化成
 * `Record<string, unknown>` 访问，空值一律显示「—」。
 */
export function cellText(row: unknown, key: string): string {
  const value = (row as Record<string, unknown>)[key]
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

