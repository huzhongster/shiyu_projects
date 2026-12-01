import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const rptDefinitions = pageDefinitions.filter((item) => item.id.startsWith('RPT-'))

/**
 * RPT-01 报工列表 / RPT-02 创建报工 用定制页面。
 *
 * 报工列表需要「实时试算 + 审批/冲销行操作」，创建报工需要
 * 「选可报工任务 → 防抖试算工资 → 提交（clientUuid 幂等）」，
 * 都不是 schema 列表/表单能表达的。
 *
 * RPT-03 报工审批 / RPT-04 报工冲销 / RPT-05 工资调整单 同样是专用工作台：
 * 审批需要勾选批量通过，冲销需要二次确认与原因留痕，工资调整单有
 * 「加项/扣项 + 期间锁定 + 二级审批」的专属规则。
 */
const overrides: Record<string, ModuleOverride> = {
  'RPT-01': { component: () => import('./pages/Rpt01List.vue') },
  'RPT-02': { component: () => import('./pages/Rpt02Create.vue') },
  'RPT-03': { component: () => import('./pages/Rpt03Approve.vue') },
  'RPT-04': { component: () => import('./pages/Rpt04Reverse.vue') },
  'RPT-05': { component: () => import('./pages/Rpt05WageAdjust.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'rpt',
      moduleLabel: '报工与工资',
      pathPrefix: '/rpt',
      layout: 'web',
      definitions: rptDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
