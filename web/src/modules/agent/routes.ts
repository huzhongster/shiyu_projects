import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './agent.css'

const agentDefinitions = pageDefinitions.filter((item) => item.id.startsWith('AGENT-'))

/**
 * 7 个页面全部走专用组件。
 *
 * - `AGENT-01` 卡片墙，点卡片进对应工作台；
 * - `AGENT-02/03/06/07` 复用 `AgentConsole`（单轮 + 流式过程时间线）；
 * - `AGENT-04` 工单对话（多轮，`thread` 续接）；
 * - `AGENT-05` 派工（待办建议 + 一键下发）。
 */
const overrides: Record<string, ModuleOverride> = {
  'AGENT-01': { component: () => import('./pages/AgentMarket.vue') },
  'AGENT-02': { component: () => import('./pages/AgentRisk.vue') },
  'AGENT-03': { component: () => import('./pages/AgentBrief.vue') },
  'AGENT-04': { component: () => import('./pages/AgentChatPage.vue') },
  'AGENT-05': { component: () => import('./pages/AgentDispatch.vue') },
  'AGENT-06': { component: () => import('./pages/AgentRca.vue') },
  'AGENT-07': { component: () => import('./pages/AgentException.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'agent',
      moduleLabel: 'Agent 市场',
      pathPrefix: '/agent',
      layout: 'web',
      definitions: agentDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
