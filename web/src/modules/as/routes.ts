import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './as.css'

const asDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('AS-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

const overrides: Record<string, ModuleOverride> = {
  'AS-01': { component: () => import('./pages/As01Intake.vue') },
  'AS-02': { component: () => import('./pages/As02Complaints.vue') },
  'AS-03': { component: () => import('./pages/As03Orders.vue') },
  'AS-04': { component: () => import('./pages/As04Insights.vue') },
  'AS-05': { component: () => import('./pages/As05Voice.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'as',
      moduleLabel: '售后与客诉',
      pathPrefix: '/as',
      layout: 'web',
      definitions: asDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
