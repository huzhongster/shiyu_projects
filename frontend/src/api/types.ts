/** 与后端 Pydantic 模型一一对应的类型定义。 */

export type Status = '绿' | '黄' | '红'
export type Nature = '必须项' | '关键项' | '普通项'
export type Priority = 'P0' | 'P1' | 'P2'

export interface UserInfo {
  id: number
  username: string
  display_name: string
  role_code: string
  member_code: string | null
  permissions: string[]
}

/** /auth/me 返回的当前登录用户（权限列表完整）。 */
export type CurrentUser = UserInfo

export interface LoginResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: Omit<UserInfo, 'permissions'>
}

export interface Project {
  id: number
  project_code: string
  name: string
  customer_name: string
  plant: string
  award_date: string | null
  sop_date: string | null
  ramp_full_date: string | null
  ramp_oee_target: string
  current_phase: string
  overall_status: string
  gate_status: string
  launch_week: number
  launch_total_weeks: number
}

export interface PmsPhase {
  phase_code: string
  phase_name: string
  phase_scope: string
  apqp_phase: string
  apqp_phase_name: string
  apqp_tools: string
  gate_review: string
  commercial_milestone: string
}

export interface RoleInfo {
  role_code: string
  role_name: string
  full_name: string
  responsibility: string
  key_nodes: string
  team_group: string
}

export interface TeamMember {
  member_code: string
  name: string
  role_code: string
  title: string
  duty: string
  email: string
  group_name: string
  pmc_role: string | null
}

export interface TaskSchedule {
  start_week: number
  end_week: number
  plan_start: string | null
  plan_end: string | null
  duration_weeks: number
}

export interface Task {
  id: number
  wbs_code: string
  seq_no: number
  phase_code: string
  task_name: string
  key_points: string
  input_desc: string
  output_desc: string
  owner_role: string
  support_roles: string
  apqp_phase: string
  apqp_element: string
  milestone: string
  due_date: string | null
  evidence_uploaded: boolean
  approved: boolean
  deviation: boolean
  status: Status
  task_nature: Nature
  priority: Priority
  schedule: TaskSchedule | null
}

export interface TaskHistoryEntry {
  field: string
  old_value: string
  new_value: string
  operator: string
  created_at: string
}

export interface TaskEvidence {
  id: number
  file_name: string
  size_bytes: number
  content_type: string
  uploaded_by: string
  created_at: string
}

export interface TaskDetail extends Task {
  history: TaskHistoryEntry[]
  evidences: TaskEvidence[]
}

export interface TaskListResponse {
  items: Task[]
  total: number
  status_counts: Record<Status, number> & { total: number }
}

export interface DispatchGroup {
  owner_role: string
  owner_name: string
  total: number
  phases: string[]
  status_counts: Record<Status, number>
  tasks: Task[]
}

export interface GanttBar {
  wbs_code: string
  task_name: string
  phase_code?: string
  owner_role: string
  status: Status
  priority?: Priority
  start_week: number
  end_week: number
  plan_start?: string | null
  plan_end?: string | null
  milestone: string
  is_milestone: boolean
}

export interface GanttResponse {
  min_week: number
  max_week: number
  bars: GanttBar[]
}

export interface LaunchTask {
  id: number
  wbs_code: string
  task_name: string
  owner_role: string
  week_window: string
  start_week: number
  end_week: number
  task_nature: Nature
  priority: Priority
  status: Status
  milestone: string
}

export interface LaunchDispatchGroup {
  owner_role: string
  total: number
  status_counts: Record<Status, number>
  tasks: LaunchTask[]
}

export type DeliverableStatus = Status | '待评审' | '未开始' | '进行中'

export interface Deliverable {
  id: number
  track: 'project' | 'launch'
  wbs_code: string
  name: string
  owner_role: string
  verification: string
  milestone: string
  status: DeliverableStatus
}

export type Decision = '待决策' | 'Go' | 'Conditional Go' | 'No-Go'

