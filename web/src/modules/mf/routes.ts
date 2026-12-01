import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './mf.css'

const mfDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('MF-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 排产甘特 / 产能日历 / 安灯都是「KPI + 画布/列表 + 单据抽屉」，schema 表达不了。 */
const overrides: Record<string, ModuleOverride> = {
  'MF-01': { component: () => import('./pages/Mf01Gantt.vue') },
  'MF-02': { component: () => import('./pages/Mf02Calendar.vue') },
  'MF-03': { component: () => import('./pages/Mf03Andon.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'mf',
      moduleLabel: '排产与异常',
      pathPrefix: '/mf',
      layout: 'web',
      definitions: mfDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
