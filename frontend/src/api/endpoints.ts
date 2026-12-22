/** 各业务模块的端点封装。组件只调用这里，不直接拼 URL。 */
import { api, getAccessToken, getRefreshToken } from './client'
import type {
  AlertEntry, AlertListResponse, AlertRuleEntry, AlertScanResult, AlertSummaryResponse,
  AssistantAnswer, DashboardResponse, Deliverable, DispatchGroup, GanttResponse,
  GateReview, Invitation, KpiResponse, LaunchDispatchGroup, LaunchTask, LoginResponse,
  Meeting, CommercialMilestone, PmsPhase, Project, RoleInfo, Status, StatusRules,
  Task, TaskDetail, TaskListResponse, TeamMember, UserInfo,
} from './types'

export const authApi = {
  login: (username: string, password: string) =>
    api.post<LoginResponse>('/api/v1/auth/login', { username, password }),
  me: () => api.get<UserInfo>('/api/v1/auth/me'),
  /** Rotates the persisted refresh token into a fresh pair. */
  refresh: () => {
    const rt = getRefreshToken()
    return api.post<LoginResponse>('/api/v1/auth/refresh', { refresh_token: rt })
  },
  /** Revokes the persisted refresh token (best effort). */
  logout: () => {
    const rt = getRefreshToken()
    return rt
      ? api.post<{ revoked: number; message: string }>('/api/v1/auth/logout', { refresh_token: rt })
      : Promise.resolve({ revoked: 0, message: 'no refresh token' })
  },
}

export const projectApi = {
  get: () => api.get<Project>('/api/v1/project'),
  update: (payload: Partial<Project>) => api.put<Project>('/api/v1/project', payload),
  phases: () => api.get<{ items: PmsPhase[] }>('/api/v1/project/phases'),
  roles: () => api.get<{ items: RoleInfo[] }>('/api/v1/project/roles'),
  members: (group?: string) =>
    api.get<{ items: TeamMember[] }>(
      group ? `/api/v1/project/members?group=${group}` : '/api/v1/project/members',
    ),
  milestones: () => api.get<{ items: CommercialMilestone[] }>('/api/v1/project/milestones'),
  updateMilestone: (code: string, status: string) =>
    api.patch<CommercialMilestone>(`/api/v1/project/milestones/${code}`, { status }),
  dashboard: () => api.get<DashboardResponse>('/api/v1/project/dashboard'),
  kpi: () => api.get<KpiResponse>('/api/v1/project/kpi'),
}

export interface TaskCreatePayload {
  wbs_code: string
  phase_code: string
  task_name: string
  owner_role: string
  task_nature: string
  priority: string
  key_points?: string
  input_desc?: string
  output_desc?: string
  support_roles?: string
  apqp_phase?: string
  apqp_element?: string
  milestone?: string
  due_date?: string | null
  deviation?: boolean
  schedule?: {
    start_week?: number | null
    end_week?: number | null
    plan_start?: string | null
    plan_end?: string | null
  } | null
}

export const taskApi = {
  rules: () => api.get<StatusRules>('/api/v1/tasks/rules'),
  list: (params: {
    status?: Status
    owner_role?: string
    phase_code?: string
    nature?: string
    priority?: string
    keyword?: string
  } = {}) => {
    const q = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v != null && v !== '') as [string, string][],
    ).toString()
    return api.get<TaskListResponse>(`/api/v1/tasks${q ? `?${q}` : ''}`)
  },
  detail: (id: number) => api.get<TaskDetail>(`/api/v1/tasks/${id}`),
  /** 新增任务（仅 PM / ADMIN）。新任务一律从红灯起步。 */
  create: (payload: TaskCreatePayload) => api.post<Task>('/api/v1/tasks', payload),
  /** 软删除任务（仅 PM / ADMIN）。 */
  remove: (id: number) =>
    api.delete<{ id: number; wbs_code: string; deleted: boolean; deleted_by: string }>(
      `/api/v1/tasks/${id}`,
    ),
  dispatch: () => api.get<{ groups: DispatchGroup[]; total_owners: number }>(
    '/api/v1/tasks/dispatch',
  ),
  gantt: () => api.get<GanttResponse>('/api/v1/tasks/gantt'),
  due: (weekOffset = 0) =>
    api.get<{ items: Task[] }>(`/api/v1/tasks/due?week_offset=${weekOffset}`),
  updateStatus: (
    id: number,
    payload: { evidence_uploaded?: boolean; approved?: boolean; deviation?: boolean },
  ) => api.post<Task>(`/api/v1/tasks/${id}/status`, payload),
  patch: (id: number, payload: Partial<Task>) =>
    api.patch<Task>(`/api/v1/tasks/${id}`, payload),
  uploadEvidence: (id: number, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return api.upload<{ task: Task; file: { name: string; size_bytes: number } }>(
      `/api/v1/tasks/${id}/evidence`,
      fd,
    )
  },
  deleteEvidence: (evidenceId: number) =>
    api.delete<Task>(`/api/v1/tasks/evidence/${evidenceId}`),
}

