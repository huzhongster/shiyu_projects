/**
 * 打印模板占位符渲染。
 *
 * 语法（与配置中心 CFG-05 的模板正文一致）：
 * - `{{wo_no}}`        → 取值，优先短名（术语别名），再退到行内字段
 * - `{{label:wo_no}}`  → 取**标题文案**（术语别名），用于表头
 * - `{{row:code}}`     → 强制取原始字段值（跳过别名）
 *
 * 缺值时按 `empty` 渲染（默认空串），绝不留 `{{...}}` 在纸上。
 */

export const PLACEHOLDER = '{{变量}}'

/** 匹配 `{{ token }}`，token 允许字母数字、下划线、点、冒号、连字符。 */
const TOKEN_RE = /\{\{\s*([\w.:-]+)\s*\}\}/g

export interface PlaceholderToken {
  /** 原始 token，例如 `wo_no` 或 `label:wo_no`。 */
  raw: string
  /** 模式：取值 / 取标题。 */
  mode: 'value' | 'label' | 'row'
  /** 去掉模式前缀后的键。 */
  key: string
}

function parseToken(raw: string): PlaceholderToken {
  const [head, ...rest] = raw.split(':')
  if (rest.length > 0 && head === 'label') return { raw, mode: 'label', key: rest.join(':') }
  if (rest.length > 0 && head === 'row') return { raw, mode: 'row', key: rest.join(':') }
  return { raw, mode: 'value', key: raw }
}

/** 提取模板正文里出现过的 token（去重、保持出现顺序）。 */
export function extractPlaceholders(content: string): string[] {
  if (!content) return []
  const seen = new Set<string>()
  for (const match of content.matchAll(TOKEN_RE)) {
    const token = match[1]
    if (token) seen.add(token)
  }
  return [...seen]
}

export interface RenderContext {
  /** 行数据。 */
  row?: Record<string, unknown> | null
  /** 短名 / 字段键 → 展示文案（通常传 `term.alias`）。 */
  labelOf?: (key: string) => string | undefined
  /** 显式取值（优先级最高，早于行数据）。 */
  valueOf?: (key: string, row: Record<string, unknown>) => unknown
  /** 缺值占位，默认空串。 */
  empty?: string
}

function pickValue(key: string, row: Record<string, unknown> | null | undefined): unknown {
  if (!row) return undefined
  if (key in row) return row[key]
  // `work_order.code` → 行内 `code`
  const tail = key.includes('.') ? key.slice(key.lastIndexOf('.') + 1) : null
  if (tail && tail in row) return row[tail]
  return undefined
}

function toText(value: unknown, empty: string): string {
  if (value === null || value === undefined) return empty
  if (typeof value === 'string') return value.trim() ? value : empty
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return empty
}

/** 渲染单个模板正文。 */
export function renderPrintTemplate(content: string, context: RenderContext = {}): string {
  if (!content) return ''
  const empty = context.empty ?? ''
  return content.replace(TOKEN_RE, (_match, token: string) => {
    const parsed = parseToken(token)
    if (parsed.mode === 'label') {
      return context.labelOf?.(parsed.key) ?? parsed.key
    }
    const explicit = context.valueOf?.(parsed.key, context.row ?? {})
    if (explicit !== undefined) return toText(explicit, empty)
    return toText(pickValue(parsed.key, context.row), empty)
  })
}

/** 把占位符替换成高亮假值，用于模板编辑器预览（不接触真实数据）。 */
export function previewPrintTemplate(content: string, empty = '—'): string {
  return renderPrintTemplate(content, {
    labelOf: (key) => `【${key}】`,
    empty,
  })
}

/** 把正文渲染成纯文本（HTML 模板去掉标签），用于弹窗里的文本预览。 */
export function renderToPlainText(html: string): string {
  return html
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|h[1-6]|tr|li)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
