import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './fin.css'

/** 财务成本模块全部为手写页面（金额口径复杂，通用 schema 页面表达不了）。 */
const overrides: Record<string, ModuleOverride> = {
  'FIN-01': { component: () => import('./pages/Fin01Receivable.vue') },
  'FIN-02': { component: () => import('./pages/Fin02Payable.vue') },
  'FIN-03': { component: () => import('./pages/Fin03Settlement.vue') },
  'FIN-04': { component: () => import('./pages/Fin04Aging.vue') },
  'FIN-05': { component: () => import('./pages/Fin05Statement.vue') },
  'FIN-06': { component: () => import('./pages/Fin06OrderMargin.vue') },
}

export const routeModule = {
  routes: defineModuleRoutes({
    module: 'fin',
    moduleLabel: '财务成本',
    pathPrefix: '/fin',
    layout: 'web',
    definitions: pageDefinitions,
    overrides,
  }).routes,
}

export default routeModule
