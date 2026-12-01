import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './inv.css'

const invDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('INV-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/**
 * 库存管理全部使用专用组件：账实相符对账、单据过账、盘点差异、齐套与预警
 * 都无法用通用 schema 页面表达。
 */
const overrides: Record<string, ModuleOverride> = {
  'INV-01': { component: () => import('./pages/Inv01Balance.vue') },
  'INV-02': { component: () => import('./pages/Inv02Inbound.vue') },
  'INV-03': { component: () => import('./pages/Inv03Outbound.vue') },
  'INV-04': { component: () => import('./pages/Inv04Transfer.vue') },
  'INV-05': { component: () => import('./pages/Inv05Stocktake.vue') },
  'INV-06': { component: () => import('./pages/Inv06Adjust.vue') },
  'INV-07': { component: () => import('./pages/Inv07Txn.vue') },
  'INV-08': { component: () => import('./pages/Inv08Summary.vue') },
  'INV-09': { component: () => import('./pages/Inv09Kitting.vue') },
  'INV-10': { component: () => import('./pages/Inv10Alert.vue') },
  'INV-11': { component: () => import('./pages/Inv11Aging.vue') },
  'INV-12': { component: () => import('./pages/Inv12Batch.vue') },
  'INV-13': { component: () => import('./pages/Inv13LabelPrint.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'inv',
      moduleLabel: '库存管理',
      pathPrefix: '/inv',
      layout: 'web',
      definitions: invDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
