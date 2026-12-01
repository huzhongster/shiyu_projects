import type { PageDefinition } from '@/pages/_engine/schemaFactory'

/**
 * 生产管理模块页面定义。
 *
 * 标题与左侧导航（`app/navigation.ts` 的「生产管理」分组）保持一致；
 * 手写组件页面统一 `contentHeader: false` —— 由页面自己的 `CfgLayout` 头部承载标题与操作区，
 * 避免「面包屑标题 + 页面内标题」两层重复。
 */
export const pageDefinitions: PageDefinition[] = [
  { id: 'WO-01', title: '工单', kind: 'L', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单'], contentHeader: false },
  { id: 'WO-02', title: '创建工单', kind: 'F', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单', '创建工单'] },
  { id: 'WO-03', title: '工单编辑与操作记录', kind: 'F', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单', '工单编辑与操作记录'] },
  { id: 'WO-04', title: '工单详情', kind: 'D', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单', '工单详情'], contentHeader: false },
  { id: 'WO-05', title: '任务', kind: 'L', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '任务'], contentHeader: false },
  { id: 'WO-06', title: '派工与改派', kind: 'C', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '任务', '派工与改派'] },
  { id: 'WO-07', title: '流转卡与标签打印', kind: 'C', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单', '流转卡与标签打印'] },
  { id: 'WO-08', title: '工单导入与导出', kind: 'C', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '工单', '工单导入与导出'] },
  { id: 'WO-09', title: '委外单', kind: 'L', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '委外单'], contentHeader: false },
  { id: 'WO-10', title: '领料退料', kind: 'F', module: 'wo', moduleLabel: '生产管理', breadcrumbs: ['生产管理', '领料退料'], contentHeader: false },
]