export const gateApi = {
  list: () =>
    api.get<{ items: GateReview[]; decision_options: string[] }>('/api/v1/gates'),
  get: (code: string) => api.get<GateReview>(`/api/v1/gates/${code}`),
  submitDecision: (
    gateId: number,
    payload: { member_code: string; decision: string; comments: string },
  ) => api.post<GateReview>(`/api/v1/gates/${gateId}/decisions`, payload),
  finalize: (gateId: number, summary: string) =>
    api.post<GateReview>(`/api/v1/gates/${gateId}/finalize`, { summary }),
  upsertAction: (
    gateId: number,
    payload: {
      seq_no?: number
      content: string
      owner_role: string
      due_date?: string | null
      is_blocker: boolean
      status: string
      related_wbs?: string
    },
  ) => api.post<GateReview>(`/api/v1/gates/${gateId}/actions`, payload),
  updateAction: (actionId: number, status: string) =>
    api.patch<GateReview>(`/api/v1/gates/actions/${actionId}`, { status }),
  deleteAction: (actionId: number) =>
    api.delete<GateReview>(`/api/v1/gates/actions/${actionId}`),
}

export interface LaunchTaskPayload {
  wbs_code?: string
  task_name?: string
  owner_role?: string
  task_nature?: string
  priority?: string
  status?: Status
  week_window?: string
  start_week?: number | null
  end_week?: number | null
  milestone?: string
  deviation?: boolean
}

export const launchApi = {
  tasks: (params: { status?: Status; owner_role?: string } = {}) => {
    const q = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v) as [string, string][],
    ).toString()
    return api.get<{
      items: LaunchTask[]
      total: number
      status_counts: Record<Status, number> & { total: number }
    }>(`/api/v1/launch/tasks${q ? `?${q}` : ''}`)
  },
  /** 新增投产任务（仅 PM / ADMIN）。 */
  createTask: (payload: LaunchTaskPayload) => api.post<LaunchTask>('/api/v1/launch/tasks', payload),
  /** 编辑投产任务。 */
  patchTask: (id: number, payload: LaunchTaskPayload) =>
    api.patch<LaunchTask>(`/api/v1/launch/tasks/${id}`, payload),
  /** 软删除投产任务（仅 PM / ADMIN）。 */
  removeTask: (id: number) =>
    api.delete<{ id: number; wbs_code: string; deleted: boolean }>(`/api/v1/launch/tasks/${id}`),
  updateStatus: (id: number, status: Status) =>
    api.patch<LaunchTask>(`/api/v1/launch/tasks/${id}`, { status }),
  dispatch: () => api.get<{ groups: LaunchDispatchGroup[]; total_owners: number }>(
    '/api/v1/launch/dispatch',
  ),
  gantt: () => api.get<GanttResponse>('/api/v1/launch/gantt'),
  deliverables: (track?: 'project' | 'launch') =>
    api.get<{ items: Deliverable[]; total: number }>(
      `/api/v1/launch/deliverables${track ? `?track=${track}` : ''}`,
    ),
  createDeliverable: (payload: {
    name: string
    owner_role: string
    track?: 'project' | 'launch'
    wbs_code?: string
    verification?: string
    milestone?: string
    status?: string
  }) => api.post<Deliverable>('/api/v1/launch/deliverables', payload),
  patchDeliverable: (id: number, payload: Partial<Deliverable>) =>
    api.patch<Deliverable>(`/api/v1/launch/deliverables/${id}`, payload),
  removeDeliverable: (id: number) =>
    api.delete<{ id: number; name: string; deleted: boolean }>(
      `/api/v1/launch/deliverables/${id}`,
    ),
  updateDeliverable: (id: number, status: string) =>
    api.patch<Deliverable>(`/api/v1/launch/deliverables/${id}`, { status }),
}

