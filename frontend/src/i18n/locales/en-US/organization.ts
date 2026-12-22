import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/organization'

const en: MessageSchema<typeof zh> = {
  loading: 'Loading organization data…',
  rolesTitle: 'Project role matrix ({{n}} roles)',
  roleCol: {
    role: 'Role',
    fullName: 'Full name',
    duty: 'Responsibility',
    keyNodes: 'Key milestones',
    team: 'Team',
    members: 'Members',
  },
  rosterTitle: 'Team roster ({{n}} people)',
  allTeams: 'All teams',
  memberCol: {
    code: 'ID',
    name: 'Name',
    role: 'Role',
    title: 'Job title',
    duty: 'Duties',
    email: 'Email',
    team: 'Team',
  },
  noEmail: 'No email configured',
  group: {
    pmTeam: 'Project management team',
    extended: 'Extended team',
    pmc: 'PMC review board',
    customer: 'Customer',
  },
}

export default en
