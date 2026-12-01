import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'SYS-01', title: '工厂信息', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '工厂信息'] },
  { id: 'SYS-02', title: '部门管理', kind: 'L', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '部门管理'] },
  { id: 'SYS-03', title: '用户管理', kind: 'L', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '用户管理'] },
  { id: 'SYS-04', title: '角色与权限', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '角色与权限'] },
  { id: 'SYS-05', title: '操作日志', kind: 'L', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '操作日志'] },
  { id: 'SYS-06', title: '消息通知', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '消息通知'] },
  { id: 'SYS-07', title: 'IP 访问限制', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', 'IP 访问限制'] },
  { id: 'SYS-08', title: '初始化向导', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '初始化向导'] },
  { id: 'SYS-11', title: '能力开关', kind: 'L', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '能力开关'] },
  { id: 'SYS-12', title: '大模型配置', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '大模型配置'] },
  { id: 'SYS-13', title: '开放平台', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '开放平台'] },
  { id: 'SYS-14', title: '续费中心', kind: 'C', module: 'sys', moduleLabel: '系统配置', breadcrumbs: ['系统配置', '续费中心'] },
]
