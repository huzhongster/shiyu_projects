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

/**
 * 中文词条聚合器（**基准语言**）。
 * 新增页面时：在 zh-CN / en-US 各建同名文件，并同时注册到两个聚合器。
 */
const zhCN = {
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

export default zhCN
