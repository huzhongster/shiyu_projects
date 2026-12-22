import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/rules'

const en: MessageSchema<typeof zh> = {
  TASK_OVERDUE: {
    label: 'Task overdue and incomplete',
    description: 'Task due date has passed and it is not complete (no evidence uploaded and approved)',
  },
  TASK_DUE_SOON: {
    label: 'Task due soon',
    description: 'Task due date is approaching and it is not complete (window set by alert_due_soon_days)',
  },
  TASK_NO_SCHEDULE: {
    label: 'Task has no schedule',
    description: 'Task is missing planned start/end dates',
  },
  DELIVERABLE_OVERDUE: {
    label: 'Deliverable incomplete',
    description: 'The linked task milestone date has passed but the deliverable is still incomplete',
  },
  GATE_OVERDUE: {
    label: 'Gate review overdue and open',
    description: 'Review date has passed but the gate review is still open',
  },
  GATE_DUE_SOON: {
    label: 'Gate review upcoming',
    description: 'Review date is approaching and the gate review has not started',
  },
  GATE_PENDING_DECISION: {
    label: 'Gate review awaiting decisions',
    description: 'Review date reached but some committee members have not voted',
  },
  GATE_ACTION_OVERDUE: {
    label: 'Corrective action overdue',
    description: 'Gate corrective action is past due and not closed (blockers are high severity)',
  },
  MILESTONE_OVERDUE: {
    label: 'Commercial milestone overdue',
    description: 'S1-S5 milestone date has passed and it is not achieved',
  },
  MILESTONE_DUE_SOON: {
    label: 'Commercial milestone due soon',
    description: 'S1-S5 milestone date is approaching and it is not achieved',
  },
  MILESTONE_NOT_STARTED: {
    label: 'Milestone not started',
    description: 'Milestone is not started, or has no milestone date',
  },
  LAUNCH_NODE_OVERDUE: {
    label: 'Launch milestone overdue',
    description: 'Launch milestone date has passed and it is incomplete',
  },
  LAUNCH_NODE_DUE_SOON: {
    label: 'Launch milestone due soon',
    description: 'Launch milestone date is approaching and it is incomplete',
  },
  PROJECT_KEYNODE: {
    label: 'Project key-node risk',
    description: 'SOP / full-ramp milestone is overdue or approaching',
  },
}

export default en
