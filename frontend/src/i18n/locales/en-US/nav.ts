import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/nav'

const en: MessageSchema<typeof zh> = {
  groups: {
    execution: 'Project execution',
    delivery: 'Delivery & reviews',
    launch: 'Launch',
    insight: 'Organization & insights',
  },
  items: {
    overview: 'Overview',
    tasks: 'PMS Tasks',
    dispatch: 'Dispatch',
    gantt: 'Gantt',
    launch: 'Launch',
    deliverables: 'Deliverables',
    gates: 'Gate Reviews',
    meetings: 'Meetings',
    organization: 'Organization',
    alerts: 'Alerts',
    dashboard: 'Dashboard',
    assistant: 'AI Assistant',
  },
  titles: {
    overview: 'Project Overview',
    tasks: 'PMS Task List',
    dispatch: 'Task Dispatch',
    gantt: 'Project Gantt',
    launch: 'Launch Management (SOP Launch)',
    deliverables: 'Deliverables / Gate Evidence',
    gates: 'Gate Review (GR)',
    meetings: 'Meetings & Invitations',
    organization: 'Organization & Roles',
    dashboard: 'Live Dashboard',
    alerts: 'Alert Center',
    assistant: 'AI Project Assistant',
  },
}

export default en
