/**
 * 枚举值的中文标签与色调。
 *
 * 后端报表把状态类字段以枚举码返回（RUNNING / FINISHED …），前端统一在这里
 * 翻译成中文，避免每个页面各写一份映射。
 */

type Tone = '' | 'is-ok' | 'is-warn' | 'is-danger'

const LABELS: Record<string, string> = {
  // 工单 / 任务状态
  DRAFT: '草稿',
  PENDING: '待下达',
  RELEASED: '已下达',
  RUNNING: '进行中',
  PAUSED: '已暂停',
  FINISHED: '已完工',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
  // 校验 / 布尔
  OK: '正常',
  ABNORMAL: '异常',
  // 责任方
  WORKER: '操作工',
  MACHINE: '设备',
  MATERIAL: '物料',
  METHOD: '工艺',
  ENV: '环境',
  SUPPLIER: '供应商',
  // 粒度
  DAY: '按日',
  WEEK: '按周',
  MONTH: '按月',
  // 通用
  NOT_STARTED: '未开工',
}

const TONES: Record<string, Tone> = {
  RUNNING: 'is-ok',
  FINISHED: 'is-ok',
  CLOSED: 'is-ok',
  OK: 'is-ok',
  PENDING: 'is-warn',
  RELEASED: 'is-warn',
  PAUSED: 'is-warn',
  NOT_STARTED: 'is-warn',
  ABNORMAL: 'is-danger',
  CANCELLED: 'is-danger',
}

/** 把枚举码翻译成中文；未收录的值原样返回。 */
export function enumLabel(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  const key = String(value)
  return LABELS[key] ?? key
}

/** 枚举码对应的状态色（未收录返回空串）。 */
export function enumTone(value: unknown): Tone {
  if (value === null || value === undefined) return ''
  return TONES[String(value)] ?? ''
}

/** 是否属于已知枚举（用于判断列值是否该走标签渲染）。 */
export function isEnum(value: unknown): boolean {
  return value !== null && value !== undefined && String(value) in LABELS
}
