import type { MessageSchema } from '../../types'
import zhCN from '../zh-CN'

import app from './app'
import nav from './nav'
import common from './common'
import labels from './labels'
import errors from './errors'
import rules from './rules'
import backend from './backend'
import login from './login'
import overview from './overview'
import tasks from './tasks'
import dispatch from './dispatch'
import gantt from './gantt'
import launch from './launch'
import deliverables from './deliverables'
import gates from './gates'
import meetings from './meetings'
import organization from './organization'
import dashboard from './dashboard'
import alerts from './alerts'
import assistant from './assistant'

/** `MessageSchema<typeof zhCN>`：英文缺词 / 多词都会编译失败。 */
const enUS: MessageSchema<typeof zhCN> = {
  app,
  nav,
  common,
  labels,
  errors,
  rules,
  backend,
  login,
  overview,
  tasks,
  dispatch,
  gantt,
  launch,
  deliverables,
  gates,
  meetings,
  organization,
  dashboard,
  alerts,
  assistant,
}

export default enUS
