import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const kioskDefinitions = pageDefinitions.filter((item) => item.id.startsWith('KIO-'))
const screenDefinitions = pageDefinitions.filter((item) => item.id.startsWith('SCR-'))

/** 大屏播放页走专用组件（令牌解析 + 数据轮询无法用 schema 表达）。 */
const screenOverrides: Record<string, ModuleOverride> = {
  'SCR-01': { component: () => import('./pages/Scr01Screen.vue') },
  'SCR-02': { component: () => import('./pages/Scr02AndonBoard.vue') },
}

/**
 * KIO-01 报工工作台用定制组件：
 * 车间工位屏需要「任务卡片流 + 扫码定位 + 一键报工」，schema 的 KPI + sections 只能渲染静态占位。
 * `TerminalLayout` 是裸 `<main>`，所以页面自带顶栏（工厂/时间/刷新/返回）。
 */
const kioskOverrides: Record<string, ModuleOverride> = {
  'KIO-01': { component: () => import('./pages/Kio01Board.vue') },
  'KIO-03': { component: () => import('./pages/Kio03Pda.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'terminal',
      moduleLabel: '终端与大屏',
      pathPrefix: '/terminal',
      layout: 'terminal',
      device: 'kiosk',
      definitions: kioskDefinitions,
      overrides: kioskOverrides,
    }).routes,
    ...defineModuleRoutes({
      module: 'terminal',
      moduleLabel: '终端与大屏',
      pathPrefix: '/screen',
      layout: 'terminal',
      device: 'screen',
      definitions: screenDefinitions,
      overrides: screenOverrides,
    }).routes,
  ],
}

export default routeModule
