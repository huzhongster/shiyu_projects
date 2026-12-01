import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const shDefinitions = pageDefinitions.filter((item) => item.id.startsWith('SH-'))
const loginDefinitions = shDefinitions.filter((item) => item.id === 'SH-01')
const consoleDefinitions = shDefinitions.filter((item) => item.id !== 'SH-01')

/**
 * SH-01 登录页是**独立布局**（`layout: 'none'`）：它没有侧栏、没有面包屑，
 * 也不该被 AppShell 包起来，否则用户第一眼看到的是「登录框嵌在后台里」。
 * 其余 SH 页面仍然挂在主框架下，所以这里分两次注册。
 */
const loginOverrides: Record<string, ModuleOverride> = {
  'SH-01': { component: () => import('./pages/Sh01Login.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'sh',
      moduleLabel: '全局壳与通用',
      pathPrefix: '/sh',
      layout: 'none',
      definitions: loginDefinitions,
      overrides: loginOverrides,
    }).routes,
    ...defineModuleRoutes({
      module: 'sh',
      moduleLabel: '全局壳与通用',
      pathPrefix: '/sh',
      layout: 'web',
      definitions: consoleDefinitions,
    }).routes,
  ],
}

export default routeModule
