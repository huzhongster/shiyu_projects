/**
 * 极简 Markdown 分块解析。
 *
 * 为什么不引第三方 markdown 库：项目至今没有 markdown / 富文本依赖，Agent 回答
 * 只用到「标题 / 段落 / 列表 / 表格 / 引用」这几种块，自己拆成结构化数组再
 * 用 `v-for` 渲染，既不用 `v-html`（没有 XSS 面），也不会为了几行样式引入
 * 几十 KB 的解析器 + 正则规则集。
 *
 * 行内样式（`**粗体**`、`` `代码` ``）不做解析：拆 token 的收益远小于复杂度，
 * 而 Agent 提示词里已经要求用短句 + 列表回答。
 */

export type ProseBlock =
  | { type: 'h'; level: number; text: string }
  | { type: 'p'; text: string }
  | { type: 'ul'; items: string[] }
  | { type: 'ol'; items: string[] }
  | { type: 'quote'; text: string }
  | { type: 'code'; text: string }
  | { type: 'table'; head: string[]; rows: string[][] }
  | { type: 'hr' }

const TABLE_DIVIDER = /^\|?[\s:-]*\|[\s|:-]*$/

function splitRow(line: string): string[] {
  return line
    .replace(/^\s*\|/, '')
    .replace(/\|\s*$/, '')
    .split('|')
    .map((cell) => cell.trim())
}

/** 去掉行内 markdown 记号，让纯文本显示干净（保留内容，去掉星号/反引号）。 */
export function plainText(text: string): string {
  return text
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*[-*]\s+/, '')
    .trim()
}

export function toBlocks(source: string): ProseBlock[] {
  const lines = String(source ?? '').replace(/\r\n/g, '\n').split('\n')
  const blocks: ProseBlock[] = []
  let index = 0

  const pushParagraph = (text: string): void => {
    const clean = plainText(text)
    if (clean) blocks.push({ type: 'p', text: clean })
  }

  while (index < lines.length) {
    const raw = lines[index] ?? ''
    const line = raw.trim()

    if (!line) {
      index += 1
      continue
    }

    // 代码块
    if (line.startsWith('```')) {
      const body: string[] = []
      index += 1
      while (index < lines.length && !(lines[index] ?? '').trim().startsWith('```')) {
        body.push(lines[index] ?? '')
        index += 1
      }
      index += 1
      blocks.push({ type: 'code', text: body.join('\n') })
      continue
    }

    // 分隔线
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) {
      blocks.push({ type: 'hr' })
      index += 1
      continue
    }

    // 标题
    const heading = /^(#{1,6})\s+(.*)$/.exec(line)
    if (heading) {
      blocks.push({
        type: 'h',
        level: (heading[1] ?? '#').length,
        text: plainText(heading[2] ?? ''),
      })
      index += 1
      continue
    }

    // 表格：当前行是 |..|，下一行是分隔行
    if (line.startsWith('|') && TABLE_DIVIDER.test((lines[index + 1] ?? '').trim())) {
      const head = splitRow(line)
      index += 2
      const rows: string[][] = []
      while (index < lines.length && (lines[index] ?? '').trim().startsWith('|')) {
        rows.push(splitRow((lines[index] ?? '').trim()))
        index += 1
      }
      blocks.push({ type: 'table', head, rows })
      continue
    }

    // 有序列表
    if (/^\d+[.)]\s+/.test(line)) {
      const items: string[] = []
      while (index < lines.length && /^\d+[.)]\s+/.test((lines[index] ?? '').trim())) {
        items.push(plainText((lines[index] ?? '').trim().replace(/^\d+[.)]\s+/, '')))
        index += 1
      }
      blocks.push({ type: 'ol', items })
      continue
    }

    // 无序列表
    if (/^[-*+]\s+/.test(line)) {
      const items: string[] = []
      while (index < lines.length && /^[-*+]\s+/.test((lines[index] ?? '').trim())) {
        items.push(plainText((lines[index] ?? '').trim().replace(/^[-*+]\s+/, '')))
        index += 1
      }
      blocks.push({ type: 'ul', items })
      continue
    }

    // 引用
    if (line.startsWith('>')) {
      const parts: string[] = []
      while (index < lines.length && (lines[index] ?? '').trim().startsWith('>')) {
        parts.push((lines[index] ?? '').trim().replace(/^>\s?/, ''))
        index += 1
      }
      blocks.push({ type: 'quote', text: plainText(parts.join(' ')) })
      continue
    }

    pushParagraph(line)
    index += 1
  }

  return blocks
}

/** 从 Agent 的结构化输出里抠出一段可读正文（不同 Agent 字段名不同）。 */
export function answerOf(payload: unknown): string {
  if (typeof payload === 'string') return payload
  if (!payload || typeof payload !== 'object') return ''
  const record = payload as Record<string, unknown>
  for (const key of ['answer', 'summary', 'briefing', 'brief', 'narrative', 'headline',
    'text', 'conclusion']) {
    const value = record[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return ''
}

/**
 * 选出要展示给人看的正文。
 *
 * 结构化 Agent 的 `answer` 有时就是整段 JSON（模型按提示词回了 json 围栏），
 * 直接贴出来对车间用户没有意义——这时优先用 payload 里的叙述性字段。
 */
export function readableAnswer(raw: string, payload: unknown): string {
  const text = raw.trim()
  const looksStructured = /^```(?:json)?/i.test(text) || text.startsWith('{')
  if (looksStructured) {
    const prose = answerOf(payload)
    if (prose) return prose
  }
  return raw || answerOf(payload)
}
