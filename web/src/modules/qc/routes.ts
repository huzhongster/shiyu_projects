import { defineModuleRoutes } from '@/router/moduleHelper'
import type { ModuleOverride } from '@/router/moduleHelper'
import { pageDefinitions } from './definitions'
import './qc.css'

const qcDefinitions = pageDefinitions
  .filter((item) => item.id.startsWith('QC-') || item.id.startsWith('EQ-'))
  .map((item) => (item.contentHeader === undefined ? { ...item, contentHeader: false } : item))

/** 质量与设备页面全部使用专用组件（KPI / 时间轴 / 看板无法用 schema 列表页表达）。 */
const overrides: Record<string, ModuleOverride> = {
  'QC-01': { component: () => import('./pages/Qc01Defect.vue') },
  'QC-02': { component: () => import('./pages/Qc02Rework.vue') },
  'QC-03': { component: () => import('./pages/Qc03Inspection.vue') },
  'QC-04': { component: () => import('./pages/Qc04Trace.vue') },
  'QC-05': { component: () => import('./pages/Qc05Sop.vue') },
  'QC-06': { component: () => import('./pages/Qc06Scrap.vue') },
  'QC-07': { component: () => import('./pages/Qc07Sampling.vue') },
  'QC-08': { component: () => import('./pages/Qc08Concession.vue') },
  'EQ-01': { component: () => import('./pages/Eq01Device.vue') },
  'EQ-02': { component: () => import('./pages/Eq02Maintenance.vue') },
}

export const routeModule = {
  routes: [
    ...defineModuleRoutes({
      module: 'qc',
      moduleLabel: '质量与追溯',
      pathPrefix: '/qc',
      layout: 'web',
      definitions: qcDefinitions,
      overrides,
    }).routes,
  ],
}

export default routeModule
