import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/gantt'

const en: MessageSchema<typeof zh> = {
  loading: 'Generating Gantt chart…',
  title: 'Gantt · {{track}} (W{{min}} – W{{max}}, {{n}} bars)',
  trackProject: 'PMS project tasks',
  trackLaunch: 'SOP launch tasks',
  colorByStatus: 'Colour by status',
  colorByPhase: 'Colour by phase',
  hint: 'Hover a bar for task details; scroll horizontally for all weeks.',
  statusLabel: 'Status',
  taskHead: 'Task',
  legendLight: '{{v}}',
  milestoneHint: '◆ marks a milestone',
  milestoneTitle: 'Milestones',
  milestoneEmpty: 'No milestones',
  col: {
    wbs: 'WBS',
    task: 'Task',
    owner: 'Owner',
    window: 'Window',
    milestone: 'Milestone',
    status: 'Status',
  },
}

export default en
