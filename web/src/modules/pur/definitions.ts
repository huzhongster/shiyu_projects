import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'PUR-01', title: '采购订单', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '采购订单'] },
  { id: 'PUR-02', title: '采购收货', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '采购收货'] },
  { id: 'PUR-03', title: '采购退货', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '采购退货'] },
  { id: 'PUR-04', title: '采购明细', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '采购明细'] },
  { id: 'PUR-05', title: '智能补货', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '智能补货'] },
  { id: 'PUR-06', title: '采购履约', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', '采购履约跟踪'] },
  { id: 'PUR-07', title: 'MRP 运算', kind: 'R', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', 'MRP 物料需求运算'] },
  { id: 'PUR-08', title: '采购建议', kind: 'L', module: 'pur', moduleLabel: '采购管理', breadcrumbs: ['采购管理', 'MRP 采购建议'] },
]
