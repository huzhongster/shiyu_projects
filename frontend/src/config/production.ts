import { dayjs } from 'element-plus'

/**
 * 生产计划达成 / 停机智能分析的展示常量与格式化工具。
 *
 * ## 为什么格式化函数放在这里而不是 `api/production.ts`
 *
 * `api/production.ts` 只负责「请求 + 类型」，不掺展示逻辑；页面里到处
 * `(v * 100).toFixed(1)` 会让「`null` 必须显示 `—`」这条规则散落到十几处，
 * 迟早有人写成 `(v || 0)`。所以比率/时长/数量一律走本文件的函数，它们**只
 * 有一个行为约定**：`null` / `undefined` / `NaN` / 非数字 → `'—'`，绝不给 0。
 *
 * ## 颜色不是装饰
 *
 * `SEVERITY_META` / `LEVEL_META` / `ADVICE_STATUS_META` 的语义与后端
 * `severityText` / `statusText` 一一对应，配色只用于**有阈值含义**的地方
 * （严重度、风险等级、建议状态）。分区标题、卡片边框这类纯装饰不要取用。
 */

// ==================== 枚举字典 ====================

/** 三级标签色（对齐 element-plus `el-tag` 的 `type`）。 */
export type TagType = 'danger' | 'warning' | 'success' | 'info' | 'primary'

/** 严重度。`critical` 目前不会有数据（PWR 类未达阈值），保留以免后端扩容时漏配。 */
export const SEVERITY_META: Record<string, { text: string; tag: TagType; color: string }> = {
  critical: { text: '严重', tag: 'danger', color: '#c0392b' },
  high: { text: '高', tag: 'danger', color: '#e3792c' },
  mid: { text: '中', tag: 'warning', color: '#d4a017' },
  low: { text: '低', tag: 'info', color: '#6b8e9f' },
  unknown: { text: '未知', tag: 'info', color: '#9aa4ad' },
}

/** 工单风险等级。`overdue` 是「已到期且晚收尾」，与 open 的 high/mid/low 不同轴。 */
export const LEVEL_META: Record<string, { text: string; tag: TagType }> = {
  high: { text: '高风险', tag: 'danger' },
  mid: { text: '关注', tag: 'warning' },
  low: { text: '正常', tag: 'success' },
  unknown: { text: '无法判定', tag: 'info' },
  overdue: { text: '已逾期', tag: 'danger' },
  onTime: { text: '按时', tag: 'success' },
  done: { text: '已完成', tag: 'success' },
}

/**
 * 建议状态。
 *
 * `next` 与 `core/improvement_store.TRANSITIONS` 保持一致，仅用于决定按钮
 * 显示什么；**真正的校验在后端**（非法跳转返回 `40001`，带 `error.hint`）。
 * 两边不一致时以后端为准 —— 不要在前端「先判断再请求」，否则后端改了规则
 * 前端会静默不生效。
 */
export const ADVICE_STATUS_META: Record<
  string,
  { text: string; tag: TagType; next: string[] }
> = {
  new: { text: '待处理', tag: 'info', next: ['accepted', 'doing', 'rejected'] },
  accepted: { text: '已采纳', tag: 'primary', next: ['doing', 'rejected'] },
  doing: { text: '进行中', tag: 'warning', next: ['done', 'rejected'] },
  done: { text: '已完成', tag: 'success', next: ['doing'] },
  rejected: { text: '不采纳', tag: 'info', next: ['accepted'] },
}

/** 停机时长分档配色（长停最重）。 */
export const BUCKET_COLORS: Record<string, string> = {
  long: '#c0392b',
  mid: '#e3792c',
  short: '#d4a017',
  micro: '#6b8e9f',
}

/** 七大报警分组的固定配色：同一分组在所有图表里必须同色，否则对不上。 */
export const GROUP_COLORS: Record<string, string> = {
  MAC: '#2f6f9f',
  MET: '#e3792c',
  MAN: '#d4a017',
  MAT: '#5c8d5b',
  PWR: '#c0392b',
  ENV: '#6b8e9f',
  MEA: '#8e6fa3',
}

/** 通用图表色板（不含分组色时按序取）。 */
export const PALETTE = [
  '#2f6f9f',
  '#e3792c',
  '#d4a017',
  '#5c8d5b',
  '#c0392b',
  '#6b8e9f',
  '#8e6fa3',
  '#9aa4ad',
]

// ==================== 查询选项 ====================

