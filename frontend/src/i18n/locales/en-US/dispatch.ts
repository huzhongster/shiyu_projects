import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/dispatch'

const en: MessageSchema<typeof zh> = {
  loading: 'Summarising dispatch view…',
  title: 'Dispatch summary · {{n}} owners',
  countFoot: 'G {{g}} / A {{y}} / R {{r}} · done rate {{pct}}%',
  phases: 'Phases involved: {{list}}',
  detail: '{{role}} · {{name}} — task details ({{n}})',
  col: {
    wbs: 'WBS',
    phase: 'Phase',
    task: 'Task name',
    nature: 'Class',
    priority: 'Pri.',
    due: 'Due',
    status: 'Status',
  },
}

export default en
