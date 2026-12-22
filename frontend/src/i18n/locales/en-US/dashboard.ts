import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/dashboard'

const en: MessageSchema<typeof zh> = {
  loading: 'Loading live dashboard…',
  kpi: {
    realtime: 'Live connection',
    connected: 'Connected',
    connecting: 'Connecting',
    offline: 'Offline',
    eventsFoot: '{{n}} events received',
    taskTotal: 'Total tasks',
    greenRate: 'Green rate',
    greenFoot: 'G {{g}} · A {{y}} · R {{r}}',
    red: 'Red',
    launchTotal: 'Launch total',
    phase3: 'Phase 3',
  },
  events: {
    title: 'Live event stream (SSE)',
    heartbeat: 'Heartbeat 15s',
    empty: 'No live events yet. Change a task status in another tab and it will show up here instantly.',
    colType: 'Event type',
    colSummary: 'Summary',
    colTime: 'Time',
  },
  workload: {
    title: 'Owner workload (live)',
    owner: 'Owner',
    tasks: 'Tasks',
    share: 'Share',
  },
  due: {
    title: 'Tasks due this week',
    wbs: 'WBS',
    task: 'Task',
    owner: 'Owner',
    due: 'Due',
    status: 'Status',
    empty: 'No tasks due this week',
  },
  alerts: {
    title: 'Alert center',
    empty: 'No alerts',
  },
}

export default en