/** 窗口预设。演示库只有 62 天数据，超过 62 天会大面积空窗。 */
export const WINDOW_PRESETS = [
  { label: '近 7 天', value: 7 },
  { label: '近 14 天', value: 14 },
  { label: '近 30 天', value: 30 },
  { label: '近 62 天（全量）', value: 62 },
]

/** 计划量口径。 */
export const PLAN_BASIS_OPTIONS = [
  {
    label: '工单计划量',
    value: 'wo',
    hint: '每包必须通过当前工位，工位计划量 = Pack 工单计划量；可与实际加工包数比较。',
  },
  {
    label: '工序定额分摊（派生）',
    value: 'takt',
    hint: '按各工位定额秒数分摊计划量；当前设备目录大多没有定额，计划量与差额会显示 —。',
  },
]

/** 时钟锚点。 */
export const ANCHOR_OPTIONS = [
  {
    label: '贴住数据末尾（auto）',
    value: 'auto',
    hint: '演示库是冻结的，auto 会把窗口平移到最新业务时间，避免打开就是空白页。',
  },
  {
    label: '真实当前时刻（now）',
    value: 'now',
    hint: '按服务器当前时间取窗口。冻结数据下最新一段会是空的，只用于验证真实目标时刻的行为。',
  },
]

// ==================== 格式化 ====================

const isNum = (value: unknown): value is number => (
  typeof value === 'number' && Number.isFinite(value)
)

/**
 * 比率 → 百分比文案。`null` 一律 `—`。
 *
 * 这是本模块唯一的百分比出口：后端给 `attainment: null`（分母为 0）时
 * 页面必须显示 `—`，不能显示 `0.0 %`（那是「产了但全废」的含义）。
 */
export const ratioText = (ratio: number | null | undefined, digits = 1): string => (
  isNum(ratio) ? `${(ratio * 100).toFixed(digits)} %` : '—'
)

/** 秒 → 人类可读时长。与后端 `duration_text()` 同档（s / min / h）。 */
export const durationText = (sec: number | null | undefined): string => {
  if (!isNum(sec)) return '—'
  if (sec < 60) return `${sec.toFixed(0)} s`
  if (sec < 3600) return `${(sec / 60).toFixed(1)} min`
  return `${(sec / 3600).toFixed(2)} h`
}

/** 数量文案（整数不带小数，其它最多两位）。 */
export const numberText = (value: number | null | undefined, digits = 0): string => {
  if (!isNum(value)) return '—'
  return digits > 0 ? value.toFixed(digits) : String(Math.round(value))
}

/** 带符号的数量（差额用；正数也显示 `+`）。 */
export const signedText = (value: number | null | undefined, digits = 0): string => {
  if (!isNum(value)) return '—'
  const body = digits > 0 ? Math.abs(value).toFixed(digits) : String(Math.round(Math.abs(value)))
  if (Math.abs(value) < (digits > 0 ? 10 ** -digits : 0.5)) return digits > 0 ? (0).toFixed(digits) : '0'
  return `${value > 0 ? '+' : '-'}${body}`
}

/** 分钟 → 时长文案（逾期时长用；`null` → `—`）。 */
export const minutesText = (minutes: number | null | undefined): string => (
  isNum(minutes) ? durationText(Math.abs(minutes) * 60) : '—'
)

/** 小数保留（节拍秒数用），`null` → `—`。 */
export const decimalText = (value: number | null | undefined, digits = 1): string => (
  isNum(value) ? value.toFixed(digits) : '—'
)

/**
 * 时间戳裁剪成 `MM-DD HH:mm`（趋势图 tooltip 用）。
 *
 * 不引入新的日期库：本项目全量使用 element-plus 附带的 dayjs。
 */
export const shortTime = (value: string | null | undefined): string => {
  if (!value) return '—'
  const parsed = dayjs(String(value))
  return parsed.isValid() ? parsed.format('MM-DD HH:mm') : String(value)
}

/** 相对锚点往前推 `days` 天，生成后端要的 `YYYY-MM-DD HH:mm:ss`。 */
export const windowStart = (anchorAt: string, days: number): string => {
  const anchor = dayjs(String(anchorAt || ''))
  if (!anchor.isValid()) return ''
  return anchor.subtract(Math.max(1, days), 'day').format('YYYY-MM-DD HH:mm:ss')
}

/** 工位按编码自然排序（P0010A → P0310A），不再依赖旧 mock 四工位常量。 */
export const sortStations = <T extends { station: string }>(rows: T[]): T[] => (
  [...rows].sort((a, b) => a.station.localeCompare(b.station, undefined, { numeric: true }))
)
