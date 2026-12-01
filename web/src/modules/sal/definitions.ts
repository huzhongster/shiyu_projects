import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'SAL-01', title: '销售订单', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '销售订单'] },
  { id: 'SAL-02', title: '销售发货', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '销售发货'] },
  { id: 'SAL-03', title: '履约助手', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '履约助手'] },
  { id: 'SAL-04', title: '销售明细', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '销售明细'] },
  { id: 'SAL-05', title: '销售退货', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '销售退货'] },
  { id: 'SAL-06', title: '客户价目表', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '客户价目表'] },
  { id: 'SAL-07', title: '报价单', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '报价单'] },
  { id: 'SAL-08', title: '报价工作台', kind: 'L', module: 'sal', moduleLabel: '销售管理', breadcrumbs: ['销售管理', '报价工作台'] },
]
