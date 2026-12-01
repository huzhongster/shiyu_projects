import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './rd.css'

const rdDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('RD-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 工程变更三页都是「KPI + 列表 + 单据详情」的组合页，schema 表达不了。 */
const overrides: Record<string, ModuleOverride> = {
  'RD-17': { component: () => import('./pages/Rd17Ecn.vue') },
  'RD-18': { component: () => import('./pages/Rd18Impact.vue') },
  'RD-19': { component: () => import('./pages/Rd19Ledger.vue') },
  'RD-20': { component: () => import('./pages/Rd20Drawing.vue') },
  'RD-21': { component: () => import('./pages/Rd21Access.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'rd',
      moduleLabel: '工程变更',
      pathPrefix: '/rd',
      layout: 'web',
      definitions: rdDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