export interface MeetingPayload {
  title?: string
  track?: 'project' | 'launch'
  series?: string
  schedule_text?: string
  location?: string
  meeting_date?: string | null
  time_text?: string
  agenda?: string
  attendee_count?: number
  attendee_scope?: string
  state?: string
}

export const meetingApi = {
  list: (track?: 'project' | 'launch') =>
    api.get<{ items: Meeting[] }>(`/api/v1/meetings${track ? `?track=${track}` : ''}`),
  /** 新增会议（仅 PM / ADMIN）。 */
  create: (payload: MeetingPayload) => api.post<Meeting>('/api/v1/meetings', payload),
  /** 编辑会议。 */
  patch: (id: number, payload: MeetingPayload) =>
    api.patch<Meeting>(`/api/v1/meetings/${id}`, payload),
  /** 软删除会议（仅 PM / ADMIN）。 */
  remove: (id: number) =>
    api.delete<{ id: number; title: string; deleted: boolean }>(`/api/v1/meetings/${id}`),
  previewInvite: (scope: string) =>
    api.post<{
      scope: string
      recipients: string[]
      recipient_labels?: string[]
      count: number
    }>('/api/v1/meetings/invite/preview', { scope }),
  sendInvite: (payload: {
    meeting_id: number | null
    meeting_label: string
    scope: string
    names: string[]
  }) => api.post<Invitation>('/api/v1/meetings/invite', payload),
  invitations: () => api.get<{ items: Invitation[] }>('/api/v1/invitations'),
}

export interface AlertQuery {
  status?: string
  severity?: string
  track?: string
  rule_code?: string
  include_resolved?: boolean
  limit?: number
  offset?: number
}

export const alertApi = {
  /** 告警列表（默认不含已解决项）。 */
  list: (params: AlertQuery = {}) => {
    const entries = Object.entries(params)
      .filter(([, v]) => v !== undefined && v !== '' && v !== null)
      .map(([k, v]) => [k, String(v)] as [string, string])
    const q = new URLSearchParams(entries).toString()
    return api.get<AlertListResponse>(`/api/v1/alerts${q ? `?${q}` : ''}`)
  },
  summary: () => api.get<AlertSummaryResponse>('/api/v1/alerts/summary'),
  rules: () => api.get<{ items: AlertRuleEntry[] }>('/api/v1/alerts/rules'),
  /** 手动触发一次关键节点扫描（仅 PM / ADMIN）。 */
  scan: (dryRun = false) =>
    api.post<AlertScanResult>('/api/v1/alerts/scan', { dry_run: dryRun }),
  /** 人工确认：未处理 / 已忽略 / 已解决。 */
  ack: (id: number, status: string) =>
    api.post<AlertEntry>(`/api/v1/alerts/${id}/ack`, { status }),
}

export const assistantApi = {
  ask: (question: string) =>
    api.post<AssistantAnswer>('/api/v1/assistant/ask', { question }),
  suggestions: () => api.get<{ items: string[] }>('/api/v1/assistant/suggestions'),
}

export const eventsApi = {
  status: () =>
    api.get<{ subscribers: number; recent: unknown[]; heartbeat_seconds: number }>(
      '/api/v1/events/status',
    ),
  /** EventSource cannot send headers — the access token travels as a query param. */
  streamUrl: (token: string, wbs?: string[]) => {
    const base = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
    const q = new URLSearchParams({ token })
    if (wbs && wbs.length) q.set('wbs', wbs.join(','))
    return `${base}/api/v1/events/stream?${q.toString()}`
  },
  /** True when an in-memory access token is currently available. */
  hasToken: () => Boolean(getAccessToken()),
}
