import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './sal.css'

const salDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('SAL-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 销售管理页面全部使用专用组件（KPI、履约风险、打印送货单无法用通用 schema 页面表达）。 */
const overrides: Record<string, ModuleOverride> = {
  'SAL-01': { component: () => import('./pages/Sal01Order.vue') },
  'SAL-02': { component: () => import('./pages/Sal02Shipment.vue') },
  'SAL-03': { component: () => import('./pages/Sal03Fulfillment.vue') },
  'SAL-04': { component: () => import('./pages/Sal04Item.vue') },
  'SAL-05': { component: () => import('./pages/Sal05Return.vue') },
  'SAL-06': { component: () => import('./pages/Sal06PriceList.vue') },
  'SAL-07': { component: () => import('./pages/Sal07Quotation.vue') },
  'SAL-08': { component: () => import('./pages/Sal08QuoteWorkbench.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'sal',
      moduleLabel: '销售管理',
      pathPrefix: '/sal',
      layout: 'web',
      definitions: salDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
