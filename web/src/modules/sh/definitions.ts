import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'SH-01', title: '登录页', kind: 'F', module: 'sh', moduleLabel: '全局壳与通用', breadcrumbs: ['全局壳与通用', '登录页'] },
  { id: 'SH-02', title: '全局框架', kind: 'C', module: 'sh', moduleLabel: '全局壳与通用', breadcrumbs: ['全局壳与通用', '全局框架'] },
  { id: 'SH-03', title: '全局搜索与快捷键', kind: 'C', module: 'sh', moduleLabel: '全局壳与通用', breadcrumbs: ['全局壳与通用', '全局搜索与快捷键'] },
  { id: 'SH-04', title: '导入导出通用弹窗', kind: 'C', module: 'sh', moduleLabel: '全局壳与通用', breadcrumbs: ['全局壳与通用', '导入导出通用弹窗'] },
  { id: 'SH-05', title: '消息中心与个人菜单', kind: 'C', module: 'sh', moduleLabel: '全局壳与通用', breadcrumbs: ['全局壳与通用', '消息中心与个人菜单'] },
]
