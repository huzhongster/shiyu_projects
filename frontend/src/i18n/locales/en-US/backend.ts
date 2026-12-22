import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/backend'

const en: MessageSchema<typeof zh> = {
  channel: {
    feishu: 'Feishu Calendar',
    email: 'Email',
    teams: 'Teams meeting',
  },
  scope: {
    team: 'Project team',
    all: 'All staff',
    launch_team: 'Launch team',
    launch_all: 'All launch staff',
    pmc: 'PMC',
    custom: 'Custom',
  },
  historyAction: {
    create: 'Created',
    update: 'Updated',
    delete: 'Deleted',
    restore: 'Restored',
  },
  yesNo: {
    yes: 'Yes',
    no: 'No',
  },
}

export default en
