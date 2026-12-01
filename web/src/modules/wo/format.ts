/**
 * 生产管理模块的展示层字典与色调映射。
 *
 * 状态码与后端保持一致（`app/services/work_order_service.py`、`state_machines.py`）；
 * 颜色沿用 `AppTag` 的 6 档 `StatusTone`，避免每个页面各写一套 class。
 */
import type { StatusTone } from '@/types/ui'

/* ------------------------------------------------------------------ 工单 */
/**
 * 与后端 `constants.LABELS['work_order']` 保持一致（MF-005 状态机补齐）。
 * 列表接口会下发 `statusLabel`，这里只作兜底，两处文案必须同步改。
 */
export const WO_STATUS_LABELS: Record<string, string> = {
  DRAFT: '草稿',
  PLANNED: '已排产',
  DISPATCHED: '已派工',
  RUNNING: '执行中',
  PAUSED: '已暂停',
  FINISHED: '已结束',
  RECEIVED: '已入库',
  CANCELLED: '已终止',
  SPLIT: '已拆分',
  MERGED: '已合并',
  DELETED: '已删除',
}

const WO_TONES: Record<string, StatusTone> = {
  DRAFT: 'idle',
  PLANNED: 'idle',
  DISPATCHED: 'warning',
  RUNNING: 'running',
  PAUSED: 'warning',
  FINISHED: 'done',
  RECEIVED: 'done',
  CANCELLED: 'neutral',
  SPLIT: 'neutral',
  MERGED: 'neutral',
}

/** 列表筛选项：只列生命周期主状态，不含拆分/合并/删除这类技术态。 */
export const WO_STATUS_OPTIONS = [
  'DRAFT',
  'PLANNED',
  'DISPATCHED',
  'RUNNING',
  'PAUSED',
  'FINISHED',
  'RECEIVED',
  'CANCELLED',
]

/** 未结案状态：逾期统计与「在制」口径都按这组算。 */
export const WO_ACTIVE_STATUSES = ['DRAFT', 'PLANNED', 'DISPATCHED', 'RUNNING', 'PAUSED']

export const PRIORITY_LABELS: Record<string, string> = {
  LOW: '低',
  NORMAL: '普通',
  HIGH: '高',
  URGENT: '加急',
}

const PRIORITY_TONES: Record<string, StatusTone> = {
  LOW: 'neutral',
  NORMAL: 'neutral',
  HIGH: 'warning',
  URGENT: 'delay',
}

/* ------------------------------------------------------------------ 任务 */
export const TASK_STATUS_LABELS: Record<string, string> = {
  PENDING: '待开始',
  READY: '可开工',
  DISPATCHED: '已派工',
  RUNNING: '进行中',
  DONE: '已完成',
  SKIPPED: '已跳过',
}

const TASK_TONES: Record<string, StatusTone> = {
  PENDING: 'idle',
  READY: 'warning',
  DISPATCHED: 'warning',
  RUNNING: 'running',
  DONE: 'done',
  SKIPPED: 'neutral',
}

/* ------------------------------------------------------------------ 委外 */
export const OS_STATUS_LABELS: Record<string, string> = {
  DRAFT: '草稿',
  SENT: '已发外',
  PARTIAL: '部分回厂',
  RETURNED: '已回厂',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}

const OS_TONES: Record<string, StatusTone> = {
  DRAFT: 'idle',
  SENT: 'running',
  PARTIAL: 'warning',
  RETURNED: 'done',
  CLOSED: 'neutral',
  CANCELLED: 'neutral',
}

/* ------------------------------------------------------------------ 报工 */
export const APPROVE_LABELS: Record<string, string> = {
  NONE: '免审批',
  PENDING: '待审批',
  APPROVED: '已通过',
  REJECTED: '已驳回',
  REVERSED: '已冲销',
}

const APPROVE_TONES: Record<string, StatusTone> = {
  NONE: 'neutral',
  PENDING: 'warning',
  APPROVED: 'done',
  REJECTED: 'delay',
  REVERSED: 'neutral',
}

/* ------------------------------------------------------------------ 动作 */
/** 工单状态机事件（`allowedEvents`）→ 按钮文案。 */
export const WO_EVENT_LABELS: Record<string, string> = {
  PLAN: '排产',
  UNPLAN: '取消排产',
  DISPATCH: '派工',
  UNDISPATCH: '取消派工',
  START: '开工',
  PAUSE: '暂停',
  RESUME: '恢复',
  FINISH: '完工',
  STOCK_IN: '入库',
  WITHDRAW_IN: '撤销入库',
  WITHDRAW: '撤回',
  CANCEL: '终止',
}

/** 任务状态机事件 → 按钮文案。 */
export const TASK_EVENT_LABELS: Record<string, string> = {
  DISPATCH: '派工',
  REASSIGN: '改派',
  CLAIM: '领取',
  RELEASE: '退回待派',
  START: '开工',
  FINISH: '完工',
  SKIP: '跳过',
  REOPEN: '重新打开',
  RESET: '重置',
  CREATE: '创建',
}

/** 委外状态机事件 → 按钮文案。 */
export const OS_EVENT_LABELS: Record<string, string> = {
  SEND: '发外',
  RECEIVE: '回厂',
  FULL: '全部回厂',
  CLOSE: '关闭',
  CANCEL: '取消',
}

/* ------------------------------------------------------------------ 工具 */
export function labelOf(dict: Record<string, string>, code: unknown, fallback = '—'): string {
  if (code === null || code === undefined || code === '') return fallback
  return dict[String(code)] ?? String(code)
}

export const woStatusLabel = (code: unknown): string => labelOf(WO_STATUS_LABELS, code, '—')
export const woStatusTone = (code: unknown): StatusTone => WO_TONES[String(code)] ?? 'neutral'
export const priorityLabel = (code: unknown): string => labelOf(PRIORITY_LABELS, code, '普通')
export const priorityTone = (code: unknown): StatusTone => PRIORITY_TONES[String(code)] ?? 'neutral'
export const taskStatusLabel = (code: unknown): string => labelOf(TASK_STATUS_LABELS, code, '—')
export const taskStatusTone = (code: unknown): StatusTone => TASK_TONES[String(code)] ?? 'neutral'
export const osStatusLabel = (code: unknown): string => labelOf(OS_STATUS_LABELS, code, '—')
export const osStatusTone = (code: unknown): StatusTone => OS_TONES[String(code)] ?? 'neutral'
export const approveLabel = (code: unknown): string => labelOf(APPROVE_LABELS, code, '—')
export const approveTone = (code: unknown): StatusTone => APPROVE_TONES[String(code)] ?? 'neutral'

/** 是否终态：终态工单不再显示开工/取消等动作。 */
export function isWoTerminal(status: unknown): boolean {
  return ['FINISHED', 'RECEIVED', 'CANCELLED', 'SPLIT', 'MERGED', 'DELETED']
    .includes(String(status))
}

/** `allowedEvents` 是否包含某事件（后端未下发时按「不含」处理）。 */
export function canDo(events: string[] | undefined, event: string): boolean {
  return Array.isArray(events) && events.includes(event)
}
