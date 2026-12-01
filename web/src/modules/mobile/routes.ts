import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const mobDefinitions = pageDefinitions.filter((item) => item.id.startsWith('MOB-'))

/** MOB-01~08 都要为「一只手、戴手套、强光下」重排版式，通用渲染器给不了这种密度。 */
const overrides: Record<string, ModuleOverride> = {
  'MOB-01': { component: () => import('./pages/Mob01Bind.vue') },
  'MOB-02': { component: () => import('./pages/Mob02Home.vue') },
  'MOB-03': { component: () => import('./pages/Mob03ScanReport.vue') },
  'MOB-04': { component: () => import('./pages/Mob04Tasks.vue') },
  'MOB-05': { component: () => import('./pages/Mob05TaskDetail.vue') },
  'MOB-06': { component: () => import('./pages/Mob06Wage.vue') },
  'MOB-07': { component: () => import('./pages/Mob07Drawings.vue') },
  'MOB-08': { component: () => import('./pages/Mob08Voice.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'mobile',
      moduleLabel: '移动端',
      pathPrefix: '/mobile',
      layout: 'mobile',
      definitions: mobDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
