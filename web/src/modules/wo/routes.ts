import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'

const woDefinitions = pageDefinitions.filter((item) => item.id.startsWith('WO-'))

/**
 * 生产管理定制页面。
 *
 * * WO-01 工单：列表 + 状态筛选 + 行内快捷动作（开工/完工/取消/加急）+ 详情抽屉；
 * * WO-02 创建工单：真实接口建单，选产品自动带单位，保存后按工艺路线生成工序任务；
 * * WO-03 工单编辑：复用 WO-02 表单（`/wo/WO-03?id=xx`），提交走 `PUT /work-orders/{id}`；
 * * WO-04 工单详情：进度泳道（`ProcessRail`）+ 领料摘要 + 报工流水，`/wo/WO-04?id=xx`；
 * * WO-05 任务：任务列表 + `allowedEvents` 驱动的动作（派工/开工/完工/跳过/重置）；
 * * WO-06 派工与改派：未派工任务池 + 批量派工 + 改派（含派工记录）；
 * * WO-07 流转卡与标签打印：模板选择 + A4 套打预览 + 条码/二维码直出；
 * * WO-08 工单导入导出：Excel/CSV 模板下载、预检、执行与错误下载；
 * * WO-09 委外单：单号/供应商/回厂进度 + 发外/回厂/取消/关闭；
 * * WO-10 领料退料：按 BOM 需求领退料，行内上限 = 剩余需求 / 已领净额。
 */
const overrides: Record<string, ModuleOverride> = {
  'WO-01': { component: () => import('./pages/Wo01List.vue') },
  'WO-02': { component: () => import('./pages/Wo02Create.vue') },
  'WO-03': { component: () => import('./pages/Wo02Create.vue') },
  'WO-04': { component: () => import('./pages/Wo04Detail.vue') },
  'WO-05': { component: () => import('./pages/Wo05Tasks.vue') },
  'WO-06': { component: () => import('./pages/Wo06Dispatch.vue') },
  'WO-07': { component: () => import('./pages/Wo07Labels.vue') },
  'WO-08': { component: () => import('./pages/Wo08Import.vue') },
  'WO-09': { component: () => import('./pages/Wo09Outsource.vue') },
  'WO-10': { component: () => import('./pages/Wo10Issue.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'wo',
      moduleLabel: '生产管理',
      pathPrefix: '/wo',
      layout: 'web',
      definitions: woDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
