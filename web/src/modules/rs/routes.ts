import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './rs.css'

const rsDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('RS-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 报表页全部替换为专用组件（schema 列表页无法表达 KPI / 图表 / 冻结列）。 */
const overrides: Record<string, ModuleOverride> = {
  'RS-01': { component: () => import('./pages/Rs01Progress.vue') },
  'RS-02': { component: () => import('./pages/Rs02Output.vue') },
  'RS-03': { component: () => import('./pages/Rs03Summary.vue') },
  'RS-04': { component: () => import('./pages/Rs04Wip.vue') },
  'RS-05': { component: () => import('./pages/Rs05Defect.vue') },
  'RS-06': { component: () => import('./pages/Rs06Employee.vue') },
  'RS-07': { component: () => import('./pages/Rs07Wage.vue') },
  'RS-08': { component: () => import('./pages/Rs08Stock.vue') },
  'RS-09': { component: () => import('./pages/Rs09Custom.vue') },
  'RS-10': { component: () => import('./pages/Rs10Board.vue') },
  'RS-11': { component: () => import('./pages/Rs11Designer.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'rs',
      moduleLabel: '报表看板',
      pathPrefix: '/rs',
      layout: 'web',
      definitions: rsDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
