import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './bas.css'

const basDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('BAS-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/**
 * 专用页面覆盖表。
 *
 * 通用 schema 列表页只会渲染「编号/名称/分类/负责人/数量/状态/创建时间」这类
 * 编造列并且不接后端，以下是必须自己实现的页面：
 * - BAS-01 删除前要先查「被多少产品引用」（`GET /units/{id}/usage`）并据此禁用删除；
 * - BAS-02 是「左选产品 + 右侧可编辑换算表」，提交走整表替换；
 * - BAS-03 物料清单是「左配方 + 右用料明细」的主从工作台；
 * - BAS-05 工艺路线是「左路线 + 右工序链」，工序图由后端 `route_graph` 建好后回显；
 * - BAS-09 需要阶梯编辑 + 试算（`POST /pay-schemes/{id}/simulate`）；
 * - BAS-13 是导入中心，与 CFG-11 共用 `components/business/ImportCenter.vue`。
 */
const overrides: Record<string, ModuleOverride> = {
  'BAS-01': { component: () => import('./pages/Bas01Unit.vue') },
  'BAS-02': { component: () => import('./pages/Bas02Product.vue') },
  'BAS-03': { component: () => import('./pages/Bas03Bom.vue') },
  'BAS-04': { component: () => import('./pages/Bas04Process.vue') },
  'BAS-05': { component: () => import('./pages/Bas05Route.vue') },
  'BAS-06': { component: () => import('./pages/Bas06Defect.vue') },
  'BAS-07': { component: () => import('./pages/Bas07Warehouse.vue') },
  'BAS-08': { component: () => import('./pages/Bas08Employee.vue') },
  'BAS-09': { component: () => import('./pages/Bas09PayScheme.vue') },
  'BAS-10': { component: () => import('./pages/Bas10Customer.vue') },
  'BAS-11': { component: () => import('./pages/Bas11Supplier.vue') },
  'BAS-12': { component: () => import('./pages/Bas12PriceList.vue') },
  'BAS-13': { component: () => import('./pages/Bas13Import.vue') },
  'BAS-14': { component: () => import('./pages/Bas14Skill.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'bas',
      moduleLabel: '基础数据',
      pathPrefix: '/bas',
      layout: 'web',
      definitions: basDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
