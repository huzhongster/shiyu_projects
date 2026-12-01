import { defineModuleRoutes } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const cfgDefinitions = pageDefinitions.filter((item) => item.id.startsWith('CFG-'))

/** 配置页都用定制组件实现（schema 引擎只覆盖通用列表/表单）。 */
export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'cfg',
      moduleLabel: '自定义配置',
      pathPrefix: '/cfg',
      layout: 'web',
      definitions: cfgDefinitions,
      overrides: {
        'CFG-01': { component: () => import('./pages/Cfg01Fields.vue') },
        'CFG-02': { component: () => import('./pages/Cfg02Layout.vue') },
        'CFG-03': { component: () => import('./pages/Cfg03NumberRules.vue') },
        'CFG-04': { component: () => import('./pages/Cfg04ValidateRules.vue') },
        'CFG-05': { component: () => import('./pages/Cfg05PrintTemplates.vue') },
        'CFG-06': { component: () => import('./pages/Cfg06Events.vue') },
        'CFG-07': { component: () => import('./pages/Cfg07Views.vue') },
        'CFG-08': { component: () => import('./pages/Cfg08MobileCards.vue') },
        'CFG-09': { component: () => import('./pages/Cfg09Quota.vue') },
        'CFG-10': { component: () => import('./pages/Cfg10Pack.vue') },
        'CFG-11': { component: () => import('./pages/Cfg11Import.vue') },
      },
    }).routes,
  ],
}

export default routeModule