export interface GateDecisionEntry {
  id: number
  member_code: string
  member_name: string
  member_title: string
  decision: Decision
  comments: string
  submitted_at: string | null
}

export interface GateActionItem {
  id: number
  seq_no: number
  content: string
  owner_role: string
  due_date: string | null
  is_blocker: boolean
  status: '未闭环' | '进行中' | '闭环'
  related_wbs: string
}

export interface GateReview {
  id: number
  code: string
  name: string
  review_date: string | null
  transition: string
  status: string
  outcome: string | null
  outcome_summary: string
  chair: string
  tally: Record<string, number>
  pending_count: number
  decisions: GateDecisionEntry[]
  actions: GateActionItem[]
}

export interface Meeting {
  id: number
  track: 'project' | 'launch'
  series: string
  title: string
  schedule_text: string
  location: string
  meeting_date: string | null
  time_text: string
  agenda: string
  attendee_count: number
  attendee_scope: string
  state: string
}

export interface Invitation {
  id: number
  meeting_label: string
  scope: string
  recipients: string
  recipient_count: number
  channel: string
  sent_by: string
  sent_at: string
}

export interface CommercialMilestone {
  code: string
  name: string
  status: string
  owner_role: string
}

export interface AlertItemEntry {
  id: number
  title: string
  detail: string
  level: string
  severity: AlertSeverity
  track: string
  status: AlertStatus
  rule_code: string | null
  node_date: string | null
  days_delta: number | null
  owner_role: string | null
}

export type AlertSeverity = '高' | '中' | '低'
export type AlertStatus = '未处理' | '已忽略' | '已解决'

export interface AlertEntry extends AlertItemEntry {
  project_id: number
  source_type: string | null
  source_ref: string | null
  sort_order: number
  first_seen_at: string | null
  last_seen_at: string | null
  resolved_at: string | null
}

export interface AlertListResponse {
  items: AlertEntry[]
  total: number
}

export interface AlertSummaryResponse {
  active: number
  open: number
  ignored: number
  resolved: number
  by_severity: Record<string, number>
  by_track: Record<string, number>
  by_rule: Record<string, number>
}

export interface AlertRuleEntry {
  rule_code: string
  category: string
  track: string
  label: string
  description: string
}

export interface AlertScanResult {
  project_ids: number[]
  created: number
  updated: number
  resolved: number
  reopened: number
  cleaned: number
  total_active: number
  scanned_at: string
  by_severity: Record<string, number>
}

export interface MilestoneTrackerEntry {
  icon: string
  name: string
  window_text: string
  status: string
}

export interface PhaseProgressEntry {
  phase_label: string
  percent: number
  color_key: string
}

export interface DueTaskEntry {
  wbs_code: string
  task_name: string
  due_date: string | null
  owner_role: string
  status: Status
  task_nature: Nature
  priority: Priority
}

export interface DashboardResponse {
  project: Project
  task_status: Record<Status, number> & { total: number; green_percent: number }
  launch_status: Record<Status, number> & { total: number }
  phase_progress: PhaseProgressEntry[]
  phase3_percent: number
  gate_milestones: {
    code: string
    name: string
    review_date: string | null
    status: string
    outcome: string | null
  }[]
  milestones_tracker: MilestoneTrackerEntry[]
  alerts: AlertItemEntry[]
  due_tasks: DueTaskEntry[]
  recent_events: RealtimeEvent[]
}

export interface KpiResponse {
  total_tasks: number
  status: Record<Status, number>
  green_percent: number
  launch: Record<Status, number> & { total: number }
  owner_workload: Record<string, number>
}

export interface AssistantAnswer {
  intent: string
  question: string
  answer: string
  items: Record<string, unknown>[]
  suggestion: string
  data: Record<string, unknown>
}

export interface RealtimeEvent {
  type: string
  ts: number
  data: Record<string, unknown>
}

export interface StatusRules {
  rule: string
  statuses: Status[]
  natures: Nature[]
  priorities: Priority[]
}
