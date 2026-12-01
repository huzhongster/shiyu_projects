/**
 * 人民币金额大写转换（销售订单 / 发货单打印用）。
 *
 * 规则遵循财务惯例：整数到「元」，角分到「角分」，无角分时补「整」；
 * 中间连续零合并为一个「零」，末尾零省略。
 *
 * `toChineseAmount(14920)` → `壹万肆仟玖佰贰拾元整`
 * `toChineseAmount(12247.56)` → `壹万贰仟贰佰肆拾柒元伍角陆分`
 */

const DIGITS = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖']
const UNITS = ['', '拾', '佰', '仟']
const SECTIONS = ['', '万', '亿', '万亿']

function sectionToChinese(section: number): string {
  let text = ''
  let zero = false
  const digits = String(section).split('').map((item) => Number(item))
  const length = digits.length
  digits.forEach((digit, index) => {
    const unit = UNITS[length - index - 1] ?? ''
    if (digit === 0) {
      zero = true
      return
    }
    if (zero && text) text += '零'
    zero = false
    text += `${DIGITS[digit] ?? ''}${unit}`
  })
  return text
}

function integerToChinese(value: number): string {
  if (value === 0) return '零'
  const sections: number[] = []
  let rest = value
  while (rest > 0) {
    sections.push(rest % 10000)
    rest = Math.floor(rest / 10000)
  }
  let text = ''
  for (let index = sections.length - 1; index >= 0; index -= 1) {
    const section = sections[index] ?? 0
    const sectionText = sectionToChinese(section)
    if (section === 0) {
      if (text && !text.endsWith('零')) text += '零'
      continue
    }
    // 低位段不足四位时补「零」，例如 10005 → 壹万零伍
    if (text && section < 1000 && !text.endsWith('零')) text += '零'
    text += sectionText + (SECTIONS[index] ?? '')
  }
  return text.replace(/零+$/g, '')
}

export function toChineseAmount(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  const negative = num < 0
  const abs = Math.abs(num)
  const yuan = Math.floor(abs)
  const cents = Math.round((abs - yuan) * 100)
  const jiao = Math.floor(cents / 10)
  const fen = cents % 10

  let text = `${integerToChinese(yuan)}元`
  if (jiao === 0 && fen === 0) {
    text += '整'
  } else {
    if (jiao > 0) text += `${DIGITS[jiao] ?? ''}角`
    else if (yuan > 0) text += '零'
    if (fen > 0) text += `${DIGITS[fen] ?? ''}分`
  }
  return negative ? `负${text}` : text
}
