import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/alerts'

const en: MessageSchema<typeof zh> = {
  kpi: {
    realtime: 'Live connection',
    realtimeFoot: 'Auto-refresh on scan events',
    active: 'Currently active',
    activeFoot: 'Open + ignored',
    open: 'Open',
    high: 'High severity',
    highFoot: 'Medium {{m}} · Low {{l}}',
    ignored: 'Ignored',
    resolved: 'Resolved',
  },
  title: 'Alert center · daily scan on key milestones',
  ruleCount: '{{n}} rules',
  scanning: 'Scanning…',
  scanNow: 'Scan now',
  filter: {
    severity: 'Severity',
    status: 'Status',
    statusDefault: 'Open (default)',
    track: 'Track',
    rule: 'Rule',
    all: 'All',
  },
  loading: 'Loading alerts…',
  col: {
    severity: 'Severity',
    rule: 'Rule',
    content: 'Alert',
    node: 'Key milestone',
    delta: 'Remaining / overdue',
    owner: 'Owner',
    status: 'Status',
    actions: 'Actions',
  },
  empty: 'No alerts match the current filters',
  act: {
    ignore: 'Ignore',
    resolve: 'Resolve',
    restore: 'Reopen',
  },
  footer: '{{n}} alerts · sorted by severity and days overdue · ignored alerts are not overwritten by scans',
  rulesTitle: 'Alert rule catalogue (computed daily from key milestone dates)',
  ruleCol: {
    rule: 'Rule',
    category: 'Category',
    track: 'Track',
    condition: 'Trigger condition',
    hits: 'Hits',
  },
  scanOk: 'Scan complete',
  scanOkDetail: '{{c}} created · {{u}} updated · {{r}} resolved · {{t}} currently active',
  scanFail: 'Scan failed',
  ackOk: 'Status updated',
  ackOkDetail: '{{title}} → {{next}}',
  ackFail: 'Operation failed',
}

export default en
