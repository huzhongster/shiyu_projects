import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'MOB-01', title: '登录与绑定', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '登录与绑定'], device: 'mobile' as const },
  { id: 'MOB-02', title: '首页', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '首页'], device: 'mobile' as const },
  { id: 'MOB-03', title: '扫码报工', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '扫码报工'], device: 'mobile' as const },
  { id: 'MOB-04', title: '我的任务', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '我的任务'], device: 'mobile' as const },
  { id: 'MOB-05', title: '任务详情', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '任务详情'], device: 'mobile' as const },
  { id: 'MOB-06', title: '我的工资', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '我的工资'], device: 'mobile' as const },
  { id: 'MOB-07', title: '图纸查看', kind: 'D', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '图纸查看'], device: 'mobile' as const },
  { id: 'MOB-08', title: '语音报工', kind: 'M', module: 'mobile', moduleLabel: '移动端', breadcrumbs: ['移动端', '语音报工'], device: 'mobile' as const },
]
