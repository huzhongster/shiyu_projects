import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './pur.css'

const purDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('PUR-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 采购管理页面全部使用专用组件（来料检验、不良处置、补货建议、履约风险无法用通用 schema 页面表达）。 */
const overrides: Record<string, ModuleOverride> = {
  'PUR-01': { component: () => import('./pages/Pur01Order.vue') },
  'PUR-02': { component: () => import('./pages/Pur02Receipt.vue') },
  'PUR-03': { component: () => import('./pages/Pur03Return.vue') },
  'PUR-04': { component: () => import('./pages/Pur04Item.vue') },
  'PUR-05': { component: () => import('./pages/Pur05Replenish.vue') },
  'PUR-06': { component: () => import('./pages/Pur06Fulfillment.vue') },
  'PUR-07': { component: () => import('./pages/Pur07Mrp.vue') },
  'PUR-08': { component: () => import('./pages/Pur08Suggest.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'pur',
      moduleLabel: '采购管理',
      pathPrefix: '/pur',
      layout: 'web',
      definitions: purDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
