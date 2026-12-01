import { defineModuleRoutes } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const sysDefinitions = pageDefinitions.filter((item) => item.id.startsWith('SYS-'))

/** 系统配置页都用定制组件实现（后端字段逐一对齐）。 */
export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'sys',
      moduleLabel: '系统配置',
      pathPrefix: '/sys',
      layout: 'web',
      definitions: sysDefinitions,
      overrides: {
        'SYS-01': { component: () => import('./pages/Sys01Factory.vue') },
        'SYS-02': { component: () => import('./pages/Sys02Dept.vue') },
        'SYS-03': { component: () => import('./pages/Sys03User.vue') },
        'SYS-04': { component: () => import('./pages/Sys04Role.vue') },
        'SYS-05': { component: () => import('./pages/Sys05Log.vue') },
        'SYS-06': { component: () => import('./pages/Sys06Notify.vue') },
        'SYS-07': { component: () => import('./pages/Sys07IpRule.vue') },
        'SYS-08': { component: () => import('./pages/Sys08Wizard.vue') },
        'SYS-11': { component: () => import('./pages/Sys11Feature.vue') },
        'SYS-12': { component: () => import('./pages/Sys12AiModel.vue') },
        'SYS-13': { component: () => import('./pages/Sys13OpenPlatform.vue') },
        'SYS-14': { component: () => import('./pages/Sys14Renew.vue') },
      },
    }).routes,
  ],
}

export default routeModule
