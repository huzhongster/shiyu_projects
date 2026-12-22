/**
 * 线值 → 显示文案。
 *
 * **铁律**：这里只影响渲染。`<option value>`、请求体、查询参数、
 * `status_counts` / `by_severity` / `by_rule` 的 key、状态机判断，全部继续使用后端中文原值。
 */
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { translate } from './index'

type Map = Record<string, string>

export const STATUS_KEY: Map = {
  绿: 'labels.status.green',
  黄: 'labels.status.yellow',
  红: 'labels.status.red',
}

export const STATUS_ORDER = ['绿', '黄', '红'] as const

export const NATURE_KEY: Map = {
  必须项: 'labels.nature.must',
  关键项: 'labels.nature.key',
  普通项: 'labels.nature.normal',
}

export const NATURE_ORDER = ['必须项', '关键项', '普通项'] as const

export const DELIVERABLE_KEY: Map = {
  ...STATUS_KEY,
  待评审: 'labels.deliverable.pendingReview',
  未开始: 'labels.deliverable.notStarted',
  进行中: 'labels.deliverable.inProgress',
  完成: 'labels.deliverable.complete',
}

export const DELIVERABLE_ORDER = ['绿', '黄', '红', '待评审', '未开始', '进行中'] as const

export const DECISION_KEY: Map = {
  Go: 'labels.decision.go',
  'Conditional Go': 'labels.decision.conditional',
  'No-Go': 'labels.decision.noGo',
  待决策: 'labels.decision.pending',
}

export const DECISION_ORDER = ['Go', 'Conditional Go', 'No-Go', '待决策'] as const

export const GATE_ACTION_KEY: Map = {
  未闭环: 'labels.gateAction.open',
  进行中: 'labels.gateAction.inProgress',
  闭环: 'labels.gateAction.closed',
}

export const GATE_ACTION_ORDER = ['未闭环', '进行中', '闭环'] as const

export const SEVERITY_KEY: Map = {
  高: 'labels.severity.high',
  中: 'labels.severity.medium',
  低: 'labels.severity.low',
  // 历史数据里出现过红/黄，仅用于显示兼容
  红: 'labels.severity.high',
  黄: 'labels.severity.medium',
}

export const SEVERITY_ORDER = ['高', '中', '低'] as const

export const ALERT_STATUS_KEY: Map = {
  未处理: 'labels.alert.open',
  已忽略: 'labels.alert.ignored',
  已解决: 'labels.alert.resolved',
}

export const ALERT_STATUS_ORDER = ['未处理', '已忽略', '已解决'] as const

export const MEETING_STATE_KEY: Map = {
  计划中: 'labels.meetingState.planned',
  待召开: 'labels.meetingState.pending',
  待确认: 'labels.meetingState.pendingConfirm',
  即将召开: 'labels.meetingState.upcoming',
  已召开: 'labels.meetingState.held',
  已取消: 'labels.meetingState.cancelled',
  已通过: 'labels.meetingState.approved',
}

export const MEETING_STATE_ORDER = ['计划中', '待召开', '已召开', '已取消'] as const

export const TRACK_KEY: Map = {
  project: 'labels.track.project',
  launch: 'labels.track.launch',
}

export const TRACK_ORDER = ['project', 'launch'] as const

export const GROUP_KEY: Map = {
  core: 'labels.group.core',
  extended: 'labels.group.extended',
  customer: 'labels.group.customer',
  pmc: 'labels.group.pmc',
}

export const RULE_CATEGORY_KEY: Map = {
  未完成: 'labels.ruleCategory.incomplete',
  已延期: 'labels.ruleCategory.overdue',
  未建立: 'labels.ruleCategory.notBuilt',
  待批准: 'labels.ruleCategory.pendingApproval',
  即将到期: 'labels.ruleCategory.dueSoon',
}

export const GATE_STATUS_KEY: Map = {
  已完成: 'labels.gateStatus.done',
  已关闭: 'labels.gateStatus.closed',
  进行中: 'labels.gateStatus.inProgress',
  待启动: 'labels.gateStatus.pending',
}

export const INTENT_KEY: Map = {
  red_alerts: 'labels.intent.redAlerts',
  gate_gap: 'labels.intent.gateGap',
  weekly_report: 'labels.intent.weeklyReport',
  due_tasks: 'labels.intent.dueTasks',
  owner_query: 'labels.intent.ownerQuery',
  phase_info: 'labels.intent.phaseInfo',
  launch_info: 'labels.intent.launchInfo',
  progress: 'labels.intent.progress',
  fallback: 'labels.intent.fallback',
}

export const HISTORY_FIELD_KEY: Map = {
  status: 'labels.historyField.status',
  owner_role: 'labels.historyField.owner_role',
  due_date: 'labels.historyField.due_date',
  task_nature: 'labels.historyField.task_nature',
  priority: 'labels.historyField.priority',
  schedule: 'labels.historyField.schedule',
  task_name: 'labels.historyField.task_name',
  key_points: 'labels.historyField.key_points',
  input_desc: 'labels.historyField.input_desc',
  output_desc: 'labels.historyField.output_desc',
  milestone: 'labels.historyField.milestone',
  evidence: 'labels.historyField.evidence',
  approved: 'labels.historyField.approved',
  deviation: 'labels.historyField.deviation',
}

type Translator = unknown

function pick(t: Translator, map: Map, value?: string | null, fallback?: string): string {
  if (value == null || value === '') return fallback ?? '—'
  const key = map[value]
  return key ? translate(t, key) : (fallback ?? value)
}

/**
 * 统一的标签函数集。组件里 `const L = useLabels()`，
 * `<option>` 的 `value` 仍用原始线值，只用 `L.status(v)` 取显示文案。
 */
export function useLabels() {
  const { t, i18n } = useTranslation()
  return useMemo(() => {
    const tr = t as unknown
    return {
      status: (v?: string | null, fb?: string) => pick(tr, STATUS_KEY, v, fb),
      nature: (v?: string | null, fb?: string) => pick(tr, NATURE_KEY, v, fb),
      deliverable: (v?: string | null, fb?: string) => pick(tr, DELIVERABLE_KEY, v, fb),
      decision: (v?: string | null, fb?: string) => pick(tr, DECISION_KEY, v, fb),
      gateAction: (v?: string | null, fb?: string) => pick(tr, GATE_ACTION_KEY, v, fb),
      severity: (v?: string | null, fb?: string) => pick(tr, SEVERITY_KEY, v, fb),
      alertStatus: (v?: string | null, fb?: string) => pick(tr, ALERT_STATUS_KEY, v, fb),
      meetingState: (v?: string | null, fb?: string) => pick(tr, MEETING_STATE_KEY, v, fb),
      track: (v?: string | null, fb?: string) => pick(tr, TRACK_KEY, v, fb),
      group: (v?: string | null, fb?: string) => pick(tr, GROUP_KEY, v, fb),
      ruleCategory: (v?: string | null, fb?: string) => pick(tr, RULE_CATEGORY_KEY, v, fb),
      gateStatus: (v?: string | null, fb?: string) => pick(tr, GATE_STATUS_KEY, v, fb),
      intent: (v?: string | null, fb?: string) => pick(tr, INTENT_KEY, v, fb),
      historyField: (v?: string | null, fb?: string) => pick(tr, HISTORY_FIELD_KEY, v, fb),
    }
  }, [t, i18n.language])
}

export type Labels = ReturnType<typeof useLabels>
