import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/labels'

const en: MessageSchema<typeof zh> = {
  status: {
    green: 'Green',
    yellow: 'Amber',
    red: 'Red',
  },
  nature: {
    must: 'Mandatory',
    key: 'Key',
    normal: 'Standard',
  },
  deliverable: {
    pendingReview: 'Pending review',
    notStarted: 'Not started',
    inProgress: 'In progress',
    complete: 'Completed',
  },
  decision: {
    go: 'Go',
    conditional: 'Conditional Go',
    noGo: 'No-Go',
    pending: 'Pending',
  },
  gateAction: {
    open: 'Open',
    inProgress: 'In progress',
    closed: 'Closed',
  },
  severity: {
    high: 'High',
    medium: 'Medium',
    low: 'Low',
  },
  alert: {
    open: 'Open',
    ignored: 'Ignored',
    resolved: 'Resolved',
  },
  meetingState: {
    planned: 'Planned',
    pending: 'Pending',
    pendingConfirm: 'Pending confirmation',
    upcoming: 'Upcoming',
    held: 'Held',
    cancelled: 'Cancelled',
    approved: 'Approved',
  },
  track: {
    project: 'Project track',
    launch: 'Launch track',
  },
  group: {
    core: 'Core Team',
    extended: 'Extended Team',
    customer: 'Customer',
    pmc: 'PMC',
  },
  ruleCategory: {
    incomplete: 'Incomplete',
    overdue: 'Overdue',
    notBuilt: 'Not established',
    pendingApproval: 'Pending approval',
    dueSoon: 'Due soon',
  },
  gateStatus: {
    done: 'Completed',
    closed: 'Closed',
    inProgress: 'In progress',
    pending: 'Not started',
  },
  intent: {
    redAlerts: 'Red-flag risks',
    gateGap: 'Gate review gaps',
    weeklyReport: 'Weekly report',
    dueTasks: 'Due tasks',
    ownerQuery: 'Owner lookup',
    phaseInfo: 'Phase info',
    launchInfo: 'Launch info',
    progress: 'Progress stats',
    fallback: 'General Q&A',
  },
  historyField: {
    status: 'Status',
    owner_role: 'Owner',
    due_date: 'Due date',
    task_nature: 'Task nature',
    priority: 'Priority',
    schedule: 'Schedule window',
    task_name: 'Task name',
    key_points: 'Key points',
    input_desc: 'Input',
    output_desc: 'Output',
    milestone: 'Milestone',
    evidence: 'Evidence',
    approved: 'Approval',
    deviation: 'Deviation waiver',
  },
}

export default en
