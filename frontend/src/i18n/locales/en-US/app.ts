import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/app'

const en: MessageSchema<typeof zh> = {
  name: 'PMS-APQP Program Workbench',
  booting: 'Restoring session…',
  logout: 'Sign out',
  logoutOk: 'Signed out',
  language: 'Language',
  sseConnected: 'Live connected',
  sseConnecting: 'Connecting…',
  sseOffline: 'Offline',
  sseTitle: 'SSE connection: {{status}}',
  events: 'Events {{n}}',
  lastEvent: 'Last: {{type}}',
  noEvent: 'No events yet',
  title: '{{page}} · PMS-APQP',
  titleLogin: 'Sign in',
  subtitle: 'Source: 20261003 PMS-APQP reference task list',
  fallbackTitle: 'Project management',
}

export default en
